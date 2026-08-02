"""Integration tests for the embedding-model guard (db._guard_embedding_model).

Mixing vectors from two different embedding models is a SILENT corruption: the
cosine similarity keeps returning numbers, they just stop meaning anything. This
guard is the only thing standing between a model swap and a quietly broken
index, so its behaviour is pinned here against a real PostgreSQL.

These tests exercise DESTRUCTIVE paths (the guard drops `chunks`). They must
never damage the developer's actual index, so each runs inside a transaction
that is always rolled back — PostgreSQL makes DDL transactional, so even the
DROP is undone. Skipped automatically when PostgreSQL is unavailable (conftest).
"""

import contextlib

import config
import db
import pytest


@contextlib.asynccontextmanager
async def _sandbox():
    """A connection whose every change — DDL included — is rolled back."""
    async with db.pool.connection() as conn:
        await conn.set_autocommit(False)
        try:
            yield conn
        finally:
            await conn.rollback()


async def _seed(conn):
    """One chunk + one mtime, so a purge is observable."""
    await conn.execute(
        "INSERT INTO chunks (affaire, source, text, embedding) VALUES (%s, %s, %s, %s::vector)",
        ("guard-test", "f.pdf", "texte", "[" + ",".join(["0.1"] * config.EMBED_DIM) + "]"),
    )
    await conn.execute(
        "INSERT INTO index_state (affaire, source, mtime) VALUES (%s, %s, %s) "
        "ON CONFLICT (affaire, source) DO UPDATE SET mtime = EXCLUDED.mtime",
        ("guard-test", "f.pdf", 1.0),
    )


async def _chunks_table_exists(conn) -> bool:
    cur = await conn.execute("SELECT to_regclass('public.chunks')")
    return (await cur.fetchone())[0] is not None


async def _index_state_count(conn) -> int:
    cur = await conn.execute("SELECT count(*) FROM index_state")
    return (await cur.fetchone())[0]


@pytest.mark.usefixtures("db_ready")
async def test_same_model_preserves_the_index():
    """The common case: restarting with an unchanged model must NOT purge."""
    async with _sandbox() as conn:
        await _seed(conn)
        assert await db._guard_embedding_model(conn) is False
        assert await _chunks_table_exists(conn)
        assert await _index_state_count(conn) >= 1


@pytest.mark.usefixtures("db_ready")
async def test_model_change_purges_index_and_state(monkeypatch):
    """Swapping the model must drop the vectors AND clear the mtimes, so the
    watcher reindexes everything instead of leaving stale vectors behind."""
    async with _sandbox() as conn:
        await _seed(conn)
        monkeypatch.setattr(config, "EMBED_MODEL", "some/other-model")

        assert await db._guard_embedding_model(conn) is True
        assert not await _chunks_table_exists(conn)  # dropped; init() recreates it
        assert await _index_state_count(conn) == 0


@pytest.mark.usefixtures("db_ready")
async def test_dimension_change_is_also_caught(monkeypatch):
    """A dimension change is fatal for a vector(N) column — it must drop too."""
    async with _sandbox() as conn:
        await _seed(conn)
        monkeypatch.setattr(config, "EMBED_DIM", config.EMBED_DIM + 128)

        assert await db._guard_embedding_model(conn) is True
        assert not await _chunks_table_exists(conn)


@pytest.mark.usefixtures("db_ready")
async def test_legacy_index_without_recorded_model_is_purged():
    """Upgrade path: a database predating the guard has vectors but no recorded
    model. Assuming they match the current model would be exactly the silent
    corruption this guard exists to prevent — they must be purged."""
    async with _sandbox() as conn:
        await _seed(conn)
        await conn.execute("DELETE FROM meta WHERE key IN ('embed_model','embed_dim')")

        assert await db._guard_embedding_model(conn) is True
        assert not await _chunks_table_exists(conn)


@pytest.mark.usefixtures("db_ready")
async def test_fresh_database_is_not_purged():
    """A brand-new install has no vectors and no recorded model: nothing to do."""
    async with _sandbox() as conn:
        await conn.execute("DELETE FROM chunks")
        await conn.execute("DELETE FROM meta WHERE key IN ('embed_model','embed_dim')")

        assert await db._guard_embedding_model(conn) is False
