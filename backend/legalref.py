"""
Grounding OPTIONNEL sur un référentiel de droit français LOCAL (local-legal-ref).

Contrairement à la recherche web, cette source ne quitte pas la machine : le
projet séparé local-legal-ref expose codes et jurisprudence PUBLICS via une API
REST locale (par défaut host.docker.internal:8001). On lui envoie la question, il
renvoie des extraits déjà pertinents — aucune pièce de dossier ne circule, aucun
secret professionnel en jeu (le corpus est public).

La fusion avec le RAG des affaires se fait au niveau TEXTE. Les deux projets
servent le même modèle d'embedding (bge-m3), mais leurs bases vectorielles
restent séparées et leurs vecteurs ne sont jamais comparés — on réunit des
passages textuels, que le modèle puis le vérificateur traitent uniformément.
Toute indisponibilité du service dégrade proprement (aucun extrait, pas d'erreur
remontée à l'utilisateur).
"""

import datetime as dt
import logging
import re
import time

import config
import httpx

log = logging.getLogger(__name__)

# ts_headline surligne les termes avec <b>…</b> sur les extraits venus du canal
# lexical : on nettoie pour ne pas injecter de balises dans le contexte du modèle.
_HL = re.compile(r"</?b>", re.IGNORECASE)


def _cite(hit: dict) -> str:
    """Libellé de citation lisible.

    Pour un article, inclut l'AXE TEMPOREL (état + date de vigueur) : c'est ce qui
    évite de citer « l'article 1382 » sans voir qu'il a été renuméroté en 1240.
    Ces métadonnées accompagnent les extraits du canal lexical ; ceux venus du
    canal vectoriel ont une référence appauvrie, d'où les replis sur le titre puis
    sur le fonds.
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
    # Fallback (mode vector, référence appauvrie).
    if hit.get("titre"):
        return hit["titre"]
    return f"Légifrance ({hit['fond']})" if hit.get("fond") else "Légifrance"


# Toujours l'hybride. Le mode n'a plus à se deviner à l'exécution, parce que
# `list_bases()` ne propose QUE des bases dont l'index vectoriel est terminé :
# ce qui n'est pas cherchable n'est pas sélectionnable, donc jamais interrogé.
#
# C'est ce qui remplace un garde-fou qui décidait du mode d'après la couverture
# GLOBALE du référentiel. Ce seuil était inatteignable : indexer les cinq codes
# d'un cabinet à 100 % porte la moyenne, tous fonds confondus, à 1,8 % — l'hybride
# n'aurait jamais été activé, même sur un code entièrement prêt.
#
# Et la fusion est déjà son propre garde-fou : le RRF conserve les résultats du
# plein-texte et le vectoriel ne peut qu'ajouter. Vérifié sur une base à 0 %
# d'index — le filtre par base s'applique aussi au canal vectoriel, qui rend zéro
# résultat plutôt que ceux d'une autre base. L'hybride y dégénère proprement en
# plein-texte, sans jamais dégrader ce que le plein-texte aurait trouvé seul.
_MODE = "hybrid"


async def search(
    query: str,
    fond: str | None = None,
    code: str | None = None,
    limit: int | None = None,
    at_date: str | None = None,
) -> list[dict]:
    """Interroge local-legal-ref, éventuellement scopé à une base. Retourne
    [{text, source, score}] ; [] si indispo.

    `code` cible un code précis (« Code civil ») → articles ; `fond` une base de
    jurisprudence (« CASS ») → décisions. Sans scope, cherche dans tout le corpus.
    `text` est l'extrait donné au modèle, `source` le libellé affiché.

    `at_date` (ISO) fixe l'ÉTAT DU DROIT interrogé ; par défaut aujourd'hui. Sans
    ce filtre, le corpus DILA rend aussi les versions non encore applicables :
    mesuré sur « droit au silence » au Code de procédure pénale, les trois
    premiers extraits venaient de la recodification de novembre 2025, dont
    l'entrée en vigueur est fixée au 1er janvier 2029. Pertinents sur le fond,
    mais ce n'est pas le droit applicable — et un avocat qui cite ça se trompe.
    Une abrogation à effet différé, elle, reste retenue : le texte s'applique
    encore aujourd'hui, c'est bien l'état du droit demandé.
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
    except Exception as e:  # service arrêté, timeout, réponse inattendue…
        # Le message d'une exception de délai est VIDE : le journaliser seul donnait
        # « indisponible () », impossible à distinguer d'un service arrêté.
        log.warning(
            "local-legal-ref indisponible (%s) — grounding Légifrance ignoré",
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
    """Bases sélectionnables (jurisprudence + codes) exposées par local-legal-ref.
    {"jurisprudence": [...], "codes": [...]} ; vide si le service est absent.

    On ne demande QUE les bases entièrement vectorisées (`complet=true`). C'est ce
    qui autorise `_MODE = "hybrid"` en toutes circonstances : un avocat ne peut pas
    cocher un code à moitié indexé, donc la recherche ne s'appuie jamais sur un
    index partiel. Une base absente de cette liste n'est pas cassée — elle n'est
    pas encore prête, et l'indexation la fera apparaître d'elle-même.

    MÉMORISÉ, parce que l'interface appelle ce catalogue en boucle pour savoir si
    le référentiel est joignable. Côté serveur il coûte un `GROUP BY` sur plus
    d'un million de décisions — mesuré jusqu'à 10,7 s à froid sous indexation.
    Le contenu, lui, ne bouge qu'à une réindexation.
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
        log.warning("local-legal-ref indisponible (%s) — aucune base Légifrance", e)
        # Un service absent doit être redétecté vite : c'est ce qui fait
        # (ré)apparaître la section Légifrance dans l'interface. On ne garde donc
        # PAS l'échec aussi longtemps qu'un catalogue valide.
        _bases_cache = (now - config.LEGALREF_BASES_TTL + 3, {"jurisprudence": [], "codes": []})
        return _bases_cache[1]
    _bases_cache = (now, bases)
    return bases
