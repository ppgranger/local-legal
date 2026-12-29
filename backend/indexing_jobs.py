"""Coordination des tâches d’indexation d’une instance du serveur."""

import asyncio
from collections.abc import Coroutine

import catalog
import config
import indexer
import siteindex
import watcher


class IndexingJobs:
    """Regroupe les demandes en attente et suit les travaux en cours."""

    def __init__(self) -> None:
        """Prépare un planificateur sans démarrer de tâche."""
        self.watcher: watcher.AffaireWatcher | None = None
        self._running: set[asyncio.Task[None]] = set()
        self._pending: set[str] = set()

    @property
    def busy(self) -> bool:
        """Indique si une indexation est programmée ou en cours."""
        return bool(self._running or self._pending)

    def _track(self, work: Coroutine[object, object, None]) -> None:
        task = asyncio.create_task(work)
        self._running.add(task)
        task.add_done_callback(self._running.discard)

    def schedule(
        self, aid: str, delay: float = 0, *, refresh_site: bool = False
    ) -> None:
        """Regroupe les dépôts successifs avant de lancer l’indexation."""
        if aid in self._pending:
            return

        async def work() -> None:
            await asyncio.sleep(delay)
            self._pending.discard(aid)
            await indexer.reindex_affaire(aid, refresh_site=refresh_site)

        self._pending.add(aid)
        self._track(work())

    def register(self, base: catalog.Base | catalog.AvailableBase) -> None:
        """Suit un nouveau dossier ou programme la copie initiale du site."""
        aid = base["id"]
        if base.get("site_url"):
            if indexer.get_status(aid)["state"] == "idle":
                indexer.queue_site(aid)
                self.schedule(aid, refresh_site=True)
            return
        if self.watcher and base["path"] is not None:
            self.watcher.watch(aid, base["path"])
        self.schedule(aid)

    def unregister(self, aid: str) -> None:
        """Retire un dossier de la surveillance avant suppression."""
        if self.watcher:
            self.watcher.unwatch(aid)

    async def start(self, bases: list[catalog.Base]) -> None:
        """Reprend les dossiers disponibles et les copies locales inachevées."""
        self.watcher = watcher.AffaireWatcher(asyncio.get_running_loop())
        sites = set()
        for base in bases:
            if not catalog.available(base):
                continue
            if base.get("site_url"):
                sites.add(base["id"])
            else:
                self.register(base)
        repairs = sites & await siteindex.pending_rebuilds() if sites else set()
        for aid in repairs:
            indexer.set_status(aid, state="indexing", error=None)
        if repairs or config.WEB_SITES_ENABLED:
            self._track(indexer.watch_sites(repairs))

    async def close(self) -> None:
        """Arrête les observateurs puis attend l’annulation de chaque tâche."""
        try:
            if self.watcher:
                await asyncio.to_thread(self.watcher.close)
        finally:
            self.watcher = None
            tasks = tuple(self._running)
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            self._running.clear()
            self._pending.clear()
