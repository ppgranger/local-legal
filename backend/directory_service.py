"""Transactions de consultation et d’administration de l’annuaire."""

import contextlib
import dataclasses
from collections.abc import AsyncIterator, Callable

from psycopg import errors

import directory_store
import sessions


class RevokedError(Exception):
    """L’administrateur a perdu sa session avant l’écriture."""


class ConflictError(Exception):
    """Le nom du groupe ou l’adresse du compte est déjà utilisé."""


class InvalidAccessError(Exception):
    """Une habilitation ne peut pas être enregistrée dans le registre."""


@dataclasses.dataclass(frozen=True)
class Directory:
    """Ouvre une seule transaction par lecture ou modification de droits."""

    connect: Callable[
        [], contextlib.AbstractAsyncContextManager[directory_store.Connection]
    ]

    async def users(self) -> list[directory_store.Row]:
        """Liste les comptes et leurs accès directs."""
        async with self.connect() as conn:
            return await directory_store.users(conn)

    async def groups(self) -> list[directory_store.Row]:
        """Liste les groupes avec leurs membres et leurs accès."""
        async with self.connect() as conn:
            return await directory_store.groups(conn)

    async def events(self) -> list[directory_store.Row]:
        """Renvoie les dernières actions enregistrées."""
        async with self.connect() as conn:
            return await directory_store.events(conn)

    @contextlib.asynccontextmanager
    async def edit(
        self, actor: sessions.Identity
    ) -> AsyncIterator[directory_store.Editor]:
        """Vérifie la session puis lie l’écriture et le journal.

        Args:
            actor: Identité de l’administrateur à l’origine du changement.

        Yields:
            Un éditeur valable pendant la transaction.

        Raises:
            RevokedError: Le compte ou le rôle d’administration a changé.
            ConflictError: L’adresse ou le nom du groupe est pris.
            InvalidAccessError: Un compte, une base ou un groupe est absent.
        """
        try:
            async with self.connect() as conn:
                name = actor.email or "Clé d’administration"
                editor = directory_store.Editor(conn, name)
                if actor.role != "admin" or not await editor.lock_admin(
                    actor.user_id, actor.version
                ):
                    raise RevokedError
                yield editor
        except errors.UniqueViolation as error:
            if error.diag.constraint_name == "directory_group_name":
                detail = "Un groupe porte déjà ce nom."
            else:
                detail = "Cette adresse électronique est déjà utilisée."
            raise ConflictError(detail) from error
        except errors.ForeignKeyViolation as error:
            raise InvalidAccessError from error
