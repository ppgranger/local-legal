"""Vérifie les réponses fondées sur une recherche Web ponctuelle."""

import json
from unittest import mock

import httpx
import pytest

import verifier

QUESTION = "Comment demander une salle ?"
WEB = (
    "[Web 1] Réservation de salle\nFormulaire présent sur la page\n"
    "Précisez la capacité souhaitée. Le délai de traitement est d'un mois."
)
ANSWER = (
    "Indiquez la capacité souhaitée dans le formulaire. "
    "Le traitement prend un mois [Web 1]."
)
APPROVAL = '{"verdict":"APPROVED","issues":[]}'


@pytest.mark.parametrize("reason", ["stop", "length"])
async def test_web_audit_bounds_only_the_verdict(monkeypatch, reason):
    sent = []

    def serve(request):
        sent.append(json.loads(request.content))
        return httpx.Response(
            200,
            json={
                "message": {"content": APPROVAL},
                "done": True,
                "done_reason": reason,
            },
        )

    client = httpx.AsyncClient
    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda **kw: client(transport=httpx.MockTransport(serve), **kw),
    )
    payload = mock.AsyncMock(return_value={"options": {"num_predict": 1024}})
    monkeypatch.setattr(verifier.runtime, "chat_payload", payload)
    audit = await verifier.verify(QUESTION, WEB, ANSWER)
    assert audit["ok"] == (reason == "stop")
    assert (audit["verdict"] == "APPROVED") == (reason == "stop")
    assert payload.await_args.kwargs["verify"] is True
    system, user = payload.await_args.args[0]
    assert "délai de traitement" in system["content"]
    assert "jamais affirmée" in system["content"]
    assert all(text in user["content"] for text in (QUESTION, WEB, ANSWER))
    assert sent[0]["format"] == "json" and not sent[0]["truncate"]
    assert sent[0]["options"] == {"num_predict": 384, "temperature": 0}


@pytest.mark.parametrize(
    "refs", ["", "[Site 1]", "[Web 1] [Web 2]", "[Web 0]", "[Web N]"]
)
async def test_missing_or_invalid_citations_prevent_approval(monkeypatch, refs):
    monkeypatch.setattr(
        verifier, "_chat", mock.AsyncMock(return_value=APPROVAL)
    )
    audit = await verifier.verify(
        QUESTION, WEB, ANSWER.replace("[Web 1]", refs)
    )
    assert audit["verdict"] == "REVISE" and audit["ok"]
    assert audit["issues"][0]["severity"] == "critical"


async def test_supported_duration_does_not_override_a_real_issue(monkeypatch):
    issue = {
        "severity": "critical",
        "claim": "acceptée",
        "problem": "Aucune garantie.",
    }
    chat = mock.AsyncMock(
        side_effect=[
            json.dumps({"verdict": "REVISE", "issues": [issue]}),
            ANSWER,
        ]
    )
    monkeypatch.setattr(verifier, "_chat", chat)
    draft = "La demande sera acceptée dans un mois [Web 1]."
    audit = await verifier.verify(QUESTION, WEB, draft)
    assert audit["verdict"] == "REVISE" and audit["issues"] == [issue]
    assert (
        await verifier.revise(QUESTION, WEB, draft, audit["issues"]) == ANSWER
    )
    system, user = chat.await_args.args
    assert "[Web N]" in system and "URL" in system
    assert issue["problem"] in user and WEB in user


@pytest.mark.parametrize(
    "raw",
    [
        None,
        f"[{APPROVAL}]",
        APPROVAL + "…",
        '{"verdict":"APPROVED"}',
        '{"verdict":"APPROVED","issues":',
        '{"verdict":"REVISE","issues":[]}',
    ],
)
async def test_malformed_verdict_neither_approves_nor_triggers_rewrite(
    monkeypatch, raw
):
    monkeypatch.setattr(verifier, "_chat", mock.AsyncMock(return_value=raw))
    audit = await verifier.verify(QUESTION, WEB, ANSWER)
    assert not audit["ok"] and audit["verdict"] != "APPROVED"


@pytest.mark.parametrize(
    "local", ["[Source: notice.pdf p.3 · Service]", "[Site 1] Page"]
)
async def test_mixed_sources_keep_full_audit_in_either_order(
    monkeypatch, local
):
    chat = mock.AsyncMock(return_value=APPROVAL)
    monkeypatch.setattr(verifier, "_chat", chat)
    for extracts in (local, local + "\n\n" + WEB, WEB + "\n\n" + local):
        audit = await verifier.verify(
            QUESTION, extracts, "Réponse fondée sur la notice."
        )
        assert audit["verdict"] == "APPROVED"
        assert chat.await_args.args[0].startswith(verifier.VERIFIER_SYSTEM)
