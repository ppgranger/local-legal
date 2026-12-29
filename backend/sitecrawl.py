"""Lecture bornée des pages HTTPS publiques pour la recherche et la copie."""

import asyncio
import collections
import heapq
import re
import zlib
from collections.abc import AsyncGenerator, AsyncIterator
from urllib import parse
from urllib import robotparser
from xml.etree import ElementTree

import httpx
from defusedxml import ElementTree as safe_xml

import site_html
import site_http
import site_urls

_BOT = site_html.BOT
_Page = site_html.Page
_PAGES = 30
_TIMEOUT = 40
_PREVIEW_TIMEOUT = 15
_PAGE_BYTES = site_http.PAGE_BYTES
_TOTAL_BYTES = 8 * _PAGE_BYTES
# Garde-fous de la copie de fond. Un dépassement interrompt explicitement la
# synchronisation. Les pages absentes sont conservées en cas d’échec.
_MAX_PATHS = 50_000
_MAX_MAPS = 500
_MAX_SITE_BYTES = 8 * 1024**3
_SITE_INTERVAL = 0.2
SiteError = site_http.SiteError
normalize_url = site_urls.normalize_url
_public_ip = site_http.public_ip


def _robots(policy: str) -> robotparser.RobotFileParser:
    # Certaines versions de robotparser réduisent « Disallow: /? » à « / ».
    # Le joker conserve le séparateur des URL avec paramètres, exclues ici.
    policy = re.sub(
        r"(?im)^([ \t]*(?:dis)?allow[ \t]*:[ \t]*/\?)(?=[ \t]*(?:#|\r?$))",
        r"\1*",
        policy,
    )
    rules = robotparser.RobotFileParser()
    rules.parse(policy.splitlines())
    return rules


def _delay(rules: robotparser.RobotFileParser) -> float:
    """Respecte le délai minimal et le débit maximal imposés par le site."""
    delay = float(rules.crawl_delay(_BOT) or 0)
    rate = rules.request_rate(_BOT)
    if rate and rate.requests:
        return max(delay, rate.seconds / rate.requests)
    return delay


_ASSET = re.compile(
    r"\.(?:pdf|docx?|xlsx?|pptx?|od[stp]|rtf|csv|zip|jpe?g|png|"
    r"gif|webp|svg|mp[34]|ics|xml)/?$",
    re.I,
)
_NEWS = re.compile(
    r"\b(?:actualit[ée]s?|actus?|agenda|[ée]v[éeè]nements?|news|archives?)\b"
)
_ACTION = re.compile(
    r"\b(?:inscri\w+|r[ée]serv\w+|demand\w+|louer|location|"
    r"pi[èe]ces?|formulaires?|"
    r"renouvel\w+|d[ée]clar\w+|rendez vous|signaler|obtenir|"
    r"justificatifs?|d[ée]poser)\b"
)
_SERVICE = re.compile(
    r"\b(?:d[ée]marches?|services?|formalit[ée]s?|[ée]tat civil|"
    r"enfance|familles?|"
    r"[ée]ducation|[ée]coles?|cr[èe]ches?|salles?|urbanisme|"
    r"identit[ée]|logement)\b"
)


def _preview_priority(url: str) -> int:
    """Classer les seules URL publiques du menu, sans connaître la question."""
    path = parse.unquote(parse.urlsplit(url).path).lower().rstrip("/")
    if _NEWS.search(path):
        return -1
    slug = re.sub(r"[\W_]+", " ", path.rsplit("/", 1)[-1]).strip()
    if _ACTION.search(slug):
        # Une démarche précise avant les pages qui en dressent la liste.
        return 4 if " " in slug else 3
    if _SERVICE.search(slug):
        return 2
    return int(bool(_SERVICE.search(path)))


