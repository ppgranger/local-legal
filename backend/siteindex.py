"""Synchronisation incrémentale des sites et reconstruction hors ligne."""

import contextlib
import dataclasses
import json
import tempfile
from collections.abc import AsyncIterator
from typing import IO, Protocol, TypedDict

import config
import site_html
import site_store
import sitecrawl

# Points de lecture utilisés par les routes et par la recherche documentaire.
documents = site_store.documents
candidates = site_store.candidates
pending_rebuilds = site_store.pending_rebuilds


class _Status(Protocol):
    def __call__(self, affaire_id: str, **fields: object) -> None: ...


class _PageTransaction(Protocol):
    """Opérations à appliquer sur la même version d’une base."""

    async def read(self, url: str) -> site_html.Document: ...
    async def write(self, page: site_html.Document) -> int: ...
    async def publish(self, removed: list[str]) -> None: ...


class _Storage(Protocol):
    """Accès au catalogue local, sans dépendance au pilote SQL."""

    async def inventory(self, aid: str) -> dict[str, str | None]: ...
    async def first_copy(self, aid: str) -> bool: ...
    def transaction(
        self, aid: str
    ) -> contextlib.AbstractAsyncContextManager[_PageTransaction]: ...


class Report(TypedDict):
    """Bilan des passages créés ou mis à jour et des sources retirées."""

    added: list[dict[str, str | int]]
    updated: list[dict[str, str | int]]
    removed: list[str]
    failed: list[str]


@dataclasses.dataclass
class _Sync:
    """Suit une passe de synchronisation sans partager d’état entre bases."""

    aid: str
    force: bool
    status: _Status
    store: _Storage
    report: Report
    cached: dict[str, str | None] = dataclasses.field(default_factory=dict)
    seen: set[str] = dataclasses.field(default_factory=set)
    changed: int = 0

    async def _write(
        self, transaction: _PageTransaction, page: site_html.Document
    ) -> None:
        count = await transaction.write(page)
        url = page["url"]
        changes = (
            self.report["updated"]
            if url in self.cached
            else self.report["added"]
        )
        changes.append({"source": url, "chunks": count})

    async def rebuild(self) -> None:
        self.cached = await self.store.inventory(self.aid)
        if not self.cached:
            raise sitecrawl.SiteError(
                "Aucune copie locale. Lancez une synchronisation du site."
            )
        todo = [
            url
            for url, digest in self.cached.items()
            if self.force or not digest
        ]
        self.status(
            self.aid,
            state="indexing",
            error=None,
            failed=[],
            total=len(todo),
            done=0,
            file=None,
            ocr=None,
        )
        for i, url in enumerate(todo):
            async with self.store.transaction(self.aid) as transaction:
                page = await transaction.read(url)
                self.status(self.aid, done=i, file=page["title"])
                await self._write(transaction, page)
        self.status(self.aid, state="done", done=len(todo), file=None)

    async def collect(
        self, pages: AsyncIterator[site_html.Document], pending: IO[str]
    ) -> None:
        """Prépare les changements sans immobiliser de connexion SQL."""
        initial = False
        async for raw in pages:
            if not self.seen:
                self.cached = await self.store.inventory(self.aid)
                initial = await self.store.first_copy(self.aid)
            page = site_store.normalized(raw)
            url = page["url"]
            if url in self.seen:
                continue
            digest = site_store.fingerprint(page)
            if self.force or self.cached.get(url) != digest:
                if initial:
                    async with self.store.transaction(self.aid) as transaction:
                        await self._write(transaction, page)
                else:
                    pending.write(json.dumps(page, ensure_ascii=False) + "\n")
                    self.changed += 1
            self.seen.add(url)
            self.status(self.aid, done=len(self.seen), file=page["title"])
        if not self.seen:
            raise sitecrawl.SiteError(
                "Aucune page exploitable. Vérifiez l’adresse du site."
            )

    async def publish(self, pending: IO[str]) -> None:
        """Publie en bloc les mises à jour, les retraits et la date."""
        async with self.store.transaction(self.aid) as transaction:
            if self.changed:
                self.status(
                    self.aid,
                    state="indexing",
                    total=self.changed,
                    done=0,
                    file=None,
                )
                pending.seek(0)
                for i, line in enumerate(pending):
                    page = json.loads(line)
                    self.status(self.aid, done=i, file=page["title"])
                    await self._write(transaction, page)
            removed = sorted(self.cached.keys() - self.seen)
            await transaction.publish(removed)
            self.report["removed"] = removed
        count = len(self.seen)
        self.status(self.aid, state="done", done=count, total=count, file=None)


async def sync(
    aid: str,
    site_url: str,
    *,
    refresh: bool,
    force: bool,
    status: _Status,
    store: _Storage = site_store,
) -> Report:
    """Synchronise une copie de site ou reconstruit uniquement l’index.

    Args:
        aid: Base documentaire propriétaire de la copie.
        site_url: Racine de la rubrique publique à parcourir.
        refresh: Autorise la collecte de nouvelles pages via le réseau.
        force: Impose un recalcul même pour les pages inchangées.
        status: Destinataire des notifications d’avancement.
        store: Catalogue de la copie locale et fournisseur de transactions.

    Returns:
        Bilan des ajouts, mises à jour et suppressions de pages.

    Raises:
        sitecrawl.SiteError: Aucune copie disponible ou parcours interdit.
    """
    operation = _Sync(
        aid,
        force,
        status,
        store,
        {"added": [], "updated": [], "removed": [], "failed": []},
    )
    if not refresh:
        await operation.rebuild()
        return operation.report
    if not config.WEB_SITES_ENABLED:
        raise sitecrawl.SiteError(
            "La synchronisation des sites est désactivée."
        )
    status(
        aid,
        state="crawling",
        error=None,
        failed=[],
        file=None,
        ocr=None,
        total=0,
        done=0,
    )
    with tempfile.SpooledTemporaryFile(
        max_size=4 * 1024**2, mode="w+t", encoding="utf-8"
    ) as pending:
        async with contextlib.aclosing(
            sitecrawl.iter_site_pages(site_url)
        ) as pages:
            await operation.collect(pages, pending)
        await operation.publish(pending)
    return operation.report
