"""API des bases, des originaux partagés et des notes de contexte."""

import asyncio
from typing import Annotated, Literal

import fastapi
import httpx
import pydantic
from fastapi import responses

import catalog
import config
import context
import corpus
import indexer
import indexing_jobs
import rag
import sitecrawl
import siteindex

router = fastapi.APIRouter()


def _catalog(request: fastapi.Request) -> catalog.Catalog:
    registry: catalog.Catalog = request.app.state.catalog
    return registry


def _jobs(request: fastapi.Request) -> indexing_jobs.IndexingJobs:
    jobs: indexing_jobs.IndexingJobs = request.app.state.jobs
    return jobs


Catalog = Annotated[catalog.Catalog, fastapi.Depends(_catalog)]
Jobs = Annotated[indexing_jobs.IndexingJobs, fastapi.Depends(_jobs)]


class CreateBase(pydantic.BaseModel):
    """Décrit le dossier ou le site à référencer."""

    name: str = pydantic.Field(min_length=1, max_length=120)
    path: str | None = pydantic.Field(default=None, max_length=4096)
    site_url: str | None = pydantic.Field(
        default=None, min_length=1, max_length=2048
    )


class ContextRequest(pydantic.BaseModel):
    """Note rédigée par l’administrateur."""

    content: str = pydantic.Field(max_length=50000)


async def get_base(aid: str, registry: Catalog) -> catalog.AvailableBase:
    """Contrôle la présence du dossier d’une base visible."""
    item = await registry.find(aid)
    if not item:
        raise fastapi.HTTPException(404, "Base introuvable.")
    if not catalog.available(item):
        raise fastapi.HTTPException(
            409, "Dossier absent ou hors de la racine documentaire."
        )
    return item


@router.get("/affaires")
async def get_affaires(
    request: fastapi.Request, registry: Catalog
) -> dict[str, list[dict[str, object]]]:
    """Masque les chemins et les bases inaccessibles aux lecteurs."""
    out: list[dict[str, object]] = []
    visible = [
        a
        for a in await registry.list_bases()
        if request.state.user.allows(a["id"])
    ]
    totals = await rag.affaire_stats([a["id"] for a in visible])
    for item in visible:
        path = item["path"]
        exists = path is not None and corpus.available(path)
        if not exists and request.state.user.role != "admin":
            continue
        empty = {"documents": 0, "chunks": 0}
        stats = totals.get(item["id"], empty) if exists else empty
        out.append(
            {
                **item,
                **stats,
                "path": path if request.state.user.role == "admin" else None,
                "path_exists": exists,
                "has_context": exists
                and path is not None
                and context.context_path(path).is_file(),
                "indexing": indexer.get_status(item["id"]),
            }
        )
    return {"affaires": out}


@router.post("/affaires", status_code=201)
async def create_affaire(
    req: CreateBase, registry: Catalog
) -> dict[str, object]:
    """Crée une base locale ou programme la copie d’un site public."""
    name = req.name.strip()
    if not name or "\0" in name:
        raise fastapi.HTTPException(400, "Le nom de la base est obligatoire.")
    site = None
    if req.site_url is not None:
        if not config.WEB_SITES_ENABLED:
            raise fastapi.HTTPException(
                403, "L’import de sites est désactivé sur ce serveur."
            )
        if req.path is not None:
            raise fastapi.HTTPException(
                400, "Choisissez un site ou un dossier."
            )
        try:
            site = sitecrawl.normalize_url(req.site_url.strip())
        except ValueError as exc:
            raise fastapi.HTTPException(
                400,
                "Indiquez une URL HTTPS publique sans "
                "identifiants ni paramètres.",
            ) from exc
    try:
        return dict(await registry.create(name, req.path, site))
    except catalog.ConflictError as exc:
        raise fastapi.HTTPException(409, str(exc)) from exc
    except (OSError, ValueError, RuntimeError) as exc:
        raise fastapi.HTTPException(
            400,
            "Dossier inaccessible. Vérifiez le chemin sous la racine "
            "documentaire et les droits.",
        ) from exc


@router.post("/affaires/{aid}/rescan", response_model=None)
async def rescan(
    aid: str, registry: Catalog, jobs: Jobs, force: bool = False
) -> indexer.Report | responses.JSONResponse:
    """Relance l’indexation des fichiers ou la copie du site."""
    base = await get_base(aid, registry)
    if base.get("site_url"):
        if not config.WEB_SITES_ENABLED:
            raise fastapi.HTTPException(
                403, "La synchronisation des sites est désactivée."
            )
        if indexer.get_status(aid).get("state") in {"crawling", "indexing"}:
            raise fastapi.HTTPException(
                409, "La synchronisation est déjà en cours."
            )
        indexer.queue_site(aid)
        jobs.schedule(aid, refresh_site=True)
        return responses.JSONResponse({"status": "pending"}, status_code=202)
    result = await indexer.reindex_affaire(aid, force=force)
    if "error" in result:
        raise fastapi.HTTPException(503, result["error"])
    return result


type _Document = dict[str, str | int | bool]


