"""Persistance des conversations et de leurs pièces jointes dans PostgreSQL.

Chaque conversation appartient à un compte et à une sélection immuable de bases.
Les archives dont la sélection initiale est inconnue restent en base uniquement.
"""

import datetime
import uuid
from typing import Any, TypedDict

from psycopg.types import json

import chat_types
import db


class Header(TypedDict):
    """Métadonnées communes à un fil et à son résumé."""

    id: str
    title: str
    created_at: str | None
    updated_at: str | None
    grounding: list[str]


class Conversation(Header):
    """Fil complet dont le propriétaire et la sélection ont été contrôlés."""

    messages: list[dict[str, Any]]


class Summary(Header):
    """Entrée d’historique sans le contenu des messages."""

    message_count: int


_FIELDS = "id, title, created_at, updated_at, grounding, messages"

# PostgreSQL réévalue cette condition après avoir attendu un autre UPDATE.
# Ainsi, deux premiers échanges concurrents ne peuvent pas lier un même fil
# à deux sélections différentes. Les listes sont triées et dédupliquées.
_MATCH_SCOPE = (
    "(grounding = %s OR (grounding = '[]'::jsonb AND messages = '[]'::jsonb))"
)


def _iso(dt: datetime.datetime | None) -> str | None:
    return dt.isoformat(timespec="seconds") if dt else None


def _conversation(row: tuple[Any, ...] | None) -> Conversation | None:
    if not row:
        return None
    return {
        "id": row[0],
        "title": row[1],
        "created_at": _iso(row[2]),
        "updated_at": _iso(row[3]),
        "grounding": row[4],
        "messages": row[5],
    }


async def list_conversations(*, owner: str = "legacy") -> list[Summary]:
    """Résumés (sans les messages), triés du plus récent au plus ancien."""
    async with db.pool.connection() as conn:
        cur = await conn.execute(
            "SELECT id, title, created_at, updated_at, "
            "jsonb_array_length(messages), grounding "
            "FROM conversations WHERE owner = %s AND "
            "scope_verified ORDER BY updated_at DESC",
            (owner,),
        )
        rows = await cur.fetchall()
    return [
        {
            "id": r[0],
            "title": r[1],
            "created_at": _iso(r[2]),
            "updated_at": _iso(r[3]),
            "message_count": r[4],
            "grounding": r[5],
        }
        for r in rows
    ]


async def get_conversation(
    cid: str, *, owner: str = "legacy"
) -> Conversation | None:
    """Lit un fil vérifié appartenant au compte demandé."""
    async with db.pool.connection() as conn:
        cur = await conn.execute(
            f"SELECT {_FIELDS} FROM conversations WHERE id "
            "= %s AND owner = %s AND scope_verified",
            (cid, owner),
        )
        return _conversation(await cur.fetchone())


async def create_conversation(
    title: str = "Nouvelle conversation",
    *,
    owner: str = "legacy",
    grounding: list[str] | None = None,
    user_id: str | None = None,
) -> Conversation | None:
    """Crée un fil si son propriétaire existe toujours et reste actif."""
    cid = uuid.uuid4().hex[:12]
    async with db.pool.connection() as conn:
        if user_id:
            # Sérialiser cette création avec la purge lors de la suppression
            # du compte.
            locked = await conn.execute(
                "SELECT 1 FROM directory_users WHERE "
                "id = %s AND active FOR KEY SHARE",
                (user_id,),
            )
            if not await locked.fetchone():
                return None
        cur = await conn.execute(
            "INSERT INTO conversations (id, title, "
            "grounding, owner, scope_verified) "
            f"VALUES (%s, %s, %s, %s, TRUE) RETURNING {_FIELDS}",
            (
                cid,
                (title or "Nouvelle conversation")[:120],
                json.Jsonb(sorted(set(grounding or []))),
                owner,
            ),
        )
        return _conversation(await cur.fetchone())


