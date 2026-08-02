"""
Registre des affaires — stocké dans PostgreSQL (tables `affaires` et
`index_state`).

Une affaire = un dossier du Mac (chemin absolu) surveillé + un ensemble nommé de
documents indexés. `index_state` mémorise la mtime de chaque fichier déjà
indexé, ce qui permet une resynchronisation incrémentale.
"""

import os
import uuid

from db import pool

# Nom du fichier de contexte/mémoire déposé dans chaque dossier d'affaire.
CONTEXT_FILENAME = "local-legal.md"


def _row(r) -> dict:
    return {
        "id": r[0],
        "name": r[1],
        "path": r[2],
        "created_at": r[3].isoformat(timespec="seconds") if r[3] else None,
    }


async def list_affaires() -> list[dict]:
    async with pool.connection() as conn:
        cur = await conn.execute(
            "SELECT id, name, path, created_at FROM affaires ORDER BY created_at"
        )
        return [_row(r) for r in await cur.fetchall()]


async def get_affaire(affaire_id: str) -> dict | None:
    async with pool.connection() as conn:
        cur = await conn.execute(
            "SELECT id, name, path, created_at FROM affaires WHERE id = %s", (affaire_id,)
        )
        r = await cur.fetchone()
    return _row(r) if r else None


async def create_affaire(name: str, path: str | None = None) -> dict:
    """Crée une affaire (ou renvoie l'existante si le nom est déjà pris)."""
    name = name.strip()
    if not name:
        raise ValueError("Le nom de l'affaire ne peut pas être vide.")
    abs_path = os.path.abspath(os.path.expanduser(path)) if path else None
    async with pool.connection() as conn:
        cur = await conn.execute(
            "SELECT id, name, path, created_at FROM affaires WHERE lower(name) = lower(%s)",
            (name,),
        )
        existing = await cur.fetchone()
        if existing:
            return _row(existing)
        affaire_id = uuid.uuid4().hex[:12]
        await conn.execute(
            "INSERT INTO affaires (id, name, path) VALUES (%s, %s, %s)",
            (affaire_id, name, abs_path),
        )
        cur = await conn.execute(
            "SELECT id, name, path, created_at FROM affaires WHERE id = %s", (affaire_id,)
        )
        return _row(await cur.fetchone())


async def set_path(affaire_id: str, path: str) -> dict | None:
    abs_path = os.path.abspath(os.path.expanduser(path))
    async with pool.connection() as conn:
        await conn.execute("UPDATE affaires SET path = %s WHERE id = %s", (abs_path, affaire_id))
    return await get_affaire(affaire_id)


async def delete_affaire(affaire_id: str) -> None:
    async with pool.connection() as conn:
        await conn.execute("DELETE FROM affaires WHERE id = %s", (affaire_id,))
        await conn.execute("DELETE FROM index_state WHERE affaire = %s", (affaire_id,))


# --- état d'indexation (mtimes des fichiers déjà indexés) --------------------


async def load_index_state(affaire_id: str) -> dict[str, float]:
    async with pool.connection() as conn:
        cur = await conn.execute(
            "SELECT source, mtime FROM index_state WHERE affaire = %s", (affaire_id,)
        )
        return {r[0]: r[1] for r in await cur.fetchall()}


async def save_index_state(affaire_id: str, state: dict[str, float]) -> None:
    async with pool.connection() as conn, conn.cursor() as cur:
        await cur.execute("DELETE FROM index_state WHERE affaire = %s", (affaire_id,))
        if state:
            await cur.executemany(
                "INSERT INTO index_state (affaire, source, mtime) VALUES (%s, %s, %s)",
                [(affaire_id, source, mtime) for source, mtime in state.items()],
            )
