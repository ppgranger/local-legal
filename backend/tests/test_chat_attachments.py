"""Vérifie le dépôt et la relecture des pièces privées avec PostgreSQL."""

import io
import json
import uuid
from unittest import mock

import docx
import httpx
import openpyxl
import pytest

import affaires
import app
import assistant
import attachments
import config
import extract
import rag
import verifier
import websearch

NAME = "Délibération.docx"
TEXT = "Le plafond de la subvention est fixé à 2 300 euros."
QUESTION = {"message": "Résumez la pièce jointe.", "affaires": []}


@pytest.fixture
async def reader(db_ready, monkeypatch, tmp_path):
    root = tmp_path / "corpus"
    root.mkdir()
    monkeypatch.setattr(config, "INDEX_ROOT", str(root))
    monkeypatch.setattr(config, "DATA_DIR", tmp_path / "data")
    monkeypatch.setattr(config, "ADMIN_TOKEN", uuid.uuid4().hex)
    monkeypatch.setattr(config, "USER_TOKEN", uuid.uuid4().hex)
    monkeypatch.setattr(config, "WEB_SEARCH_ENABLED", True)
    monkeypatch.setattr(config, "VERIFY_ENABLED", True)
    monkeypatch.setattr(
        websearch, "web_search", mock.AsyncMock(return_value=[])
    )
    monkeypatch.setattr(rag, "search", mock.AsyncMock(return_value=[]))
    monkeypatch.setattr(
        verifier,
        "verify",
        mock.AsyncMock(
            return_value={"ok": True, "verdict": "APPROVED", "issues": []}
        ),
    )
    prompts = []

    async def generate(messages):
        prompts.append(messages[-1]["content"])
        citation = prompts[-1].splitlines()[0]
        yield f"Plafond de 2 300 euros. {citation}"

    monkeypatch.setattr(assistant, "_tokens", generate)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app.app),
        base_url="https://test.local",
        headers={"Authorization": f"Bearer {config.USER_TOKEN}"},
    ) as api:
        cid = (await api.post("/conversations", json={})).json()["id"]
        try:
            yield api, {**QUESTION, "conversation_id": cid}, prompts
        finally:
            await api.delete("/conversations/" + cid)


async def upload(api, query, name, data, **kwargs):
    return await api.post(
        "/chat/attachment",
        data={"payload": json.dumps(query)},
        files={"file": (name, data)},
        **kwargs,
    )


def events(response):
    assert response.status_code == 200, response.text
    stream = [json.loads(line) for line in response.text.splitlines()]
    assert stream[-1]["type"] == "done", stream
    return {event["type"]: event for event in stream}


async def test_reader_can_summarize_and_reuse_a_private_document(
    reader, tmp_path
):
    api, query, prompts = reader
    doc = docx.Document()
    doc.add_paragraph(TEXT)
    data = io.BytesIO()
    doc.save(data)
    stream = events(await upload(api, query, NAME, data.getvalue()))
    attachment = stream["attachment"]["attachment"]
    assert attachment == {
        "id": attachment["id"],
        "name": NAME,
        "size": len(data.getvalue()),
    }
    assert stream["verdict"]["verdict"] == "APPROVED"
    assert TEXT in verifier.verify.await_args.args[1]
    source = stream["sources"]["sources"][0]
    assert source["kind"] == "attachment" and source["source"] == NAME
    assert TEXT in source["excerpt"] and not source.get("affaire")

    url = "/conversations/" + query["conversation_id"]
    saved = (await api.get(url)).json()
    assert saved["grounding"] == []
    question, answer = saved["messages"]
    assert question["attachment"] == attachment
    assert answer["sources"] == [source]
    followup = {
        **query,
        "message": "Quel plafond ?",
        "attachment_id": question["attachment"]["id"],
    }
    events(await api.post("/chat", json=followup))
    history = (await api.get(url)).json()["messages"]
    assert len(history) == 4 and history[-2]["attachment"] == attachment
    assert len(prompts) == 2 and all(TEXT in prompt for prompt in prompts)
    assert (await api.post("/chat", json=query)).status_code == 422
    rag.search.assert_not_awaited()
    websearch.web_search.assert_not_awaited()
    assert not list((tmp_path / "corpus").iterdir())


