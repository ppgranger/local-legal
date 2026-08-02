import db
import legalref
import pytest
import pytest_asyncio


@pytest.fixture(autouse=True)
def _reset_legalref_cache():
    """Le catalogue des bases est mémorisé dans une globale du module. Sans remise
    à zéro, un test qui le renseigne dicterait ce que voient les suivants — un
    ordre d'exécution différent suffirait à changer le résultat."""
    legalref._bases_cache = None
    yield
    legalref._bases_cache = None


@pytest_asyncio.fixture(scope="session")
async def db_ready():
    """Ouvre le pool + crée le schéma. Les tests d'intégration qui en dépendent
    sont ignorés (skip) si PostgreSQL n'est pas joignable (ex. en CI sans base)."""
    try:
        await db.pool.open(wait=True, timeout=3)
        await db.init()
    except Exception as e:  # noqa: BLE001
        pytest.skip(f"PostgreSQL indisponible : {e}")
    yield
    await db.pool.close()
