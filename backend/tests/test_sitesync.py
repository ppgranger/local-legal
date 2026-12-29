"""Horloge et reprise des collectes, sans réseau ni attente réelle."""

import asyncio
import datetime
import types
import uuid
from unittest import mock

import fastapi
import httpx
import pytest

import affaires
import app
import assistant
import base_api
import config
import embeddings
import indexer
import rag
import sitecrawl
import siteindex
import watcher


@pytest.fixture
def bases(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "INDEX_ROOT", str(tmp_path.resolve()))
    monkeypatch.setattr(config, "WEB_SITES_ENABLED", True)
    monkeypatch.setattr(indexer, "_STATUS", {})
    monkeypatch.setattr(indexer, "_SITE_RETRY_AT", {})
    old = (
        datetime.datetime.now(datetime.UTC) - datetime.timedelta(hours=25)
    ).isoformat()
    recent = (
        datetime.datetime.now(datetime.UTC) - datetime.timedelta(hours=23)
    ).isoformat()
    rows = {
        "due": {"site_synced_at": old},
        "first": {"site_synced_at": None},
        "recent": {"site_synced_at": recent},
        "folder": {"site_url": None},
        "absent": {"path": str(tmp_path / "absent")},
        "busy": {},
    }
    for aid, row in rows.items():
        rows[aid] = {
            "id": aid,
            "path": str(tmp_path),
            "site_url": "https://example.org/",
            **row,
        }
    indexer.set_status("busy", state="crawling")
    monkeypatch.setattr(
        affaires,
        "list_affaires",
        mock.AsyncMock(return_value=list(rows.values())),
    )
    monkeypatch.setattr(
        affaires, "get_affaire", mock.AsyncMock(side_effect=rows.get)
    )
    monkeypatch.setattr(siteindex, "sync", mock.AsyncMock(return_value={}))
    return rows


async def test_sync_only_overdue_and_interrupted_sites(bases, monkeypatch):
    await indexer.sync_due_sites()
    assert [c.args[0] for c in siteindex.sync.await_args_list] == [
        "due",
        "first",
    ]
    assert all(c.kwargs["refresh"] for c in siteindex.sync.await_args_list)
    siteindex.sync.reset_mock()
    monkeypatch.setattr(config, "WEB_SITES_ENABLED", False)
    indexer.set_status("busy", state="done")
    await indexer.sync_due_sites()
    siteindex.sync.assert_not_awaited()


async def test_recheck_after_concurrent_manual_sync_and_deletion(bases):
    # La liste initiale ne reflète pas encore les deux changements.
    bases["due"] = {
        **bases["due"],
        "site_synced_at": datetime.datetime.now(datetime.UTC).isoformat(),
    }
    del bases["first"]
    await indexer.sync_due_sites()
    assert affaires.get_affaire.await_count == 2
    siteindex.sync.assert_not_awaited()


async def test_retry_delay_does_not_block_other_sites_or_manual_rescan(
    bases, monkeypatch
):
    clock = mock.Mock(return_value=100)
    monkeypatch.setattr(indexer, "time", types.SimpleNamespace(monotonic=clock))
    siteindex.sync.side_effect = [
        sitecrawl.SiteError("Indisponible"),
        {},
        {},
        {},
    ]
    await indexer.sync_due_sites()
    assert indexer.get_status("due")["state"] == "error"
    assert siteindex.sync.await_count == 2
    bases["first"]["site_synced_at"] = datetime.datetime.now(
        datetime.UTC
    ).isoformat()
    clock.return_value += 3599
    await indexer.sync_due_sites()
    assert siteindex.sync.await_count == 2
    clock.return_value += 1
    await indexer.sync_due_sites()
    assert siteindex.sync.await_count == 3
    assert not indexer._SITE_RETRY_AT
    indexer._SITE_RETRY_AT["due"] = clock.return_value + 3600
    await indexer.reindex_affaire("due", refresh_site=True)
    assert siteindex.sync.await_count == 4
    assert not indexer._SITE_RETRY_AT


