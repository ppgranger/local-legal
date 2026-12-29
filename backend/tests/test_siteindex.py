"""Vérification du cache de site, sans connexion à un site ni à Ollama."""

import datetime
import json
import uuid
from unittest import mock

import httpx
import pytest

import affaires
import assistant
import config
import embeddings
import indexer
import rag
import sitecrawl
import siteindex

URL = "https://example.org/accueil/"
PAGE = {"url": URL, "title": "Accueil", "text": "Démarches administratives."}
OTHER = {
    "url": URL + "dates",
    "title": "Dates",
    "text": "Ouvert du lundi au jeudi.",
}


@pytest.mark.parametrize("enabled", [False, True])
async def test_crawl_error_is_visible_before_any_index_change(
    monkeypatch, enabled
):
    aid = uuid.uuid4().hex
    monkeypatch.setattr(
        affaires, "get_affaire", mock.AsyncMock(return_value={"site_url": URL})
    )
    monkeypatch.setattr(config, "WEB_SITES_ENABLED", enabled)
    blocked = "Le fichier robots.txt interdit l’accès à cette adresse."
    crawl = mock.Mock(side_effect=sitecrawl.SiteError(blocked))
    monkeypatch.setattr(sitecrawl, "iter_site_pages", crawl)
    result = await indexer.reindex_affaire(aid, refresh_site=True)
    status = indexer.get_status(aid)
    assert status["state"] == "error" and status["error"] == result["error"]
    if enabled:
        crawl.assert_called_once_with(URL)
        assert status["error"] == blocked
    else:
        crawl.assert_not_called()
        assert "désactivée" in status["error"]


@pytest.fixture
async def website(db_ready, monkeypatch, tmp_path):
    monkeypatch.setattr(config, "WEB_SITES_ENABLED", True)
    monkeypatch.setattr(config, "INDEX_ROOT", str(tmp_path.resolve()))
    vector = [1.0] + [0.0] * (config.EMBED_DIM - 1)
    monkeypatch.setattr(
        embeddings, "embed_passages", mock.AsyncMock(return_value=[vector])
    )

    async def stream(url):
        for page in stream.pages:
            yield page

    stream.pages = [PAGE, OTHER]
    monkeypatch.setattr(
        sitecrawl, "iter_site_pages", mock.Mock(side_effect=stream)
    )
    folder = tmp_path.resolve() / "site"
    folder.mkdir()
    base = await affaires.create_affaire(
        uuid.uuid4().hex, path=str(folder), site_url=URL
    )
    aid = base["id"]
    try:
        assert base["site_url"] == URL and base["site_synced_at"] is None
        assert base in await affaires.list_affaires()
        yield aid
    finally:
        await rag.delete_affaire_points(aid)
        await affaires.delete_affaire(aid)
        assert await siteindex.documents(aid) == []


@pytest.mark.parametrize("search", [rag.search, rag.lexical_search])
async def test_site_title_belongs_to_the_matching_case_and_url(
    website, monkeypatch, search
):
    vector = embeddings.embed_passages.return_value[0]
    monkeypatch.setattr(
        embeddings, "embed_query", mock.AsyncMock(return_value=vector)
    )
    await indexer.reindex_affaire(website, refresh_site=True)
    other = await affaires.create_affaire(uuid.uuid4().hex, site_url=URL)
    try:
        # Deux copies de la même URL peuvent avoir des titres différents.
        async with rag.pool.connection() as conn:
            await conn.execute(
                "INSERT INTO site_pages (affaire, url, title, texte) "
                "VALUES (%s, %s, %s, %s)",
                (other["id"], URL, "Autre titre", PAGE["text"]),
            )
        hits = await search("démarches", [website])
        assert [hit["title"] for hit in hits if hit["source"] == URL] == [
            PAGE["title"]
        ]
        assert hits[0]["source"] == URL and hits[0]["score"] > 0
    finally:
        await affaires.delete_affaire(other["id"])


async def test_restart_rebuilds_missing_vectors_from_copy_only(
    website, monkeypatch
):
    aid = website
    assert "error" in await indexer.reindex_affaire(aid)
    sitecrawl.iter_site_pages.assert_not_called()
    report = await indexer.reindex_affaire(aid, refresh_site=True)
    assert report["added"] == [
        {"source": page["url"], "chunks": 1} for page in [PAGE, OTHER]
    ]
    assert indexer.get_status(aid)["state"] == "done"
    assert indexer.get_status(aid)["error"] is None
    synced = (await affaires.get_affaire(aid))["site_synced_at"]
    assert datetime.datetime.fromisoformat(synced).tzinfo is not None
    expected = [
        {
            "name": p["title"],
            "url": p["url"],
            "indexed": True,
            "size": len(p["text"].encode()),
        }
        for p in (PAGE, OTHER)
    ]
    assert await siteindex.documents(aid) == expected

    monkeypatch.setattr(config, "WEB_SITES_ENABLED", False)
    embeddings.embed_passages.reset_mock()
    assert not (await indexer.reindex_affaire(aid))["updated"]
    embeddings.embed_passages.assert_not_called()
    await rag.delete_source(aid, URL)
    assert not (await siteindex.documents(aid))[0]["indexed"]
    assert (await indexer.reindex_affaire(aid))["updated"] == [
        {"source": URL, "chunks": 1}
    ]
    assert await siteindex.documents(aid) == expected
    assert len((await indexer.reindex_affaire(aid, force=True))["updated"]) == 2
    assert (await affaires.get_affaire(aid))["site_synced_at"] == synced
    sitecrawl.iter_site_pages.assert_called_once_with(URL)


