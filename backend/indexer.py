"""
Indexation / resynchronisation d'une affaire à partir de son dossier surveillé.

reindex_affaire() compare l'état sur disque à l'état déjà indexé (mtimes) et ne
traite que les différences : fichiers nouveaux ou modifiés → (ré)indexés,
fichiers disparus → retirés de la base. Idempotent, appelable au démarrage, à la
demande, ou par le watcher à chaque changement de fichier.
"""

import asyncio
import logging
import os
import threading
from pathlib import Path

import affaires as registry
import context as ctx
from extract import SUPPORTED, extract_pages, extract_text
from rag import delete_source, index_document

log = logging.getLogger(__name__)

# fichiers/dossiers à ne jamais indexer
_IGNORED_NAMES = {registry.CONTEXT_FILENAME}
_IGNORED_DIRS = {".git", ".local-legal", "__pycache__", ".obsidian"}

# --- suivi d'état d'indexation (en mémoire, par affaire) --------------------
_STATUS: dict[str, dict] = {}
_STATUS_LOCK = threading.Lock()

# Un verrou par affaire : sérialise les réindexations concurrentes (démarrage,
# watcher, rescan manuel) pour la même affaire → jamais deux passes en course.
_REINDEX_LOCKS: dict[str, asyncio.Lock] = {}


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


def _read_and_extract(path: str, rel: str, progress=None) -> str | None:
    """Lecture + extraction texte (PDF/OCR/DOCX) — opération SYNCHRONE et
    potentiellement lourde (OCR). À exécuter dans un thread pour ne jamais
    bloquer la boucle asyncio du backend."""
    data = (Path(path) / rel).read_bytes()
    return extract_text(rel, data, progress=progress)


def _read_and_extract_pages(path: str, rel: str, progress=None):
    """Comme _read_and_extract mais renvoie (texte, offsets_de_page) pour tracer
    la page d'origine de chaque chunk (citations cliquables)."""
    data = (Path(path) / rel).read_bytes()
    return extract_pages(rel, data, progress=progress)


def _scan(affaire_path: str) -> dict[str, float]:
    """Chemins relatifs -> mtime des fichiers pris en charge du dossier."""
    root = Path(affaire_path)
    found: dict[str, float] = {}
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in _IGNORED_DIRS and not d.startswith(".")]
        for name in filenames:
            if name in _IGNORED_NAMES or name.startswith(".") or name.endswith("~"):
                continue
            if Path(name).suffix.lower() not in SUPPORTED:
                continue
            full = Path(dirpath) / name
            rel = str(full.relative_to(root))
            try:
                found[rel] = full.stat().st_mtime
            except OSError:
                pass
    return found


async def reindex_affaire(affaire_id: str, force: bool = False) -> dict:
    """Resynchronise une affaire. Sérialisé par un verrou par affaire pour
    éviter deux passes concurrentes (démarrage / watcher / rescan). `force`
    re-traite tous les fichiers (ex. après un changement de découpage). Retourne
    un petit rapport."""
    async with _reindex_lock(affaire_id):
        return await _reindex_affaire(affaire_id, force=force)


async def _reindex_affaire(affaire_id: str, force: bool = False) -> dict:
    affaire = await registry.get_affaire(affaire_id)
    if not affaire or not affaire.get("path"):
        return {"error": "affaire ou chemin introuvable"}
    path = affaire["path"]
    if not os.path.isdir(path):
        return {"error": f"dossier introuvable : {path}"}

    current = _scan(path)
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
            if rel in previous and mtime <= previous[rel]
        }
    )

    # textes extraits, mémorisés pour ne pas ré-OCR-iser lors de la génération de
    # la note de contexte (l'OCR est l'opération la plus coûteuse).
    extracted: dict[str, str] = {}

    # fichiers à (ré)indexer (tous si force, sinon nouveaux ou modifiés)
    if force:
        todo = list(current.keys())
    else:
        todo = [
            rel
            for rel, mtime in current.items()
            if not (rel in previous and mtime <= previous[rel])
        ]
    set_status(affaire_id, state="indexing", total=len(todo), done=0, file=None, ocr=None)

    for i, rel in enumerate(todo):
        set_status(affaire_id, done=i, file=rel, ocr=None)

        # callback de progression OCR (met à jour le statut page par page)
        def _ocr_progress(page, tot, _rel=rel):
            set_status(affaire_id, file=_rel, ocr={"page": page, "total": tot})

        try:
            # OCR/extraction dans un thread → ne bloque pas la boucle asyncio
            extracted_res = await asyncio.to_thread(
                _read_and_extract_pages, path, rel, _ocr_progress
            )
        except Exception as e:
            log.warning("extraction échouée %s : %s (sera réessayé)", rel, e)
            failed.append(rel)
            continue
        if not extracted_res or not extracted_res[0].strip():
            log.info("aucun texte extrait de %s (sera réessayé)", rel)
            failed.append(rel)
            continue
        text, page_offsets = extracted_res
        n = await index_document(
            text, source=rel, affaire=affaire_id, page_offsets=page_offsets, replace=True
        )
        extracted[rel] = text
        new_state[rel] = current[rel]  # marqué indexé UNIQUEMENT en cas de succès
        (updated if rel in previous else added).append({"source": rel, "chunks": n})

    set_status(affaire_id, done=len(todo), file=None, ocr=None)

    # disparus
    for rel in list(previous.keys()):
        if rel not in current:
            await delete_source(affaire_id, rel)
            removed.append(rel)

    await registry.save_index_state(affaire_id, new_state)

    # note de contexte : générée uniquement si absente (on ne réécrit pas les
    # modifications de l'avocat). Réutilise les textes déjà extraits.
    generated_context = False
    if new_state and not os.path.exists(ctx.context_path(path)):
        set_status(affaire_id, state="context", file=None, ocr=None)
        corpus_parts = []
        for rel in list(new_state.keys())[:50]:
            t = extracted.get(rel)
            if t is None:  # fichier déjà indexé lors d'une passe précédente
                try:
                    t = await asyncio.to_thread(_read_and_extract, path, rel) or ""
                except Exception:
                    t = ""
            if t.strip():
                corpus_parts.append(f"### {rel}\n{t[:4000]}")
        if corpus_parts:
            try:
                await ctx.generate_context(affaire["name"], path, "\n\n".join(corpus_parts))
                generated_context = True
            except Exception as e:
                log.warning("génération contexte échouée : %s", e)

    set_status(affaire_id, state="done", file=None, ocr=None)
    return {
        "added": added,
        "updated": updated,
        "removed": removed,
        "failed": failed,
        "context_generated": generated_context,
    }
