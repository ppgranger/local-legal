"""Teste les documents privés et leurs copies avec HTTP et PostgreSQL."""

import asyncio
import contextlib
import json
import uuid
from urllib import parse

import httpx
import pytest

import app
import assistant
import attachments
import config
import db

URL = "/me/documents"
NAME = "Délibérations 2027.txt"
CONTENT = "La mise en service est prévue le 17 juin.".encode()


@pytest.fixture
async def accounts(db_ready, monkeypatch, tmp_path):
    monkeypatch.setattr(app, "app", app.create_app())
    monkeypatch.setattr(config, "ADMIN_TOKEN", uuid.uuid4().hex)
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "INDEX_ROOT", str(tmp_path / "corpus"))
    async with contextlib.AsyncExitStack() as stack:

        async def client():
            return await stack.enter_async_context(
                httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=app.app),
                    base_url="https://test.local",
                )
            )

        root = await client()
        root.headers["Authorization"] = "Bearer " + config.ADMIN_TOKEN
        created = {}

        async def create(role="user"):
            credentials = {
                "email": uuid.uuid4().hex + "@example.org",
                "password": uuid.uuid4().hex,
            }
            result = await root.post(
                "/admin/users",
                json={
                    **credentials,
                    "name": "Agent de test",
                    "role": role,
                    "active": True,
                    "all_bases": False,
                    "groups": [],
                    "bases": [],
                    "must_change_password": False,
                },
            )
            assert result.status_code == 201, result.text
            uid = result.json()["id"]
            created[uid] = credentials["email"]
            api = await client()
            login = await api.post("/session", json=credentials)
            assert login.status_code == 200 and login.json()["user_id"] == uid
            return api

        try:
            yield root, create
        finally:
            for uid in created:
                await root.delete("/admin/users/" + uid)
            async with db.pool.connection() as conn:
                await conn.execute(
                    "DELETE FROM directory_events WHERE target = ANY(%s)",
                    (list(created.values()),),
                )


async def upload(api, name=NAME, content=CONTENT):
    return await api.post(URL, files={"file": (name, content)})


async def test_documents_are_private_even_from_administrators(
    accounts, tmp_path
):
    key, create = accounts
    agent, admin = await create(), await create("admin")
    assert (await key.get(URL)).status_code == 403
    assert (await upload(key)).status_code == 403
    response = await upload(agent)
    assert response.status_code == 201
    doc = response.json()
    assert set(doc) == {"id", "name", "size", "created_at"}
    assert doc["name"] == NAME and doc["size"] == len(CONTENT)
    path = URL + "/" + doc["id"]
    inventory = (await agent.get(URL)).json()
    assert inventory["documents"] == [doc]
    assert inventory["used_bytes"] == len(CONTENT)
    assert not (tmp_path / "corpus").exists()

    assert (await admin.get(URL)).json()["documents"] == []
    assert (await admin.get(path + "/file")).status_code == 404
    assert (await admin.delete(path)).status_code == 404
    assert (await upload(admin, content=b"Autre contenu")).status_code == 201
    assert (await upload(agent, NAME.upper())).status_code == 409
    download = await agent.get(path + "/file")
    assert download.content == CONTENT
    assert download.headers[
        "Content-Disposition"
    ] == "attachment; filename*=UTF-8''" + parse.quote(NAME)
    assert download.headers["Cache-Control"] == "no-store"
    assert (await agent.delete(path)).status_code == 204
    assert (await agent.delete(path)).status_code == 404
    assert (await agent.get(URL)).json()["used_bytes"] == 0
    assert len((await admin.get(URL)).json()["documents"]) == 1


async def test_original_and_chat_copies_have_independent_lifetimes(
    accounts, monkeypatch
):
    _, create = accounts
    agent, other = await create(), await create()
    prompts = []

    async def generate(messages):
        prompts.append(messages[-1]["content"])
        yield "Le 17 juin."

    monkeypatch.setattr(assistant, "_tokens", generate)
    monkeypatch.setattr(config, "VERIFY_ENABLED", False)
    doc = (await upload(agent)).json()
    question = {"message": "À quelle date ?", "affaires": []}
    first = {**question, "personal_document_id": doc["id"]}
    assert (await agent.post("/chat", json=first)).status_code == 422
    outsider = (await other.post("/conversations", json={})).json()["id"]
    denied = await other.post(
        "/chat", json={**first, "conversation_id": outsider}
    )
    assert denied.status_code == 404 and not prompts
    thread = (await agent.post("/conversations", json={})).json()["id"]
    first["conversation_id"] = thread
    conflict = await agent.post(
        "/chat", json={**first, "attachment_id": "autre"}
    )
    assert conflict.status_code == 422
    response = await agent.post("/chat", json=first)
    assert response.status_code == 200
    events = [json.loads(line) for line in response.text.splitlines()]
    saved = next(e["attachment"] for e in events if e["type"] == "attachment")
    assert saved["id"] != doc["id"]
    assert (await agent.delete(URL + "/" + doc["id"])).status_code == 204
    assert (await agent.post("/chat", json=first)).status_code == 404
    follow = {
        **question,
        "conversation_id": thread,
        "attachment_id": saved["id"],
    }
    assert (await other.post("/chat", json=follow)).status_code == 404
    assert (await agent.post("/chat", json=follow)).status_code == 200
    assert len(prompts) == 2 and all(CONTENT.decode() in p for p in prompts)
    assert (
        len((await agent.get("/conversations/" + thread)).json()["messages"])
        == 4
    )


async def test_quota_and_names_are_checked_under_concurrent_uploads(
    accounts, monkeypatch
):
    _, create = accounts
    agent = await create()
    assert (await upload(agent, "refus.exe")).status_code == 400
    assert (await upload(agent, content=b"")).status_code == 400
    monkeypatch.setattr(config, "MAX_UPLOAD_MB", 1)
    assert (
        await upload(agent, content=b"x" * (1024**2 + 1))
    ).status_code == 413
    same = await asyncio.gather(upload(agent), upload(agent))
    assert sorted(r.status_code for r in same) == [201, 409]
    monkeypatch.setattr(app.app.state.library, "quota_bytes", 2 * len(CONTENT))
    different = await asyncio.gather(
        upload(agent, "a.txt"), upload(agent, "b.txt")
    )
    assert sorted(r.status_code for r in different) == [201, 413]
    monkeypatch.setattr(app.app.state.library, "quota_bytes", 3 * len(CONTENT))
    monkeypatch.setattr(app.app.state.library, "max_documents", 2)
    assert (await upload(agent, "c.txt", b"court")).status_code == 413
    assert (await agent.get(URL)).json()["used_bytes"] == 2 * len(CONTENT)


async def test_deleting_account_removes_original_and_blocks_pending_import(
    accounts, monkeypatch
):
    key, create = accounts
    agent = await create()
    uid = (await agent.get("/session")).json()["user_id"]
    assert (await upload(agent)).status_code == 201
    read = attachments.read

    async def remove_account(file):
        doc = await read(file)
        response = await key.delete("/admin/users/" + uid)
        assert response.is_success
        return doc

    monkeypatch.setattr(attachments, "read", remove_account)
    assert (await upload(agent, "autre.txt")).status_code == 401
    async with db.pool.connection() as conn:
        cur = await conn.execute(
            "SELECT id FROM personal_documents WHERE user_id = %s", (uid,)
        )
        assert not await cur.fetchall()