async def test_partial_embedding_failure_rolls_back_pages_and_chunks(website):
    aid = website
    await indexer.reindex_affaire(aid, refresh_site=True)
    before = await siteindex.documents(aid)
    base = await affaires.get_affaire(aid)
    updated = {**PAGE, "text": "Changement des horaires d’accueil."}
    new = {**OTHER, "url": URL + "nouveau"}
    sitecrawl.iter_site_pages.side_effect.pages = [updated, new]
    embeddings.embed_passages.side_effect = [
        embeddings.embed_passages.return_value,
        RuntimeError("détail confidentiel"),
    ]
    result = await indexer.reindex_affaire(aid, refresh_site=True)
    assert "error" in result and "confidentiel" not in result["error"]
    assert await siteindex.documents(aid) == before
    assert await affaires.get_affaire(aid) == base
    hits = await rag.lexical_search("démarches", [aid])
    assert (
        hits[0]["source"] == URL
        and hits[0]["page"] is None
        and hits[0]["text"] == PAGE["text"]
    )

    embeddings.embed_passages.side_effect = None
    result = await indexer.reindex_affaire(aid, refresh_site=True)
    assert result == {
        "added": [{"source": new["url"], "chunks": 1}],
        "updated": [{"source": URL, "chunks": 1}],
        "removed": [OTHER["url"]],
        "failed": [],
    }
    assert not await rag.lexical_search("démarches", [aid])
    assert {d["url"] for d in await siteindex.documents(aid)} == {
        URL,
        new["url"],
    }
    assert (await rag.affaire_stats([aid]))[aid] == {
        "documents": 2,
        "chunks": 2,
    }


async def test_refresh_reuses_vectors_and_keeps_last_complete_snapshot(
    website,
):
    await indexer.reindex_affaire(website, refresh_site=True)
    embeddings.embed_passages.reset_mock()
    report = await indexer.reindex_affaire(website, refresh_site=True)
    assert not any(report.values())
    embeddings.embed_passages.assert_not_called()
    original = await affaires.get_affaire(website)

    async def interrupted(_url):
        yield {**PAGE, "text": "Brouillon."}
        raise sitecrawl.SiteError("Échec du téléchargement")

    sitecrawl.iter_site_pages.side_effect = interrupted
    assert "error" in await indexer.reindex_affaire(website, refresh_site=True)
    assert len(await siteindex.documents(website)) == 2
    assert await affaires.get_affaire(website) == original
    embeddings.embed_passages.assert_not_called()


async def test_initial_import_is_queryable_before_finishing_and_resumes(
    website,
):
    stream = sitecrawl.iter_site_pages.side_effect

    async def interrupted(_url):
        yield PAGE
        assert (await siteindex.documents(website))[0]["indexed"]
        assert indexer.get_status(website)["done"] == 1
        assert (await affaires.get_affaire(website))["site_synced_at"] is None
        raise sitecrawl.SiteError("Serveur indisponible")

    sitecrawl.iter_site_pages.side_effect = interrupted
    assert "error" in await indexer.reindex_affaire(website, refresh_site=True)
    assert (await affaires.get_affaire(website))["site_synced_at"] is None
    sitecrawl.iter_site_pages.side_effect = stream
    report = await indexer.reindex_affaire(website, refresh_site=True)
    assert report["added"] == [{"source": OTHER["url"], "chunks": 1}]
    assert (await affaires.get_affaire(website))["site_synced_at"]
    assert website not in await siteindex.pending_rebuilds()
    await rag.delete_source(website, OTHER["url"])
    assert website in await siteindex.pending_rebuilds()


