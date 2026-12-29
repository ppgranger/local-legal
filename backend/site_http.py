"""Transport HTTPS des collectes avec résolution et taille contrôlées."""

import asyncio
import contextlib
import dataclasses
import ipaddress
import socket
import zlib
from collections.abc import AsyncIterator
from concurrent import futures
from urllib import parse

import httpx

PAGE_BYTES = 1024 * 1024

# Un résolveur lent ne doit pas retarder la fermeture de la boucle asyncio.
_DNS = futures.ThreadPoolExecutor(max_workers=2, thread_name_prefix="site-dns")


class SiteError(RuntimeError):
    """Erreur présentable à l’administrateur, dépourvue de données distantes."""


async def public_ip(host: str) -> str:
    """Résout un hôte et vérifie que toutes ses adresses sont publiques."""
    addresses = await asyncio.get_running_loop().run_in_executor(
        _DNS,
        socket.getaddrinfo,
        host,
        443,
        socket.AF_UNSPEC,
        socket.SOCK_STREAM,
    )
    ips = [ipaddress.ip_address(row[4][0]) for row in addresses]
    for ip in ips:
        if (
            not ip.is_global
            or ip.is_multicast
            or ip.is_reserved
            or (
                isinstance(ip, ipaddress.IPv6Address)
                and (
                    ip.ipv4_mapped
                    or ip.sixtofour
                    or ip.teredo
                    or ip.is_site_local
                )
            )
        ):
            raise SiteError(
                "Le site doit avoir uniquement des adresses IP publiques."
            )
    if not ips:
        raise SiteError("Adresse du site introuvable.")
    return str(min(ips, key=lambda ip: ip.version))


@dataclasses.dataclass(slots=True)
class Resource:
    """Contenu d’une réponse autorisée ou cible à valider séparément."""

    text: str | None = None
    size: int = 0
    redirect: str | None = None
    directives: str = ""


class Unavailable(SiteError):
    """Erreur transitoire sans publication de la copie en cours."""


@dataclasses.dataclass(frozen=True)
class Reader:
    """Liaison entre le client HTTPS et l’adresse IP approuvée."""

    client: httpx.AsyncClient
    ip: str

    async def fetch(
        self,
        url: str,
        remaining: int,
        *,
        robots: bool = False,
        archive: bool = False,
        sitemap: bool = False,
    ) -> Resource:
        """Lit une ressource en gardant le nom DNS pour TLS, SNI et Host.

        Args:
            url: Adresse canonique située dans la rubrique autorisée.
            remaining: Nombre d’octets restant pour le parcours complet.
            robots: Impose les règles de lecture de robots.txt.
            archive: Autorise la taille prévue pour une copie locale.
            sitemap: Accepte les formats utilisés par les plans de site.

        Returns:
            Ressource décodée, sans exposer de réponse brute à l’utilisateur.

        Raises:
            SiteError: Le site refuse la lecture ou dépasse les limites.
        """
        host = parse.urlsplit(url).hostname or ""
        target = httpx.URL(url).copy_with(host=self.ip)
        self.client.cookies.clear()
        async with self.client.stream(
            "GET",
            target,
            headers={"Host": host},
            extensions={"sni_hostname": host},
        ) as response:
            if response.status_code != 200:
                return _http_error(response, robots, archive)
            if not _supported(response, robots, sitemap):
                return Resource()
            limit = (8 if sitemap else 4 if archive else 1) * PAGE_BYTES
            maximum = min(remaining, 512 * 1024 if robots else limit)
            body = await _download(response, maximum, sitemap)
            encoding = "utf-8-sig"
            if not (robots or sitemap) and (
                response.encoding or ""
            ).lower() in {
                "iso-8859-1",
                "windows-1252",
            }:
                encoding = "cp1252"
            return Resource(
                body.decode(
                    encoding,
                    errors="strict" if robots or sitemap else "replace",
                ),
                len(body),
                directives=response.headers.get("x-robots-tag", ""),
            )


@contextlib.asynccontextmanager
async def session(ip: str, *, bot: str, timeout: int) -> AsyncIterator[Reader]:
    """Ouvre un client sans proxy, sans redirections et sans compression."""
    headers = {"User-Agent": f"{bot}/1.0", "Accept-Encoding": "identity"}
    async with httpx.AsyncClient(
        timeout=timeout,
        trust_env=False,
        follow_redirects=False,
        verify=True,
        headers=headers,
    ) as client:
        yield Reader(client, ip)


def _http_error(
    response: httpx.Response, robots: bool, archive: bool
) -> Resource:
    if robots and response.status_code in {404, 410}:
        return Resource("")
    if robots:
        raise SiteError("Impossible de vérifier les règles robots.txt du site.")
    if (
        response.status_code in {206, 408, 425, 429}
        or response.status_code >= 500
    ):
        # Laisser le planificateur réessayer plus tard en cas de limitation.
        if response.status_code == 429 or "retry-after" in response.headers:
            raise SiteError("Le site est temporairement indisponible.")
        raise Unavailable("Le site est temporairement indisponible.")
    if archive and response.has_redirect_location:
        return Resource(redirect=response.headers["location"])
    return Resource()


def _supported(response: httpx.Response, robots: bool, sitemap: bool) -> bool:
    mime = (
        response.headers.get("content-type", "").split(";")[0].strip().lower()
    )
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
            return False
    elif not robots and mime not in {"text/html", "application/xhtml+xml"}:
        return False
    if response.headers.get("content-encoding", "identity") != "identity":
        raise SiteError("Encodage de la réponse du site non pris en charge.")
    return True


async def _download(
    response: httpx.Response, maximum: int, sitemap: bool
) -> bytes:
    body = bytearray()
    async for part in response.aiter_bytes(chunk_size=16384):
        if len(body) + len(part) > maximum:
            raise SiteError("Volume maximal de téléchargement du site dépassé.")
        body.extend(part)
    if sitemap and body.startswith(b"\x1f\x8b"):
        decoder = zlib.decompressobj(wbits=31)
        unpacked = decoder.decompress(body, maximum + 1)
        if len(unpacked) > maximum or not decoder.eof or decoder.unused_data:
            raise SiteError(
                "Le plan de site compressé est incomplet ou trop volumineux."
            )
        return unpacked
    return bytes(body)