async def test_poll_survives_temporary_registry_failure(bases, monkeypatch):
    monkeypatch.setattr(indexer, "_SITE_POLL_SECONDS", 0)
    affaires.list_affaires.side_effect = [RuntimeError(), [bases["due"]]]

    async def finish(*args, **kwargs):
        monkeypatch.setattr(config, "WEB_SITES_ENABLED", False)

    siteindex.sync.side_effect = finish
    await asyncio.wait_for(indexer.watch_sites(set()), timeout=2)
    siteindex.sync.assert_awaited_once()


@pytest.mark.parametrize("enabled", [True, False])
async def test_lifespan_catches_up_and_stops_before_pool_close(
    bases, monkeypatch, enabled
):
    monkeypatch.setattr(config, "WEB_SITES_ENABLED", enabled)
    monkeypatch.setattr(app.auth, "validate_settings", mock.Mock())
    monkeypatch.setattr(app.runtime, "refresh", mock.AsyncMock())
    monkeypatch.setattr(watcher, "AffaireWatcher", mock.Mock())
    monkeypatch.setattr(
        app,
        "db",
        types.SimpleNamespace(init=mock.AsyncMock(), pool=mock.AsyncMock()),
    )
    monkeypatch.setattr(
        affaires, "load_index_state", mock.AsyncMock(return_value={})
    )
    monkeypatch.setattr(affaires, "save_index_state", mock.AsyncMock())
    affaires.list_affaires.return_value = [
        bases["due"],
        bases["recent"],
        bases["first"],
    ]
    monkeypatch.setattr(
        siteindex,
        "pending_rebuilds",
        mock.AsyncMock(return_value={"due", "recent"}),
    )
    repaired = []
    started = asyncio.Event()
    stopped = []

    async def sync(aid, url, *, refresh, **kwargs):
        if not refresh:
            repaired.append(aid)
            kwargs["status"](aid, state="done")
            if not enabled and len(repaired) == 2:
                started.set()
            return {}
        assert enabled and aid == "due"
        started.set()
        try:
            await asyncio.Event().wait()
        finally:
            stopped.append(app.db.pool.close.await_count)

    siteindex.sync.side_effect = sync
    async with app.lifespan(app.app):
        await asyncio.wait_for(started.wait(), timeout=2)
        assert repaired == ["due", "recent"]
        if enabled:
            with pytest.raises(fastapi.HTTPException) as exc:
                await asyncio.wait_for(
                    base_api.delete_affaire("due", app.app.state.catalog),
                    timeout=2,
                )
            assert exc.value.status_code == 409
        # L’attente du réseau ne bloque pas l’indexation des fichiers.
        await asyncio.wait_for(indexer.reindex_affaire("folder"), timeout=2)
        affaires.save_index_state.assert_awaited_once_with("folder", {})
    assert stopped == ([0] if enabled else [])
    assert not app.app.state.jobs.busy
    app.db.pool.close.assert_awaited_once()


async def test_db_due_date_and_local_repair_survive_offline_refresh(
    db_ready, monkeypatch, tmp_path
):
    monkeypatch.setattr(config, "INDEX_ROOT", str(tmp_path.resolve()))
    monkeypatch.setattr(config, "WEB_SITES_ENABLED", True)
    monkeypatch.setattr(indexer, "_SITE_POLL_SECONDS", 0)
    vector = [1.0] + [0.0] * (config.EMBED_DIM - 1)
    monkeypatch.setattr(
        embeddings, "embed_passages", mock.AsyncMock(return_value=[vector])
    )
    url = "https://example.org/"

    async def pages(url):
        yield {
            "url": url,
            "title": "Accueil",
            "text": "Démarches administratives.",
        }

    def offline(url):
        monkeypatch.setattr(config, "WEB_SITES_ENABLED", False)
        raise sitecrawl.SiteError("Indisponible")

    crawl = mock.Mock(side_effect=pages)
    monkeypatch.setattr(sitecrawl, "iter_site_pages", crawl)
    base = await affaires.create_affaire(
        uuid.uuid4().hex, path=str(tmp_path), site_url=url
    )
    aid = base["id"]
    try:
        await indexer.sync_due_sites()
        await indexer.sync_due_sites()
        crawl.assert_called_once_with(url)
        assert aid not in await siteindex.pending_rebuilds()
        async with rag.pool.connection() as conn:
            await conn.execute(
                "UPDATE affaires SET site_synced_at = now() - "
                "interval '25 hours' WHERE id = %s",
                (aid,),
            )
        previous = await affaires.get_affaire(aid)
        await rag.delete_source(aid, url)
        pending = await siteindex.pending_rebuilds()
        assert aid in pending
        crawl.side_effect = offline
        await asyncio.wait_for(indexer.watch_sites({aid}), timeout=5)
        assert crawl.call_count == 2
        assert indexer.get_status(aid)["state"] == "error"
        assert await affaires.get_affaire(aid) == previous
        assert aid not in await siteindex.pending_rebuilds()
        assert (await rag.lexical_search("démarches", [aid]))[0][
            "source"
        ] == url
    finally:
        await rag.delete_affaire_points(aid)
        await affaires.delete_affaire(aid)