@pytest.mark.parametrize("offline", [False, True])
async def test_local_site_chat_hybrid_and_lexical_forms_without_web(
    website, monkeypatch, offline
):
    room = {
        "title": "Réserver une salle municipale",
        "url": URL + "salle/",
        "form_url": URL + "salle/#demande",
        "text": "Le délai de traitement des demandes "
        "de salle est de trois semaines.\n"
        "Le formulaire ne vaut pas réservation.",
    }
    nursery = {
        "title": "Inscription en crèche",
        "url": URL + "enfance/",
        "document_url": URL + "formulaire-de-pre-inscription-en-creche.pdf",
        "text": "Compléter le formulaire de pré-inscription "
        "et l’adresser au service.\n"
        "Par courriel : service@example.org\nÀ partir du sixième mois.",
    }
    association = {
        **room,
        "url": URL + "association/",
        "form_url": URL + "association/#tiers",
    }
    sitecrawl.iter_site_pages.side_effect.pages = [
        {
            **PAGE,
            "text": "Inscrivez-vous à la newsletter "
            "et découvrez les crèches sur Instagram.",
        },
        association,
        room,
        nursery,
    ]
    assert (
        len(
            (await indexer.reindex_affaire(website, refresh_site=True))["added"]
        )
        == 4
    )
    monkeypatch.setattr(config, "WEB_SITES_ENABLED", False)
    monkeypatch.setattr(config, "WEB_SEARCH_ENABLED", False)
    monkeypatch.setattr(config, "VERIFY_ENABLED", True)
    monkeypatch.setattr(
        sitecrawl,
        "read_pages",
        mock.AsyncMock(side_effect=AssertionError("Web")),
    )

    async def generate(messages):
        assert "[Site 1]" in messages[-1]["content"]
        yield "Consultez le formulaire [Site 1]."

    model = mock.Mock(side_effect=generate)
    audit = mock.AsyncMock(
        return_value={"ok": True, "verdict": "APPROVED", "issues": []}
    )
    monkeypatch.setattr(assistant, "_tokens", model)
    monkeypatch.setattr(assistant.verifier, "verify", audit)
    embed = mock.AsyncMock(
        return_value=embeddings.embed_passages.return_value[0]
    )
    if offline:
        embed.side_effect = httpx.ConnectError("Indisponible")
    monkeypatch.setattr(embeddings, "embed_query", embed)
    for question, page, field, expected in [
        (
            "Comment inscrire ma fille à la creche ?",
            nursery,
            "document_url",
            "service@example.org",
        ),
        (
            "comment louer une salle pour une assemblée "
            "générale de copropriété ?",
            room,
            "form_url",
            "trois semaines",
        ),
    ]:
        model.reset_mock()
        audit.reset_mock()
        query = assistant.ChatRequest(message=question, affaires=[website])
        base = await affaires.get_affaire(website)
        events = [
            json.loads(e)
            async for e in assistant._generate(query, [base], [], "user")
        ]
        [probe] = next(e["probes"] for e in events if e["type"] == "retrieval")
        assert probe["mode"] == ("lexical" if offline else "hybrid")
        [source] = next(e["sources"] for e in events if e["type"] == "sources")
        assert source["kind"] == "site" and source["url"] == page["url"]
        assert source[field] == page[field] and "site_page" not in source
        answer = "".join(e["text"] for e in events if e["type"] == "token")
        model.assert_called_once()
        audit.assert_awaited_once_with(
            question, mock.ANY, "Consultez le formulaire [Site 1]."
        )
        extracts = audit.await_args.args[1]
        assert expected in extracts and "newsletter" not in extracts
        assert extracts in model.call_args.args[0][-1]["content"]
        assert answer.startswith("Consultez le formulaire [Site 1].")
        assert answer.count(page[field]) == 1
        assert (
            next(e["verdict"] for e in events if e["type"] == "verdict")
            == "APPROVED"
        )
    assert embed.await_count == 2
    sitecrawl.iter_site_pages.assert_called_once_with(URL)


async def test_procedure_survives_title_limit_and_other_bases(
    website,
):
    question = (
        "comment louer une salle pour une assemblée générale de copropriété ?"
    )
    stream = sitecrawl.iter_site_pages.side_effect
    announcement = {
        "title": "Assemblée générale",
        "text": "Rendez-vous à la salle des fêtes.",
    }
    room = {
        "title": "Réserver une salle municipale",
        "url": URL + "salle/",
        "form_url": URL + "salle/#demande",
        "text": "Le formulaire ne vaut pas réservation.",
    }
    # Les annonces ont aussi deux mots du titre en commun avec la demande.
    stream.pages = [
        {**announcement, "url": URL + f"archives/{i}"} for i in range(25)
    ] + [room]
    await indexer.reindex_affaire(website, refresh_site=True)
    other = await affaires.create_affaire(uuid.uuid4().hex, site_url=URL)
    try:
        stream.pages = [
            {
                **room,
                "title": "Réservation de salle pour assemblée générale privée",
            }
        ]
        await indexer.reindex_affaire(other["id"], refresh_site=True)
        pages = await siteindex.candidates([website], question, [])
        assert len(pages) == 16
        assert {p["affaire"] for p in pages} == {website}
        assert any(p.get("form_url") == room["form_url"] for p in pages)
    finally:
        await rag.delete_affaire_points(other["id"])
        await affaires.delete_affaire(other["id"])
