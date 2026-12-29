"""Vérifie les requêtes publiques et le repli sans réseau."""

import socket
from unittest import mock

import api_helpers
import httpx
import pytest

import assistant
import config
import conversations
import rag
import sitecrawl
import verifier


async def test_web_requires_permission_before_any_external_call(
    client, monkeypatch, web
):
    data = {**api_helpers.QUERY, "web_query": api_helpers.WEB_QUERY}
    assert (await client.post("/chat", json=data)).status_code == 401
    await api_helpers.login(client, api_helpers.READER)
    assert (
        await client.post("/chat", json={**data, "affaires": ["unknown"]})
    ).status_code == 404
    monkeypatch.setattr(
        conversations, "get_conversation", mock.AsyncMock(return_value=None)
    )
    missing = await client.post(
        "/chat", json={**data, "conversation_id": "private"}
    )
    assert missing.status_code == 404
    monkeypatch.setattr(config, "WEB_SEARCH_ENABLED", False)
    assert (await client.post("/chat", json=data)).status_code == 403
    assert (
        await client.post("/chat", json={**data, "affaires": []})
    ).status_code == 403
    web.assert_not_called()


@pytest.mark.parametrize(
    "query", ["", "   ", "a\0b", "a\nb", "a\x7fb", "a" * 301]
)
async def test_reject_invalid_public_queries(client, web, query):
    await api_helpers.login(client, api_helpers.READER)
    assert (
        await client.post(
            "/chat", json={**api_helpers.QUERY, "web_query": query}
        )
    ).status_code == 422
    web.assert_not_called()


@pytest.mark.parametrize("with_documents", [False, True])
async def test_only_explicit_public_query_leaves_the_service(
    client, monkeypatch, web, with_documents
):
    await api_helpers.login(client, api_helpers.READER)
    prompts = []

    async def generate(messages):
        prompts.append(messages[-1]["content"])
        if api_helpers.WEB_HIT["snippet"] in prompts[-1]:
            yield "Le formulaire est décrit dans la notice [Web 1]."
        else:
            yield "Le dossier doit être complet (plan.txt)."

    monkeypatch.setattr(assistant, "_tokens", generate)
    monkeypatch.setattr(config, "VERIFY_ENABLED", True)
    verify = mock.AsyncMock(
        return_value={"verdict": "APPROVED", "issues": [], "ok": True}
    )
    monkeypatch.setattr(verifier, "verify", verify)
    events = await api_helpers.chat_events(
        client,
        {
            "message": "Question interne sur le dossier 971",
            "affaires": ["b1"] if with_documents else [],
            "history": [
                {"role": "user", "content": "Compte rendu confidentiel"}
            ],
            "web_query": f"  {api_helpers.WEB_QUERY}  ",
        },
    )
    web.assert_awaited_once_with(api_helpers.WEB_QUERY)
    sources = next(e["sources"] for e in events if e["type"] == "sources")
    public = [s for s in sources if s.get("kind") == "web"]
    assert len(public) == 1
    hit = public[0]
    assert not hit.get("affaire")
    assert hit["source"] == "Web 1"
    assert hit["title"] == api_helpers.WEB_HIT["title"]
    assert hit["url"] == api_helpers.WEB_HIT["url"]
    assert hit["excerpt"] == api_helpers.WEB_HIT["snippet"]
    assert len(prompts) == 1 and api_helpers.WEB_HIT["snippet"] in prompts[0]
    assert api_helpers.WEB_HIT["snippet"] in verify.await_args.args[1]
    assert (api_helpers.HIT["text"] in prompts[0]) is with_documents
    if not with_documents:
        rag.search.assert_not_called()
    # Une requête publique ne doit jamais activer le Web sur le tour suivant.
    following = await api_helpers.chat_events(client, api_helpers.QUERY)
    web.assert_awaited_once_with(api_helpers.WEB_QUERY)
    assert api_helpers.WEB_HIT["snippet"] not in prompts[-1]
    assert not any(
        s.get("kind") == "web"
        for event in following
        for s in event.get("sources", [])
    )


