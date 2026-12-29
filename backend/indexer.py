"""Indexation des dossiers surveillés et des copies locales de sites.

Pour les fichiers, reindex_affaire() compare les chemins et dates de révision
avec le dernier état enregistré. Il retire les passages des fichiers disparus
et traite les ajouts et modifications. Pour les sites, la reconstruction de
l’index local et le téléchargement des pages sont deux opérations distinctes.
"""

import asyncio
import datetime
import logging
import os
import pathlib
import threading
import time

import affaires as registry
import catalog
import config
import corpus
import extract
import rag
import sitecrawl
import siteindex

type Report = dict[str, object]

# Chaque opération sur les passages est indépendante des fichiers sources.
index_document = rag.index_document
delete_source = rag.delete_source

log = logging.getLogger(__name__)

# fichiers/dossiers à ne jamais indexer
_IGNORED_NAMES = {registry.CONTEXT_FILENAME}
_IGNORED_DIRS = {".git", ".local-legal", "__pycache__", ".obsidian"}

# --- suivi d'état d'indexation (en mémoire, par affaire) --------------------
_STATUS: dict[str, dict[str, object]] = {}
_STATUS_LOCK = threading.Lock()

# Un verrou par base évite deux indexations simultanées au démarrage,
# lors d’une modification de fichier ou à la demande d’un administrateur.
_REINDEX_LOCKS: dict[str, asyncio.Lock] = {}
# Le parcours d’un site ne doit pas bloquer les imports de fichiers.
_INDEX_SLOT = asyncio.Semaphore(1)
_SITE_SLOT = asyncio.Semaphore(1)
_SITE_RETRY_AT: dict[str, float] = {}
_SITE_RETRY_SECONDS = 3600
_SITE_POLL_SECONDS = 300


def reindex_lock(affaire_id: str) -> asyncio.Lock:
    """Partage le verrou d’une base avec les opérations administratives."""
    lock = _REINDEX_LOCKS.get(affaire_id)
    if lock is None:
        lock = _REINDEX_LOCKS[affaire_id] = asyncio.Lock()
    return lock


def set_status(affaire_id: str, **kw: object) -> None:
    """Publie les seuls champs d’avancement modifiés par le traitement."""
    with _STATUS_LOCK:
        _STATUS.setdefault(affaire_id, {}).update(kw)


def get_status(affaire_id: str) -> dict[str, object]:
    """Renvoie un instantané de l’avancement pour la base demandée."""
    with _STATUS_LOCK:
        return dict(_STATUS.get(affaire_id, {"state": "idle"}))


def queue_site(affaire_id: str) -> None:
    """Signale une synchronisation en attente du créneau réseau."""
    set_status(
        affaire_id,
        state="crawling",
        error=None,
        failed=[],
        file=None,
        ocr=None,
        total=0,
        done=0,
    )


def site_due(base: catalog.Base) -> bool:
    """Détermine l’échéance depuis la dernière publication complète."""
    if not config.WEB_SITES_ENABLED or not base.get("site_url"):
        return False
    last = base.get("site_synced_at")
    yesterday = datetime.datetime.now(datetime.UTC) - datetime.timedelta(days=1)
    return not last or datetime.datetime.fromisoformat(last) <= yesterday


def _can_sync(base: catalog.Base | None) -> bool:
    if not base or not site_due(base):
        return False
    aid = base["id"]
    if not aid:
        return False
    return (
        time.monotonic() >= _SITE_RETRY_AT.get(aid, 0)
        and get_status(aid)["state"] not in {"crawling", "indexing"}
        and corpus.available(base["path"])
    )


async def sync_due_sites() -> None:
    """Synchronise les sites dont l’échéance est atteinte."""
    for base in await registry.list_affaires():
        if _can_sync(base):
            await reindex_affaire(base["id"], refresh_site=True, daily=True)


async def watch_sites(repairs: set[str]) -> None:
    """Restaure les copies hors ligne puis surveille les échéances."""
    for aid in sorted(repairs):
        await reindex_affaire(aid)
    while config.WEB_SITES_ENABLED:
        try:
            await sync_due_sites()
        except Exception:
            log.exception("Impossible de vérifier les échéances des sites.")
        await asyncio.sleep(_SITE_POLL_SECONDS)


def _read_and_extract_pages(
    path: str, rel: str, progress: extract.Progress | None = None
) -> extract.Document | None:
    """Renvoie le texte et les positions de début des pages."""
    data = corpus.document(path, rel).read_bytes()
    return extract.extract_pages(rel, data, progress=progress)


def scan(affaire_path: str) -> dict[str, float]:
    """Associe chaque chemin relatif admissible à sa date de modification."""
    root = corpus.folder(affaire_path)
    found: dict[str, float] = {}
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [
            d
            for d in dirnames
            if d not in _IGNORED_DIRS and not d.startswith(".")
        ]
        for name in filenames:
            if (
                name in _IGNORED_NAMES
                or name.startswith(".")
                or name.endswith("~")
            ):
                continue
            if not corpus.supported(name):
                continue
            full = pathlib.Path(dirpath) / name
            rel = str(full.relative_to(root))
            try:
                if not full.is_symlink() and full.is_file():
                    found[rel] = full.stat().st_mtime
            except OSError:
                pass
    return found


