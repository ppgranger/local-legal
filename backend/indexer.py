"""Indexation des dossiers surveillés et des copies locales de sites.

Pour les fichiers, reindex_affaire() compare les chemins et dates de modification
avec le dernier état enregistré. Il retire les passages des fichiers disparus
et traite les ajouts et modifications. Pour les sites, la reconstruction de
l’index local et le téléchargement des pages sont deux opérations distinctes."""

import asyncio
import logging
import os
import threading
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import affaires as registry
import config
import corpus
import sitecrawl
import siteindex
from extract import extract_pages
from rag import delete_source, index_document

log = logging.getLogger(__name__)

# fichiers/dossiers à ne jamais indexer
_IGNORED_NAMES = {registry.CONTEXT_FILENAME}
_IGNORED_DIRS = {".git", ".local-legal", "__pycache__", ".obsidian"}

# --- suivi d'état d'indexation (en mémoire, par affaire) --------------------
_STATUS: dict[str, dict] = {}
_STATUS_LOCK = threading.Lock()

# Un verrou par base évite deux indexations simultanées au démarrage,
# lors d’une modification de fichier ou à la demande d’un administrateur.
_REINDEX_LOCKS: dict[str, asyncio.Lock] = {}
# Un parcours réseau de plusieurs heures ne doit pas bloquer les imports de fichiers.
_INDEX_SLOT = asyncio.Semaphore(1)
_SITE_SLOT = asyncio.Semaphore(1)
_SITE_RETRY_AT: dict[str, float] = {}
_SITE_RETRY_SECONDS = 3600
_SITE_POLL_SECONDS = 300


def _reindex_lock(affaire_id: str) -> asyncio.Lock:
    lock = _REINDEX_LOCKS.get(affaire_id)
    if lock is None:
        lock = _REINDEX_LOCKS[affaire_id] = asyncio.Lock()
    return lock


def set_status(affaire_id: str, **kw) -> None:
    with _STATUS_LOCK:
        _STATUS.setdefault(affaire_id, {}).update(kw)


def get_status(affaire_id: str) -> dict:
    with _STATUS_LOCK:
        return dict(_STATUS.get(affaire_id, {"state": "idle"}))


def queue_site(affaire_id: str) -> None:
    set_status(
        affaire_id, state="crawling", error=None, failed=[], file=None, ocr=None, total=0, done=0
    )


def site_due(base: dict) -> bool:
    """La dernière publication complète en base fait foi, même après un redémarrage."""
    if not config.WEB_SITES_ENABLED or not base.get("site_url"):
        return False
    last = base.get("site_synced_at")
    return not last or datetime.fromisoformat(last) <= datetime.now(UTC) - timedelta(days=1)


def _can_sync(base: dict | None) -> bool:
    if not base or not site_due(base):
        return False
    aid = base["id"]
    return (
        time.monotonic() >= _SITE_RETRY_AT.get(aid, 0)
        and get_status(aid)["state"] not in {"crawling", "indexing"}
        and corpus.available(base["path"])
    )


async def sync_due_sites() -> None:
    for base in await registry.list_affaires():
        if _can_sync(base):
            await reindex_affaire(base["id"], refresh_site=True, daily=True)


async def watch_sites(repairs: set[str]) -> None:
    """Restaurer les copies sans réseau, puis rattraper les échéances quotidiennes."""
    for aid in sorted(repairs):
        await reindex_affaire(aid)
    while config.WEB_SITES_ENABLED:
        try:
            await sync_due_sites()
        except Exception:
            log.exception("Impossible de vérifier les échéances des sites.")
        await asyncio.sleep(_SITE_POLL_SECONDS)


def _read_and_extract_pages(path: str, rel: str, progress=None):
    """Renvoie le texte et les positions de début des pages pour les citations."""
    data = corpus.document(path, rel).read_bytes()
    return extract_pages(rel, data, progress=progress)


def _scan(affaire_path: str) -> dict[str, float]:
    """Associe à chaque fichier admissible son chemin relatif et sa date de modification."""
    root = corpus.folder(affaire_path)
    found: dict[str, float] = {}
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in _IGNORED_DIRS and not d.startswith(".")]
        for name in filenames:
            if name in _IGNORED_NAMES or name.startswith(".") or name.endswith("~"):
                continue
            if not corpus.supported(name):
                continue
            full = Path(dirpath) / name
            rel = str(full.relative_to(root))
            try:
                if not full.is_symlink() and full.is_file():
                    found[rel] = full.stat().st_mtime
            except OSError:
                pass
    return found


