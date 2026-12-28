"""Lecture bornée des pages HTTPS publiques pour l’import et la recherche ponctuelle."""

import asyncio
import heapq
import ipaddress
import re
import socket
import zlib
from collections import deque
from collections.abc import AsyncIterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from html.parser import HTMLParser
from urllib.parse import quote, unquote, urldefrag, urljoin, urlsplit
from urllib.robotparser import RobotFileParser
from xml.etree.ElementTree import ParseError

import httpx
from defusedxml.ElementTree import fromstring

_BOT = "PublicAI"
_PAGES = 30
_TIMEOUT = 40
_PREVIEW_TIMEOUT = 15
_PAGE_BYTES = 1024 * 1024
_TOTAL_BYTES = 8 * _PAGE_BYTES
# Garde-fous de la copie de fond. Un dépassement interrompt explicitement la
# synchronisation, sans marquer la copie comme complète ni en purger les absents.
_MAX_PATHS = 50_000
_MAX_MAPS = 500
_MAX_SITE_BYTES = 8 * 1024**3
_SITE_INTERVAL = 0.2
_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")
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
_INVALID = "Indiquez une adresse HTTPS publique sans identifiants, paramètres ni fragment."
# Un résolveur système lent ne doit pas retarder la fermeture de la boucle asyncio.
_DNS = ThreadPoolExecutor(max_workers=2, thread_name_prefix="site-dns")


class SiteError(RuntimeError):
    """Erreur présentable à l’administrateur, dépourvue de données distantes."""


def normalize_url(url: str) -> str:
    """Valider le périmètre avant stockage. La résolution DNS se fait à chaque import."""
    try:
        if not url or len(url) > 2048 or re.search(r'[\s\x00-\x1f\x7f\\?#<>"]', url):
            raise ValueError
        parts = urlsplit(url)
        host = parts.hostname or ""
        labels = host.split(".")
        if (
            parts.scheme != "https"
            or parts.netloc.lower() not in {host, f"{host}:443"}
            or len(host) > 253
            or len(labels) < 2
            or not all(_LABEL.fullmatch(label) for label in labels)
            or not re.fullmatch(r"[a-z]{2,63}|xn--[a-z0-9-]+", labels[-1])
            or labels[-1] in _LOCAL
        ):
            raise ValueError
        if re.search(r"%(?:2f|5c|25)|%(?![0-9a-f]{2})", parts.path, re.I):
            raise ValueError
        path = unquote(parts.path or "/", errors="strict")
        if re.search(r'[\x00-\x1f\x7f\\?#;<>"]|//', path) or any(
            segment in {".", ".."} for segment in path.split("/")
        ):
            raise ValueError
        normalized = "https://" + host + quote(path, safe="/-._~")
        if len(normalized) > 2048:
            raise ValueError
        return normalized
    except ValueError:
        raise ValueError(_INVALID) from None


async def _public_ip(host):
    addresses = await asyncio.get_running_loop().run_in_executor(
        _DNS, socket.getaddrinfo, host, 443, socket.AF_UNSPEC, socket.SOCK_STREAM
    )
    ips = [ipaddress.ip_address(row[4][0]) for row in addresses]
    for ip in ips:
        if (
            not ip.is_global
            or ip.is_multicast
            or ip.is_reserved
            or (
                ip.version == 6
                and (ip.ipv4_mapped or ip.sixtofour or ip.teredo or ip.is_site_local)
            )
        ):
            raise SiteError("Le site doit avoir uniquement des adresses IP publiques.")
    if not ips:
        raise SiteError("Adresse du site introuvable.")
    return str(min(ips, key=lambda ip: ip.version))