async def test_daily_site_sync_from_xml_to_local_search(
    db_ready, monkeypatch, tmp_path
):
    """Deux parcours publics dont une modification hors du menu."""
    root = "https://mairie.example.org/"
    monkeypatch.setattr(config, "INDEX_ROOT", str(tmp_path.resolve()))
    monkeypatch.setattr(config, "WEB_SITES_ENABLED", True)
    monkeypatch.setattr(sitecrawl, "_SITE_INTERVAL", 0)
    monkeypatch.setattr(
        sitecrawl, "_public_ip", mock.AsyncMock(return_value="93.184.216.34")
    )
    vector = [1.0] + [0.0] * (config.EMBED_DIM - 1)
    monkeypatch.setattr(
        embeddings, "embed_query", mock.AsyncMock(return_value=vector)
    )
    embed = mock.AsyncMock(return_value=[vector])
    monkeypatch.setattr(embeddings, "embed_passages", embed)
    base = await affaires.create_affaire(
        uuid.uuid4().hex, path=str(tmp_path), site_url=root
    )
    aid = base["id"]

    # Isoler cette base même si plusieurs tests partagent PostgreSQL.
    async def bases():
        return [await affaires.get_affaire(aid)]

    monkeypatch.setattr(affaires, "list_affaires", bases)
    routes = {f"pub/{n}/": f"<main>Publication {n}</main>" for n in range(34)}
    routes[""] = "<main>Accueil</main>"
    visits = []

    async def serve(request):
        path = request.url.path[1:]
        visits.append(path)
        assert not request.url.query
        if path == "robots.txt":
            return httpx.Response(
                200, text=f"User-agent: *\nSitemap: {root}plan.xml"
            )
        if path == "plan.xml":
            urls = "".join(
                f"<url><loc>{root}{slug}</loc></url>" for slug in routes
            )
            return httpx.Response(
                200,
                text=f"<urlset>{urls}</urlset>",
                headers={"content-type": "text/xml"},
            )
        return httpx.Response(200, html=routes[path])

    factory = httpx.AsyncClient
    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda **kw: factory(transport=httpx.MockTransport(serve), **kw),
    )
    try:
        for i, hour in enumerate((16, 18)):
            if i:
                del routes["pub/1/"]
                async with rag.pool.connection() as conn:
                    await conn.execute(
                        "UPDATE affaires SET site_synced_at = now() - "
                        "interval '25 hours' WHERE id = %s",
                        (aid,),
                    )
            routes["mediatheque/"] = (
                "<title>La médiathèque</title>"
                f"<main>Fermeture de la médiathèque à {hour} h.</main>"
            )
            embed.reset_mock()
            await indexer.sync_due_sites()
            assert indexer.get_status(aid)["state"] == "done"
            assert len(await siteindex.documents(aid)) == len(routes)
            assert embed.await_count == (1 if i else len(routes))
            count = len(visits)
            result = await assistant.retrieve(
                assistant.Query(message="Médiathèque", affaires=[aid]),
                1,
                bases=[base],
            )
            [hit] = result["sources"]
            assert (
                hit["url"] == root + "mediatheque/"
                and f"{hour} h" in hit["excerpt"]
            )
            assert result["mode"] == "hybrid" and len(visits) == count
    finally:
        await rag.delete_affaire_points(aid)
        await affaires.delete_affaire(aid)
