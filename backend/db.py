"""Cycle de vie du pool PostgreSQL et initialisation du stockage."""

import psycopg_pool

import config
import database_schema
import legacy_import

pool = psycopg_pool.AsyncConnectionPool(
    config.DATABASE_URL, open=False, min_size=1, max_size=8
)
HNSW_ITERATIVE_SCAN = False


async def init() -> None:
    """Applique les migrations du schéma avant celles des données."""
    global HNSW_ITERATIVE_SCAN
    await pool.open()
    async with pool.connection() as conn:
        HNSW_ITERATIVE_SCAN = await database_schema.initialize(conn)
    async with pool.connection() as conn:
        await legacy_import.migrate(conn, config.DATA_DIR)


async def ping() -> bool:
    """Vérifie que la base répond (health check /health/ready)."""
    try:
        async with pool.connection(timeout=2) as conn:
            await conn.execute("SELECT 1")
        return True
    except Exception:
        return False
