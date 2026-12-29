"""Vérifie les propriétaires, les sélections et les pièces de chaque fil."""

import asyncio
import uuid

import pytest
from psycopg import errors

import conversations as convs
import db

pytestmark = pytest.mark.usefixtures("db_ready")


async def test_create_defaults():
    c = await convs.create_conversation("Prescription")
    try:
        assert c["title"] == "Prescription"
        assert c["messages"] == []
        assert c["grounding"] == []
    finally:
        await convs.delete_conversation(c["id"])


async def test_save_reload_and_summary():
    c = await convs.create_conversation("Conv")
    try:
        await convs.save_conversation(
            c["id"],
            grounding=["aff1", "aff2"],
            messages=[{"role": "user", "content": "bonjour"}],
        )
        got = await convs.get_conversation(c["id"])
        assert got["grounding"] == ["aff1", "aff2"]
        assert len(got["messages"]) == 1

        summary = next(
            x for x in await convs.list_conversations() if x["id"] == c["id"]
        )
        assert summary["message_count"] == 1
        assert (
            "messages" not in summary
        )  # les résumés n'embarquent pas les messages
    finally:
        await convs.delete_conversation(c["id"])


async def test_delete():
    c = await convs.create_conversation("A")
    assert await convs.delete_conversation(c["id"]) is True
    assert await convs.get_conversation(c["id"]) is None
    assert await convs.delete_conversation("inexistante-xyz") is False


async def test_history_isolation():
    c = await convs.create_conversation("Plan mobilité", owner="alice")
    try:
        assert await convs.get_conversation(c["id"], owner="bob") is None
        assert not await convs.save_conversation(
            c["id"], title="Modifiée", owner="bob"
        )
        assert not await convs.delete_conversation(c["id"], owner="bob")
        assert not await convs.append_turn(c["id"], "bob", [], [])
        assert all(
            item["id"] != c["id"]
            for item in await convs.list_conversations(owner="bob")
        )
        assert await convs.append_turn(
            c["id"], "alice", [{"role": "user", "content": "test"}], ["base"]
        )
        saved = await convs.get_conversation(c["id"], owner="alice")
        assert (
            saved["title"] == "Plan mobilité"
            and saved["messages"][0]["content"] == "test"
        )
    finally:
        await convs.delete_conversation(c["id"], owner="alice")


@pytest.mark.parametrize("offsets", [None, [0, 7]])
async def test_attachment_is_private_reusable_and_deleted_with_conversation(
    offsets,
):
    cid = (await convs.create_conversation(owner="alice"))["id"]
    other = (await convs.create_conversation(owner="alice"))["id"]
    ref = {"id": "piece", "name": "note.pdf", "size": 3048}
    attachment = {**ref, "text": "Début\n\nConclusion", "offsets": offsets}
    first = [{"role": "user", "content": "Résumez", "attachment": ref}]
    followup = [{"role": "user", "content": "Et la fin ?", "attachment": ref}]
    try:
        assert await convs.append_turn(
            cid, "alice", first, [], attachment=attachment
        )
        assert await convs.get_attachment(cid, "alice", ref["id"]) == attachment
        assert await convs.get_attachment(cid, "bob", ref["id"]) is None
        assert await convs.get_attachment(other, "alice", ref["id"]) is None
        assert not await convs.append_turn(other, "alice", followup, [])
        assert not await convs.append_turn(cid, "bob", followup, [])
        assert await convs.append_turn(cid, "alice", followup, [])
        data = await convs.get_conversation(cid, owner="alice")
        assert data["messages"] == first + followup
        assert data["grounding"] == []
        assert not await convs.append_turn(cid, "alice", followup, ["base"])
        async with db.pool.connection() as conn:
            await conn.execute(
                "UPDATE conversations SET scope_verified = FALSE WHERE id = %s",
                (cid,),
            )
        assert await convs.get_attachment(cid, "alice", ref["id"]) is None
    finally:
        async with db.pool.connection() as conn:
            await conn.execute(
                "UPDATE conversations SET scope_verified = TRUE WHERE id = %s",
                (cid,),
            )
        await convs.delete_conversation(cid, owner="alice")
        await convs.delete_conversation(other, owner="alice")
    async with db.pool.connection() as conn:
        cur = await conn.execute(
            "SELECT 1 FROM conversation_attachments WHERE conversation_id = %s",
            (cid,),
        )
        assert await cur.fetchone() is None


