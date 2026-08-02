"""
Recherche internet OPTIONNELLE (opt-in strict).

⚠️ Contrairement au reste de local-legal, ce module envoie la requête de
l'utilisateur à un moteur externe (DuckDuckGo). Il n'est appelé QUE lorsque
l'utilisateur coche « Recherche internet » dans le grounding. Seule la question
tapée est envoyée — jamais le contenu des dossiers/affaires.

Pas de clé API : on interroge le point d'entrée HTML de DuckDuckGo, puis on
récupère le texte des premiers résultats pour enrichir le contexte du LLM.
"""

import ipaddress
import logging
import re
import socket
import urllib.parse

import httpx
from bs4 import BeautifulSoup

log = logging.getLogger(__name__)

_UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0 Safari/537.36"
_HEADERS = {"User-Agent": _UA, "Accept-Language": "fr-FR,fr;q=0.9"}

# Taille max d'une page téléchargée (garde-fou mémoire).
_MAX_PAGE_BYTES = 3_000_000
# Hôtes internes explicitement interdits (anti-SSRF).
_BLOCKED_HOSTS = {"localhost", "host.docker.internal", "postgres", "ollama"}


def _is_safe_url(url: str) -> bool:
    """Anti-SSRF : n'autorise que http/https vers des adresses publiques.
    Bloque localhost, IP privées/loopback/link-local/réservées et hôtes internes."""
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return False
    host = parsed.hostname.lower()
    if host in _BLOCKED_HOSTS:
        return False
    try:
        addrs = socket.getaddrinfo(host, None)
    except OSError:
        return False
    for info in addrs:
        ip = ipaddress.ip_address(info[4][0])
        if (
            ip.is_private
            or ip.is_loopback
            or ip.is_link_local
            or ip.is_reserved
            or ip.is_multicast
            or ip.is_unspecified
        ):
            return False
    return True


async def _ddg_results(query: str, n: int) -> list[dict]:
    """Liste (titre, url, extrait) depuis le point d'entrée HTML de DuckDuckGo."""
    async with httpx.AsyncClient(timeout=15, headers=_HEADERS) as client:
        resp = await client.post("https://html.duckduckgo.com/html/", data={"q": query})
        resp.raise_for_status()
        soup = BeautifulSoup(resp.text, "html.parser")

    out = []
    for res in soup.select(".result"):
        a = res.select_one("a.result__a")
        if not a:
            continue
        href = a.get("href", "")
        # DDG enveloppe l'URL réelle dans un paramètre de redirection uddg=
        m = re.search(r"[?&]uddg=([^&]+)", href)
        url = urllib.parse.unquote(m.group(1)) if m else href
        if url.startswith("//"):
            url = "https:" + url
        snip = res.select_one(".result__snippet")
        out.append(
            {
                "title": a.get_text(strip=True),
                "url": url,
                "snippet": snip.get_text(" ", strip=True) if snip else "",
            }
        )
        if len(out) >= n:
            break
    return out


async def _fetch_text(url: str, limit: int = 2500) -> str:
    """Récupère et nettoie le texte principal d'une page (best effort).
    Ne suit PAS les redirections (une redirection pourrait viser un service
    interne) et refuse les URLs non publiques (anti-SSRF)."""
    if not _is_safe_url(url):
        return ""
    try:
        async with httpx.AsyncClient(
            timeout=12, headers=_HEADERS, follow_redirects=False
        ) as client:
            resp = await client.get(url)
            if "text/html" not in resp.headers.get("content-type", ""):
                return ""
            if len(resp.content) > _MAX_PAGE_BYTES:
                return ""
            soup = BeautifulSoup(resp.text, "html.parser")
        for tag in soup(["script", "style", "nav", "header", "footer", "aside", "form"]):
            tag.decompose()
        text = re.sub(r"\s+", " ", soup.get_text(" ", strip=True))
        return text[:limit]
    except Exception:
        return ""


async def web_search(query: str, max_results: int = 4, fetch_pages: int = 3) -> list[dict]:
    """Retourne des résultats web enrichis : titre, url, extrait et texte de page."""
    try:
        results = await _ddg_results(query, max_results)
    except Exception as e:
        log.warning("échec DuckDuckGo : %s", e)
        return []
    # enrichit les premiers résultats avec le texte de la page
    for r in results[:fetch_pages]:
        r["text"] = await _fetch_text(r["url"])
    return results