async def _pages(
    start: str, *, preview: bool
) -> AsyncIterator[site_html.Document]:
    host = parse.urlsplit(start).hostname or ""
    ip = await _public_ip(host)
    prefix = start.rstrip("/") + "/"
    single = start.lower().endswith((".html", ".htm"))
    async with site_http.session(ip, bot=_BOT, timeout=6) as reader:
        policy = await reader.fetch(
            f"https://{host}/robots.txt", _TOTAL_BYTES, robots=True
        )
        size = policy.size
        rules = _robots(policy.text or "")
        if not rules.can_fetch(_BOT, start):
            raise SiteError(
                "Le fichier robots.txt interdit l’accès à cette adresse."
            )
        delay = _delay(rules)
        pending, seen = collections.deque([start]), {start}
        remaining = _PAGES
        while pending and remaining:
            url = pending.popleft()
            remaining -= 1
            if delay:
                await asyncio.sleep(delay)
            resource = await reader.fetch(url, _TOTAL_BYTES - size)
            size += resource.size
            if resource.text is None:
                continue
            page = _Page(preview=preview)
            page.feed(resource.text)
            page.close()
            doc = page.document(url)
            if doc["text"] and not page.noindex:
                yield doc
            if single or page.nofollow or not remaining:
                continue
            _add_links(url, page.links, prefix, preview, rules, seen, pending)
            # Parcours en largeur pour les petits sites et les imports.
            # En cas de dépassement, les démarches découvertes sur les pages
            # suivantes peuvent aussi remplacer une URL de moindre priorité.
            if preview and len(pending) > remaining:
                pending = collections.deque(
                    sorted(pending, key=_preview_priority, reverse=True)[
                        :remaining
                    ]
                )


def _add_links(
    url: str,
    links: list[str],
    prefix: str,
    preview: bool,
    rules: robotparser.RobotFileParser,
    seen: set[str],
    pending: collections.deque[str],
) -> None:
    for href in links:
        if not preview and len(seen) >= _PAGES:
            break
        try:
            link = normalize_url(parse.urldefrag(parse.urljoin(url, href)).url)
        except ValueError:
            continue
        if not link.startswith(prefix) or link in seen:
            continue
        if preview and _ASSET.search(link):
            continue
        if rules.can_fetch(_BOT, link):
            seen.add(link)
            pending.append(link)


async def read_pages(
    url: str, *, preview: bool = False
) -> list[site_html.Document]:
    """Parcourt une rubrique en limitant le nombre de pages et le volume.

    Args:
        url: Adresse de la page ou de la rubrique de départ.
        preview: Active le filtre éditorial et autorise un aperçu partiel.

    Returns:
        Pages publiables situées dans le périmètre et admises par robots.txt.

    Raises:
        SiteError: Aucune page exploitable ou parcours complet impossible.
    """
    pages = []
    try:
        async with asyncio.timeout(_PREVIEW_TIMEOUT if preview else _TIMEOUT):
            async for page in _pages(normalize_url(url), preview=preview):
                pages.append(page)
    except (TimeoutError, httpx.TimeoutException):
        if not (preview and pages):
            raise SiteError(
                "Durée maximale de consultation du site dépassée."
            ) from None
    except SiteError:
        if not (preview and pages):
            raise
    except (
        ValueError,
        OSError,
        OverflowError,
        httpx.HTTPError,
        httpx.InvalidURL,
    ):
        if not (preview and pages):
            raise SiteError(
                "Impossible de lire le site HTTPS public."
            ) from None
    if not pages:
        raise SiteError(
            "Aucune page HTML exploitable. Vérifiez l’adresse HTTPS finale."
        )
    return pages


def crawl(url: str) -> list[site_html.Document]:
    """Lecture historique limitée à 30 pages, pour les appels synchrones."""
    return asyncio.run(read_pages(url))


def _sitemap(text: str) -> tuple[bool, list[str]]:
    """Ne lire que les loc directs du plan, jamais ceux des images/vidéos."""
    try:
        root = safe_xml.fromstring(text, forbid_dtd=True)
    except (ElementTree.ParseError, ValueError):
        raise SiteError("Impossible de lire un plan XML du site.") from None
    kind = root.tag.rsplit("}", 1)[-1]
    if kind not in {"urlset", "sitemapindex"}:
        raise SiteError("Format de plan de site non reconnu.")
    index = kind == "sitemapindex"
    child = "sitemap" if index else "url"
    return index, [
        item.text.strip()
        for item in root.iterfind(f"{{*}}{child}/{{*}}loc")
        if item.text
    ]