async def reindex_affaire(
    affaire_id: str, force: bool = False, refresh_site: bool = False, *, daily: bool = False
) -> dict:
    """Sérialise les demandes de synchronisation pour une même base.

    `force` impose la relecture des sources locales. Seul `refresh_site` permet
    de consulter le site distant. Une passe quotidienne revérifie son échéance
    après l’acquisition du verrou.
    """
    async with _reindex_lock(affaire_id):
        try:
            # Un import manuel a pu se terminer depuis la lecture du registre.
            affaire = await registry.get_affaire(affaire_id)
            if daily:
                if not _can_sync(affaire):
                    return {}
                queue_site(affaire_id)
            slot = _SITE_SLOT if affaire and affaire.get("site_url") else _INDEX_SLOT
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
    affaire_id: str, affaire: dict | None, force: bool = False, refresh_site: bool = False
) -> dict:
    if affaire and affaire.get("site_url"):
        return await siteindex.sync(
            affaire_id, affaire["site_url"], refresh=refresh_site, force=force, status=set_status
        )
    if not affaire or not affaire.get("path"):
        return {"error": "affaire ou chemin introuvable"}
    path = affaire["path"]
    if not corpus.available(path):
        set_status(affaire_id, state="error")
        return {"error": f"dossier introuvable : {path}"}

    current = await asyncio.to_thread(_scan, path)
    previous = await registry.load_index_state(affaire_id)

    added, updated, removed, failed = [], [], [], []

    # État à persister : on repart des fichiers déjà indexés ET encore présents
    # et inchangés (leur mtime reste valable). Les fichiers (ré)indexés dans cette
    # passe ne seront ajoutés QUE s'ils produisent effectivement des chunks — un
    # échec d'extraction/OCR les laisse hors de l'état, donc ils seront réessayés.
    # En mode `force`, on repart de zéro : tout est re-traité.
    new_state: dict[str, float] = (
        {}
        if force
        else {
            rel: previous[rel]
            for rel, mtime in current.items()
            if rel in previous and mtime == previous[rel]
        }
    )

    # fichiers à (ré)indexer (tous si force, sinon nouveaux ou modifiés)
    if force:
        todo = list(current.keys())
    else:
        todo = [
            rel
            for rel, mtime in current.items()
            if not (rel in previous and mtime == previous[rel])
        ]
    set_status(
        affaire_id, state="indexing", failed=[], total=len(todo), done=0, file=None, ocr=None
    )

    for i, rel in enumerate(todo):
        set_status(affaire_id, done=i, file=rel, ocr=None)

        # callback de progression OCR (met à jour le statut page par page)
        def _ocr_progress(page, tot, _rel=rel):
            set_status(affaire_id, file=_rel, ocr={"page": page, "total": tot})

        try:
            # OCR/extraction dans un thread → ne bloque pas la boucle asyncio
            if corpus.document(path, rel).stat().st_size > config.MAX_UPLOAD_MB * 1024**2:
                raise ValueError("Document trop volumineux")
            extracted_res = await asyncio.to_thread(
                _read_and_extract_pages, path, rel, _ocr_progress
            )
            if not extracted_res or not extracted_res[0].strip():
                raise ValueError("Document sans texte exploitable")
            text, page_offsets = extracted_res
            n = await index_document(
                text.replace("\0", " "),
                source=rel,
                affaire=affaire_id,
                page_offsets=page_offsets,
                replace=True,
            )
        except Exception as exc:
            log.warning("Échec d’indexation de %s (%s)", rel, type(exc).__name__)
            failed.append(rel)
            if previous.get(rel) == current[rel]:
                new_state[rel] = previous[rel]
            elif rel in previous:
                # Ne jamais répondre à partir de l'ancienne version après une modification.
                await delete_source(affaire_id, rel)
            continue
        new_state[rel] = current[rel]  # marqué indexé UNIQUEMENT en cas de succès
        (updated if rel in previous else added).append({"source": rel, "chunks": n})

    set_status(affaire_id, done=len(todo), file=None, ocr=None)

    # disparus
    for rel in list(previous.keys()):
        if rel not in current:
            await delete_source(affaire_id, rel)
            removed.append(rel)

    await registry.save_index_state(affaire_id, new_state)

    set_status(affaire_id, state="done", failed=failed, file=None, ocr=None)
    return {"added": added, "updated": updated, "removed": removed, "failed": failed}
