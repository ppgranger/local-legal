"""Vérifie sur PostgreSQL le contrôle du modèle de vectorisation (db._guard_embedding_model).

Si l’index mélange des vecteurs de modèles différents, la similarité cosinus
renvoie encore des nombres, mais ils ne permettent plus de comparer les textes.
Ces tests vérifient que le serveur détecte les changements de modèle et de dimension.

Le contrôle peut supprimer la table `chunks`. Chaque test annule systématiquement
sa transaction. PostgreSQL annule aussi les modifications de schéma, y compris
DROP TABLE. Hors intégration continue, conftest ignore ces tests si PostgreSQL
est inaccessible.
"""

import contextlib

import config
import db
import pytest


@contextlib.asynccontextmanager
async def _sandbox():
    """Annule toutes les modifications de la connexion, y compris celles du schéma."""
    async with db.pool.connection() as conn:
        await conn.set_autocommit(False)
        try:
            yield conn
        finally:
            await conn.rollback()


async def _seed(conn):
    """Insère un passage et une date de modification pour rendre la purge observable."""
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
    """Un redémarrage avec le même modèle doit conserver l’index."""
    async with _sandbox() as conn:
        await _seed(conn)
        assert await db._guard_embedding_model(conn) is False
        assert await _chunks_table_exists(conn)
        assert await _index_state_count(conn) >= 1


@pytest.mark.usefixtures("db_ready")
async def test_model_change_purges_index_and_state(monkeypatch):
    """Un changement de modèle doit supprimer les vecteurs et les dates de modification.

    Le service de surveillance peut ainsi réindexer tous les fichiers.
    """
    async with _sandbox() as conn:
        await _seed(conn)
        monkeypatch.setattr(config, "EMBED_MODEL", "some/other-model")

        assert await db._guard_embedding_model(conn) is True
        assert not await _chunks_table_exists(conn)  # init() recrée ensuite cette table.
        assert await _index_state_count(conn) == 0


@pytest.mark.usefixtures("db_ready")
async def test_dimension_change_is_also_caught(monkeypatch):
    """Un changement de dimension impose de recréer la table contenant la colonne vector(N)."""
    async with _sandbox() as conn:
        await _seed(conn)
        monkeypatch.setattr(config, "EMBED_DIM", config.EMBED_DIM + 128)

        assert await db._guard_embedding_model(conn) is True
        assert not await _chunks_table_exists(conn)


@pytest.mark.usefixtures("db_ready")
async def test_legacy_index_without_recorded_model_is_purged():
    """Purge les vecteurs des anciennes installations dont le modèle reste inconnu.

    Rien ne garantit que ces vecteurs soient compatibles avec le modèle actuel.
    """
    async with _sandbox() as conn:
        await _seed(conn)
        await conn.execute("DELETE FROM meta WHERE key IN ('embed_model','embed_dim')")

        assert await db._guard_embedding_model(conn) is True
        assert not await _chunks_table_exists(conn)


@pytest.mark.usefixtures("db_ready")
async def test_fresh_database_is_not_purged():
    """Une installation neuve sans vecteur ni modèle enregistré ne nécessite aucune purge."""
    async with _sandbox() as conn:
        await conn.execute("DELETE FROM chunks")
        await conn.execute("DELETE FROM meta WHERE key IN ('embed_model','embed_dim')")

        assert await db._guard_embedding_model(conn) is False
