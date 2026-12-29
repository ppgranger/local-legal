"""Teste l’API Ollama avec le transport et la base simulés."""

import json
from unittest import mock

import httpx
import pytest

import assistant
import config
import doctor
import embeddings
import rag
import runtime
import verifier

DRAFT = "ministral-3:8b"
AUDIT = "mistral-5-nano:95b-a7b"
APPROVAL = '{"verdict":"APPROVED","issues":[]}'


@pytest.fixture
def local(monkeypatch):
    """Simule les services externes en gardant la sérialisation réelle."""
    monkeypatch.setenv("HARDWARE_RAM_GB", "32")
    monkeypatch.setenv("HARDWARE_ACCELERATOR", "metal")
    monkeypatch.delenv("NUM_CTX", raising=False)
    monkeypatch.setattr(config, "MODEL_CHOICE", "auto")
    monkeypatch.setattr(config, "VERIFY_CHOICE", AUDIT)
    monkeypatch.setattr(config, "VERIFY_ENABLED", True)
    monkeypatch.setattr(config, "VERIFY_MAX_REVISIONS", 1)
    monkeypatch.setattr(config, "EMBED_MODEL", "bge-m3")
    monkeypatch.setattr(config, "EMBED_DIM", 2)
    monkeypatch.setattr(config, "OLLAMA_HOST", "http://127.0.0.1:11434")
    tags = [{"name": t} for t in (DRAFT, AUDIT, "bge-m3:latest")]
    submitted = []
    replies = []
    original = httpx.AsyncClient
    previous = config.PROFILE

    def serve(request):
        assert request.url.host == "127.0.0.1"
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": tags})
        payload = json.loads(request.content)
        submitted.append(payload)
        if request.url.path == "/api/embed":
            return httpx.Response(200, json={"embeddings": [[1, 0]]})
        assert request.url.path == "/api/chat"
        content, reason = replies.pop(0)
        data = {
            "message": {"content": content},
            "done": True,
            "done_reason": reason,
        }
        return httpx.Response(200, json=data)

    def client(**kwargs):
        assert kwargs["trust_env"] is False
        return original(transport=httpx.MockTransport(serve), **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", client)
    try:
        yield tags, submitted, replies
    finally:
        config.apply_profile(previous)


async def test_index_search_stream_audit_revision_and_second_audit(
    local, monkeypatch
):
    _, sent, replies = local
    await runtime.refresh()
    assert config.CHAT_MODEL == DRAFT  # Repli sur le modèle déjà installé.
    assert config.VERIFY_MODEL == AUDIT
    # Simulation d’un choix manuel trop grand pour ce Mac.
    assert any(AUDIT in warning for warning in config.PROFILE["warnings"])

    pool = mock.MagicMock()
    conn = pool.connection.return_value.__aenter__.return_value
    conn.cursor = mock.MagicMock()
    cursor = conn.cursor.return_value.__aenter__.return_value
    cursor.execute = mock.AsyncMock()
    cursor.executemany = mock.AsyncMock()
    conn.execute = mock.AsyncMock()
    conn.execute.return_value.fetchall.return_value = [
        ("notice.txt", "a", doctor.SAMPLE, 1, 0.9)
    ]
    monkeypatch.setattr(rag, "pool", pool)
    monkeypatch.setattr(assistant.context, "read_context", lambda _: "")
    assert await rag.index_document(doctor.SAMPLE, "notice.txt", "a", [0]) == 1
    assert cursor.executemany.await_args.args[1][0][-1] == "[1.0,0.0]"

    replies.extend(
        [
            ("Code ROUGE", "stop"),
            (
                '{"verdict":"REVISE","issues":[{"severity":"major",'
                '"problem":"code erroné"}]}',
                "stop",
            ),
            ("Code AZUR (notice.txt, p.1)", "stop"),
            (APPROVAL, "stop"),
        ]
    )
    req = assistant.ChatRequest(message="Quel code ?", affaires=["a"])
    bases = [{"id": "a", "name": "Locaux", "path": "dossier"}]
    events = [
        json.loads(e)
        async for e in assistant._generate(req, bases, [], "agent")
    ]
    assert events[-1]["type"] == "done"
    assert (
        next(e for e in events if e["type"] == "verdict")["verdict"]
        == "APPROVED"
    )
    assert [p["model"] for p in sent] == [
        "bge-m3",
        "bge-m3",
        DRAFT,
        AUDIT,
        DRAFT,
        AUDIT,
    ]
    passages, query, draft, first, revision, second = sent
    assert passages["input"] == [config.EMBED_PASSAGE_PREFIX + doctor.SAMPLE]
    assert query["input"] == [config.EMBED_QUERY_PREFIX + req.message]
    assert draft["stream"] and not revision["stream"]
    for payload in (draft, revision):
        assert payload["options"]["num_ctx"] == 16384
        assert payload["options"]["num_predict"] == 2048
        assert "think" not in payload and "format" not in payload
    for payload in (first, second):
        assert payload["options"]["num_ctx"] == 4096
        assert payload["options"]["num_predict"] == 1024
        assert payload["think"] == "low"
        assert not payload["stream"] and not payload["truncate"]
        assert payload["format"] == "json"
        assert doctor.SAMPLE in payload["messages"][-1]["content"]
    assert "Code ROUGE" in first["messages"][-1]["content"]
    assert "code erroné" in revision["messages"][-1]["content"]
    assert "Code AZUR" in second["messages"][-1]["content"]


async def test_incomplete_approval_never_certifies_an_answer(local):
    _, _, replies = local
    await runtime.refresh()
    replies.append((APPROVAL, "length"))
    audit = await verifier.verify("Question", doctor.SAMPLE, "Réponse")
    assert not audit["ok"] and audit["verdict"] != "APPROVED"


async def test_missing_local_verifier_degrades_only_when_enabled(
    local, monkeypatch
):
    tags, sent, _ = local
    tags[1]["remote_host"] = "https://example.invalid"
    monkeypatch.setattr(runtime.db, "ping", mock.AsyncMock(return_value=True))
    info = await runtime.readiness()
    assert info["status"] == "degraded" and not info["verify_installed"]
    assert any("absent" in w and AUDIT in w for w in config.PROFILE["warnings"])
    audit = await verifier.verify("Question", doctor.SAMPLE, "Réponse")
    assert not audit["ok"] and not sent
    monkeypatch.setattr(config, "VERIFY_ENABLED", False)
    info = await runtime.readiness()
    assert info["status"] == "ok" and info["verify_model"] is None
    assert config.PROFILE["verify_num_ctx"] is None
    assert all(AUDIT not in w for w in config.PROFILE["warnings"])


async def test_offline_start_search_fallback_and_recovery_without_restart(
    local, monkeypatch
):
    _, sent, _ = local
    lexical = mock.AsyncMock(return_value=[])
    monkeypatch.setattr(rag, "lexical_search", lexical)
    with monkeypatch.context() as offline:
        offline.setattr(runtime, "models", mock.AsyncMock(return_value=None))
        assert await runtime.refresh() is None
        query = assistant.Query(message="Quel code ?", affaires=["a"])
        result = await assistant.retrieve(query, 5)
        assert result["mode"] == "lexical"
        lexical.assert_awaited_once()
        with pytest.raises(httpx.RequestError):
            await anext(
                assistant._tokens([{"role": "user", "content": query.message}])
            )
        assert not sent
    assert await embeddings.embed_query("Quel code ?") == [1, 0]
    assert (await runtime.chat_payload([]))["model"] == DRAFT


async def test_remote_alias_after_successful_check_blocks_all_content(
    local, tmp_path
):
    tags, sent, _ = local
    await runtime.refresh()
    tags[0]["remote_model"] = "remote"
    tags[2]["remote_host"] = "https://example.invalid"
    with pytest.raises(httpx.RequestError):
        await embeddings.embed_passages([doctor.SAMPLE])
    with pytest.raises(httpx.RequestError):
        await anext(
            assistant._tokens([{"role": "user", "content": doctor.SAMPLE}])
        )
    with pytest.raises(httpx.RequestError):
        await assistant.context.generate_context(
            "Locaux", str(tmp_path), doctor.SAMPLE
        )
    assert not sent


async def test_doctor_checks_verification_model_with_real_payload(
    local, monkeypatch
):
    _, sent, replies = local
    monkeypatch.setattr(doctor, "database", mock.AsyncMock(return_value=True))
    monkeypatch.setattr(doctor, "ocr", mock.AsyncMock(return_value=True))
    replies.extend([("AZUR", "stop"), (APPROVAL, "stop")])
    assert await doctor.main() == 0
    assert [p["model"] for p in sent] == ["bge-m3", DRAFT, AUDIT]
    replies.extend([("AZUR", "stop"), ("illisible", "stop")])
    assert await doctor.main() == 1
    monkeypatch.setattr(config, "VERIFY_ENABLED", False)
    replies.append(("AZUR", "stop"))
    assert await doctor.main() == 0
    assert sent[-1]["model"] == DRAFT


async def test_each_batch_must_return_one_vector_per_passage(local):
    with pytest.raises(httpx.DecodingError):
        await embeddings.embed_passages(["premier", "second"])
