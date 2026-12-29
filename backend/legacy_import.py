"""Import transactionnel unique des anciens fichiers JSON."""

import json
import logging
import pathlib

import psycopg
from psycopg.types import json as pg_json

log = logging.getLogger(__name__)


async def _empty(conn: psycopg.AsyncConnection, table: str) -> bool:
    query = psycopg.sql.SQL("SELECT 1 FROM {} LIMIT 1").format(
        psycopg.sql.Identifier(table)
    )
    cur = await conn.execute(query)
    return await cur.fetchone() is None


async def _import_bases(
    conn: psycopg.AsyncConnection, data_dir: pathlib.Path
) -> None:
    aff_json = data_dir / "affaires.json"
    if await _empty(conn, "affaires") and aff_json.exists():
        data = json.loads(aff_json.read_text(encoding="utf-8"))
        for a in data.get("affaires", []):
            await conn.execute(
                "INSERT INTO affaires (id, name, path, created_at) "
                "VALUES (%s, %s, %s, %s) ON CONFLICT (id) DO NOTHING",
                (a["id"], a["name"], a.get("path"), a.get("created_at")),
            )
        log.info(
            "migré %d affaires depuis affaires.json",
            len(data.get("affaires", [])),
        )


async def _import_dates(
    conn: psycopg.AsyncConnection, data_dir: pathlib.Path
) -> None:
    is_dir = data_dir / "index_state"
    if await _empty(conn, "index_state") and is_dir.is_dir():
        for f in is_dir.glob("*.json"):
            state = json.loads(f.read_text(encoding="utf-8"))
            for source, mtime in state.items():
                await conn.execute(
                    "INSERT INTO index_state (affaire, source,"
                    " mtime) VALUES (%s, %s, %s) "
                    "ON CONFLICT (affaire, source) DO NOTHING",
                    (f.stem, source, mtime),
                )
        log.info("migré l'index_state depuis %s", is_dir)


async def _import_history(
    conn: psycopg.AsyncConnection, data_dir: pathlib.Path
) -> None:
    conv_dir = data_dir / "conversations"
    if await _empty(conn, "conversations") and conv_dir.is_dir():
        n = 0
        for f in conv_dir.glob("*.json"):
            c = json.loads(f.read_text(encoding="utf-8"))
            await conn.execute(
                "INSERT INTO conversations (id, title, grounding,"
                " messages, created_at, updated_at) "
                "VALUES (%s, %s, %s, %s, %s, %s) ON CONFLICT (id) DO NOTHING",
                (
                    c["id"],
                    c.get("title", "Sans titre"),
                    pg_json.Jsonb(c.get("grounding", [])),
                    pg_json.Jsonb(c.get("messages", [])),
                    c.get("created_at"),
                    c.get("updated_at"),
                ),
            )
            n += 1
        if n:
            log.info("migré %d conversations depuis %s", n, conv_dir)


async def migrate(
    conn: psycopg.AsyncConnection, data_dir: pathlib.Path
) -> None:
    """Importe uniquement les tables vides et empêche un second passage."""
    migrated = await conn.execute(
        "SELECT 1 FROM meta WHERE key = 'legacy_json_migrated'"
    )
    if await migrated.fetchone():
        return
    await _import_bases(conn, data_dir)
    await _import_dates(conn, data_dir)
    await _import_history(conn, data_dir)
    # Ne pas recréer les données supprimées au prochain démarrage.
    await conn.execute(
        "INSERT INTO meta(key,value) VALUES ('legacy_json_migrated',"
        "'yes') ON CONFLICT DO NOTHING"
    )