_VOID = set("area base br col embed hr img input link meta param source track wbr".split())
_BLOCK = set(
    "article br dd div dl dt h1 h2 h3 h4 h5 h6 hr li main ol p section table tr ul".split()
)
_PROSE = set("p dd td th address blockquote figcaption".split())
_FIELD = set("text date datetime-local time email tel number file".split())
_NAV = re.compile(
    r"(?:^|[\s_-])(?:breadcrumb\w*|fil-ariane|same-level|siblings?|social|share|sharing|"
    r"tools|vote|pagination|menu|nav|navigation|sidebar|print|export|sr-only|hidden|"
    r"newsletter|feedback|login|search|survey)(?:$|[\s_-])",
    re.I,
)
_HIDDEN = re.compile(r"(?:display\s*:\s*none|visibility\s*:\s*hidden)", re.I)
_AUXILIARY = re.compile(
    r"search|recherche|newsletter|lettre.d.information|login|connexion|feedback|"
    r"sondage|avis|satisfaction|utile|évaluation|survey|usefulness",
    re.I,
)
_PROCEDURE = re.compile(
    r"r[ée]serv|demande|d[ée]marche|inscri|signalement|rendez.vous|candidature|"
    r"salle souhait[ée]e|objet du pr[êe]t",
    re.I,
)
_ROOM_FORM = re.compile(r"salle|r[ée]serv|objet du pr[êe]t", re.I)
_ANCHOR = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.:-]{0,127}")
_PRE_REGISTRATION = re.compile(r"\bpr[ée] ?inscriptions?\b", re.I)
_SUPPLEMENT = re.compile(
    r"\b(?:annexes?|r[èe]glement|tarifs?|pi[èe]ces|justificatifs?|notice|guide|"
    r"calendrier|charte|liste|conditions|attestation|autorisation)\b",
    re.I,
)


def _href(attrs):
    href = attrs.get("href") or ""
    if 0 < len(href) <= 2048 and "nofollow" not in (attrs.get("rel") or "").lower().split():
        return href
    return ""


def _registration_document(url, documents):
    """Un lien publié sur la page, jamais une URL déduite ni un téléchargement."""
    best, score = None, 0
    for href, *label in documents:
        try:
            target = normalize_url(urljoin(url, href))
        except ValueError:
            continue
        if urlsplit(target).netloc != urlsplit(url).netloc or not target.lower().endswith(".pdf"):
            continue
        name = re.sub(r"[\W_]+", " ", unquote(target.rsplit("/", 1)[-1]))
        title = re.sub(r"[\W_]+", " ", " ".join(label))
        if _SUPPLEMENT.search(name) or _SUPPLEMENT.search(title):
            continue
        priority = (
            2 if _PRE_REGISTRATION.search(name) else int(bool(_PRE_REGISTRATION.search(title)))
        )
        if priority and re.search(r"\b(formulaire|fiche|dossier)\b", name, re.I):
            priority += 1
        if priority > score:
            best, score = target, priority
    return best


@dataclass(slots=True)
class _Scope:
    tag: str
    content: bool = False
    prose: bool = False
    hidden: bool = False
    anchor: str = ""
    field_label: bool = False
    document: list[str] | None = None


