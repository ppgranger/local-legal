"""Contrôles communs aux imports, à la surveillance et à la consultation."""

import os
import pathlib
import re
import secrets
import shutil
import tempfile
from typing import BinaryIO

import affaires
import config
import extract


def folder(path: str) -> pathlib.Path:
    """Résout un dossier existant sans sortir de la racine autorisée."""
    root = pathlib.Path(config.INDEX_ROOT).resolve(strict=True)
    given = pathlib.Path(path)
    candidate = root / given
    if not candidate.is_relative_to(root) or any(
        p.startswith(".") for p in candidate.relative_to(root).parts
    ):
        raise ValueError("Dossier non autorisé.")
    result = candidate.resolve(strict=True)
    if (
        result != candidate
        or not result.is_relative_to(root)
        or not result.is_dir()
    ):
        raise ValueError("Dossier hors de la racine documentaire.")
    return result


def available(path: str | None) -> bool:
    """Indique si un dossier est accessible dans le périmètre du service."""
    try:
        return bool(path and folder(path))
    except (ValueError, OSError, RuntimeError):
        return False


def create_folder() -> pathlib.Path:
    """Crée un répertoire vide et unique sous la racine du corpus."""
    return pathlib.Path(tempfile.mkdtemp(prefix="base-", dir=config.INDEX_ROOT))


def supported(name: str) -> bool:
    """Vérifie le format et exclut les notes et fichiers temporaires."""
    return (
        not name.startswith((".", "~$"))
        and name.casefold() != affaires.CONTEXT_FILENAME
        and pathlib.Path(name).suffix.lower() in extract.SUPPORTED
        and not re.search(r"[\x00-\x1f\\:]", name)
    )


def document(base: str, rel: str) -> pathlib.Path:
    """Résout un original local sans suivre de lien symbolique."""
    source = pathlib.Path(rel)
    if source.is_absolute() or not source.parts or not supported(source.name):
        raise ValueError("Fichier non autorisé.")
    path = folder(base)
    for part in source.parts:
        path = path / part
        if part.startswith(".") or path.is_symlink() or part == "__pycache__":
            raise ValueError("Chemin non autorisé.")
    if not path.is_file():
        raise FileNotFoundError(rel)
    return path


def validate_upload_name(name: str) -> None:
    """Refuse les chemins et les noms incompatibles avec un dépôt."""
    if "/" in name or not supported(name) or len(name.encode()) > 240:
        raise ValueError(
            "Nom ou format refusé. Formats acceptés : "
            + ", ".join(sorted(extract.SUPPORTED))
        )


def save_upload(base: str, name: str, stream: BinaryIO) -> None:
    """Publie le contenu du flux sans écraser un fichier existant."""
    validate_upload_name(name)
    root = folder(base)
    target = root / name
    tmp = root / (".import-" + secrets.token_hex(16))
    try:
        with tmp.open("xb") as f:
            shutil.copyfileobj(stream, f, length=1024**2)
        # Publication sans écrasement, y compris si deux agents importent le
        # même nom.
        try:
            os.link(tmp, target)
        except FileExistsError:
            raise
        except OSError:
            # Certaines ressources partagées SMB ne gèrent pas les liens
            # physiques.
            with target.open("xb") as dest, tmp.open("rb") as src:
                try:
                    shutil.copyfileobj(src, dest)
                except OSError:
                    target.unlink(missing_ok=True)
                    raise
    finally:
        tmp.unlink(missing_ok=True)