def _inventory(path: str, state: dict[str, float]) -> list[_Document]:
    docs: list[_Document] = []
    for name, mtime in sorted(indexer.scan(path).items()):
        try:
            size = corpus.document(path, name).stat().st_size
        except (OSError, ValueError):
            continue
        docs.append(
            {"name": name, "size": size, "indexed": state.get(name) == mtime}
        )
    return docs


@router.get("/affaires/{aid}/documents")
async def documents(aid: str, registry: Catalog) -> dict[str, list[_Document]]:
    """Liste les fichiers indexés ou les pages copiées."""
    base = await get_base(aid, registry)
    if base.get("site_url"):
        return {"documents": await siteindex.documents(aid)}
    state = await registry.load_index_state(aid)
    return {
        "documents": await asyncio.to_thread(_inventory, base["path"], state)
    }


@router.post("/affaires/{aid}/documents", status_code=202)
async def upload(
    aid: str, file: fastapi.UploadFile, registry: Catalog, jobs: Jobs
) -> dict[str, str | None]:
    """Dépose un fichier puis planifie la mise à jour de la base."""
    base = await get_base(aid, registry)
    if base.get("site_url"):
        raise fastapi.HTTPException(
            409, "Utilisez une base de fichiers pour cet import."
        )
    if not file.size:
        raise fastapi.HTTPException(400, "Le document est vide.")
    if file.size > config.MAX_UPLOAD_MB * 1024**2:
        raise fastapi.HTTPException(
            413, f"Limite par document : {config.MAX_UPLOAD_MB} Mo."
        )
    try:
        await asyncio.to_thread(
            corpus.save_upload, base["path"], file.filename or "", file.file
        )
    except FileExistsError as exc:
        raise fastapi.HTTPException(
            409, "Un fichier de ce nom existe déjà. Renommez-le avant l’import."
        ) from exc
    except ValueError as exc:
        raise fastapi.HTTPException(400, str(exc)) from exc
    except OSError as exc:
        raise fastapi.HTTPException(
            409,
            "Écriture impossible. Vérifiez l’espace "
            "libre et les droits sur le dossier.",
        ) from exc
    jobs.schedule(aid, delay=0.5)
    return {"name": file.filename, "status": "pending"}


@router.get("/affaires/{aid}/file")
async def get_file(
    aid: str, rel: str, registry: Catalog
) -> responses.FileResponse:
    """Transmet un original sans exposer son chemin absolu."""
    base = await get_base(aid, registry)
    if base.get("site_url"):
        raise fastapi.HTTPException(
            404, "Ouvrez la page originale depuis les sources."
        )
    try:
        target = corpus.document(base["path"], rel)
    except (ValueError, OSError) as exc:
        raise fastapi.HTTPException(404, "Document introuvable.") from exc
    disposition: Literal["inline", "attachment"] = (
        "inline" if target.suffix.lower() == ".pdf" else "attachment"
    )
    return responses.FileResponse(
        target, filename=target.name, content_disposition_type=disposition
    )


@router.delete("/affaires/{aid}")
async def delete_affaire(aid: str, registry: Catalog) -> dict[str, str]:
    """Retire la base sans interrompre une copie de site."""
    base = await registry.find(aid)
    if not base:
        raise fastapi.HTTPException(404, "Base introuvable.")
    lock = indexer.reindex_lock(aid)
    if base.get("site_url") and lock.locked():
        raise fastapi.HTTPException(
            409, "Attendez la fin de la synchronisation pour supprimer ce site."
        )
    async with lock:
        await rag.delete_affaire_points(aid)
        await registry.remove(aid)
    return {"deleted": aid}


@router.get("/affaires/{aid}/context")
async def get_context(aid: str, registry: Catalog) -> dict[str, str]:
    """Lit la note de contexte de la base."""
    base = await get_base(aid, registry)
    return {"content": context.read_context(base["path"])}


@router.put("/affaires/{aid}/context")
async def put_context(
    aid: str, req: ContextRequest, registry: Catalog
) -> dict[str, bool]:
    """Enregistre une note rédigée par l’administrateur."""
    base = await get_base(aid, registry)
    try:
        context.write_context(base["path"], req.content)
    except (ValueError, OSError) as exc:
        raise fastapi.HTTPException(
            409, "Écriture de la note impossible."
        ) from exc
    return {"saved": True}


@router.post("/affaires/{aid}/context/regenerate")
async def regenerate_context(aid: str, registry: Catalog) -> dict[str, str]:
    """Propose une note à partir des passages déjà indexés."""
    base = await get_base(aid, registry)
    parts = await registry.context_samples(aid)
    if not parts:
        raise fastapi.HTTPException(400, "Aucun document indexé à résumer.")
    try:
        content = await context.generate_context(
            base["name"], base["path"], "\n\n".join(parts)
        )
    except (ValueError, OSError, KeyError, httpx.HTTPError) as exc:
        raise fastapi.HTTPException(
            503,
            "Génération impossible. Vérifiez le "
            "modèle et les droits d’écriture.",
        ) from exc
    return {"content": content}
