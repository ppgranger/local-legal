"""Gestion des originaux personnels et des copies destinées aux fils."""

import contextlib
import dataclasses
import uuid
from collections.abc import Callable

import chat_types
import personal_store


class SessionExpiredError(Exception):
    """Le compte n’est plus disponible après la lecture du document."""


class QuotaExceededError(Exception):
    """L’ajout dépasserait la taille ou le nombre de documents autorisés."""


class DuplicateNameError(Exception):
    """Le compte possède déjà un document du même nom."""


@dataclasses.dataclass
class Library:
    """Réunit la règle de quota et les opérations sur les documents privés."""

    connect: Callable[
        [], contextlib.AbstractAsyncContextManager[personal_store.Connection]
    ]
    max_documents: int = 200
    quota_bytes: int = 500 * 1024**2

    async def inventory(self, uid: str) -> list[personal_store.Summary]:
        """Liste les métadonnées des documents du titulaire."""
        async with self.connect() as conn:
            return await personal_store.inventory(conn, uid)

    async def add(
        self,
        uid: str,
        version: int,
        doc: chat_types.Attachment,
        original: bytes,
    ) -> personal_store.Summary:
        """Vérifie le quota et enregistre le fichier sous le même verrou.

        Args:
            uid: Compte qui dépose le fichier.
            version: Version de la session avant le traitement du document.
            doc: Texte et métadonnées extraits avant la transaction.
            original: Octets du fichier déposé.

        Returns:
            La fiche du nouveau document.

        Raises:
            SessionExpiredError: Compte supprimé ou session révoquée.
            QuotaExceededError: Volume ou nombre de documents dépassé.
            DuplicateNameError: Un original de ce nom existe déjà.
        """
        async with self.connect() as conn:
            usage = await personal_store.lock_usage(conn, uid, version)
            if usage is None:
                raise SessionExpiredError
            count, total = usage
            if count >= self.max_documents or (
                total + len(original) > self.quota_bytes
            ):
                raise QuotaExceededError
            item = await personal_store.insert(conn, uid, doc, original)
            if item is None:
                raise DuplicateNameError
            return item

    async def original(self, uid: str, doc_id: str) -> tuple[str, bytes] | None:
        """Charge les octets uniquement pour le titulaire."""
        async with self.connect() as conn:
            return await personal_store.original(conn, uid, doc_id)

    async def delete(self, uid: str, doc_id: str) -> bool:
        """Supprime l’original sans affecter les copies dans les fils."""
        async with self.connect() as conn:
            return await personal_store.delete(conn, uid, doc_id)

    async def copy_for_chat(
        self, owner: str, doc_id: str
    ) -> chat_types.Attachment | None:
        """Fournit au fil une copie privée avec son propre identifiant."""
        async with self.connect() as conn:
            doc = await personal_store.text_for_chat(conn, owner, doc_id)
        if not doc:
            return None
        return {
            "id": uuid.uuid4().hex,
            "name": doc["name"],
            "size": doc["size"],
            "text": doc["text"],
            "offsets": doc["offsets"],
        }
