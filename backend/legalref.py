"""
Optional grounding against a local French law reference (local-legal-ref).

Unlike web search, this source never leaves the machine: the separate
local-legal-ref project serves public codes and case law over a local REST API
(host.docker.internal:8001 by default). We send it the question and get back
relevant extracts. No case material travels, and privilege isn't in play since
the corpus is public.

The merge with the case RAG happens at the text level. Both projects run the
same embedding model (bge-m3) but keep separate vector stores, and their vectors
are never compared — we're pooling text passages, which the writer and then the
verifier treat like any other source. If the service is down, we degrade
quietly: no extracts, no error surfaced to the user.
"""

import datetime as dt
import logging
import re
import time

import config
import httpx

log = logging.getLogger(__name__)

# ts_headline wraps matched terms in <b>…</b> on extracts from the lexical
# channel. Strip them so we don't feed markup into the model's context.
_HL = re.compile(r"</?b>", re.IGNORECASE)


def _cite(hit: dict) -> str:
    """Build a readable citation label.

    For an article this includes the temporal axis (state plus date of force),
    which is what stops you citing "article 1382" without noticing it was
    renumbered to 1240. Those fields come with extracts from the lexical
    channel; extracts from the vector channel carry a thinner reference, hence
    the fallbacks to the title and then to the fond.
    """
    ref = hit.get("ref") or {}
    if hit.get("kind") == "article" and ref.get("num"):
        label = f"{ref.get('code') or 'Légifrance'}, art. {ref['num']}"
        etat, debut = ref.get("etat"), ref.get("date_debut")
        if etat and debut:
            label += f" · {etat.lower()} depuis {debut}"
        elif debut:
            label += f" · en vigueur au {debut}"
        return label
    if hit.get("kind") == "decision" and (ref.get("num_affaire") or ref.get("ecli")):
        jur = ref.get("juridiction") or "Décision"
        num = ref.get("num_affaire") or ref.get("ecli")
        date = ref.get("date")
        return f"{jur} · {num}" + (f" ({date})" if date else "")
    # Vector-channel hits have a stripped-down reference.
    if hit.get("titre"):
        return hit["titre"]
    return f"Légifrance ({hit['fond']})" if hit.get("fond") else "Légifrance"


# Always hybrid. There's nothing to work out at request time, because
# `list_bases()` only ever offers sources whose vector index is finished: what
# isn't fully searchable isn't selectable, so it's never queried.
#
# This replaced a guard that chose the mode from the reference service's global
# coverage. That threshold was unreachable — indexing a firm's five codes to
# 100% still leaves the all-sources average at 1.8%, so hybrid would never have
# switched on, not even for a code that was completely ready.
#
# Fusion is its own guard anyway: RRF keeps whatever full-text found and the
# vector channel can only add to it. Checked against a source with a 0% index —
# the per-source filter applies to the vector channel too, which returns nothing
# rather than results from somewhere else. Hybrid degrades cleanly into
# full-text without ever losing what full-text alone would have found.
_MODE = "hybrid"


async def search(
    query: str,
    fond: str | None = None,
    code: str | None = None,
    limit: int | None = None,
    at_date: str | None = None,
) -> list[dict]:
    """Query local-legal-ref, optionally scoped to one source.

    Returns [{text, source, score}], or [] if the service is unreachable.

    `code` targets one specific code ("Code civil") and therefore articles;
    `fond` targets a case-law source ("CASS") and therefore decisions. With
    neither, it searches the whole corpus. `text` is the extract handed to the
    model, `source` the label shown to the user.

    `at_date` (ISO) pins which state of the law is queried, defaulting to today.
    Without that bound the DILA corpus also returns versions that aren't
    applicable yet: measured on "droit au silence" in the Code de procédure
    pénale, the top three extracts came from the November 2025 recodification,
    which takes effect on 1 January 2029. Relevant, but not the law in force —
    and a lawyer citing that is simply wrong. A deferred repeal is kept, though:
    that text still applies today, which is exactly what was asked for.
    """
    limit = limit or config.LEGALREF_LIMIT
    params: dict = {"q": query, "limit": limit}
    if code:
        params["code"] = code
        params["type"] = "article"
    elif fond:
        params["fond"] = fond
        params["type"] = "decision"
    params["mode"] = _MODE
    params["date"] = at_date or dt.date.today().isoformat()
    try:
        async with httpx.AsyncClient(timeout=config.LEGALREF_TIMEOUT) as client:
            resp = await client.get(f"{config.LEGALREF_URL}/search", params=params)
            resp.raise_for_status()
            hits = resp.json().get("hits", [])
    except Exception as e:  # service down, timeout, unexpected payload…
        # A timeout exception stringifies to nothing, which logged as
        # "unavailable ()" — impossible to tell apart from a stopped service.
        log.warning(
            "local-legal-ref unavailable (%s) — skipping Légifrance grounding",
            f"{type(e).__name__}: {e}" if not str(e) else e,
        )
        return []

    out: list[dict] = []
    for h in hits:
        extrait = _HL.sub("", (h.get("extrait") or "")).strip()
        if not extrait:
            continue
        out.append({"text": extrait, "source": _cite(h), "score": float(h.get("score") or 0.0)})
    return out


_bases_cache: tuple[float, dict] | None = None


async def list_bases() -> dict:
    """Sources local-legal-ref offers for selection (case law + codes).

    Returns {"jurisprudence": [...], "codes": [...]}, empty if the service isn't
    there.

    We ask only for fully vectorised sources (`complet=true`). That's what makes
    `_MODE = "hybrid"` safe unconditionally: a lawyer can't tick a half-indexed
    code, so no search ever leans on a partial index. A source missing from the
    list isn't broken — it isn't ready, and indexing will make it appear.

    Cached, because the UI polls this to work out whether the reference service
    is reachable. Server-side it costs a GROUP BY over a million-plus decisions,
    measured at up to 10.7s cold while indexing was running, and the contents
    only change on a reindex.
    """
    global _bases_cache
    now = time.monotonic()
    if _bases_cache and now - _bases_cache[0] < config.LEGALREF_BASES_TTL:
        return _bases_cache[1]
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            resp = await client.get(f"{config.LEGALREF_URL}/bases", params={"complet": "true"})
            resp.raise_for_status()
            data = resp.json()
            bases = {
                "jurisprudence": data.get("jurisprudence", []),
                "codes": data.get("codes", []),
            }
    except Exception as e:
        log.warning("local-legal-ref unavailable (%s) — no Légifrance sources", e)
        # A missing service needs to be re-detected quickly, since that's what
        # makes the Légifrance section reappear in the UI. So we don't hold on
        # to the failure as long as we would a valid catalogue.
        _bases_cache = (now - config.LEGALREF_BASES_TTL + 3, {"jurisprudence": [], "codes": []})
        return _bases_cache[1]
    _bases_cache = (now, bases)
    return bases
