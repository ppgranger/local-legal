"""Schéma et transactions PostgreSQL de l’annuaire.

L’annuaire ne dépend ni du serveur HTTP ni du pool de l’application.
L’appelant fournit la connexion qui délimite la transaction.
"""

import dataclasses
import uuid
from typing import Any

import psycopg
from psycopg import rows
from psycopg import sql

Row = dict[str, Any]
Connection = psycopg.AsyncConnection


class NotFoundError(LookupError):
    """Le compte ou le groupe ciblé n’existe plus."""


async def init(conn: Connection) -> None:
    """Installe le schéma après la création des bases documentaires."""
    await conn.execute("""
        CREATE TABLE IF NOT EXISTS directory_users (
            id TEXT PRIMARY KEY,
            email TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            password_hash TEXT NOT NULL,
            role TEXT NOT NULL CHECK (role IN ('admin','user')),
            active BOOLEAN NOT NULL DEFAULT TRUE,
            all_bases BOOLEAN NOT NULL DEFAULT FALSE,
            must_change_password BOOLEAN NOT NULL DEFAULT TRUE,
            version BIGINT NOT NULL DEFAULT 1,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            last_login_at TIMESTAMPTZ
        );
        CREATE TABLE IF NOT EXISTS directory_groups (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            description TEXT NOT NULL DEFAULT '',
            all_bases BOOLEAN NOT NULL DEFAULT FALSE
        );
        CREATE UNIQUE INDEX IF NOT EXISTS directory_group_name
            ON directory_groups (lower(name));
        CREATE TABLE IF NOT EXISTS directory_members (
            user_id TEXT NOT NULL REFERENCES directory_users ON DELETE CASCADE,
            group_id TEXT NOT NULL
                REFERENCES directory_groups ON DELETE CASCADE,
            PRIMARY KEY (user_id, group_id)
        );
        CREATE INDEX IF NOT EXISTS directory_members_group
            ON directory_members (group_id);
        CREATE TABLE IF NOT EXISTS directory_user_bases (
            user_id TEXT NOT NULL REFERENCES directory_users ON DELETE CASCADE,
            base_id TEXT NOT NULL REFERENCES affaires ON DELETE CASCADE,
            PRIMARY KEY (user_id, base_id)
        );
        CREATE TABLE IF NOT EXISTS directory_group_bases (
            group_id TEXT NOT NULL
                REFERENCES directory_groups ON DELETE CASCADE,
            base_id TEXT NOT NULL REFERENCES affaires ON DELETE CASCADE,
            PRIMARY KEY (group_id, base_id)
        );
        CREATE TABLE IF NOT EXISTS directory_events (
            id BIGSERIAL PRIMARY KEY,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            actor TEXT NOT NULL,
            action TEXT NOT NULL,
            target TEXT NOT NULL
        )
    """)


async def _one(
    conn: Connection, statement: str, params: tuple[object, ...]
) -> Row | None:
    async with conn.cursor(row_factory=rows.dict_row) as cur:
        await cur.execute(statement, params)
        return await cur.fetchone()


async def _all(conn: Connection, statement: str) -> list[Row]:
    async with conn.cursor(row_factory=rows.dict_row) as cur:
        await cur.execute(statement)
        return await cur.fetchall()


async def identity(conn: Connection, uid: str, version: int) -> Row | None:
    """Renvoie le compte actif et ses habilitations pour cette session.

    La valeur NULL de bases inclut toutes les bases futures. Un tableau vide
    signifie qu’aucune base partagée n’est accessible.
    """
    return await _one(
        conn,
        """
        SELECT u.id, u.email, u.name, u.role, u.version, u.must_change_password,
            CASE WHEN u.role = 'admin' OR u.all_bases OR EXISTS (
                SELECT 1 FROM directory_members m
                JOIN directory_groups g ON g.id = m.group_id
                WHERE m.user_id = u.id AND g.all_bases
            ) THEN NULL ELSE ARRAY(
                SELECT base_id FROM directory_user_bases WHERE user_id = u.id
                UNION
                SELECT b.base_id FROM directory_group_bases b
                JOIN directory_members m USING (group_id) WHERE m.user_id = u.id
                ORDER BY base_id
            ) END AS bases
        FROM directory_users u WHERE u.id = %s AND u.version = %s AND u.active
        """,
        (uid, version),
    )


async def credentials_for(conn: Connection, email: str) -> Row | None:
    """Lit l’empreinte et la version à vérifier avant d’ouvrir une session."""
    return await _one(
        conn,
        """SELECT id, version, password_hash FROM directory_users
           WHERE email = %s AND active""",
        (email,),
    )


