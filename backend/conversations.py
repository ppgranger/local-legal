"""
Persistance des conversations — table `conversations` de PostgreSQL.

Colonnes : id, title, grounding (jsonb), messages (jsonb), created_at, updated_at.
Une seule base ACID partagée avec les vecteurs et le registre des affaires.
"""

import uuid

from db import pool
from psycopg.types.json import Jsonb


def _iso(dt):
    return dt.isoformat(timespec="seconds") if dt else None


async def list_conversations() -> list[dict]:
    """Résumés (sans les messages), triés du plus récent au plus ancien."""
    async with pool.connection() as conn:
        cur = await conn.execute(
            "SELECT id, title, created_at, updated_at, jsonb_array_length(messages) "
            "FROM conversations ORDER BY updated_at DESC"
        )
        rows = await cur.fetchall()
    return [
        {
            "id": r[0],
            "title": r[1],
            "created_at": _iso(r[2]),
            "updated_at": _iso(r[3]),
            "message_count": r[4],
        }
        for r in rows
    ]


async def get_conversation(cid: str) -> dict | None:
    async with pool.connection() as conn:
        cur = await conn.execute(
            "SELECT id, title, created_at, updated_at, grounding, messages "
            "FROM conversations WHERE id = %s",
            (cid,),
        )
        r = await cur.fetchone()
    if not r:
        return None
    return {
        "id": r[0],
        "title": r[1],
        "created_at": _iso(r[2]),
        "updated_at": _iso(r[3]),
        "grounding": r[4],
        "messages": r[5],
    }


async def create_conversation(title: str = "Nouvelle conversation") -> dict:
    cid = uuid.uuid4().hex[:12]
    async with pool.connection() as conn:
        await conn.execute(
            "INSERT INTO conversations (id, title, grounding, messages) VALUES (%s, %s, %s, %s)",
            (cid, (title or "Nouvelle conversation")[:120], Jsonb([]), Jsonb([])),
        )
    return await get_conversation(cid)


async def save_conversation(
    cid: str,
    title: str | None = None,
    grounding: list | None = None,
    messages: list | None = None,
) -> dict | None:
    sets, params = [], []
    if title is not None:
        sets.append("title = %s")
        params.append(title[:120])
    if grounding is not None:
        sets.append("grounding = %s")
        params.append(Jsonb(grounding))
    if messages is not None:
        sets.append("messages = %s")
        params.append(Jsonb(messages))
    sets.append("updated_at = now()")
    params.append(cid)
    async with pool.connection() as conn:
        await conn.execute(f"UPDATE conversations SET {', '.join(sets)} WHERE id = %s", params)
    return await get_conversation(cid)


async def delete_conversation(cid: str) -> bool:
    async with pool.connection() as conn:
        cur = await conn.execute("DELETE FROM conversations WHERE id = %s", (cid,))
        return cur.rowcount > 0