def _editorial_page(
    url: str, resource: site_http.Resource
) -> tuple[site_html.Document | None, list[str]]:
    """Extrait la page entière en respectant les directives HTTP."""
    page = _Page(preview=True)
    flags = set(re.split(r"[\s,]+", resource.directives.lower()))
    page.noindex = bool(flags & {"noindex", "none"})
    page.nofollow = bool(flags & {"nofollow", "none"})
    page.feed(resource.text or "")
    page.close()
    return (
        None if page.noindex else page.document(url, limit=None),
        [] if page.nofollow else page.links,
    )


_STATIC = re.compile(
    r"\.(?:gz|tar|7z|rar|avif|bmp|tiff?|ico|heic|mov|m4[av]|webm|avi|ogg|wav|"
    r"woff2?|ttf|css|js|json|rss|atom|epub|vcf|kml|kmz|gpx)/?$"
    r"|/(?:wp-admin|wp-json|wp-login\.php|xmlrpc\.php|feed|trackback)(?:/|$)",
    re.I,
)
_CALENDAR_VIEW = re.compile(
    r"/(?:agenda|calendrier|calendar|events?|evenements?)"
    r"/(?:(?:day|week|month|jour|semaine|"
    r"mois)/)?\d{4}[-/]\d{1,2}(?:[-/]\d{1,2})?/?$",
    re.I,
)


type _Queue = asyncio.Queue[site_html.Document | Exception | None]


class _Archive:
    """Une seule file dédupliquée pour les menus publics et les plans XML."""

    def __init__(self, start: str, rules: robotparser.RobotFileParser) -> None:
        self.start = start
        self.prefix = start.rstrip("/") + "/"
        self.rules = rules
        self.pending: list[tuple[int, int, str, bool]] = []
        self.seen: set[str] = set()
        self.maps = 0
        self.remaining = _MAX_SITE_BYTES
        self.last = asyncio.get_running_loop().time()
        self.interval = max(_SITE_INTERVAL, _delay(rules))
        if not rules.can_fetch(_BOT, start):
            raise SiteError(
                "Le fichier robots.txt interdit l’accès à cette adresse."
            )
        self.enqueue(start, start)
        if not self.pending:
            raise SiteError("Vérifiez l’adresse HTTPS de la page de départ.")
        if not start.lower().endswith((".htm", ".html")):
            for href in rules.site_maps() or ():
                self.enqueue(start, href, sitemap=True)
            if not self.maps and parse.urlsplit(start).path == "/":
                for href in (
                    "sitemap.xml",
                    "sitemap_index.xml",
                    "wp-sitemap.xml",
                ):
                    self.enqueue(start, href, sitemap=True)

    def enqueue(self, base: str, href: str, *, sitemap: bool = False) -> None:
        if not href or len(href) > 2048:
            return
        try:
            url = normalize_url(parse.urldefrag(parse.urljoin(base, href)).url)
        except ValueError:
            return
        if (
            url in self.seen
            or (
                url != self.prefix.rstrip("/")
                and not url.startswith(self.prefix)
            )
            or (not sitemap and (_ASSET.search(url) or _STATIC.search(url)))
            # Certains calendriers génèrent un « mois suivant » sans fin.
            # Garder toutes les dates publiées dans le plan ou le menu et les
            # fiches des événements, sans parcourir le calendrier à l’infini.
            or (
                url != self.start
                and _CALENDAR_VIEW.search(url)
                and _CALENDAR_VIEW.search(base)
            )
            or not self.rules.can_fetch(_BOT, url)
        ):
            return
        self.seen.add(url)
        self.maps += int(sitemap)
        if self.maps > _MAX_MAPS or len(self.seen) - self.maps > _MAX_PATHS:
            raise SiteError(
                "Trop d’adresses à parcourir. "
                "Choisissez une rubrique plus précise."
            )
        # L’accueil découvre immédiatement les démarches du menu. Les plans
        # enrichissent ensuite la file avant les pages et archives.
        priority = (
            5 if url == self.start else 2 if sitemap else _preview_priority(url)
        )
        heapq.heappush(self.pending, (-priority, len(self.seen), url, sitemap))

    async def read(
        self, reader: site_http.Reader, url: str, sitemap: bool
    ) -> site_http.Resource:
        loop = asyncio.get_running_loop()
        attempt = 0
        while True:
            pause = self.last + self.interval - loop.time()
            if pause > 0:
                await asyncio.sleep(pause)
            self.last = loop.time()
            try:
                async with asyncio.timeout(20):
                    result = await reader.fetch(
                        url,
                        self.remaining,
                        archive=True,
                        sitemap=sitemap,
                    )
                self.remaining -= result.size
                return result
            except (TimeoutError, httpx.TransportError, site_http.Unavailable):
                if attempt == 2:
                    raise
                await asyncio.sleep(2**attempt)
                attempt += 1

    async def collect(self, reader: site_http.Reader, queue: _Queue) -> None:
        count = 0
        while self.pending:
            _, _, url, sitemap = heapq.heappop(self.pending)
            resource = await self.read(reader, url, sitemap)
            if resource.text is None and url == self.start:
                self._redirect_start(url, resource.redirect)
                continue
            if resource.redirect:
                self.enqueue(url, resource.redirect, sitemap=sitemap)
                continue
            if resource.text is None:
                continue
            if sitemap:
                await self._read_map(url, resource.text)
                continue
            document, links = await asyncio.to_thread(
                _editorial_page, url, resource
            )
            if document and document["text"]:
                await queue.put(document)
                count += 1
            if not self.start.lower().endswith((".htm", ".html")):
                for link in links:
                    self.enqueue(url, link)
        if not count:
            raise SiteError(
                "Aucune page HTML exploitable. Vérifiez l’adresse HTTPS finale."
            )

    async def _read_map(self, url: str, text: str) -> None:
        index, links = await asyncio.to_thread(_sitemap, text)
        for link in links:
            self.enqueue(url, link, sitemap=index)

    def _redirect_start(self, url: str, redirect: str | None) -> None:
        """Suit uniquement la redirection canonique vers la même page."""
        if redirect:
            try:
                canonical = normalize_url(parse.urljoin(url, redirect))
            except ValueError:
                canonical = ""
            if (
                canonical.rstrip("/") == url.rstrip("/")
                and canonical not in self.seen
                and self.rules.can_fetch(_BOT, canonical)
            ):
                self.start = canonical
                self.enqueue(url, canonical)
                return
        raise SiteError("Vérifiez l’adresse HTTPS finale de la page de départ.")