async def test_attachment_is_scoped_to_owner_and_conversation(reader):
    api, query, prompts = reader
    stream = events(await upload(api, query, "note.txt", TEXT.encode()))
    followup = {
        **query,
        "attachment_id": stream["attachment"]["attachment"]["id"],
    }
    admin = {"Authorization": f"Bearer {config.ADMIN_TOKEN}"}
    assert (
        await api.post("/chat", json=followup, headers=admin)
    ).status_code == 404
    denied = await upload(
        api, query, "autre.txt", b"Autre contenu", headers=admin
    )
    assert denied.status_code == 404
    other = (await api.post("/conversations", json={})).json()["id"]
    try:
        response = await api.post(
            "/chat", json={**followup, "conversation_id": other}
        )
        assert response.status_code == 404 and TEXT not in response.text
    finally:
        await api.delete("/conversations/" + other)
    assert len(prompts) == 1


async def test_only_explicit_public_keywords_leave_the_server(reader):
    api, query, prompts = reader
    terms = "aides aux associations"
    events(
        await upload(
            api, {**query, "web_query": terms}, "note.txt", TEXT.encode()
        )
    )
    websearch.web_search.assert_awaited_once_with(terms)
    assert TEXT in prompts[0]


async def test_attach_to_existing_conversation_respects_the_selected_base(
    reader, monkeypatch
):
    api, query, prompts = reader
    base = {"id": "a1", "name": "Finances", "path": config.INDEX_ROOT}
    monkeypatch.setattr(
        affaires, "list_affaires", mock.AsyncMock(return_value=[base])
    )
    notice = "Toute subvention nécessite un justificatif."
    rag.search.return_value = [
        {
            "source": "aides.txt",
            "affaire": "a1",
            "text": notice,
            "score": 0.9,
            "page": None,
        }
    ]
    initial = {
        **query,
        "affaires": ["a1"],
        "message": "Quelles conditions pour les aides ?",
    }
    events(await api.post("/chat", json=initial))
    assert (
        await upload(api, query, "note.txt", TEXT.encode())
    ).status_code == 409
    compare = {**initial, "message": "Comparez le document au règlement."}
    stream = events(await upload(api, compare, "note.txt", TEXT.encode()))
    assert {s["source"] for s in stream["sources"]["sources"]} == {
        "note.txt",
        "aides.txt",
    }
    assert TEXT in prompts[-1] and notice in prompts[-1]


async def test_invalid_uploads_never_reach_the_model_or_history(
    reader, monkeypatch
):
    api, query, prompts = reader
    monkeypatch.setattr(config, "MAX_UPLOAD_MB", 1)
    for name, data in [
        ("../note.txt", b"texte"),
        ("photo.png", b"image"),
        ("note.txt", b""),
        ("note.txt", b"  \n "),
        ("note.txt", b"\x00binaire"),
        ("note.docx", b"illisible"),
    ]:
        response = await upload(api, query, name, data)
        assert response.status_code in {400, 422}, (name, response.text)
    large = await upload(api, query, "note.txt", b"a" * (1024**2 + 1))
    assert large.status_code == 413
    missing = await upload(api, QUESTION, "note.txt", b"texte")
    assert missing.status_code in {400, 422}
    assert (await api.get("/conversations/" + query["conversation_id"])).json()[
        "messages"
    ] == []
    assert not prompts


async def test_only_one_file_and_one_valid_payload_are_accepted(reader):
    api, query, prompts = reader
    files = [("file", ("un.txt", b"un")), ("file", ("deux.txt", b"deux"))]
    route = "/chat/attachment"
    payload = {"payload": json.dumps(query)}
    assert (await api.post(route, data=payload, files=files)).status_code == 400
    assert (
        await api.post(route, data={"payload": "{"}, files=files[:1])
    ).status_code == 422
    assert (await api.post(route, data=payload)).status_code == 422
    conflict = await upload(
        api, {**query, "attachment_id": "test"}, "autre.txt", b"contenu"
    )
    assert conflict.status_code == 422
    assert (
        await api.post("/chat", json={**QUESTION, "attachment_id": "x"})
    ).status_code == 422
    invalid = await upload(
        api, query, "note.txt", b"texte", headers={"Authorization": "Bearer x"}
    )
    assert invalid.status_code == 401
    assert not prompts


