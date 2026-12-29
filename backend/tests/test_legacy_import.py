"""Teste la reprise d’une ancienne installation avec des tables temporaires."""

import json
import pathlib

import pytest

import db
import legacy_import


@pytest.mark.usefixtures("db_ready")
async def test_migration_does_not_restore_removed_files(
    tmp_path: pathlib.Path,
) -> None:
    sources = tmp_path / "index_state"
    sources.mkdir()
    (sources / "a.json").write_text('{"notice.pdf": 12}', encoding="utf-8")
    (tmp_path / "affaires.json").write_text(
        json.dumps({"affaires": [{"id": "a", "name": "Accueil"}]}),
        encoding="utf-8",
    )
    archive = tmp_path / "conversations"
    archive.mkdir()
    (archive / "b.json").write_text('{"id":"b"}', encoding="utf-8")
    async with db.pool.connection() as conn:
        # Ces quatre tables ne vivent que pendant la transaction du test.
        await conn.execute("""
            CREATE TEMP TABLE meta (key text PRIMARY KEY, value text)
                ON COMMIT DROP;
            CREATE TEMP TABLE affaires (
                id text PRIMARY KEY, name text, path text, created_at timestamp
            ) ON COMMIT DROP;
            CREATE TEMP TABLE index_state (
                affaire text, source text, mtime float,
                PRIMARY KEY (affaire, source)
            ) ON COMMIT DROP;
            CREATE TEMP TABLE conversations (
                id text PRIMARY KEY, title text, grounding jsonb,
                messages jsonb, created_at timestamp, updated_at timestamp
            ) ON COMMIT DROP;
            INSERT INTO affaires (id, name) VALUES ('déjà', 'En place');
        """)
        await legacy_import.migrate(conn, tmp_path)
        cur = await conn.execute("SELECT id FROM affaires")
        assert await cur.fetchall() == [("déjà",)]
        cur = await conn.execute("SELECT * FROM index_state")
        assert await cur.fetchall() == [("a", "notice.pdf", 12)]
        cur = await conn.execute("SELECT id, messages FROM conversations")
        assert await cur.fetchall() == [("b", [])]
        await conn.execute("DELETE FROM pg_temp.conversations")
        await legacy_import.migrate(conn, tmp_path)
        cur = await conn.execute("SELECT id FROM conversations")
        assert not await cur.fetchall()