async def record_login(conn: Connection, uid: str, version: int) -> Row | None:
    """Enregistre la connexion si le compte n’a pas changé entre-temps."""
    cur = await conn.execute(
        "UPDATE directory_users SET last_login_at = now() "
        "WHERE id = %s AND version = %s AND active",
        (uid, version),
    )
    return await identity(conn, uid, version) if cur.rowcount else None


async def _audit(
    conn: Connection,
    actor: str,
    action: str,
    target: str,
) -> None:
    await conn.execute(
        """INSERT INTO directory_events (actor, action, target)
           VALUES (%s, %s, %s)""",
        (actor, action, target),
    )


async def change_password(
    conn: Connection,
    uid: str,
    version: int,
    digest: str,
) -> bool:
    """Modifie le mot de passe et révoque les sessions en une transaction."""
    cur = await conn.execute(
        """UPDATE directory_users
           SET password_hash = %s, must_change_password = FALSE,
               version = version + 1
           WHERE id = %s AND version = %s AND active RETURNING email""",
        (digest, uid, version),
    )
    row = await cur.fetchone()
    if not row:
        return False
    await _audit(conn, row[0], "Mot de passe modifié", row[0])
    return True


_USERS = """
    SELECT id, name, email, role, active, all_bases, must_change_password,
        created_at, last_login_at,
        ARRAY(SELECT base_id FROM directory_user_bases
              WHERE user_id = u.id ORDER BY base_id) AS bases,
        ARRAY(SELECT group_id FROM directory_members
              WHERE user_id = u.id ORDER BY group_id) AS groups
    FROM directory_users u
"""
_GROUPS = """
    SELECT id, name, description, all_bases,
        ARRAY(SELECT base_id FROM directory_group_bases
              WHERE group_id = g.id ORDER BY base_id) AS bases,
        ARRAY(SELECT user_id FROM directory_members
              WHERE group_id = g.id ORDER BY user_id) AS members
    FROM directory_groups g
"""


async def users(conn: Connection) -> list[Row]:
    """Liste les profils et les accès directs sans charger les empreintes."""
    return await _all(conn, _USERS + " ORDER BY lower(name), email")


async def groups(conn: Connection) -> list[Row]:
    """Liste les groupes avec leurs membres et leurs bases."""
    return await _all(conn, _GROUPS + " ORDER BY lower(name)")


async def events(conn: Connection) -> list[Row]:
    """Renvoie les cent opérations les plus récentes."""
    return await _all(
        conn,
        """SELECT created_at, actor, action, target FROM directory_events
           ORDER BY id DESC LIMIT 100""",
    )


async def _links(
    conn: Connection,
    table: str,
    column: str,
    uid: str,
    other: str,
    ids: list[str],
) -> None:
    """Remplace les liens d’une fiche sans dupliquer les habilitations."""
    relation = sql.Identifier(table)
    key = sql.Identifier(column)
    delete = sql.SQL("DELETE FROM {} WHERE {} = %s")
    await conn.execute(delete.format(relation, key), (uid,))
    if ids:
        insert = sql.SQL(
            "INSERT INTO {} ({}, {}) SELECT %s, unnest(%s::text[])",
        )
        await conn.execute(
            insert.format(relation, key, sql.Identifier(other)),
            (uid, sorted(set(ids))),
        )


