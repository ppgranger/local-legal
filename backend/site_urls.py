"""Règles de nommage communes à la copie de sites et aux liens publics."""

import re
from urllib import parse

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
_INVALID = (
    "Indiquez une adresse HTTPS publique sans identifiants, "
    "paramètres ni fragment."
)


def public_hostname(host: str) -> bool:
    """Vérifie la syntaxe du nom DNS, indépendamment de sa résolution."""
    labels = host.split(".")
    return (
        len(host) <= 253
        and len(labels) >= 2
        and all(_LABEL.fullmatch(label) for label in labels)
        and bool(re.fullmatch(r"[a-z]{2,63}|xn--[a-z0-9-]+", labels[-1]))
        and labels[-1] not in _LOCAL
    )


def normalize_url(url: str) -> str:
    """Normalise une adresse sans résoudre son nom DNS.

    Args:
        url: Adresse de la page ou de la rubrique à collecter.

    Returns:
        URL HTTPS canonique, limitée au port 443 et sans paramètres.

    Raises:
        ValueError: L’adresse ne respecte pas le périmètre de collecte.
    """
    try:
        if (
            not url
            or len(url) > 2048
            or re.search(r'[\s\x00-\x1f\x7f\\?#<>"]', url)
        ):
            raise ValueError
        parts = parse.urlsplit(url)
        host = parts.hostname or ""
        if (
            parts.scheme != "https"
            or parts.netloc.lower() not in {host, f"{host}:443"}
            or not public_hostname(host)
        ):
            raise ValueError
        if re.search(r"%(?:2f|5c|25)|%(?![0-9a-f]{2})", parts.path, re.I):
            raise ValueError
        path = parse.unquote(parts.path or "/", errors="strict")
        if re.search(r'[\x00-\x1f\x7f\\?#;<>"]|//', path) or any(
            segment in {".", ".."} for segment in path.split("/")
        ):
            raise ValueError
        normalized = "https://" + host + parse.quote(path, safe="/-._~")
        if len(normalized) > 2048:
            raise ValueError
        return normalized
    except ValueError:
        raise ValueError(_INVALID) from None