async def reindex_affaire(
    affaire_id: str,
    force: bool = False,
    refresh_site: bool = False,
    *,
    daily: bool = False,
) -> Report:
    """Sérialise les demandes de synchronisation pour une même base.

    La passe quotidienne revérifie son échéance après avoir acquis le verrou.

    Args:
        affaire_id: Identifiant de la base sélectionnée.
        force: Impose un recalcul des passages même sans modification.
        refresh_site: Autorise la lecture réseau pour une copie de site.
        daily: Conditionne le traitement à l’échéance quotidienne.

    Returns:
        Bilan par source, message d’erreur ou bilan vide si la base est à jour.
    """
    async with reindex_lock(affaire_id):
        try:
            # Un import manuel a pu se terminer depuis la lecture du registre.
            affaire = await registry.get_affaire(affaire_id)
            if daily:
                if not _can_sync(affaire):
                    return {}
                queue_site(affaire_id)
            slot = (
                _SITE_SLOT
                if affaire and affaire.get("site_url")
                else _INDEX_SLOT
            )
            async with slot:
                result = await _reindex_affaire(
                    affaire_id, affaire, force=force, refresh_site=refresh_site
                )
            if refresh_site:
                _SITE_RETRY_AT.pop(affaire_id, None)
            return result
        except asyncio.CancelledError:
            set_status(affaire_id, state="idle", file=None, ocr=None)
            raise
        except sitecrawl.SiteError as exc:
            error = str(exc)
        except Exception:
            log.exception("Échec de synchronisation de la base %s", affaire_id)
            error = "Échec de synchronisation, consultez le journal du serveur."
        if refresh_site:
            _SITE_RETRY_AT[affaire_id] = time.monotonic() + _SITE_RETRY_SECONDS
        set_status(affaire_id, state="error", error=error, file=None, ocr=None)
        return {"error": error}


async def _reindex_affaire(
    affaire_id: str,
    affaire: catalog.Base | None,
    force: bool = False,
    refresh_site: bool = False,
) -> Report:
    site = affaire.get("site_url") if affaire else None
    if site:
        report = await siteindex.sync(
            affaire_id,
            site,
            refresh=refresh_site,
            force=force,
            status=set_status,
        )
        return dict(report)
    path = affaire.get("path") if affaire else None
    if not path:
        return {"error": "affaire ou chemin introuvable"}
    if not corpus.available(path):
        set_status(affaire_id, state="error")
        return {"error": f"dossier introuvable : {path}"}

    current = await asyncio.to_thread(scan, path)
    previous = await registry.load_index_state(affaire_id)
    return await _sync_files(affaire_id, path, current, previous, force)


async def _index_file(affaire_id: str, path: str, rel: str) -> int:
    """Extrait la pièce hors de la boucle réseau puis remplace ses passages."""

    def progress(page: int, total: int) -> None:
        set_status(affaire_id, file=rel, ocr={"page": page, "total": total})

    if (
        corpus.document(path, rel).stat().st_size
        > config.MAX_UPLOAD_MB * 1024**2
    ):
        raise ValueError("Document trop volumineux")
    document = await asyncio.to_thread(
        _read_and_extract_pages, path, rel, progress
    )
    if not document or not document[0].strip():
        raise ValueError("Document sans texte exploitable")
    text, page_offsets = document
    return await index_document(
        text.replace("\0", " "),
        source=rel,
        affaire=affaire_id,
        page_offsets=page_offsets,
        replace=True,
    )


async def _sync_files(
    affaire_id: str,
    path: str,
    current: dict[str, float],
    previous: dict[str, float],
    force: bool,
) -> Report:
    """Applique les changements et mémorise uniquement les versions indexées."""
    added: list[dict[str, str | int]] = []
    updated: list[dict[str, str | int]] = []
    failed: list[str] = []
    new_state = {
        rel: mtime
        for rel, mtime in current.items()
        if not force and previous.get(rel) == mtime
    }
    todo = [rel for rel in current if rel not in new_state]
    set_status(
        affaire_id,
        state="indexing",
        failed=[],
        total=len(todo),
        done=0,
        file=None,
        ocr=None,
    )
    for i, rel in enumerate(todo):
        set_status(affaire_id, done=i, file=rel, ocr=None)
        try:
            count = await _index_file(affaire_id, path, rel)
        except Exception as exc:
            log.warning(
                "Échec d’indexation de %s (%s)", rel, type(exc).__name__
            )
            failed.append(rel)
            if previous.get(rel) == current[rel]:
                new_state[rel] = previous[rel]
            elif rel in previous:
                # Ne jamais répondre à partir de la version obsolète.
                await delete_source(affaire_id, rel)
            continue
        new_state[rel] = current[rel]
        changes = updated if rel in previous else added
        changes.append({"source": rel, "chunks": count})
    set_status(affaire_id, done=len(todo), file=None, ocr=None)

    removed = [rel for rel in previous if rel not in current]
    for rel in removed:
        await delete_source(affaire_id, rel)
    await registry.save_index_state(affaire_id, new_state)
    set_status(affaire_id, state="done", failed=failed, file=None, ocr=None)
    return {
        "added": added,
        "updated": updated,
        "removed": removed,
        "failed": failed,
    }