async def _collect_site(url: str, queue: _Queue) -> None:
    try:
        start = normalize_url(url)
        host = parse.urlsplit(start).hostname or ""
        async with asyncio.timeout(20):
            ip = await _public_ip(host)
        async with site_http.session(ip, bot=_BOT, timeout=10) as reader:
            async with asyncio.timeout(20):
                policy = await reader.fetch(
                    f"https://{host}/robots.txt",
                    _MAX_SITE_BYTES,
                    robots=True,
                )
            archive = _Archive(start, _robots(policy.text or ""))
            await archive.collect(reader, queue)
    except SiteError as exc:
        await queue.put(exc)
    except (TimeoutError, httpx.TimeoutException):
        await queue.put(
            SiteError("Durée maximale de lecture d’une page dépassée.")
        )
    except (
        ValueError,
        OSError,
        OverflowError,
        httpx.HTTPError,
        httpx.InvalidURL,
        zlib.error,
    ):
        await queue.put(SiteError("Impossible de lire le site HTTPS public."))
    except Exception as exc:
        await queue.put(exc)
    else:
        await queue.put(None)


async def iter_site_pages(url: str) -> AsyncGenerator[site_html.Document, None]:
    """Parcourt le site avec lecture anticipée.

    Args:
        url: Adresse de la rubrique publique à parcourir.

    Yields:
        Chaque page publiable. Utiliser contextlib.aclosing pour interrompre
        aussi la collecte anticipée si la lecture se termine avant la fin.

    Raises:
        SiteError: La collecte complète du site a échoué.
    """
    queue: _Queue = asyncio.Queue(maxsize=3)
    task = asyncio.create_task(_collect_site(url, queue))
    try:
        while (item := await queue.get()) is not None:
            if isinstance(item, Exception):
                raise item
            yield item
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