@pytest.mark.parametrize(
    "failure", [False, True], ids=["aucun-resultat", "indisponible"]
)
async def test_no_web_evidence_no_model_generation(client, web, failure):
    await api_helpers.login(client, api_helpers.READER)
    if failure:
        web.side_effect = assistant.websearch.WebSearchError(
            "détail technique privé"
        )
    else:
        web.return_value = []
    events = await api_helpers.chat_events(
        client,
        {
            **api_helpers.QUERY,
            "affaires": [],
            "web_query": api_helpers.WEB_QUERY,
        },
    )
    assert any(e["type"] == "warning" for e in events)
    assert "détail technique privé" not in str(events)
    assistant._tokens.assert_not_called()
    rag.search.assert_not_called()
    web.assert_awaited_once_with(api_helpers.WEB_QUERY)


async def test_site_reads_the_same_pages_for_different_private_questions(
    client, monkeypatch, web
):
    await api_helpers.login(client, api_helpers.READER)
    monkeypatch.setattr(config, "WEB_SITES_ENABLED", True)
    host = "www.paris.fr"
    room = "/pages/reserver-une-salle-municipale/"
    html = {
        "/": (
            '<nav><a href="/bus/">Bus</a><a '
            f'href="{room}">Salles</a></nav><main>Accueil</main>'
        ),
        "/bus/": "<title>Transport</title><main>Horaires "
        "des bus le dimanche.</main>",
        room: (
            "<title>Réserver une salle municipale</title>"
            "<main>Les salles se réservent via le "
            "formulaire. Prévoir un mois.</main>"
        ),
    }
    visits = []

    def resolve(name, *args):
        assert name == host
        return [
            (socket.AF_INET, socket.SOCK_STREAM, 0, "", ("93.184.216.34", 443))
        ]

    async def serve(request):
        assert request.method == "GET" and not request.content
        assert request.url.host == "93.184.216.34"
        assert (
            request.headers["Host"]
            == request.extensions["sni_hostname"]
            == host
        )
        assert not request.url.query and "cookie" not in request.headers
        assert "authorization" not in request.headers
        visits.append(request.url.path)
        if request.url.path == "/robots.txt":
            return httpx.Response(
                200, text="User-agent: *\nDisallow: /?\nDisallow: /search"
            )
        return httpx.Response(200, html=html[request.url.path])

    async def generate(messages):
        assert "[Web 1]" in messages[-1]["content"]
        yield "Démarches [Web 1]."

    original = httpx.AsyncClient
    monkeypatch.setattr(socket, "getaddrinfo", resolve)
    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda **kw: original(transport=httpx.MockTransport(serve), **kw),
    )
    monkeypatch.setattr(assistant, "_tokens", generate)
    for question, path, excerpt in [
        (
            "Comment louer une salle pour une "
            "assemblée générale de copropriété ?",
            room,
            "un mois",
        ),
        ("Quels sont les horaires des bus le dimanche ?", "/bus/", "dimanche"),
    ]:
        visits.clear()
        events = await api_helpers.chat_events(
            client,
            {
                "message": question,
                "web_query": f" site:{host} ",
                "affaires": [],
                "history": [
                    {"role": "user", "content": "Dossier confidentiel 420"}
                ],
            },
        )
        assert visits == ["/robots.txt", "/", "/bus/", room]
        assert not any(e["type"] == "warning" for e in events)
        sources = next(e["sources"] for e in events if e["type"] == "sources")
        assert len(sources) == 1
        hit = sources[0]
        assert hit["provider"] == "direct" and hit["kind"] == "web"
        assert (
            hit["source"] == "Web 1" and hit["url"] == f"https://{host}{path}"
        )
        assert excerpt in hit["excerpt"]
    web.assert_not_awaited()
    rag.search.assert_not_awaited()


