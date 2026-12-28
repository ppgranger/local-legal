"""Surveillance des dossiers documentaires avec watchdog.

Le mode `native` utilise les événements du système. Dans Docker, le mode
`polling` compare le contenu des dossiers toutes les WATCH_POLL_INTERVAL
secondes pour détecter aussi les modifications effectuées sur l’hôte.
Après deux secondes sans nouvel événement pour une base, le processus
planifie sa synchronisation sur la boucle asyncio du serveur. L’actualisation
quotidienne des sites est gérée séparément par indexer.watch_sites."""

import asyncio
import logging
import os
import threading
import time

import affaires as registry
import config
from indexer import reindex_affaire
from watchdog.events import FileSystemEventHandler
from watchdog.observers import Observer
from watchdog.observers.polling import PollingObserver

log = logging.getLogger(__name__)

_DEBOUNCE_S = 2.0  # délai de regroupement des événements par base
_WATCH_MODE = config.WATCH_MODE
_POLL_INTERVAL = config.WATCH_POLL_INTERVAL


class _Handler(FileSystemEventHandler):
    def __init__(self, affaire_id: str, notify):
        self.affaire_id = affaire_id
        self.notify = notify

    def on_any_event(self, event):
        if event.is_directory or event.event_type in {"opened", "closed_no_write"}:
            return
        name = os.path.basename(getattr(event, "dest_path", "") or event.src_path)
        if name == registry.CONTEXT_FILENAME or name.startswith(".") or name.endswith("~"):
            return  # ignore le fichier mémoire + fichiers cachés/temporaires
        self.notify(self.affaire_id)


class AffaireWatcher:
    def __init__(self, loop: asyncio.AbstractEventLoop):
        self._loop = loop
        if _WATCH_MODE == "polling":
            self._observer = PollingObserver(timeout=_POLL_INTERVAL)
        else:
            self._observer = Observer()
        self._watches: dict[str, object] = {}
        self._pending: dict[str, float] = {}
        self._lock = threading.Lock()
        self._stop = False
        self._observer.start()
        threading.Thread(target=self._debounce_loop, daemon=True).start()

    def close(self):
        self._stop = True
        self._observer.stop()
        self._observer.join(timeout=3)

    def watch(self, affaire_id: str, path: str) -> None:
        if not path or not os.path.isdir(path):
            return
        with self._lock:
            if affaire_id in self._watches:
                self._observer.unschedule(self._watches[affaire_id])
            self._watches[affaire_id] = self._observer.schedule(
                _Handler(affaire_id, self._notify), path, recursive=True
            )

    def unwatch(self, affaire_id: str) -> None:
        with self._lock:
            w = self._watches.pop(affaire_id, None)
            if w:
                self._observer.unschedule(w)
            self._pending.pop(affaire_id, None)

    def _notify(self, affaire_id: str) -> None:
        with self._lock:
            self._pending[affaire_id] = time.time()

    def _debounce_loop(self) -> None:
        while not self._stop:
            time.sleep(0.5)
            now = time.time()
            due = []
            with self._lock:
                for aid, t in list(self._pending.items()):
                    if now - t >= _DEBOUNCE_S:
                        due.append(aid)
                        del self._pending[aid]
            for aid in due:
                try:
                    fut = asyncio.run_coroutine_threadsafe(reindex_affaire(aid), self._loop)
                    report = fut.result(timeout=600)
                    log.info("Resynchronisation %s, %d échecs", aid, len(report.get("failed", [])))
                except Exception as e:
                    log.warning("resync %s échouée : %s", aid, e)
