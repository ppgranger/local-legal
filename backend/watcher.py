"""Surveillance des dossiers documentaires avec watchdog.

Le mode `native` utilise les événements du système. Dans Docker, le mode
`polling` compare le contenu des dossiers toutes les WATCH_POLL_INTERVAL
secondes pour détecter aussi les modifications effectuées sur l’hôte.
Après deux secondes sans nouvel événement pour une base, le processus
planifie sa synchronisation sur la boucle asyncio du serveur. L’actualisation
quotidienne des sites est gérée séparément par indexer.watch_sites.
"""

import asyncio
import logging
import os
import threading
import time
from collections.abc import Callable, Coroutine

from watchdog import events
from watchdog import observers
from watchdog.observers import api
from watchdog.observers import polling

import affaires as registry
import config
import indexer

log = logging.getLogger(__name__)

_DEBOUNCE_S = 2.0  # délai de regroupement des événements par base
_WATCH_MODE = config.WATCH_MODE
_POLL_INTERVAL = config.WATCH_POLL_INTERVAL


class _Handler(events.FileSystemEventHandler):
    def __init__(self, affaire_id: str, notify: Callable[[str], None]) -> None:
        self.affaire_id = affaire_id
        self.notify = notify

    def on_any_event(self, event: events.FileSystemEvent) -> None:
        if event.is_directory or event.event_type in {
            "opened",
            "closed_no_write",
        }:
            return
        name = os.path.basename(os.fsdecode(event.dest_path or event.src_path))
        if (
            name == registry.CONTEXT_FILENAME
            or name.startswith(".")
            or name.endswith("~")
        ):
            return  # ignore le fichier mémoire + fichiers cachés/temporaires
        self.notify(self.affaire_id)


class AffaireWatcher:
    """Regroupe les événements par base avant de planifier une indexation."""

    def __init__(
        self,
        loop: asyncio.AbstractEventLoop,
        *,
        synchronize: Callable[
            [str], Coroutine[object, object, indexer.Report]
        ] = indexer.reindex_affaire,
    ) -> None:
        """Transmet les travaux à la boucle du serveur."""
        self._synchronize = synchronize
        self._loop = loop
        self._observer: api.BaseObserver
        if _WATCH_MODE == "polling":
            self._observer = polling.PollingObserver(timeout=_POLL_INTERVAL)
        else:
            self._observer = observers.Observer()
        self._watches: dict[str, api.ObservedWatch] = {}
        self._pending: dict[str, float] = {}
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._observer.start()
        threading.Thread(target=self._debounce_loop, daemon=True).start()

    def close(self) -> None:
        """Arrête la surveillance et empêche les nouvelles synchronisations."""
        self._stop.set()
        self._observer.stop()
        self._observer.join(timeout=3)

    def watch(self, affaire_id: str, path: str) -> None:
        """Ajoute un dossier ou remplace le chemin déjà observé."""
        if not path or not os.path.isdir(path):
            return
        with self._lock:
            if affaire_id in self._watches:
                self._observer.unschedule(self._watches[affaire_id])
            self._watches[affaire_id] = self._observer.schedule(
                _Handler(affaire_id, self._notify), path, recursive=True
            )

    def unwatch(self, affaire_id: str) -> None:
        """Retire le dossier et ses événements en attente."""
        with self._lock:
            w = self._watches.pop(affaire_id, None)
            if w:
                self._observer.unschedule(w)
            self._pending.pop(affaire_id, None)

    def _notify(self, affaire_id: str) -> None:
        with self._lock:
            self._pending[affaire_id] = time.monotonic()

    def _debounce_loop(self) -> None:
        while not self._stop.wait(0.5):
            now = time.monotonic()
            due = []
            with self._lock:
                for aid, t in list(self._pending.items()):
                    if now - t >= _DEBOUNCE_S:
                        due.append(aid)
                        del self._pending[aid]
            for aid in due:
                try:
                    fut = asyncio.run_coroutine_threadsafe(
                        self._synchronize(aid), self._loop
                    )
                    report = fut.result(timeout=600)
                    failures = report.get("failed")
                    log.info(
                        "Resynchronisation %s, %d échecs",
                        aid,
                        len(failures) if isinstance(failures, list) else 0,
                    )
                except Exception as e:
                    log.warning("resync %s échouée : %s", aid, e)
