"""Recherche facultative. Seuls les termes publics saisis sont envoyés à DuckDuckGo."""

import asyncio
import ipaddress
import re
from enum import StrEnum
from html.parser import HTMLParser
from urllib.parse import parse_qs, urlsplit

import httpx

_ENDPOINT = "https://html.duckduckgo.com/html/"
_MAX_BYTES = 512 * 1024
_TIMEOUT = 10
_DDG = {"duckduckgo.com", "www.duckduckgo.com", "html.duckduckgo.com"}
_LOCAL = {
    "localhost",
    "local",
    "internal",
    "lan",
    "home",
    "corp",
    "arpa",
    "onion",
    "invalid",
    "test",
}
_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")


class _Failure(StrEnum):
    CHALLENGE = "DuckDuckGo demande une vérification humaine."
    RATE_LIMIT = "DuckDuckGo limite temporairement le nombre de recherches."
    UNAVAILABLE = "DuckDuckGo est temporairement indisponible."
    FORMAT = "Format de réponse inattendu de DuckDuckGo."
    TOO_LARGE = "Réponse de DuckDuckGo trop volumineuse."
    TOO_LONG = "Requête trop longue pour la recherche Web."
    TIMEOUT = "Délai de réponse de DuckDuckGo dépassé."
    CONNECTION = "Connexion à DuckDuckGo impossible."


class WebSearchError(RuntimeError):
    """Seuls les motifs prédéfinis peuvent être affichés et enregistrés dans le fil."""

    def __init__(self, reason: str = ""):
        self.public_message = (
            reason.value if isinstance(reason, _Failure) else "Recherche Web indisponible."
        )
        super().__init__(self.public_message)


def _result_url(href: str) -> str:
    """Filtrer les liens sans résoudre leurs noms ni contacter les sites cités."""
    try:
        if href.startswith("//"):
            href = "https:" + href
        url = urlsplit(href)
        if url.path in ("/l", "/l/") and (url.hostname in _DDG or not url.netloc):
            href = parse_qs(url.query, max_num_fields=16).get("uddg", [""])[0]
            url = urlsplit(href)
        if len(href) > 2048 or re.search(r'[\s\x00-\x1f\x7f\\<>"%]', url.netloc):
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
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        labels = host.split(".")
        # Refuser aussi les notations numériques abrégées, octales ou hexadécimales.
        if (
            len(host) > 253
            or len(labels) < 2
            or not all(_LABEL.fullmatch(label) for label in labels)
            or not re.fullmatch(r"[a-z]{2,63}|xn--[a-z0-9-]+", labels[-1])
            or labels[-1] in _LOCAL
            or host in _DDG
        ):
            return ""
    else:
        if not address.is_global or address.is_multicast or address.is_reserved:
            return ""
    return href


class _Results(HTMLParser):
    """Associer le titre et l’extrait d’un même résultat, sans inclure les annonces."""

    def __init__(self, limit):
        super().__init__()
        self.limit = limit
        self.items = []
        self.recognized = False
        self.ad = False
        self.url = self.title = self.tag = ""
        self.parts = []

    def handle_starttag(self, tag, attrs):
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

    def handle_data(self, data):
        if self.tag:
            self.parts.append(data)

    def handle_endtag(self, tag):
        if tag != self.tag:
            return
        self.tag = ""
        text = " ".join("".join(self.parts).split())
        if not self.title:
            self.title = text[:240]
        elif text and not any(item["url"] == self.url for item in self.items):
            self.items.append({"title": self.title, "url": self.url, "snippet": text[:800]})
            self.url = ""


async def _search(query, limit):
    headers = {"Accept": "text/html", "Accept-Encoding": "identity", "Accept-Language": "fr-FR,fr"}
    async with httpx.AsyncClient(
        timeout=6, follow_redirects=False, trust_env=False, headers=headers
    ) as client:
        async with client.stream("POST", _ENDPOINT, data={"q": query}) as response:
            if response.status_code == 202:
                raise WebSearchError(_Failure.CHALLENGE)
            if response.status_code == 429:
                raise WebSearchError(_Failure.RATE_LIMIT)
            if response.status_code != 200:
                raise WebSearchError(_Failure.UNAVAILABLE)
            mime = response.headers.get("content-type", "").split(";")[0].strip().lower()
            if (
                mime != "text/html"
                or response.headers.get("content-encoding", "identity") != "identity"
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


async def web_search(query: str, max_results: int = 4) -> list[dict]:
    """Obtenir les seuls extraits du moteur. Aucun lien de résultat n’est suivi."""
    if not query.strip() or max_results <= 0:
        return []
    if len(query) > 4000:
        raise WebSearchError(_Failure.TOO_LONG)
    try:
        return await asyncio.wait_for(_search(query, min(max_results, 10)), timeout=_TIMEOUT)
    except (TimeoutError, httpx.TimeoutException):
        raise WebSearchError(_Failure.TIMEOUT) from None
    except httpx.HTTPError:
        raise WebSearchError(_Failure.CONNECTION) from None
    except ValueError:
        raise WebSearchError(_Failure.FORMAT) from None
