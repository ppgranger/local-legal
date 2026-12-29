"""Registre PostgreSQL des bases et des dates d’indexation des fichiers."""

from __future__ import annotations

import datetime
import os
import uuid
from typing import TYPE_CHECKING

import db

if TYPE_CHECKING:
    import catalog

type _Row = tuple[
    str,
    str,
    str | None,
    datetime.datetime | None,
    str | None,
    datetime.datetime | None,
]

# Nom du fichier de contexte/mémoire déposé dans chaque dossier d'affaire.
CONTEXT_FILENAME = "local-legal.md"
_FIELDS = "id, name, path, created_at, site_url, site_synced_at"


def _row(r: _Row) -> catalog.Base:
    return {
        "id": r[0],
        "name": r[1],
        "path": r[2],
        "created_at": r[3].isoformat(timespec="seconds") if r[3] else None,
        "site_url": r[4],
        "site_synced_at": r[5].isoformat(timespec="seconds") if r[5] else None,
    }


async def list_affaires() -> list[catalog.Base]:
    """Liste les bases par ordre de création."""
    async with db.pool.connection() as conn:
        cur = await conn.execute(
            f"SELECT {_FIELDS} FROM affaires ORDER BY created_at"
        )
        return [_row(r) for r in await cur.fetchall()]


async def get_affaire(affaire_id: str) -> catalog.Base | None:
    """Lit une base par son identifiant ou renvoie None en son absence."""
    async with db.pool.connection() as conn:
        cur = await conn.execute(
            f"SELECT {_FIELDS} FROM affaires WHERE id = %s", (affaire_id,)
        )
        r = await cur.fetchone()
    return _row(r) if r else None


async def create_affaire(
    name: str, path: str | None = None, *, site_url: str | None = None
) -> catalog.Base:
    """Crée une affaire (ou renvoie l'existante si le nom est déjà pris)."""
    name = name.strip()
    if not name:
        raise ValueError("Le nom de l'affaire ne peut pas être vide.")
    abs_path = os.path.abspath(os.path.expanduser(path)) if path else None
    async with db.pool.connection() as conn:
        cur = await conn.execute(
            f"SELECT {_FIELDS} FROM affaires WHERE lower(name) = lower(%s)",
            (name,),
        )
        existing = await cur.fetchone()
        if existing:
            return _row(existing)
        affaire_id = uuid.uuid4().hex[:12]
        cur = await conn.execute(
            "INSERT INTO affaires (id, name, path, site_url) "
            f"VALUES (%s, %s, %s, %s) RETURNING {_FIELDS}",
            (affaire_id, name, abs_path, site_url),
        )
        created = await cur.fetchone()
        if created is None:
            raise RuntimeError("Création de la base sans identifiant.")
        return _row(created)


async def set_path(affaire_id: str, path: str) -> catalog.Base | None:
    """Modifie le chemin de la base puis recharge sa fiche."""
    abs_path = os.path.abspath(os.path.expanduser(path))
    async with db.pool.connection() as conn:
        await conn.execute(
            "UPDATE affaires SET path = %s WHERE id = %s",
            (abs_path, affaire_id),
        )
    return await get_affaire(affaire_id)


async def delete_affaire(affaire_id: str) -> None:
    """Supprime le registre et les dates de la base en une transaction."""
    async with db.pool.connection() as conn:
        await conn.execute("DELETE FROM affaires WHERE id = %s", (affaire_id,))
        await conn.execute(
            "DELETE FROM index_state WHERE affaire = %s", (affaire_id,)
        )


# --- état d'indexation (mtimes des fichiers déjà indexés) --------------------


async def load_index_state(affaire_id: str) -> dict[str, float]:
    """Associe les sources aux dates prises en compte par l’index."""
    async with db.pool.connection() as conn:
        cur = await conn.execute(
            "SELECT source, mtime FROM index_state WHERE affaire = %s",
            (affaire_id,),
        )
        return {r[0]: r[1] for r in await cur.fetchall()}


async def save_index_state(affaire_id: str, state: dict[str, float]) -> None:
    """Remplace les dates après traitement des fichiers de la base."""
    async with db.pool.connection() as conn, conn.cursor() as cur:
        await cur.execute(
            "DELETE FROM index_state WHERE affaire = %s", (affaire_id,)
        )
        if state:
            await cur.executemany(
                "INSERT INTO index_state (affaire, "
                "source, mtime) VALUES (%s, %s, %s)",
                [
                    (affaire_id, source, mtime)
                    for source, mtime in state.items()
                ],
            )


async def context_samples(aid: str) -> list[str]:
    """Renvoie le premier passage de chaque source pour la note de contexte."""
    async with db.pool.connection() as conn:
        cur = await conn.execute(
            "SELECT DISTINCT ON (source) source, text FROM chunks "
            "WHERE affaire = %s ORDER BY source, id LIMIT 50",
            (aid,),
        )
        return [f"### {name}\n{text}" for name, text in await cur.fetchall()]
