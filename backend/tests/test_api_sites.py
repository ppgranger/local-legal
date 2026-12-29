"""Contrôle la gestion des copies de sites depuis le navigateur."""

from unittest import mock

import api_helpers
import pytest

import affaires
import app
import assistant
import config
import corpus
import indexer
import rag
import runtime
import sitecrawl
import siteindex

SITE_URL = "https://bureau.example.org/demarches/"
SITE_BASE = {"name": "Démarches publiques", "site_url": SITE_URL}


@pytest.fixture
def site_api(client, monkeypatch):
    monkeypatch.setattr(config, "WEB_SITES_ENABLED", True)
    monkeypatch.setattr(indexer, "_STATUS", {})
    monkeypatch.setattr(app.app.state.jobs, "schedule", mock.Mock())
    monkeypatch.setattr(
        sitecrawl,
        "iter_site_pages",
        mock.Mock(side_effect=AssertionError("Accès distant")),
    )
    monkeypatch.setattr(affaires, "create_affaire", mock.AsyncMock())
    affaires.get_affaire.return_value["site_url"] = SITE_URL
    return app.app.state.jobs.schedule


async def test_site_requires_administrator_and_enabled_import(
    client, monkeypatch, site_api
):
    await api_helpers.login(client, api_helpers.READER)
    assert (await client.post("/affaires", json=SITE_BASE)).status_code == 403
    assert (await client.post("/affaires/b1/rescan")).status_code == 403
    await api_helpers.login(client)
    monkeypatch.setattr(config, "WEB_SITES_ENABLED", False)
    monkeypatch.setattr(
        runtime, "readiness", mock.AsyncMock(return_value={"status": "ok"})
    )
    assert (await client.get("/status")).json()["web_sites_enabled"] is False
    assert (await client.post("/affaires", json=SITE_BASE)).status_code == 403
    assert (await client.post("/affaires/b1/rescan")).status_code == 403
    affaires.create_affaire.assert_not_awaited()
    site_api.assert_not_called()
    sitecrawl.iter_site_pages.assert_not_called()


async def test_site_rejects_mixed_sources_and_invalid_urls(client, site_api):
    await api_helpers.login(client)
    for fields in (
        {"path": "urbanisme"},
        {"site_url": "http://bureau.example.org/"},
        {"site_url": "https://localhost/"},
        {"site_url": "https://agent@bureau.example.org/"},
        {"site_url": SITE_URL + "?recherche=texte"},
    ):
        response = await client.post("/affaires", json={**SITE_BASE, **fields})
        assert response.status_code == 400
    affaires.create_affaire.assert_not_awaited()
    site_api.assert_not_called()


async def test_site_creation_and_explicit_rescan(client, monkeypatch, site_api):
    await api_helpers.login(client)
    monkeypatch.setattr(app.app.state.jobs, "watcher", mock.Mock())
    affaires.create_affaire.side_effect = lambda name, path, site_url: {
        "id": "site",
        "name": name,
        "path": path,
        "site_url": site_url,
    }
    data = {
        **SITE_BASE,
        "site_url": " https://BUREAU.example.org:443/demarches/ ",
    }
    response = await client.post("/affaires", json=data)
    assert response.status_code == 201
    base = response.json()
    assert base["site_url"] == SITE_URL and corpus.available(base["path"])
    app.app.state.jobs.watcher.watch.assert_not_called()
    site_api.assert_called_once_with("site", refresh_site=True)
    assert indexer.get_status("site")["state"] == "crawling"
    affaires.get_affaire.return_value = base
    site_api.reset_mock()
    path = "/affaires/site/rescan"
    assert (await client.post(path)).status_code == 409
    indexer.set_status("site", state="done")
    pending = await client.post(path)
    assert pending.status_code == 202 and pending.json() == {
        "status": "pending"
    }
    assert (await client.post(path)).status_code == 409
    site_api.assert_called_once_with("site", refresh_site=True)
    sitecrawl.iter_site_pages.assert_not_called()


async def test_site_inventory_replaces_local_files_and_rejects_upload(
    client, monkeypatch, site_api
):
    page = {"name": "Accueil", "url": SITE_URL, "size": 73, "indexed": True}
    monkeypatch.setattr(
        siteindex, "documents", mock.AsyncMock(return_value=[page])
    )
    await api_helpers.login(client, api_helpers.READER)
    path = "/affaires/b1/documents"
    assert (await client.get(path)).json() == {"documents": [page]}
    siteindex.documents.assert_awaited_once_with("b1")
    affaires.load_index_state.assert_not_awaited()
    assert (
        await client.get("/affaires/b1/file", params={"rel": "plan.txt"})
    ).status_code == 404
    await api_helpers.login(client)
    upload = await client.post(path, files={"file": ("dossier.txt", b"texte")})
    assert upload.status_code == 409
    site_api.assert_not_called()


async def test_site_search_and_citation_use_local_copy_without_internet(
    client, monkeypatch, site_api, web
):
    await api_helpers.login(client, api_helpers.READER)
    monkeypatch.setattr(config, "WEB_SITES_ENABLED", False)
    monkeypatch.setattr(config, "WEB_SEARCH_ENABLED", False)
    monkeypatch.setattr(
        assistant.siteindex, "candidates", mock.AsyncMock(return_value=[])
    )
    rag.search.return_value = [
        {**api_helpers.HIT, "source": SITE_URL, "title": "Démarches locales"}
    ]
    response = await client.post("/search", json=api_helpers.QUERY)
    assert response.status_code == 200
    hit = response.json()["sources"][0]
    assert hit["kind"] == "site" and hit["source"] == "Site 1"
    assert hit["title"] == "Démarches locales"
    assert (
        hit["url"] == SITE_URL
        and hit["affaire"] == "b1"
        and hit["excerpt"] == api_helpers.HIT["text"]
    )

    async def generate(messages):
        assert (
            "[Site 1]" in messages[-1]["content"]
            and api_helpers.HIT["text"] in messages[-1]["content"]
        )
        yield "Un dossier complet [Site 1]."

    monkeypatch.setattr(assistant, "_tokens", generate)
    events = await api_helpers.chat_events(client, api_helpers.QUERY)
    assert next(
        event["sources"] for event in events if event["type"] == "sources"
    ) == [hit]
    assert any(e["type"] == "token" and "[Site 1]" in e["text"] for e in events)
    site_api.assert_not_called()
    web.assert_not_awaited()
    sitecrawl.iter_site_pages.assert_not_called()
