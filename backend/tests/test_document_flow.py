"""Parcours ASGI et pgvector avec réponses Ollama déterministes."""

import json
import uuid

import httpx
import pytest

import app
import config
import db


@pytest.mark.usefixtures("db_ready")
async def test_import_search_answer_and_withdraw(tmp_path, monkeypatch):
    # Déclencher l’indexation directement pour éviter le délai de
    # surveillance du dossier.
    monkeypatch.setattr(
        app.app.state.jobs, "schedule", lambda *args, **kwargs: None
    )
    monkeypatch.setattr(config, "INDEX_ROOT", str(tmp_path.resolve()))
    monkeypatch.setattr(config, "DATA_DIR", tmp_path / "data")
    monkeypatch.setattr(config, "ADMIN_TOKEN", uuid.uuid4().hex)
    monkeypatch.setattr(config, "USER_TOKEN", uuid.uuid4().hex)
    monkeypatch.setattr(config, "VERIFY_ENABLED", True)
    monkeypatch.setattr(config, "VERIFY_MODEL", config.CHAT_MODEL)
    monkeypatch.setattr(config, "VERIFY_NUM_CTX", config.NUM_CTX)
    admin = {"Authorization": f"Bearer {config.ADMIN_TOKEN}"}
    reader = {"Authorization": f"Bearer {config.USER_TOKEN}"}
    source = "notice.txt"
    original = "La salle d’accueil porte le nom de CYPRÈS."
    expected = "La salle s’appelle CYPRÈS (notice.txt)."
    calls = []
    malformed = False

    def respond(request):
        if request.url.path == "/api/tags":
            return httpx.Response(
                200,
                json={
                    "models": [
                        {"name": name if ":" in name else name + ":latest"}
                        for name in (config.CHAT_MODEL, config.EMBED_MODEL)
                    ]
                },
            )
        body = json.loads(request.content)
        calls.append(body["model"])
        if request.url.path == "/api/embed":
            vec = [0.0 if malformed else 1.0] + [0.0] * (config.EMBED_DIM - 1)
            return httpx.Response(
                200, json={"embeddings": [vec for _ in body["input"]]}
            )
        assert request.url.path == "/api/chat"
        assert original in body["messages"][-1]["content"]
        content = (
            expected if body["stream"] else '{"verdict":"APPROVED","issues":[]}'
        )
        return httpx.Response(
            200, json={"done": True, "message": {"content": content}}
        )

    client = httpx.AsyncClient
    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda **kw: client(transport=httpx.MockTransport(respond), **kw),
    )
    async with client(
        transport=httpx.ASGITransport(app=app.app),
        base_url="https://test.local",
        headers=reader,
    ) as api:
        created = await api.post(
            "/affaires",
            headers=admin,
            json={"name": "Test-" + uuid.uuid4().hex},
        )
        assert created.status_code == 201
        aid = created.json()["id"]
        path = "/affaires/" + aid
        cid = None
        try:
            files = {"file": (source, original.encode(), "text/plain")}
            assert (
                await api.post(path + "/documents", files=files)
            ).status_code == 403
            assert (
                await api.post(path + "/documents", files=files, headers=admin)
            ).status_code == 202
            indexed = (await api.post(path + "/rescan", headers=admin)).json()
            assert indexed["added"] == [{"source": source, "chunks": 1}]
            assert (await api.get(path + "/documents")).json()["documents"][0][
                "indexed"
            ]
            assert (
                await api.get(path + "/file", params={"rel": source})
            ).text == original

            query = {
                "message": "Quel est le nom de la salle ?",
                "affaires": [aid],
            }
            results = (await api.post("/search", json=query)).json()
            assert (
                results["mode"] == "hybrid"
                and results["sources"][0]["excerpt"] == original
            )
            convo = await api.post("/conversations", json={"grounding": [aid]})
            cid = convo.json()["id"]
            chat = await api.post(
                "/chat", json={**query, "conversation_id": cid}
            )
            events = [json.loads(line) for line in chat.text.splitlines()]
            assert events[-1]["type"] == "done"
            assert any(e.get("verdict") == "APPROVED" for e in events)
            url = "/conversations/" + cid
            answer = (await api.get(url)).json()["messages"][-1]
            assert answer["content"] == expected
            assert answer["sources"][0]["source"] == source
            assert (await api.get(url, headers=admin)).status_code == 404
            assert calls == [config.EMBED_MODEL] * 3 + [
                config.CHAT_MODEL,
                config.VERIFY_MODEL,
            ]

            malformed = True
            fallback = await api.post(
                "/search", json={**query, "message": "salle"}
            )
            assert fallback.json()["mode"] == "lexical"
            assert fallback.json()["sources"][0]["source"] == source

            assert (await api.delete(path, headers=admin)).status_code == 200
            assert (await api.get(url)).status_code == 404
            assert (await api.post("/search", json=query)).status_code == 404
            visible = (await api.get("/conversations")).json()["conversations"]
            assert all(item["id"] != cid for item in visible)
        finally:
            async with db.pool.connection() as conn:
                if cid:
                    await conn.execute(
                        "DELETE FROM conversations WHERE id = %s", (cid,)
                    )
                for table in ("index_state", "chunks"):
                    await conn.execute(
                        f"DELETE FROM {table} WHERE affaire = %s", (aid,)
                    )
                await conn.execute("DELETE FROM affaires WHERE id = %s", (aid,))