async def test_empty_office_tables_and_oversized_extracted_text_are_rejected(
    reader, monkeypatch
):
    api, query, prompts = reader
    book = openpyxl.Workbook()
    word = docx.Document()
    word.add_table(rows=2, cols=3)
    for name, doc in [("vide.xlsx", book), ("vide.docx", word)]:
        buf = io.BytesIO()
        doc.save(buf)
        assert (
            await upload(api, query, name, buf.getvalue())
        ).status_code == 400
    monkeypatch.setattr(config, "MAX_UPLOAD_MB", 5)
    oversized = await upload(
        api, query, "note.txt", b"a" * (attachments.MAX_TEXT + 1)
    )
    assert oversized.status_code == 413
    # L’enveloppe multipart d’un envoi valide peut dépasser le plafond JSON
    # de 2 Mio.
    with_padding = TEXT.encode() + b" " * (3 * 1024**2)
    monkeypatch.setattr(extract, "_pdf_text_pages", lambda data: [TEXT])
    assert events(await upload(api, query, "note.pdf", with_padding))[
        "attachment"
    ]
    assert len(prompts) == 1


async def test_failed_generation_does_not_save_the_file_or_an_empty_exchange(
    reader, monkeypatch
):
    api, query, _ = reader

    async def interrupted(messages):
        yield "Brouillon"
        raise httpx.ReadError("indisponible")

    monkeypatch.setattr(assistant, "_tokens", interrupted)
    response = await upload(api, query, "note.txt", TEXT.encode())
    stream = [json.loads(line) for line in response.text.splitlines()]
    assert stream[-1]["type"] == "error"
    assert not any(e["type"] == "attachment" for e in stream)
    assert (await api.get("/conversations/" + query["conversation_id"])).json()[
        "messages"
    ] == []


async def test_small_pdf_keeps_all_pages_and_homonymous_files_remain_distinct(
    reader, monkeypatch
):
    api, query, prompts = reader
    pages = [TEXT, "Le comité doit approuver le dossier avant le 12 avril."]
    monkeypatch.setattr(extract, "_pdf_text_pages", lambda data: pages)
    first = events(await upload(api, query, "avis.pdf", b"pdf"))
    assert [s["page"] for s in first["sources"]["sources"]] == [1, 2]
    assert first["retrieval"]["probes"] == [
        {"kind": "attachment", "count": 2, "partial": False}
    ]
    assert "avis.pdf p.2" in prompts[-1] and pages[1] in prompts[-1]
    monkeypatch.setattr(
        extract, "_pdf_text_pages", lambda data: ["Nouvelle version. " * 4]
    )
    second = events(await upload(api, query, "avis.pdf", b"pdf"))
    assert first["attachment"] != second["attachment"]
    assert "Nouvelle version" in prompts[-1] and pages[1] not in prompts[-1]
    ref = first["attachment"]["attachment"]["id"]
    events(await api.post("/chat", json={**query, "attachment_id": ref}))
    assert pages[1] in prompts[-1] and "Nouvelle version" not in prompts[-1]


async def test_long_pdf_warns_and_can_retrieve_another_page_on_followup(
    reader, monkeypatch
):
    api, query, prompts = reader
    monkeypatch.setattr(config, "NUM_CTX", 4096)
    pages = [
        f"Chapitre {n}.\n" + "Réunion du conseil. " * 40 for n in range(1, 51)
    ]
    monkeypatch.setattr(extract, "_pdf_text_pages", lambda data: pages)
    first = events(await upload(api, query, "rapport.pdf", b"pdf"))
    used = [s["page"] for s in first["sources"]["sources"]]
    assert used == sorted(used) and used[0] == 1 and used[-1] == len(pages)
    assert (
        first["retrieval"]["probes"][0]["partial"]
        and "sélection" in first["warning"]["text"]
    )
    assert len(prompts[-1]) < 2 * config.NUM_CTX
    unseen = next(i for i in range(1, 51) if i not in used)
    ref = first["attachment"]["attachment"]["id"]
    followup = {
        **query,
        "attachment_id": ref,
        "message": f"Que dit la page {unseen} ?",
    }
    second = events(await api.post("/chat", json=followup))
    assert unseen in [s["page"] for s in second["sources"]["sources"]]
    extracts = verifier.verify.await_args.args[1]
    assert extracts in prompts[-1] and f"Chapitre {unseen}." in extracts


def test_targeted_question_finds_an_accented_term_in_a_long_text():
    text = "Introduction.\n" + "Rapport annuel.\n" * 800 + "Échéancier 2027.\n"
    text += "État des lieux.\n" * 900 + "Conclusion."
    doc = {"name": "bilan.txt", "text": text, "offsets": None}
    sources, partial = attachments.select_sources(
        doc, "Quel echeancier ?", 4200
    )
    assert partial and any("Échéancier 2027." in s["excerpt"] for s in sources)
    assert sources[0]["excerpt"].startswith("Introduction.")
    assert sources[-1]["excerpt"].endswith("Conclusion.")
    assert all(s["excerpt"] in text and s["page"] is None for s in sources)
