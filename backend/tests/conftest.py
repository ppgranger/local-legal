import os

import db
import pytest
import pytest_asyncio
from psycopg_pool import PoolTimeout


@pytest_asyncio.fixture(scope="session")
async def db_ready():
    """Seule l'absence de serveur hors CI autorise à ignorer ces tests."""
    try:
        try:
            await db.pool.open(wait=True, timeout=15 if os.getenv("CI") else 3)
        except PoolTimeout:
            if os.getenv("CI"):
                raise
            pytest.skip("PostgreSQL inaccessible")
        await db.init()
        yield
    finally:
        await db.pool.close()
