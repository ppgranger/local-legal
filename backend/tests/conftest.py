"""Prépare PostgreSQL pour les tests d’intégration."""

import os
import pathlib
from collections.abc import AsyncIterator
from unittest import mock

import api_helpers
import httpx
import psycopg_pool
import pytest
import pytest_asyncio

import affaires
import app
import assistant
import config
import db
import rag


@pytest_asyncio.fixture(scope="session")
async def db_ready() -> AsyncIterator[None]:
    """Seule l'absence de serveur hors CI autorise à ignorer ces tests."""
    try:
        try:
            await db.pool.open(wait=True, timeout=15 if os.getenv("CI") else 3)
        except psycopg_pool.PoolTimeout:
            if os.getenv("CI"):
                raise
            pytest.skip("PostgreSQL inaccessible")
        await db.init()
        yield
    finally:
        await db.pool.close()


@pytest.fixture
async def client(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> AsyncIterator[httpx.AsyncClient]:
    """Isole un serveur ASGI et son dossier documentaire sans base réelle."""
    monkeypatch.setattr(config, "ADMIN_TOKEN", api_helpers.ADMIN)
    monkeypatch.setattr(config, "USER_TOKEN", api_helpers.READER)
    monkeypatch.setattr(config, "DATA_DIR", tmp_path / "data")
    monkeypatch.setattr(config, "INDEX_ROOT", str(tmp_path / "corpus"))
    monkeypatch.setattr(app, "app", app.create_app())
    folder = tmp_path / "corpus" / "urbanisme"
    folder.mkdir(parents=True)
    (folder / "plan.txt").write_text(
        "Le dossier doit être complet.", encoding="utf-8"
    )
    base = {"id": "b1", "name": "Urbanisme", "path": str(folder)}
    monkeypatch.setattr(
        affaires, "list_affaires", mock.AsyncMock(return_value=[base])
    )
    monkeypatch.setattr(
        affaires, "get_affaire", mock.AsyncMock(return_value=base)
    )
    monkeypatch.setattr(
        affaires, "load_index_state", mock.AsyncMock(return_value={})
    )
    monkeypatch.setattr(rag, "affaire_stats", mock.AsyncMock(return_value={}))
    monkeypatch.setattr(app.app.state.jobs, "schedule", lambda *a, **kw: None)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app.app),
        base_url="https://test.local",
    ) as c:
        yield c


@pytest.fixture
def web(monkeypatch: pytest.MonkeyPatch) -> mock.AsyncMock:
    """Intercepte les recherches et refuse une génération non attendue."""
    search = mock.AsyncMock(return_value=[api_helpers.WEB_HIT])
    monkeypatch.setattr(assistant.websearch, "web_search", search)
    monkeypatch.setattr(
        assistant,
        "_tokens",
        mock.Mock(side_effect=AssertionError("Génération imprévue")),
    )
    monkeypatch.setattr(config, "WEB_SEARCH_ENABLED", True)
    monkeypatch.setattr(
        rag, "search", mock.AsyncMock(return_value=[api_helpers.HIT])
    )
    monkeypatch.setattr(config, "VERIFY_ENABLED", False)
    return search
