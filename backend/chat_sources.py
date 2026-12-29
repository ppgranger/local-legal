"""Transforme les résultats documentaires et Web en extraits citables."""

import asyncio
from collections.abc import Awaitable, Callable, Iterable

import chat_types
import passages
import sitecrawl
import sitesearch
import websearch


def _links(
    source: chat_types.Source, hit: dict[str, str] | passages.SearchHit
) -> None:
    if hit.get("form_url"):
        source["form_url"] = hit["form_url"]
    if hit.get("document_url"):
        source["document_url"] = hit["document_url"]


def local_sources(
    rows: Iterable[passages.SearchHit],
) -> list[chat_types.Source]:
    """Attribue un seul repère par page et par base pour les copies locales."""
    sources = []
    sites: dict[tuple[str, str], str] = {}
    for row in rows:
        source = chat_types.Source(
            source=row["source"],
            affaire=row["affaire"],
            page=row["page"],
            score=round(row["score"], 3),
            excerpt=row["text"],
        )
        # Les noms de fichiers du corpus ne contiennent pas de deux-points.
        url = row["source"]
        if url.startswith("https://"):
            ref = sites.setdefault(
                (row["affaire"], url), f"Site {len(sites) + 1}"
            )
            source["kind"] = "site"
            source["source"] = ref
            source["url"] = url
            source["title"] = row.get("title") or url
            _links(source, row)
        sources.append(source)
    return sources


def _web_source(
    number: int, hit: dict[str, str], direct: bool
) -> chat_types.Source:
    source = chat_types.Source(
        kind="web",
        source=f"Web {number}",
        title=hit["title"],
        url=hit["url"],
        excerpt=hit["snippet"],
    )
    if direct:
        source["provider"] = "direct"
        _links(source, hit)
    return source


async def public_sources(
    question: str,
    terms: str,
    site: str | None,
    search: Callable[[str], Awaitable[list[dict[str, str]]]],
) -> chat_types.Evidence:
    """Recherche en ligne et classe les résultats sur le serveur local.

    Args:
        question: Question privée utilisée uniquement pour le classement.
        terms: Mots-clés publics saisis dans le champ Web.
        site: URL normalisée du site à consulter directement, le cas échéant.
        search: Recherche publique par mots-clés.

    Returns:
        Les extraits et le bilan de la recherche. Une indisponibilité du Web
        donne un avertissement sans empêcher le recours aux documents locaux.
    """
    warning = None
    try:
        if site:
            pages = await sitecrawl.read_pages(site, preview=True)
            hits = await asyncio.to_thread(
                sitesearch.rank_pages, question, pages
            )
        else:
            hits = sitesearch.filter_results(question, await search(terms))
        if not hits:
            warning = (
                "Aucun passage pertinent dans les pages consultées."
                if site
                else "Aucun résultat Web exploitable."
            )
    except websearch.WebSearchError as exc:
        hits = []
        warning = exc.public_message + " Aucun extrait Web utilisé."
    except sitecrawl.SiteError as exc:
        hits = []
        warning = f"{exc} Aucun extrait Web utilisé."
    sources = [_web_source(i, hit, bool(site)) for i, hit in enumerate(hits, 1)]
    return chat_types.Evidence(
        sources, {"kind": "web", "count": len(sources)}, warning
    )
