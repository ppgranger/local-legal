"""Teste les réponses et le respect des autorisations des fils."""

import json
from unittest import mock

import api_helpers
import httpx
import pytest

import accounts
import affaires
import assistant
import config
import conversations
import rag
import verifier


async def test_scopes_and_lexical_fallback(client, monkeypatch):
    await api_helpers.login(client, api_helpers.READER)
    monkeypatch.setattr(
        rag, "search", mock.AsyncMock(side_effect=httpx.ConnectError("offline"))
    )
    monkeypatch.setattr(
        rag, "lexical_search", mock.AsyncMock(return_value=[api_helpers.HIT])
    )
    for endpoint in ("/chat", "/search"):
        assert (
            await client.post(
                endpoint, json={**api_helpers.QUERY, "affaires": []}
            )
        ).status_code == 422
        assert (
            await client.post(
                endpoint, json={**api_helpers.QUERY, "affaires": ["unknown"]}
            )
        ).status_code == 404
    response = (await client.post("/search", json=api_helpers.QUERY)).json()
    assert (
        response["mode"] == "lexical"
        and response["sources"][0]["excerpt"] == api_helpers.HIT["text"]
    )


async def test_no_passages_no_generation(client, monkeypatch):
    await api_helpers.login(client)
    monkeypatch.setattr(rag, "search", mock.AsyncMock(return_value=[]))
    events = [
        json.loads(line)
        for line in (
            await client.post("/chat", json=api_helpers.QUERY)
        ).text.splitlines()
    ]
    assert [e["type"] for e in events] == [
        "status",
        "retrieval",
        "sources",
        "token",
        "done",
    ]
    assert "Aucun extrait" in events[-2]["text"]


async def test_chat_stream_and_persistence(client, monkeypatch):
    await api_helpers.login(client, api_helpers.READER)

    async def tokens(messages):
        assert api_helpers.HIT["text"] in messages[-1]["content"]
        yield "Dossier complet "
        yield "(plan.txt)."

    monkeypatch.setattr(assistant, "_tokens", tokens)
    monkeypatch.setattr(config, "VERIFY_ENABLED", True)
    monkeypatch.setattr(
        rag, "search", mock.AsyncMock(return_value=[api_helpers.HIT])
    )
    monkeypatch.setattr(
        verifier,
        "verify",
        mock.AsyncMock(
            return_value={"verdict": "APPROVED", "issues": [], "ok": True}
        ),
    )
    monkeypatch.setattr(
        conversations,
        "get_conversation",
        mock.AsyncMock(return_value={"messages": [], "grounding": []}),
    )
    saved = mock.AsyncMock(return_value=True)
    monkeypatch.setattr(conversations, "append_turn", saved)
    response = await client.post(
        "/chat", json={**api_helpers.QUERY, "conversation_id": "c1"}
    )
    events = [json.loads(line) for line in response.text.splitlines()]
    assert events[-1]["type"] == "done"
    assert saved.await_args.args[1].startswith("user:")
    message = saved.await_args.args[2][1]
    assert (
        message["verdict"]["verdict"] == "APPROVED" and not message["warnings"]
    )
    assert message["sources"][0]["excerpt"] == api_helpers.HIT["text"]
    assert message["content"] == "Dossier complet (plan.txt)."


