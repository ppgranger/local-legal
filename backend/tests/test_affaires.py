"""Vérifie la persistance et la suppression des bases documentaires."""

import uuid

import pytest

import affaires
import db

pytestmark = pytest.mark.usefixtures("db_ready")


def _name() -> str:
    return "test-" + uuid.uuid4().hex[:8]


async def test_create_get_list():
    a = await affaires.create_affaire(_name(), path="/tmp/x")
    try:
        assert await affaires.get_affaire(a["id"]) == a
        assert any(x["id"] == a["id"] for x in await affaires.list_affaires())
    finally:
        await affaires.delete_affaire(a["id"])


async def test_dedupe_by_name_case_insensitive():
    name = _name()
    a1 = await affaires.create_affaire(name, path="/a")
    a2 = await affaires.create_affaire(name.upper(), path="/b")
    try:
        assert a1["id"] == a2["id"]
    finally:
        await affaires.delete_affaire(a1["id"])


async def test_empty_name_raises():
    with pytest.raises(ValueError):
        await affaires.create_affaire("   ")


async def test_delete():
    a = await affaires.create_affaire(_name(), path="/a")
    await affaires.delete_affaire(a["id"])
    assert await affaires.get_affaire(a["id"]) is None


async def test_index_state_roundtrip():
    aid = _name()
    try:
        await affaires.save_index_state(
            aid, {"note.txt": 123.0, "acte.pdf": 456.0}
        )
        assert await affaires.load_index_state(aid) == {
            "note.txt": 123.0,
            "acte.pdf": 456.0,
        }
        # save remplace intégralement l'état précédent
        await affaires.save_index_state(aid, {"note.txt": 999.0})
        assert await affaires.load_index_state(aid) == {"note.txt": 999.0}
    finally:
        async with db.pool.connection() as conn:
            await conn.execute(
                "DELETE FROM index_state WHERE affaire = %s", (aid,)
            )