class _Preview:
    """Isoler le contenu éditorial sans modifier la collecte des liens du site."""

    def __init__(self):
        self.stack = [_Scope("")]
        self.main, self.other = [], []
        self.form_anchor = None
        self.form_priority = 0
        self.in_form = False
        self.panels = set()
        self.documents = []

    def start(self, tag, attrs):
        parent = self.stack[-1]
        role = (attrs.get("role") or "").lower()
        identifier = attrs.get("id") or ""
        hint = " ".join((identifier, attrs.get("class") or "", attrs.get("aria-label") or ""))
        content = parent.content or tag in {"main", "article"} or role in {"main", "article"}
        prose = parent.prose or tag in _PROSE
        # Un accordéon replié reste public si sa commande est elle-même visible.
        controls = attrs.get("aria-controls") or ""
        toggle = tag == "button" and content and not self.in_form and _ANCHOR.fullmatch(controls)
        panel = content and tag in {"div", "section"} and identifier in self.panels
        hidden = (
            parent.hidden
            or "inert" in attrs
            or (
                not panel
                and (
                    "hidden" in attrs
                    or (attrs.get("aria-hidden") or "").lower() == "true"
                    or _HIDDEN.search(attrs.get("style") or "")
                )
            )
            or tag in {"nav", "aside", "footer"}
            or (tag == "button" and not toggle)
            or role in {"navigation", "search", "menu", "menubar", "toolbar"}
            or _NAV.search(hint)
        )
        if toggle and not hidden:
            self.panels.add(controls)
        document = parent.document
        if tag == "a" and not hidden and not self.in_form:
            href = _href(attrs)
            if href.lower().endswith(".pdf") and "?" not in href and "#" not in href:
                document = [href, attrs.get("aria-label") or "", attrs.get("title") or ""]
                self.documents.append(document)
            elif not prose and not href.lower().startswith(("mailto:", "tel:")):
                hidden = True
        anchor = parent.anchor
        if _ANCHOR.fullmatch(identifier) and (
            tag == "form" or _PROCEDURE.search(hint) or "gform_wrapper" in hint
        ):
            anchor = identifier
        if tag not in _VOID:
            label = parent.field_label or tag in {"legend", "label"}
            self.stack.append(_Scope(tag, content, prose, bool(hidden), anchor, label, document))
        if tag in _BLOCK and not hidden and not self.in_form:
            self.break_line(content)

        # Seuls la structure et les libellés des contrôles visibles servent à
        # identifier une démarche. Ne jamais exploiter action, value ou le contenu saisi.
        if tag == "form":
            self.in_form = True
            self.fields = 0
            self.auxiliary = not content or bool(hidden) or bool(_AUXILIARY.search(hint))
            self.procedure = bool(_PROCEDURE.search(hint) or _PROCEDURE.search(anchor))
            self.room_form = bool(_ROOM_FORM.search(hint) or _ROOM_FORM.search(anchor))
        elif self.in_form and not hidden and tag in {"input", "select", "textarea"}:
            kind = (attrs.get("type") or "text").lower()
            if kind in {"password", "search"}:
                self.auxiliary = True
            elif kind in _FIELD:
                self.fields += 1

    def end(self, tag):
        if tag in _VOID or len(self.stack) == 1:
            return
        # Des balises HTML comme li et option peuvent ne pas être fermées.
        # Borner la remontée pour éviter un coût quadratique sur du HTML mal formé.
        for depth in range(1, min(len(self.stack), 65)):
            scope = self.stack[-depth]
            if scope.tag == tag:
                del self.stack[-depth:]
                break
        else:
            return
        if tag == "form" and self.in_form:
            self.in_form = False
            if not self.auxiliary and self.fields and self.procedure:
                # Un simple formulaire de contact peut lui aussi comporter de
                # nombreux champs. Privilégier les libellés de la démarche.
                priority = 2 if self.room_form else 1
                if priority > self.form_priority:
                    self.form_anchor = scope.anchor
                    self.form_priority = priority
        if tag in _BLOCK and not scope.hidden and not self.in_form:
            self.break_line(scope.content)

    def break_line(self, content):
        parts = self.main if content else self.other
        if parts and parts[-1] != "\n":
            parts.append("\n")

    def data(self, value):
        scope = self.stack[-1]
        if scope.hidden:
            return
        if self.in_form:
            if scope.field_label:
                self.auxiliary |= bool(_AUXILIARY.search(value))
                self.procedure |= bool(_PROCEDURE.search(value))
                self.room_form |= bool(_ROOM_FORM.search(value))
        else:
            if scope.document is not None:
                scope.document.append(value)
                if not scope.prose:
                    return
            # Respecter les espaces et la ponctuation autour des balises en ligne.
            parts = self.main if scope.content else self.other
            if parts or value.strip():
                parts.append(re.sub(r"\s+", " ", value))

    def text(self):
        lines = "".join(self.main or self.other).splitlines()
        return "\n".join(" ".join(line.split()) for line in lines if line.strip())