@dataclasses.dataclass(frozen=True)
class Editor:
    """Associe chaque écriture administrative à son auteur et à son journal."""

    conn: Connection
    actor: str

    async def lock_admin(self, uid: str | None, version: int) -> bool:
        """Sérialise les modifications croisées des membres et des groupes.

        Les administrateurs par clé sont vérifiés en dehors de l’annuaire.
        Pour les autres, relire la version après l’attente du verrou protège
        contre une révocation pendant la préparation de la requête.
        """
        await self.conn.execute(
            "LOCK TABLE directory_members IN SHARE ROW EXCLUSIVE MODE",
        )
        if not uid:
            return True
        cur = await self.conn.execute(
            "SELECT 1 FROM directory_users WHERE id = %s AND version = %s "
            "AND active AND role = 'admin' FOR SHARE",
            (uid, version),
        )
        return bool(await cur.fetchone())

    async def _account(self, uid: str) -> Row:
        row = await _one(
            self.conn,
            """SELECT email, role, active FROM directory_users
               WHERE id = %s FOR UPDATE""",
            (uid,),
        )
        if not row:
            raise NotFoundError("Compte introuvable.")
        return row

    async def _user_links(self, uid: str, data: Row) -> Row:
        await _links(
            self.conn,
            "directory_user_bases",
            "user_id",
            uid,
            "base_id",
            data["bases"],
        )
        await _links(
            self.conn,
            "directory_members",
            "user_id",
            uid,
            "group_id",
            data["groups"],
        )
        row = await _one(self.conn, _USERS + " WHERE id = %s", (uid,))
        if not row:
            raise NotFoundError("Compte introuvable.")
        return row

    async def create_user(self, data: Row, digest: str) -> Row:
        """Crée un compte à partir du profil validé et de son empreinte."""
        uid = uuid.uuid4().hex
        await self.conn.execute(
            """INSERT INTO directory_users
               (id, name, email, role, active, all_bases,
                password_hash, must_change_password)
               VALUES (%(id)s, %(name)s, %(email)s, %(role)s, %(active)s,
                       %(all_bases)s, %(digest)s, %(must_change_password)s)""",
            {**data, "id": uid, "digest": digest},
        )
        await _audit(self.conn, self.actor, "Compte créé", data["email"])
        return await self._user_links(uid, data)

    async def update_user(self, uid: str, data: Row) -> Row:
        """Remplace le profil et les droits en préservant l’identité privée."""
        old = await self._account(uid)
        identity_keys = ("email", "role", "active")
        revoke = any(old[key] != data[key] for key in identity_keys)
        await self.conn.execute(
            """UPDATE directory_users SET name = %(name)s, email = %(email)s,
               role = %(role)s, active = %(active)s, all_bases = %(all_bases)s,
               version = version + %(revoke)s WHERE id = %(id)s""",
            {**data, "id": uid, "revoke": int(revoke)},
        )
        action = "Compte modifié"
        if data["active"] != old["active"]:
            action = "Compte réactivé" if data["active"] else "Compte désactivé"
        elif data["role"] != old["role"]:
            action = "Rôle modifié"
        await _audit(self.conn, self.actor, action, data["email"])
        return await self._user_links(uid, data)

    async def delete_user(self, uid: str) -> None:
        """Supprime les fils puis le compte et ses documents par cascade."""
        account = await self._account(uid)
        await self.conn.execute(
            "DELETE FROM conversations WHERE owner = %s",
            ("user:" + uid,),
        )
        await self.conn.execute(
            "DELETE FROM directory_users WHERE id = %s",
            (uid,),
        )
        await _audit(self.conn, self.actor, "Compte supprimé", account["email"])

    async def revoke(self, uid: str) -> None:
        """Rend toutes les sessions en cours du compte inutilisables."""
        account = await self._account(uid)
        await self.conn.execute(
            "UPDATE directory_users SET version = version + 1 WHERE id = %s",
            (uid,),
        )
        await _audit(
            self.conn,
            self.actor,
            "Sessions révoquées",
            account["email"],
        )

    async def reset_password(
        self,
        uid: str,
        digest: str,
        must_change: bool,
    ) -> None:
        """Remplace l’empreinte et révoque toutes les sessions."""
        account = await self._account(uid)
        await self.conn.execute(
            """UPDATE directory_users
               SET password_hash = %s, must_change_password = %s,
                   version = version + 1 WHERE id = %s""",
            (digest, must_change, uid),
        )
        await _audit(
            self.conn,
            self.actor,
            "Mot de passe réinitialisé",
            account["email"],
        )

    async def save_group(self, data: Row, gid: str | None = None) -> Row:
        """Crée ou remplace un groupe, ses membres et ses habilitations."""
        if gid is None:
            action = "Groupe créé"
            gid = uuid.uuid4().hex
            query = """INSERT INTO directory_groups
                       (id, name, description, all_bases)
                       VALUES (
                           %(id)s, %(name)s, %(description)s, %(all_bases)s
                       )"""
        else:
            action = "Groupe modifié"
            query = """UPDATE directory_groups
                       SET name = %(name)s, description = %(description)s,
                           all_bases = %(all_bases)s WHERE id = %(id)s"""
        cur = await self.conn.execute(query, {**data, "id": gid})
        if not cur.rowcount:
            raise NotFoundError("Groupe introuvable.")
        await _links(
            self.conn,
            "directory_group_bases",
            "group_id",
            gid,
            "base_id",
            data["bases"],
        )
        await _links(
            self.conn,
            "directory_members",
            "group_id",
            gid,
            "user_id",
            data["members"],
        )
        await _audit(self.conn, self.actor, action, data["name"])
        row = await _one(self.conn, _GROUPS + " WHERE id = %s", (gid,))
        if not row:
            raise NotFoundError("Groupe introuvable.")
        return row

    async def delete_group(self, gid: str) -> None:
        """Retire le groupe et ses attributions, sans supprimer ses membres."""
        cur = await self.conn.execute(
            "DELETE FROM directory_groups WHERE id = %s RETURNING name", (gid,)
        )
        if not (row := await cur.fetchone()):
            raise NotFoundError("Groupe introuvable.")
        await _audit(self.conn, self.actor, "Groupe supprimé", row[0])
