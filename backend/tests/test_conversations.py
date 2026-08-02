import conversations as convs
import pytest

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
            grounding=["aff1", "__internet__"],
            messages=[{"role": "user", "content": "bonjour"}],
        )
        got = await convs.get_conversation(c["id"])
        assert got["grounding"] == ["aff1", "__internet__"]
        assert len(got["messages"]) == 1

        summary = next(x for x in await convs.list_conversations() if x["id"] == c["id"])
        assert summary["message_count"] == 1
        assert "messages" not in summary  # les résumés n'embarquent pas les messages
    finally:
        await convs.delete_conversation(c["id"])


async def test_delete():
    c = await convs.create_conversation("A")
    assert await convs.delete_conversation(c["id"]) is True
    assert await convs.get_conversation(c["id"]) is None
    assert await convs.delete_conversation("inexistante-xyz") is False
