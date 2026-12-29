"""Gestion des bases et de leurs dossiers, indépendante du transport HTTP."""

import asyncio
import pathlib
from typing import Protocol, TypedDict, TypeGuard

import corpus


class _Details(TypedDict):
    id: str
    name: str
    created_at: str | None
    site_url: str | None
    site_synced_at: str | None


class Base(_Details):
    """Entrée du registre qui peut encore être dépourvue de dossier."""

    path: str | None


class AvailableBase(_Details):
    """Base dont le dossier existe dans la racine documentaire."""

    path: str


def available(base: Base) -> TypeGuard[AvailableBase]:
    """Contrôle le dossier avant de transmettre son chemin à un service."""
    path = base.get("path")
    return path is not None and corpus.available(path)


class Registry(Protocol):
    """Opérations nécessaires à la gestion des bases."""

    async def list_affaires(self) -> list[Base]:
        """Énumère les bases gérées."""
        ...

    async def get_affaire(self, affaire_id: str) -> Base | None:
        """Retrouve une base si elle existe."""
        ...

    async def load_index_state(self, affaire_id: str) -> dict[str, float]:
        """Retrouve les dates des fichiers traités."""
        ...

    async def context_samples(self, aid: str) -> list[str]:
        """Prélève les extraits destinés à la note de contexte."""
        ...

    async def create_affaire(
        self, name: str, path: str | None = None, *, site_url: str | None = None
    ) -> Base:
        """Enregistre le dossier et l’éventuel site associé."""
        ...

    async def delete_affaire(self, affaire_id: str) -> None:
        """Retire une base du registre."""
        ...


class Subscriptions(Protocol):
    """Abonnements aux changements d’une base."""

    def register(self, base: Base) -> None:
        """Débute la surveillance d’une nouvelle base."""
        ...

    def unregister(self, aid: str) -> None:
        """Met fin à la surveillance de la base."""
        ...


class ConflictError(Exception):
    """Un nom ou un emplacement de base entre en conflit avec le registre."""


def _reserve_folder(raw: str, bases: list[Base]) -> pathlib.Path:
    """Vérifie que chaque document dépend d’une seule base."""
    path = corpus.folder(raw) if raw else corpus.create_folder()
    for item in bases:
        if not available(item):
            continue
        existing = corpus.folder(item["path"])
        if path.is_relative_to(existing) or existing.is_relative_to(path):
            if not raw:
                path.rmdir()
            raise ConflictError(
                "Ce dossier recoupe une base existante. "
                "Choisissez des dossiers distincts."
            )
    return path


class Catalog:
    """Coordonne l’enregistrement des bases et leur surveillance."""

    def __init__(
        self, registry: Registry, subscriptions: Subscriptions
    ) -> None:
        """Associe un registre de bases et son observateur."""
        self._registry = registry
        self._subscriptions = subscriptions
        self._creation_lock = asyncio.Lock()

    async def list_bases(self) -> list[Base]:
        """Retourne les bases connues, y compris les dossiers indisponibles."""
        return await self._registry.list_affaires()

    async def find(self, aid: str) -> Base | None:
        """Lit le registre même si le dossier n’est plus disponible."""
        return await self._registry.get_affaire(aid)

    async def load_index_state(self, aid: str) -> dict[str, float]:
        """Donne les dates à comparer à l’inventaire du dossier."""
        return await self._registry.load_index_state(aid)

    async def context_samples(self, aid: str) -> list[str]:
        """Donne les extraits déjà indexés pour éviter un second OCR."""
        return await self._registry.context_samples(aid)

    async def create(
        self, name: str, path: str | None, site: str | None
    ) -> Base:
        """Réserve un nom et un dossier, puis active leur surveillance.

        Args:
            name: Nom affiché dans la liste des bases.
            path: Dossier existant ou valeur vide pour un nouveau dossier.
            site: Adresse normalisée du site à synchroniser, le cas échéant.

        Returns:
            La base telle qu’elle a été inscrite dans le registre.

        Raises:
            ConflictError: Nom déjà pris ou dossiers qui se recouvrent.
            ValueError: Dossier situé hors de la racine documentaire.
            OSError: Impossible de préparer le dossier.
        """
        async with self._creation_lock:
            bases = await self.list_bases()
            if any(b["name"].casefold() == name.casefold() for b in bases):
                raise ConflictError("Ce nom est déjà utilisé.")
            folder = _reserve_folder((path or "").strip(), bases)
            options = {"site_url": site} if site else {}
            base = await self._registry.create_affaire(
                name, path=str(folder), **options
            )
        self._subscriptions.register(base)
        return base

    async def remove(self, aid: str) -> None:
        """Retire l’abonnement et la base sans supprimer les fichiers."""
        self._subscriptions.unregister(aid)
        await self._registry.delete_affaire(aid)