async def test_direct_site_respects_permissions_and_never_falls_back_to_ddg(
    client, monkeypatch, web
):
    read = mock.AsyncMock(
        side_effect=sitecrawl.SiteError(
            "Le fichier robots.txt interdit cet accès."
        )
    )
    monkeypatch.setattr(sitecrawl, "read_pages", read)
    monkeypatch.setattr(config, "WEB_SITES_ENABLED", True)
    data = {
        **api_helpers.QUERY,
        "web_query": "SITE:Exemple.fr/services/",
        "affaires": [],
    }
    assert (await client.post("/chat", json=data)).status_code == 401
    await api_helpers.login(client, api_helpers.READER)
    for target in [
        "site:",
        "site:localhost",
        "site:10.0.0.1",
        "site:user@exemple.fr",
        "site:exemple.fr/?q=x",
        "https://localhost/",
        "https://exemple.fr/?prive=1",
        "https://exemple.fr/page/#secret",
        "https://user@exemple.fr/",
    ]:
        response = await client.post(
            "/chat", json={**data, "web_query": target}
        )
        assert response.status_code == 422
    for flag in ["WEB_SITES_ENABLED", "WEB_SEARCH_ENABLED"]:
        with monkeypatch.context() as disabled:
            disabled.setattr(config, flag, False)
            assert (await client.post("/chat", json=data)).status_code == 403
    assert (
        await client.post("/chat", json={**data, "affaires": ["unknown"]})
    ).status_code == 404
    read.assert_not_awaited()
    events = await api_helpers.chat_events(client, data)
    assert any(
        e["type"] == "warning" and "robots.txt" in e["text"] for e in events
    )
    read.assert_awaited_once_with("https://exemple.fr/services/", preview=True)
    read.side_effect = None
    read.return_value = [
        {"title": "Accueil", "url": "https://exemple.fr/", "text": "Calendrier"}
    ]
    events = await api_helpers.chat_events(client, data)
    assert any(
        e["type"] == "warning" and "pertinent" in e["text"] for e in events
    )
    assistant._tokens.assert_not_called()
    web.assert_not_awaited()


async def test_public_keywords_with_site_filter_stay_on_ddg_and_explain_202(
    client, monkeypatch
):
    await api_helpers.login(client, api_helpers.READER)
    monkeypatch.setattr(config, "WEB_SEARCH_ENABLED", True)
    monkeypatch.setattr(config, "WEB_SITES_ENABLED", True)
    read = mock.AsyncMock()
    monkeypatch.setattr(sitecrawl, "read_pages", read)
    requests = []

    async def serve(request):
        requests.append(request)
        return httpx.Response(202, text="Contenu distant à masquer")

    original = httpx.AsyncClient
    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda **kw: original(transport=httpx.MockTransport(serve), **kw),
    )
    events = await api_helpers.chat_events(
        client,
        {
            **api_helpers.QUERY,
            "affaires": [],
            "web_query": "salles site:exemple.fr",
        },
    )
    assert (
        len(requests) == 1
        and requests[0].content == b"q=salles+site%3Aexemple.fr"
    )
    assert "Contenu distant" not in str(events)
    assert any(
        e["type"] == "warning" and "vérification humaine" in e["text"]
        for e in events
    )
    assert any(
        e["type"] == "token" and "site:exemple.fr" in e["text"] for e in events
    )
    read.assert_not_awaited()


async def test_web_outage_preserves_document_answer_with_warning(
    client, monkeypatch, web
):
    await api_helpers.login(client, api_helpers.READER)
    web.side_effect = assistant.websearch.WebSearchError("erreur privée")

    async def generate(messages):
        assert api_helpers.HIT["text"] in messages[-1]["content"]
        yield "Le dossier doit être complet (plan.txt)."

    monkeypatch.setattr(assistant, "_tokens", generate)
    events = await api_helpers.chat_events(
        client, {**api_helpers.QUERY, "web_query": api_helpers.WEB_QUERY}
    )
    assert any(e["type"] == "warning" for e in events)
    assert any(e["type"] == "token" and "plan.txt" in e["text"] for e in events)
    assert "erreur privée" not in str(events)
    sources = next(e["sources"] for e in events if e["type"] == "sources")
    assert [s["source"] for s in sources] == ["plan.txt"]