class _Page(HTMLParser):
    """Ne retenir que le titre, le texte visible et les liens de navigation."""

    _SKIP = {"script", "style", "noscript", "template", "iframe", "svg"}

    def __init__(self, *, preview=False):
        super().__init__()
        self.skipped = []
        self.in_title = False
        self.preview = _Preview() if preview else None
        self.title, self.text, self.links = [], [], []
        self.noindex = self.nofollow = False

    def handle_starttag(self, tag, attrs):
        if tag in self._SKIP or (tag == "form" and not self.preview):
            self.skipped.append(tag)
        if self.skipped:
            return
        attrs = dict(attrs)
        if self.preview:
            self.preview.start(tag, attrs)
            if self.preview.in_form:
                return
        if tag == "title":
            self.in_title = True
        elif tag == "meta" and (attrs.get("name") or "").lower() in {"robots", _BOT.lower()}:
            flags = re.split(r"[\s,]+", (attrs.get("content") or "").lower())
            self.noindex |= "noindex" in flags or "none" in flags
            self.nofollow |= "nofollow" in flags or "none" in flags
        elif tag == "a" and (self.preview or len(self.links) < 500):
            href = _href(attrs)
            if href:
                self.links.append(href)

    def handle_endtag(self, tag):
        if self.skipped:
            if self.skipped[-1] == tag:
                self.skipped.pop()
            return
        if self.preview:
            self.preview.end(tag)
        if tag == "title":
            self.in_title = False

    def handle_data(self, data):
        if not self.skipped:
            value = data.replace("\0", " ")
            if self.in_title:
                self.title.append(value)
            elif self.preview:
                self.preview.data(value)
            else:
                self.text.append(value)

    def document(self, url, *, limit=60000):
        title = " ".join(" ".join(self.title).split())[:240]
        text = self.preview.text() if self.preview else " ".join(" ".join(self.text).split())
        result = {"url": url, "title": title or url, "text": text[:limit]}
        if self.preview and self.preview.form_anchor is not None:
            anchor = self.preview.form_anchor
            result["form_url"] = f"{url}#{anchor}" if anchor else url
        if self.preview and not self.nofollow:
            document = _registration_document(url, self.preview.documents)
            if document:
                result["document_url"] = document
        return result


@dataclass(slots=True)
class _Resource:
    text: str | None = None
    size: int = 0
    redirect: str | None = None
    directives: str = ""


class _Unavailable(SiteError):
    """Erreur HTTP transitoire, à réessayer sans publier une copie incomplète."""


async def _fetch(client, ip, url, remaining, *, robots=False, archive=False, sitemap=False):
    # L’origine réseau reste l’IP approuvée. Le certificat, le SNI et Host utilisent le nom.
    host = urlsplit(url).hostname
    target = httpx.URL(url).copy_with(host=ip)
    client.cookies.clear()
    async with client.stream(
        "GET", target, headers={"Host": host}, extensions={"sni_hostname": host}
    ) as response:
        if robots and response.status_code in {404, 410}:
            return _Resource("")
        if response.status_code != 200:
            if robots:
                raise SiteError("Impossible de vérifier les règles robots.txt du site.")
            if response.status_code in {206, 408, 425, 429} or response.status_code >= 500:
                # Laisser le planificateur réessayer plus tard en cas de limitation.
                if response.status_code == 429 or "retry-after" in response.headers:
                    raise SiteError("Le site est temporairement indisponible.")
                raise _Unavailable("Le site est temporairement indisponible.")
            if archive and response.has_redirect_location:
                return _Resource(redirect=response.headers["location"])
            return _Resource()
        mime = response.headers.get("content-type", "").split(";")[0].strip().lower()
        if robots and mime != "text/plain":
            raise SiteError("Le fichier robots.txt n’est pas exploitable.")
        if sitemap:
            if mime not in {
                "application/xml",
                "text/xml",
                "text/plain",
                "application/gzip",
                "application/x-gzip",
                "application/octet-stream",
            }:
                return _Resource()
        elif not robots and mime not in {"text/html", "application/xhtml+xml"}:
            return _Resource()
        if response.headers.get("content-encoding", "identity") != "identity":
            raise SiteError("Encodage de la réponse du site non pris en charge.")
        body = bytearray()
        limit = (8 if sitemap else 4 if archive else 1) * _PAGE_BYTES
        maximum = min(remaining, 512 * 1024 if robots else limit)
        async for part in response.aiter_bytes(chunk_size=16384):
            if len(body) + len(part) > maximum:
                raise SiteError("Volume maximal de téléchargement du site dépassé.")
            body.extend(part)
        if sitemap and body.startswith(b"\x1f\x8b"):
            decoder = zlib.decompressobj(wbits=31)
            body = decoder.decompress(body, maximum + 1)
            if len(body) > maximum or not decoder.eof or decoder.unused_data:
                raise SiteError("Le plan de site compressé est incomplet ou trop volumineux.")
        encoding = "utf-8-sig"
        if not (robots or sitemap) and response.encoding.lower() in {"iso-8859-1", "windows-1252"}:
            encoding = "cp1252"
        return _Resource(
            body.decode(encoding, errors="strict" if robots or sitemap else "replace"),
            len(body),
            directives=response.headers.get("x-robots-tag", ""),
        )