async def save_conversation(
    cid: str,
    title: str | None = None,
    grounding: list[str] | None = None,
    messages: list[dict[str, Any]] | None = None,
    *,
    owner: str = "legacy",
) -> Conversation | None:
    """Met à jour le fil tant que la sélection reste compatible."""
    sets = []
    params: list[str | json.Jsonb] = []
    if title is not None:
        sets.append("title = %s")
        params.append(title[:120])
    if grounding is not None:
        sets.append("grounding = %s")
        params.append(json.Jsonb(sorted(set(grounding))))
    if messages is not None:
        sets.append("messages = %s")
        params.append(json.Jsonb(messages))
    sets.append("updated_at = now()")
    params.extend([cid, owner])
    where = "id = %s AND owner = %s AND scope_verified"
    if grounding is not None:
        where += " AND " + _MATCH_SCOPE
        params.append(json.Jsonb(sorted(set(grounding))))
    async with db.pool.connection() as conn:
        cur = await conn.execute(
            f"UPDATE conversations SET {', '.join(sets)} "
            f"WHERE {where} RETURNING {_FIELDS}",
            params,
        )
        return _conversation(await cur.fetchone())


async def delete_conversation(cid: str, *, owner: str = "legacy") -> bool:
    """Efface le fil et ses pièces si le propriétaire correspond."""
    async with db.pool.connection() as conn:
        cur = await conn.execute(
            "DELETE FROM conversations WHERE id = %s "
            "AND owner = %s AND scope_verified",
            (cid, owner),
        )
        return cur.rowcount > 0


async def get_attachment(
    cid: str, owner: str, attachment_id: str
) -> chat_types.Attachment | None:
    """Charge le texte de la pièce pour ce fil et ce compte."""
    async with db.pool.connection() as conn:
        cur = await conn.execute(
            "SELECT a.id, a.name, a.size_bytes, a.content, a.page_offsets "
            "FROM conversation_attachments a JOIN conversations "
            "c ON c.id = a.conversation_id "
            "WHERE c.id = %s AND c.owner = %s AND "
            "c.scope_verified AND a.id = %s",
            (cid, owner, attachment_id),
        )
        row = await cur.fetchone()
        if not row:
            return None
        return {
            "id": row[0],
            "name": row[1],
            "size": row[2],
            "text": row[3],
            "offsets": row[4],
        }


async def append_turn(
    cid: str,
    owner: str,
    messages: list[dict[str, Any]],
    grounding: list[str],
    *,
    attachment: chat_types.Attachment | None = None,
) -> bool:
    """Enregistre le tour et sa pièce dans la même transaction."""
    question = messages[0] if messages else {}
    ref = question.get("attachment")
    if not (grounding or question.get("web_query") or ref):
        return False
    if attachment is not None and ref != {
        k: attachment[k] for k in ("id", "name", "size")
    }:
        return False

    selection = json.Jsonb(sorted(set(grounding)))
    params = [json.Jsonb(messages), selection, cid, owner, selection]
    where = f"id = %s AND owner = %s AND scope_verified AND {_MATCH_SCOPE}"
    if ref and attachment is None:
        # Une relance ne peut référencer qu’une pièce déjà enregistrée dans
        # ce fil.
        where += (
            " AND EXISTS (SELECT 1 FROM conversation_attachments a "
            "WHERE a.conversation_id = conversations.id AND a.id = %s "
            "AND a.name = %s AND a.size_bytes = %s)"
        )
        params.extend([ref["id"], ref["name"], ref["size"]])
    async with db.pool.connection() as conn:
        cur = await conn.execute(
            "UPDATE conversations SET messages = messages || "
            "%s, grounding = %s, updated_at = now() "
            f"WHERE {where}",
            params,
        )
        if not cur.rowcount:
            return False
        if attachment is not None:
            await conn.execute(
                "INSERT INTO conversation_attachments "
                "(conversation_id, id, name, size_bytes,"
                " content, page_offsets) "
                "VALUES (%s, %s, %s, %s, %s, %s)",
                (
                    cid,
                    attachment["id"],
                    attachment["name"],
                    attachment["size"],
                    attachment["text"],
                    attachment["offsets"],
                ),
            )
        return True
