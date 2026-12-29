"""Vérification hors ligne du contrat DuckDuckGo et des liens retournés."""

import asyncio
from urllib import parse

import httpx
import pytest

import websearch


@pytest.fixture
def engine(monkeypatch):
    requests, responses = [], []
    client = httpx.AsyncClient

    async def serve(request):
        requests.append(request)
        reply = responses.pop(0)
        if isinstance(reply, Exception):
            raise reply
        if isinstance(reply, httpx.Response):
            return reply
        if reply is None:
            await asyncio.sleep(10)
        return httpx.Response(
            200,
            headers={"Content-Type": "text/html; charset=UTF-8"},
            text=reply,
        )

    def factory(**kwargs):
        assert kwargs["trust_env"] is kwargs["follow_redirects"] is False
        return client(transport=httpx.MockTransport(serve), **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", factory)
    return requests, responses


def result(href, snippet="Extrait", extra=""):
    return (
        f'<div class="result {extra}">'
        f'<a href="{href}" class="result__a">Aide &amp; <b>emploi</b></a>'
        f'<a class="result__snippet">{snippet}</a></div>'
    )


async def test_only_one_post_with_question_and_no_followup(engine):
    requests, responses = engine
    query = "Formalités & emploi ?"
    url = "https://www.service-public.fr/aide?id=3"
    responses.append(
        result(
            "//duckduckgo.com/l/?uddg=https%3A%2F%2F"
            "www.service-public.fr%2Faide%3Fid%3D3&amp;x=1",
            "Une <b>aide</b><br>ici.",
        )
        + result(url)
        + result("https://pub.fr", extra="result--ad")
        + result("https://vide.fr", "  ")
        + result("https://deux.fr")
    )
    assert await websearch.web_search(query) == [
        {"url": url, "title": "Aide & emploi", "snippet": "Une aide ici."},
        {
            "url": "https://deux.fr",
            "title": "Aide & emploi",
            "snippet": "Extrait",
        },
    ]
    assert len(requests) == 1
    request = requests[0]
    assert request.method == "POST"
    assert str(request.url) == "https://html.duckduckgo.com/html/"
    assert parse.parse_qs(request.content.decode()) == {"q": [query]}
    assert (
        "authorization" not in request.headers
        and "cookie" not in request.headers
    )


async def test_ignore_unusable_links_without_dns(engine):
    bad = [
        "http://www.service-public.fr",
        "javascript:alert(1)",
        "https://localhost",
        "https://host.docker.internal",
        "https://postgres",
        "https://a.local",
        "https://127.0.0.1",
        "https://169.254.169.254",
        "https://10.0.0.1",
        "https://[::1]",
        "https://[fd00::1]",
        "https://[::ffff:127.0.0.1]",
        "https://127.1",
        "https://0x7f.0.0.1",
        "https://0x7f000001",
        "https://%31%32%37.0.0.1",
        "https://public.fr@127.0.0.1",
        "https://me:password@public.fr",
        "https://public.fr:abc",
        "https://[bad",
        "https://public.fr:8000",
        r"https://localhost\@public.fr",
        "//duckduckgo.com/l/?uddg=https%3A%2F%2F192.168.1.1",
    ]
    engine[1].append("".join(result(url) for url in bad))
    assert await websearch.web_search("question") == []


async def test_empty_and_bounded_results(engine):
    requests, responses = engine
    assert await websearch.web_search("  ") == []
    assert await websearch.web_search("question", 0) == []
    assert not requests
    responses.append('<div class="no-results__message">Aucun résultat</div>')
    assert await websearch.web_search("question") == []
    responses.append(
        "".join(result(f"https://public.fr/{i}", "x" * 1500) for i in range(20))
    )
    items = await websearch.web_search("question", 99)
    assert len(items) == 10 and all(
        len(item["snippet"]) == 800 for item in items
    )


async def test_errors_are_explicit_and_never_expose_the_question(
    engine, caplog
):
    requests, responses = engine
    query = "Question confidentielle"
    for reply, reason in (
        (
            httpx.Response(302, headers={"Location": "https://other.fr/"}),
            "indisponible",
        ),
        (httpx.Response(202, text=query), "vérification humaine"),
        (httpx.Response(429), "limite"),
        (httpx.Response(503), "indisponible"),
        (httpx.Response(200, text=query), "Format"),
        (httpx.ConnectError(query), "Connexion"),
        (httpx.ReadTimeout(query), "Délai"),
        ("<html>Page inconnue</html>", "Format"),
        (
            '<form id="challenge-form"></form>' + result("https://public.fr"),
            "vérification humaine",
        ),
        (
            result("https://public.fr") + "x" * websearch._MAX_BYTES,
            "trop volumineuse",
        ),
    ):
        requests.clear()
        responses.append(reply)
        with pytest.raises(websearch.WebSearchError) as error:
            await websearch.web_search(query)
        assert len(requests) == 1 and requests[0].method == "POST"
        assert reason in error.value.public_message
        assert query not in error.value.public_message
        assert query not in str(error.value)
    assert query not in caplog.text


def test_unknown_errors_never_expose_technical_details():
    error = websearch.WebSearchError("détail confidentiel")
    assert error.public_message == "Recherche Web indisponible."
    assert "confidentiel" not in str(error)


async def test_total_timeout(engine, monkeypatch):
    monkeypatch.setattr(websearch, "_TIMEOUT", 0.02)
    engine[1].append(None)
    with pytest.raises(websearch.WebSearchError, match="Délai"):
        await websearch.web_search("question")
