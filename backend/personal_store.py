"""Conservation des documents personnels dans PostgreSQL.

La connexion fournie par l’appelant délimite la transaction. Chaque opération
filtre les données par compte, même lorsque celui-ci est administrateur.
"""

import datetime
import unicodedata
from typing import Any, TypedDict

import psycopg

import chat_types

Connection = psycopg.AsyncConnection


class Summary(TypedDict):
    """Métadonnées renvoyées au titulaire du document."""

    id: str
    name: str
    size: int
    created_at: str


async def init(conn: Connection) -> None:
    """Installe la bibliothèque après la création de l’annuaire."""
    await conn.execute("""
        CREATE TABLE IF NOT EXISTS personal_documents (
            id           TEXT PRIMARY KEY,
            user_id      TEXT NOT NULL
                         REFERENCES directory_users(id) ON DELETE CASCADE,
            owner        TEXT GENERATED ALWAYS AS ('user:' || user_id) STORED,
            name         TEXT NOT NULL,
            name_key     TEXT NOT NULL,
            original     BYTEA NOT NULL,
            size_bytes   INTEGER GENERATED ALWAYS AS
                         (octet_length(original)) STORED,
            content      TEXT NOT NULL,
            page_offsets INTEGER[],
            created_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
            UNIQUE (owner, name_key)
        );
        CREATE INDEX IF NOT EXISTS personal_documents_user_created
            ON personal_documents (user_id, created_at DESC, id)
    """)


def _summary(row: tuple[str, str, int, datetime.datetime]) -> Summary:
    """Formate les métadonnées sans charger le contenu du document."""
    return {
        "id": row[0],
        "name": row[1],
        "size": row[2],
        "created_at": row[3].isoformat(),
    }


async def inventory(conn: Connection, uid: str) -> list[Summary]:
    """Liste les documents du compte, du plus récent au plus ancien."""
    cur = await conn.execute(
        """SELECT id, name, size_bytes, created_at FROM personal_documents
           WHERE user_id = %s ORDER BY created_at DESC, id""",
        (uid,),
    )
    return [_summary(row) for row in await cur.fetchall()]


async def lock_usage(
    conn: Connection,
    uid: str,
    version: int,
) -> tuple[int, int] | None:
    """Sérialise les dépôts d’un même compte pour faire respecter les quotas.

    Le verrou sur le compte doit rester acquis jusqu’à la fin du dépôt.

    Args:
        conn: Connexion de la transaction d’import.
        uid: Identifiant du compte connecté.
        version: Version du compte avant la lecture du document.

    Returns:
        Nombre de documents et volume des originaux en octets, ou None si le
        compte a été supprimé ou sa session révoquée pendant la lecture.
    """
    cur = await conn.execute(
        """SELECT 1 FROM directory_users
           WHERE id = %s AND active AND version = %s FOR UPDATE""",
        (uid, version),
    )
    if not await cur.fetchone():
        return None
    cur = await conn.execute(
        """SELECT count(*), coalesce(sum(size_bytes), 0)
           FROM personal_documents WHERE user_id = %s""",
        (uid,),
    )
    return await cur.fetchone()


async def insert(
    conn: Connection,
    uid: str,
    doc: chat_types.Attachment,
    original: bytes,
) -> Summary | None:
    """Dépose le document après contrôle du quota dans la même transaction.

    Args:
        conn: Connexion portant le verrou obtenu par lock_usage.
        uid: Identifiant du propriétaire.
        doc: Métadonnées et texte de la pièce contrôlée.
        original: Contenu binaire du fichier reçu.

    Returns:
        Les métadonnées ou None si le propriétaire utilise déjà ce nom.
    """
    name_key = unicodedata.normalize("NFC", doc["name"].casefold())
    cur = await conn.execute(
        """INSERT INTO personal_documents
           (id, user_id, name, name_key, original, content, page_offsets)
           VALUES (%s, %s, %s, %s, %b, %s, %s)
           ON CONFLICT (owner, name_key) DO NOTHING
           RETURNING id, name, size_bytes, created_at""",
        (
            doc["id"],
            uid,
            doc["name"],
            name_key,
            original,
            doc["text"],
            doc["offsets"],
        ),
    )
    row = await cur.fetchone()
    return _summary(row) if row else None


async def original(
    conn: Connection,
    uid: str,
    doc_id: str,
) -> tuple[str, bytes] | None:
    """Lit le nom et le fichier original s’il appartient au compte."""
    cur = await conn.execute(
        """SELECT name, original FROM personal_documents
           WHERE user_id = %s AND id = %s""",
        (uid, doc_id),
        binary=True,
    )
    return await cur.fetchone()


async def delete(conn: Connection, uid: str, doc_id: str) -> bool:
    """Efface l’original et son texte sans toucher aux copies dans les fils."""
    cur = await conn.execute(
        "DELETE FROM personal_documents WHERE user_id = %s AND id = %s",
        (uid, doc_id),
    )
    return cur.rowcount > 0


async def text_for_chat(
    conn: Connection,
    owner: str,
    doc_id: str,
) -> dict[str, Any] | None:
    """Lit la pièce pour le propriétaire du fil sans charger l’original."""
    cur = await conn.execute(
        """SELECT name, size_bytes, content, page_offsets
           FROM personal_documents WHERE owner = %s AND id = %s""",
        (owner, doc_id),
    )
    row = await cur.fetchone()
    if not row:
        return None
    return {"name": row[0], "size": row[1], "text": row[2], "offsets": row[3]}