async def test_attachment_and_turn_are_saved_atomically():
    cid = (await convs.create_conversation(owner="alice", grounding=["base"]))[
        "id"
    ]
    ref = {"id": "piece", "name": "note.txt", "size": 4}
    attachment = {**ref, "text": "note", "offsets": None}
    turn = [{"role": "user", "content": "Résumez", "attachment": ref}]
    try:
        assert not await convs.append_turn(
            cid, "bob", turn, ["base"], attachment=attachment
        )
        assert not await convs.append_turn(
            cid, "alice", turn, [], attachment=attachment
        )
        assert await convs.get_attachment(cid, "alice", ref["id"]) is None
        assert await convs.append_turn(
            cid, "alice", turn, ["base"], attachment=attachment
        )
        with pytest.raises(errors.UniqueViolation):
            await convs.append_turn(
                cid, "alice", turn, ["base"], attachment=attachment
            )
        data = await convs.get_conversation(cid, owner="alice")
        assert data["messages"] == turn
        assert await convs.get_attachment(cid, "alice", ref["id"]) == attachment
    finally:
        await convs.delete_conversation(cid, owner="alice")


async def test_scope_lock_is_atomic_even_for_two_first_requests():
    cid = (await convs.create_conversation(owner="test-race"))["id"]
    try:
        results = await asyncio.gather(
            *(
                convs.append_turn(
                    cid,
                    "test-race",
                    [{"role": "user", "content": base}],
                    [base],
                )
                for base in ["a", "b"]
            )
        )
        assert sorted(results) == [False, True]
        data = await convs.get_conversation(cid, owner="test-race")
        assert data["grounding"] == [m["content"] for m in data["messages"]]
        assert not await convs.save_conversation(
            cid, grounding=[], owner="test-race"
        )
        assert not await convs.save_conversation(
            cid, grounding=["a", "b"], owner="test-race"
        )
    finally:
        await convs.delete_conversation(cid, owner="test-race")


async def test_scope_order_and_duplicate_ids_do_not_split_history():
    c = await convs.create_conversation(
        owner="test-scope", grounding=["b", "a", "b"]
    )
    try:
        assert c["grounding"] == ["a", "b"]
        assert not await convs.append_turn(c["id"], "test-scope", [], ["b"])
        assert await convs.append_turn(
            c["id"],
            "test-scope",
            [{"role": "user", "content": "test"}],
            ["b", "a"],
        )
        assert await convs.save_conversation(
            c["id"], title="Renommée", grounding=["b", "a"], owner="test-scope"
        )
    finally:
        await convs.delete_conversation(c["id"], owner="test-scope")


async def test_legacy_scope_is_archived_without_deletion():
    cid = uuid.uuid4().hex
    async with db.pool.connection() as conn:
        await conn.execute(
            "INSERT INTO conversations (id, title, owner) "
            "VALUES (%s, 'Ancien titre', 'test-archive')",
            (cid,),
        )
    try:
        assert not await convs.list_conversations(owner="test-archive")
        assert not await convs.get_conversation(cid, owner="test-archive")
        assert not await convs.save_conversation(
            cid, grounding=["a"], owner="test-archive"
        )
        assert not await convs.append_turn(cid, "test-archive", [], ["a"])
        assert not await convs.delete_conversation(cid, owner="test-archive")
    finally:
        async with db.pool.connection() as conn:
            cur = await conn.execute(
                "DELETE FROM conversations WHERE id = %s RETURNING title",
                (cid,),
            )
            assert (await cur.fetchone())[0] == "Ancien titre"