async def test_chat_switching_bases_never_reuses_previous_thread(
    client, monkeypatch, tmp_path
):
    await api_helpers.login(client, api_helpers.READER)
    folder = tmp_path / "corpus" / "finances"
    folder.mkdir()
    affaires.list_affaires.return_value.append(
        {"id": "b2", "name": "Finances", "path": str(folder)}
    )
    rooms = {
        "a": {"grounding": ["b1"], "messages": []},
        "b": {"grounding": ["b2"], "messages": []},
    }
    prompts = []

    async def get(cid, *, owner):
        return rooms[cid]

    async def save(cid, owner, messages, grounding):
        rooms[cid]["messages"].extend(messages)
        return True

    async def retrieve(query, limit, *, bases):
        return {
            "sources": [
                {
                    **api_helpers.HIT,
                    "affaire": query.affaires[0],
                    "excerpt": query.message,
                }
            ],
            "mode": "hybrid",
        }

    async def tokens(messages):
        prompts.append(messages)
        yield "Réponse (plan.txt)."

    monkeypatch.setattr(conversations, "get_conversation", get)
    monkeypatch.setattr(conversations, "append_turn", save)
    monkeypatch.setattr(assistant, "retrieve", retrieve)
    monkeypatch.setattr(assistant, "_tokens", tokens)
    monkeypatch.setattr(config, "VERIFY_ENABLED", False)

    async def ask(cid, base, question):
        data = {
            "message": question,
            "conversation_id": cid,
            "affaires": [base],
            "history": [
                {"role": "assistant", "content": "Historique client à ignorer"}
            ],
        }
        return await client.post("/chat", json=data)

    assert (await ask("a", "b1", "Confidentiel A")).status_code == 200
    assert (await ask("a", "b2", "Autre base")).status_code == 409
    for target in ([], ["b2"], ["b1", "b2"]):
        response = await client.put(
            "/conversations/a", json={"grounding": target}
        )
        assert response.status_code == 409
    assert (await ask("b", "b2", "Question B")).status_code == 200
    assert (await ask("b", "b2", "Précision B")).status_code == 200
    assert len(prompts) == 3
    assert "Confidentiel A" not in str(prompts[1:])
    assert "Historique client" not in str(prompts)
    assert [m["content"] for m in prompts[-1][1:-1]] == [
        "Question B",
        "Réponse (plan.txt).",
    ]


@pytest.mark.parametrize("reason", ["missing", "withdrawn", "restricted"])
async def test_inaccessible_base_hides_whole_conversation(
    client, monkeypatch, tmp_path, reason
):
    folder = tmp_path / "corpus" / "finances"
    folder.mkdir()
    if reason != "withdrawn":
        affaires.list_affaires.return_value.append(
            {"id": "b2", "name": "Finances", "path": str(folder)}
        )
    if reason == "missing":
        folder.rmdir()
    if reason == "restricted":
        key = "restricted-personal-key"
        accounts.write(
            config.DATA_DIR / "accounts.json",
            {
                "agent": {
                    "id": "a9",
                    "role": "user",
                    "digest": accounts.fingerprint(key),
                    "bases": ["b1"],
                }
            },
        )
        await api_helpers.login(client, key)
    else:
        await api_helpers.login(client)

    metadata = {
        "created_at": "2026-03-01T10:00:00",
        "updated_at": "2026-03-01T10:02:00",
        "message_count": 1,
    }
    visible = {
        **metadata,
        "id": "ok",
        "title": "Consultable",
        "grounding": ["b1"],
    }
    hidden = {
        **metadata,
        "id": "mixed",
        "title": "Titre privé",
        "grounding": ["b1", "b2"],
    }
    monkeypatch.setattr(
        conversations,
        "list_conversations",
        mock.AsyncMock(return_value=[visible, hidden]),
    )
    monkeypatch.setattr(
        conversations,
        "get_conversation",
        mock.AsyncMock(
            return_value={
                **hidden,
                "messages": [{"role": "user", "content": "Message privé"}],
            }
        ),
    )
    listing = await client.get("/conversations")
    assert listing.json() == {"conversations": [visible]}
    for method, url, data in [
        ("GET", "/conversations/mixed", None),
        ("PUT", "/conversations/mixed", {"grounding": ["b1"]}),
        ("PUT", "/conversations/mixed", {"title": "Nouveau titre"}),
        ("DELETE", "/conversations/mixed", None),
        ("POST", "/conversations", {"grounding": ["b1", "b2"]}),
        ("POST", "/chat", {**api_helpers.QUERY, "conversation_id": "mixed"}),
    ]:
        result = await client.request(method, url, json=data)
        assert result.status_code == 404 and "privé" not in result.text
    if reason == "missing":
        folder.mkdir()
        assert (await client.get("/conversations/mixed")).status_code == 200