def _robots(policy):
    # Certaines versions de robotparser réduisent « Disallow: /? » à « / ».
    # Le joker conserve le séparateur des URL avec paramètres, exclues du parcours.
    policy = re.sub(
        r"(?im)^([ \t]*(?:dis)?allow[ \t]*:[ \t]*/\?)(?=[ \t]*(?:#|\r?$))", r"\1*", policy
    )
    rules = RobotFileParser()
    rules.parse(policy.splitlines())
    return rules


_ASSET = re.compile(
    r"\.(?:pdf|docx?|xlsx?|pptx?|od[stp]|rtf|csv|zip|jpe?g|png|gif|webp|svg|mp[34]|ics|xml)/?$",
    re.I,
)
_NEWS = re.compile(r"\b(?:actualit[ée]s?|actus?|agenda|[ée]v[éeè]nements?|news|archives?)\b")
_ACTION = re.compile(
    r"\b(?:inscri\w+|r[ée]serv\w+|demand\w+|louer|location|pi[èe]ces?|formulaires?|"
    r"renouvel\w+|d[ée]clar\w+|rendez vous|signaler|obtenir|justificatifs?|d[ée]poser)\b"
)
_SERVICE = re.compile(
    r"\b(?:d[ée]marches?|services?|formalit[ée]s?|[ée]tat civil|enfance|familles?|"
    r"[ée]ducation|[ée]coles?|cr[èe]ches?|salles?|urbanisme|identit[ée]|logement)\b"
)


def _preview_priority(url):
    """Classer les seules URL publiques du menu, sans connaître la question."""
    path = unquote(urlsplit(url).path).lower().rstrip("/")
    if _NEWS.search(path):
        return -1
    slug = re.sub(r"[\W_]+", " ", path.rsplit("/", 1)[-1]).strip()
    if _ACTION.search(slug):
        # Une démarche précise avant les pages qui en dressent la liste.
        return 4 if " " in slug else 3
    if _SERVICE.search(slug):
        return 2
    return int(bool(_SERVICE.search(path)))


async def _pages(start, *, preview):
    host = urlsplit(start).hostname
    ip = await _public_ip(host)
    prefix = start.rstrip("/") + "/"
    single = start.lower().endswith((".html", ".htm"))
    headers = {"User-Agent": f"{_BOT}/1.0", "Accept-Encoding": "identity"}
    async with httpx.AsyncClient(
        timeout=6, trust_env=False, follow_redirects=False, verify=True, headers=headers
    ) as client:
        policy = await _fetch(client, ip, f"https://{host}/robots.txt", _TOTAL_BYTES, robots=True)
        size = policy.size
        rules = _robots(policy.text)
        if not rules.can_fetch(_BOT, start):
            raise SiteError("Le fichier robots.txt interdit l’accès à cette adresse.")
        delay = rules.crawl_delay(_BOT) or 0
        rate = rules.request_rate(_BOT)
        if rate and rate.requests:
            delay = max(delay, rate.seconds / rate.requests)
        pending, seen = deque([start]), {start}
        remaining = _PAGES
        while pending and remaining:
            url = pending.popleft()
            remaining -= 1
            if delay:
                await asyncio.sleep(delay)
            resource = await _fetch(client, ip, url, _TOTAL_BYTES - size)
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
            for href in page.links:
                if not preview and len(seen) >= _PAGES:
                    break
                try:
                    link = normalize_url(urldefrag(urljoin(url, href)).url)
                except ValueError:
                    continue
                if not link.startswith(prefix) or link in seen:
                    continue
                if preview and _ASSET.search(link):
                    continue
                if rules.can_fetch(_BOT, link):
                    seen.add(link)
                    pending.append(link)
            # Conserver le parcours en largeur des petits sites et de tout import.
            # En cas de dépassement, les démarches découvertes sur les pages
            # suivantes peuvent aussi remplacer une URL de moindre priorité.
            if preview and len(pending) > remaining:
                pending = deque(sorted(pending, key=_preview_priority, reverse=True)[:remaining])


