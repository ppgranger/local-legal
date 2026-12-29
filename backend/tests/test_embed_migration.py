"""Vérifie le contrôle du modèle de vectorisation sur PostgreSQL.

Si l’index mélange des vecteurs de modèles différents, la similarité cosinus
renvoie encore des nombres, mais ils ne permettent plus de comparer les textes.
Les essais couvrent les changements de modèle et de dimension.

Chaque test annule sa transaction, y compris la suppression de chunks.
Hors intégration continue, la suite ignore ces tests si PostgreSQL est
inaccessible.
"""

import contextlib

import pytest

import config
import database_schema
import db


@contextlib.asynccontextmanager
async def _sandbox():
    """Annule les changements des données et du schéma."""
    async with db.pool.connection() as conn:
        await conn.set_autocommit(False)
        try:
            yield conn
        finally:
            await conn.rollback()


async def _seed(conn):
    """Insère un passage et une date pour rendre la purge observable."""
    await conn.execute(
        "INSERT INTO chunks (affaire, source, text, "
        "embedding) VALUES (%s, %s, %s, %s::vector)",
        (
            "guard-test",
            "f.pdf",
            "texte",
            "[" + ",".join(["0.1"] * config.EMBED_DIM) + "]",
        ),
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
    """Un redémarrage avec le même modèle doit conserver l’index."""
    async with _sandbox() as conn:
        await _seed(conn)
        assert await database_schema.guard_embedding_model(conn) is False
        assert await _chunks_table_exists(conn)
        assert await _index_state_count(conn) >= 1


@pytest.mark.usefixtures("db_ready")
async def test_model_change_purges_index_and_state(monkeypatch):
    """Un nouveau modèle invalide les vecteurs et les dates.

    Le service de surveillance peut ainsi réindexer tous les fichiers.
    """
    async with _sandbox() as conn:
        await _seed(conn)
        monkeypatch.setattr(config, "EMBED_MODEL", "some/other-model")

        assert await database_schema.guard_embedding_model(conn) is True
        assert not await _chunks_table_exists(
            conn
        )  # init() recrée ensuite cette table.
        assert await _index_state_count(conn) == 0


@pytest.mark.usefixtures("db_ready")
async def test_dimension_change_is_also_caught(monkeypatch):
    """Un changement de dimension impose de recréer la table."""
    async with _sandbox() as conn:
        await _seed(conn)
        monkeypatch.setattr(config, "EMBED_DIM", config.EMBED_DIM + 128)

        assert await database_schema.guard_embedding_model(conn) is True
        assert not await _chunks_table_exists(conn)


@pytest.mark.usefixtures("db_ready")
async def test_legacy_index_without_recorded_model_is_purged():
    """Purge les vecteurs si le modèle d’origine est inconnu.

    Rien ne garantit que ces vecteurs soient compatibles avec le modèle actuel.
    """
    async with _sandbox() as conn:
        await _seed(conn)
        await conn.execute(
            "DELETE FROM meta WHERE key IN ('embed_model','embed_dim')"
        )

        assert await database_schema.guard_embedding_model(conn) is True
        assert not await _chunks_table_exists(conn)


@pytest.mark.usefixtures("db_ready")
async def test_fresh_database_is_not_purged():
    """Une nouvelle installation ne nécessite aucune purge."""
    async with _sandbox() as conn:
        await conn.execute("DELETE FROM chunks")
        await conn.execute(
            "DELETE FROM meta WHERE key IN ('embed_model','embed_dim')"
        )

        assert await database_schema.guard_embedding_model(conn) is False
