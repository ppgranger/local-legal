"""Contrôle les diagnostics du service sans solliciter un modèle réel."""

from unittest import mock

import pytest

import doctor


async def test_read_only_pgvector(monkeypatch):
    connect = mock.MagicMock()
    monkeypatch.setattr(doctor.psycopg, "connect", connect)
    query = connect.return_value.__enter__.return_value.execute
    query.return_value.fetchone.return_value = (2,)
    assert await doctor.database()
    assert (
        "default_transaction_read_only=on"
        in connect.call_args.kwargs["options"]
    )
    assert query.call_args.args[0].startswith("SELECT vector_dims(")


async def test_ocr_requires_french_and_poppler(monkeypatch):
    commands = mock.MagicMock(
        side_effect=["", "", "eng\nfra\n", "", "", "eng\n"]
    )
    monkeypatch.setattr(doctor.subprocess, "check_output", commands)
    assert await doctor.ocr()
    assert [call.args[0][0] for call in commands.call_args_list] == [
        "pdfinfo",
        "pdftoppm",
        "tesseract",
    ]
    assert not await doctor.ocr()


@pytest.mark.parametrize(
    "vector,expected",
    [([0, 1], True), ([1], False), ([0, 0], False), ([1, float("nan")], False)],
)
async def test_embedding_dimension(monkeypatch, vector, expected):
    monkeypatch.setattr(doctor.config, "EMBED_DIM", 2)
    monkeypatch.setattr(
        doctor.embeddings, "embed_query", mock.AsyncMock(return_value=vector)
    )
    assert await doctor.embedding() == expected


async def test_inference_is_local_brief_and_checked(monkeypatch):
    tag = doctor.config.CHAT_MODEL
    monkeypatch.setattr(
        doctor.runtime,
        "models",
        mock.AsyncMock(return_value={tag if ":" in tag else tag + ":latest"}),
    )
    response = mock.MagicMock()
    response.json.side_effect = [
        {"message": {"content": "AZUR."}},
        {"message": {"content": "Autre réponse"}},
    ]
    client = mock.MagicMock()
    post = mock.AsyncMock(return_value=response)
    client.return_value.__aenter__.return_value.post = post
    monkeypatch.setattr(doctor.httpx, "AsyncClient", client)
    assert await doctor.generation()
    assert not await doctor.generation()
    payload = post.call_args.kwargs["json"]
    assert payload["model"] == doctor.config.CHAT_MODEL
    assert doctor.SAMPLE in payload["messages"][0]["content"]
    if not payload.get("think"):
        assert payload["options"]["num_predict"] <= 100
    assert client.call_args.kwargs["trust_env"] is False


async def test_failures_hide_secrets_and_skip_missing_models(
    monkeypatch, capsys
):
    monkeypatch.setattr(
        doctor.runtime, "refresh", mock.AsyncMock(return_value=set())
    )
    monkeypatch.setattr(
        doctor,
        "database",
        mock.AsyncMock(side_effect=RuntimeError("mot-de-passe")),
    )
    monkeypatch.setattr(doctor, "ocr", mock.AsyncMock(return_value=True))
    for name in ("embedding", "generation"):
        monkeypatch.setattr(doctor, name, mock.AsyncMock())
    assert await doctor.main() == 1
    doctor.embedding.assert_not_called()
    doctor.generation.assert_not_called()
    out = capsys.readouterr().out
    assert "mot-de-passe" not in out
    assert "OK" in out and "ÉCHEC" in out