async def read_pages(url: str, *, preview: bool = False) -> list[dict]:
    """Seule une recherche ponctuelle peut exploiter un parcours interrompu."""
    pages = []
    try:
        async with asyncio.timeout(_PREVIEW_TIMEOUT if preview else _TIMEOUT):
            async for page in _pages(normalize_url(url), preview=preview):
                pages.append(page)
    except (TimeoutError, httpx.TimeoutException):
        if not (preview and pages):
            raise SiteError("Durée maximale de consultation du site dépassée.") from None
    except SiteError:
        if not (preview and pages):
            raise
    except (ValueError, OSError, OverflowError, httpx.HTTPError, httpx.InvalidURL):
        if not (preview and pages):
            raise SiteError("Impossible de lire le site HTTPS public.") from None
    if not pages:
        raise SiteError("Aucune page HTML exploitable. Vérifiez l’adresse HTTPS finale.")
    return pages


def crawl(url: str) -> list[dict]:
    """Lecture historique limitée à 30 pages, pour les appels synchrones."""
    return asyncio.run(read_pages(url))


def _sitemap(text):
    """Ne lire que les loc directs du plan, jamais ceux des images/vidéos."""
    try:
        root = fromstring(text, forbid_dtd=True)
    except (ParseError, ValueError):
        raise SiteError("Impossible de lire un plan XML du site.") from None
    kind = root.tag.rsplit("}", 1)[-1]
    if kind not in {"urlset", "sitemapindex"}:
        raise SiteError("Format de plan de site non reconnu.")
    index = kind == "sitemapindex"
    child = "sitemap" if index else "url"
    return index, [
        item.text.strip() for item in root.iterfind(f"{{*}}{child}/{{*}}loc") if item.text
    ]


def _editorial_page(url, resource):
    """Réutiliser l’extraction éditoriale, sans tronquer le texte de la copie."""
    page = _Page(preview=True)
    flags = set(re.split(r"[\s,]+", resource.directives.lower()))
    page.noindex = bool(flags & {"noindex", "none"})
    page.nofollow = bool(flags & {"nofollow", "none"})
    page.feed(resource.text)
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
    r"/(?:(?:day|week|month|jour|semaine|mois)/)?\d{4}[-/]\d{1,2}(?:[-/]\d{1,2})?/?$",
    re.I,
)


