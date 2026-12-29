"""Recherche facultative réservée aux termes publics saisis par l’agent."""

import asyncio
import enum
import ipaddress
import re
from html import parser as html_parser
from urllib import parse

import httpx

import site_urls

_ENDPOINT = "https://html.duckduckgo.com/html/"
_MAX_BYTES = 512 * 1024
_TIMEOUT = 10
_DDG = {"duckduckgo.com", "www.duckduckgo.com", "html.duckduckgo.com"}


class _Failure(enum.StrEnum):
    CHALLENGE = "DuckDuckGo demande une vérification humaine."
    RATE_LIMIT = "DuckDuckGo limite temporairement le nombre de recherches."
    UNAVAILABLE = "DuckDuckGo est temporairement indisponible."
    FORMAT = "Format de réponse inattendu de DuckDuckGo."
    TOO_LARGE = "Réponse de DuckDuckGo trop volumineuse."
    TOO_LONG = "Requête trop longue pour la recherche Web."
    TIMEOUT = "Délai de réponse de DuckDuckGo dépassé."
    CONNECTION = "Connexion à DuckDuckGo impossible."


class WebSearchError(RuntimeError):
    """Erreur dont seuls les motifs prédéfinis sont affichables."""

    def __init__(self, reason: str = "") -> None:
        """Remplace les erreurs de l’hôte par une description locale."""
        self.public_message = (
            reason.value
            if isinstance(reason, _Failure)
            else "Recherche Web indisponible."
        )
        super().__init__(self.public_message)


def _result_url(href: str) -> str:
    """Vérifie les liens hors ligne, sans résolution de noms."""
    try:
        if href.startswith("//"):
            href = "https:" + href
        url = parse.urlsplit(href)
        if url.path in ("/l", "/l/") and (
            url.hostname in _DDG or not url.netloc
        ):
            href = parse.parse_qs(url.query, max_num_fields=16).get(
                "uddg", [""]
            )[0]
            url = parse.urlsplit(href)
        if len(href) > 2048 or re.search(
            r'[\s\x00-\x1f\x7f\\<>"%]', url.netloc
        ):
            return ""
        if re.search(r'[\s\x00-\x1f\x7f\\<>"]', href):
            return ""
        host = url.hostname
        if (
            not host
            or url.scheme != "https"
            or url.username is not None
            or url.port not in (None, 443)
        ):
            return ""
    except ValueError:
        return ""
    return href if _public_target(host) else ""


def _public_target(host: str) -> bool:
    """Accepte les noms publics et les écritures canoniques des IP globales."""
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return host not in _DDG and site_urls.public_hostname(host)
    return (
        address.is_global
        and not address.is_multicast
        and not address.is_reserved
    )


class _Results(html_parser.HTMLParser):
    """Associe titre et extrait d’un même résultat hors annonces."""

    def __init__(self, limit: int) -> None:
        super().__init__()
        self.limit = limit
        self.items: list[dict[str, str]] = []
        self.recognized = False
        self.ad = False
        self.url = self.title = self.tag = ""
        self.parts: list[str] = []

    def handle_starttag(
        self, tag: str, attrs: list[tuple[str, str | None]]
    ) -> None:
        attr = dict(attrs)
        classes = (attr.get("class") or "").split()
        if (
            attr.get("id") in {"challenge-form", "captcha", "img-form"}
            or "anomaly-modal" in classes
            or (tag == "form" and "/anomaly.js" in (attr.get("action") or ""))
        ):
            raise WebSearchError(_Failure.CHALLENGE)
        if "no-results" in classes or "no-results__message" in classes:
            self.recognized = True
        if "result" in classes:
            self.ad = "result--ad" in classes
            self.url = self.title = self.tag = ""
        if self.ad or len(self.items) >= self.limit:
            return
        if tag == "a" and "result__a" in classes:
            self.recognized = True
            self.url = _result_url(attr.get("href") or "")
            self.title = ""
            self.tag, self.parts = tag, []
        elif "result__snippet" in classes and self.url and self.title:
            self.tag, self.parts = tag, []
        elif tag in {"script", "style"}:
            self.tag = ""
        elif tag == "br" and self.tag:
            self.parts.append(" ")

    def handle_data(self, data: str) -> None:
        if self.tag:
            self.parts.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag != self.tag:
            return
        self.tag = ""
        text = " ".join("".join(self.parts).split())
        if not self.title:
            self.title = text[:240]
        elif text and not any(item["url"] == self.url for item in self.items):
            self.items.append(
                {"title": self.title, "url": self.url, "snippet": text[:800]}
            )
            self.url = ""


async def _search(query: str, limit: int) -> list[dict[str, str]]:
    headers = {
        "Accept": "text/html",
        "Accept-Encoding": "identity",
        "Accept-Language": "fr-FR,fr",
    }
    async with httpx.AsyncClient(
        timeout=6, follow_redirects=False, trust_env=False, headers=headers
    ) as client:
        async with client.stream(
            "POST", _ENDPOINT, data={"q": query}
        ) as response:
            if response.status_code == 202:
                raise WebSearchError(_Failure.CHALLENGE)
            if response.status_code == 429:
                raise WebSearchError(_Failure.RATE_LIMIT)
            if response.status_code != 200:
                raise WebSearchError(_Failure.UNAVAILABLE)
            mime = (
                response.headers.get("content-type", "")
                .split(";")[0]
                .strip()
                .lower()
            )
            if (
                mime != "text/html"
                or response.headers.get("content-encoding", "identity")
                != "identity"
            ):
                raise WebSearchError(_Failure.FORMAT)
            body = bytearray()
            async for chunk in response.aiter_bytes(chunk_size=16384):
                if len(body) + len(chunk) > _MAX_BYTES:
                    raise WebSearchError(_Failure.TOO_LARGE)
                body.extend(chunk)
    parser = _Results(limit)
    parser.feed(body.decode("utf-8", errors="replace"))
    parser.close()
    if not parser.recognized:
        raise WebSearchError(_Failure.FORMAT)
    return parser.items


async def web_search(query: str, max_results: int = 4) -> list[dict[str, str]]:
    """Renvoie les extraits du moteur sans suivre leurs liens.

    Args:
        query: Mots-clés publics explicitement fournis par l’agent.
        max_results: Limite des extraits, plafonnée à dix par requête.

    Returns:
        Titres, liens publics et extraits fournis par le moteur.

    Raises:
        WebSearchError: Recherche impossible ou réponse inutilisable.
    """
    if not query.strip() or max_results <= 0:
        return []
    if len(query) > 4000:
        raise WebSearchError(_Failure.TOO_LONG)
    try:
        return await asyncio.wait_for(
            _search(query, min(max_results, 10)), timeout=_TIMEOUT
        )
    except (TimeoutError, httpx.TimeoutException):
        raise WebSearchError(_Failure.TIMEOUT) from None
    except httpx.HTTPError:
        raise WebSearchError(_Failure.CONNECTION) from None
    except ValueError:
        raise WebSearchError(_Failure.FORMAT) from None