class _Archive:
    """Une seule file dédupliquée pour les menus publics et les plans XML."""

    def __init__(self, start, rules):
        self.start = start
        self.prefix = start.rstrip("/") + "/"
        self.rules = rules
        self.pending = []
        self.seen = set()
        self.maps = 0
        self.remaining = _MAX_SITE_BYTES
        self.last = asyncio.get_running_loop().time()
        self.interval = max(_SITE_INTERVAL, rules.crawl_delay(_BOT) or 0)
        rate = rules.request_rate(_BOT)
        if rate and rate.requests:
            self.interval = max(self.interval, rate.seconds / rate.requests)
        if not rules.can_fetch(_BOT, start):
            raise SiteError("Le fichier robots.txt interdit l’accès à cette adresse.")
        self.enqueue(start, start)
        if not self.pending:
            raise SiteError("Vérifiez l’adresse HTTPS de la page de départ.")
        if not start.lower().endswith((".htm", ".html")):
            for href in rules.site_maps() or ():
                self.enqueue(start, href, sitemap=True)
            if not self.maps and urlsplit(start).path == "/":
                for href in ("sitemap.xml", "sitemap_index.xml", "wp-sitemap.xml"):
                    self.enqueue(start, href, sitemap=True)

    def enqueue(self, base, href, *, sitemap=False):
        if not href or len(href) > 2048:
            return
        try:
            url = normalize_url(urldefrag(urljoin(base, href)).url)
        except ValueError:
            return
        if (
            url in self.seen
            or (url != self.prefix.rstrip("/") and not url.startswith(self.prefix))
            or (not sitemap and (_ASSET.search(url) or _STATIC.search(url)))
            # Certains calendriers génèrent un « mois suivant » sans fin.
            # Garder toutes les dates publiées dans le plan ou le menu et les
            # fiches des événements, sans parcourir le calendrier à l’infini.
            or (url != self.start and _CALENDAR_VIEW.search(url) and _CALENDAR_VIEW.search(base))
            or not self.rules.can_fetch(_BOT, url)
        ):
            return
        self.seen.add(url)
        self.maps += int(sitemap)
        if self.maps > _MAX_MAPS or len(self.seen) - self.maps > _MAX_PATHS:
            raise SiteError("Trop d’adresses à parcourir. Choisissez une rubrique plus précise.")
        # L’accueil découvre immédiatement les démarches du menu. Les plans
        # enrichissent ensuite la file avant les pages ordinaires et les archives.
        priority = 5 if url == self.start else 2 if sitemap else _preview_priority(url)
        heapq.heappush(self.pending, (-priority, len(self.seen), url, sitemap))

    async def read(self, client, ip, url, sitemap):
        loop = asyncio.get_running_loop()
        for attempt in range(3):
            pause = self.last + self.interval - loop.time()
            if pause > 0:
                await asyncio.sleep(pause)
            self.last = loop.time()
            try:
                async with asyncio.timeout(20):
                    result = await _fetch(
                        client, ip, url, self.remaining, archive=True, sitemap=sitemap
                    )
                self.remaining -= result.size
                return result
            except (TimeoutError, httpx.TransportError, _Unavailable):
                if attempt == 2:
                    raise
                await asyncio.sleep(2**attempt)

    async def collect(self, client, ip, queue):
        count = 0
        while self.pending:
            _, _, url, sitemap = heapq.heappop(self.pending)
            resource = await self.read(client, ip, url, sitemap)
            if resource.text is None and url == self.start:
                # Accepter la barre finale canonique sans élargir le périmètre.
                if resource.redirect:
                    try:
                        canonical = normalize_url(urljoin(url, resource.redirect))
                    except ValueError:
                        canonical = ""
                    if (
                        canonical.rstrip("/") == url.rstrip("/")
                        and canonical not in self.seen
                        and self.rules.can_fetch(_BOT, canonical)
                    ):
                        self.start = canonical
                        self.enqueue(url, canonical)
                        continue
                raise SiteError("Vérifiez l’adresse HTTPS finale de la page de départ.")
            if resource.redirect:
                self.enqueue(url, resource.redirect, sitemap=sitemap)
                continue
            if resource.text is None:
                continue
            if sitemap:
                index, links = await asyncio.to_thread(_sitemap, resource.text)
                for link in links:
                    self.enqueue(url, link, sitemap=index)
                continue
            document, links = await asyncio.to_thread(_editorial_page, url, resource)
            if document and document["text"]:
                await queue.put(document)
                count += 1
            if not self.start.lower().endswith((".htm", ".html")):
                for link in links:
                    self.enqueue(url, link)
        if not count:
            raise SiteError("Aucune page HTML exploitable. Vérifiez l’adresse HTTPS finale.")


async def _collect_site(url, queue):
    try:
        start = normalize_url(url)
        host = urlsplit(start).hostname
        async with asyncio.timeout(20):
            ip = await _public_ip(host)
        headers = {"User-Agent": f"{_BOT}/1.0", "Accept-Encoding": "identity"}
        async with httpx.AsyncClient(
            timeout=10, trust_env=False, follow_redirects=False, verify=True, headers=headers
        ) as client:
            async with asyncio.timeout(20):
                policy = await _fetch(
                    client, ip, f"https://{host}/robots.txt", _MAX_SITE_BYTES, robots=True
                )
            archive = _Archive(start, _robots(policy.text))
            await archive.collect(client, ip, queue)
    except SiteError as exc:
        await queue.put(exc)
    except (TimeoutError, httpx.TimeoutException):
        await queue.put(SiteError("Durée maximale de lecture d’une page dépassée."))
    except (ValueError, OSError, OverflowError, httpx.HTTPError, httpx.InvalidURL, zlib.error):
        await queue.put(SiteError("Impossible de lire le site HTTPS public."))
    except Exception as exc:
        await queue.put(exc)
    else:
        await queue.put(None)


async def iter_site_pages(url: str) -> AsyncIterator[dict]:
    """Parcours de fond. Utiliser aclosing pour interrompre aussi la lecture anticipée."""
    queue = asyncio.Queue(maxsize=3)
    task = asyncio.create_task(_collect_site(url, queue))
    try:
        while (item := await queue.get()) is not None:
            if isinstance(item, Exception):
                raise item
            yield item
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
