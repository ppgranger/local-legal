"""API de l’assistant documentaire. L’interface et l’API partagent la même origine."""

import asyncio
import logging
from contextlib import asynccontextmanager
from pathlib import Path

import affaires as registry
import assistant
import auth
import config
import context as ctx
import conversations as convs
import corpus
import db
import directory
import httpx
import indexer
import personal
import runtime
import sitecrawl
import siteindex
from fastapi import FastAPI, HTTPException, Request, UploadFile
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from rag import affaire_stats, delete_affaire_points
from watcher import AffaireWatcher

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("local_legal")
watcher: AffaireWatcher | None = None
_pending: dict[str, asyncio.Task] = {}
_running: set[asyncio.Task] = set()
_creation_lock = asyncio.Lock()


def schedule(aid: str, delay: float = 0, *, refresh_site: bool = False):
    """Regrouper les imports consécutifs sans interrompre une indexation démarrée."""
    if aid in _pending:
        return

    async def work():
        await asyncio.sleep(delay)
        _pending.pop(aid, None)
        await indexer.reindex_affaire(aid, refresh_site=refresh_site)

    task = asyncio.create_task(work())
    _pending[aid] = task
    _track(task)


def _track(task: asyncio.Task) -> None:
    _running.add(task)
    task.add_done_callback(_running.discard)


@asynccontextmanager
async def lifespan(app: FastAPI):
    global watcher
    auth.validate_settings()
    Path(config.INDEX_ROOT).mkdir(exist_ok=True, parents=True)
    await db.init()
    try:
        await runtime.refresh()
        watcher = AffaireWatcher(asyncio.get_running_loop())
        sites = set()
        for base in await registry.list_affaires():
            if not corpus.available(base["path"]):
                continue
            if base.get("site_url"):
                sites.add(base["id"])
            else:
                watcher.watch(base["id"], base["path"])
                schedule(base["id"])
        repairs = sites.intersection(await siteindex.pending_rebuilds()) if sites else set()
        for aid in repairs:
            indexer.set_status(aid, state="indexing", error=None)
        if repairs or config.WEB_SITES_ENABLED:
            _track(asyncio.create_task(indexer.watch_sites(repairs)))
        yield
    finally:
        if watcher:
            await asyncio.to_thread(watcher.close)
            watcher = None
        for task in _running:
            task.cancel()
        await asyncio.gather(*_running, return_exceptions=True)
        _pending.clear()
        await db.pool.close()


app = FastAPI(title="Public AI", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
app.middleware("http")(auth.protect)
app.include_router(auth.router)
app.include_router(assistant.router)
app.include_router(directory.router)
app.include_router(personal.router)


@app.exception_handler(RequestValidationError)
async def validation_error(request: Request, exc: RequestValidationError):
    # FastAPI inclut habituellement les valeurs rejetées, parfois le corps entier.
    if request.url.path.startswith(("/admin/", "/session", "/me/password")):
        return JSONResponse({"detail": "Vérifiez les champs saisis et leur format."}, 422)
    return await request_validation_exception_handler(request, exc)


# Déclarer HEAD avant le montage de l’interface à la racine. Sans route
# explicite, les sondes HEAD aboutissent au gestionnaire de fichiers statiques.
@app.head("/health")
@app.get("/health")
async def health():
    return {"status": "ok"}


@app.head("/health/ready")
@app.get("/health/ready")
async def ready():
    info = await runtime.readiness()
    return JSONResponse(info, 200 if info["status"] == "ok" else 503)


@app.get("/status")
async def status():
    info = await runtime.readiness()
    return {
        **config.PROFILE,
        **info,
        "verify_enabled": config.VERIFY_ENABLED,
        "web_search_enabled": config.WEB_SEARCH_ENABLED,
        "web_sites_enabled": config.WEB_SITES_ENABLED,
        "max_upload_mb": config.MAX_UPLOAD_MB,
        "root": config.INDEX_ROOT,
    }


class CreateBase(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    path: str | None = Field(default=None, max_length=4096)
    site_url: str | None = Field(default=None, min_length=1, max_length=2048)


class ContextRequest(BaseModel):
    content: str = Field(max_length=50000)


class ConversationCreate(BaseModel):
    title: str | None = None
    grounding: list[str] | None = Field(default=None, max_length=100)


async def get_base(aid: str) -> dict:
    item = await registry.get_affaire(aid)
    if not item:
        raise HTTPException(404, "Base introuvable.")
    if not corpus.available(item.get("path")):
        raise HTTPException(409, "Dossier absent ou hors de la racine documentaire.")
    return item


@app.get("/affaires")
async def get_affaires(request: Request):
    out = []
    visible = [a for a in await registry.list_affaires() if request.state.user.allows(a["id"])]
    totals = await affaire_stats([a["id"] for a in visible])
    for item in visible:
        path = item["path"]
        exists = corpus.available(path)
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
                "has_context": exists and ctx.context_path(path).is_file(),
                "indexing": indexer.get_status(item["id"]),
            }
        )
    return {"affaires": out}


@app.post("/affaires", status_code=201)
async def create_affaire(req: CreateBase):
    name = req.name.strip()
    if not name or "\0" in name:
        raise HTTPException(400, "Le nom de la base est obligatoire.")
    site = None
    if req.site_url is not None:
        if not config.WEB_SITES_ENABLED:
            raise HTTPException(403, "L’import de sites est désactivé sur ce serveur.")
        if req.path is not None:
            raise HTTPException(400, "Choisissez un site ou un dossier.")
        try:
            site = sitecrawl.normalize_url(req.site_url.strip())
        except ValueError as exc:
            raise HTTPException(
                400, "Indiquez une URL HTTPS publique sans identifiants ni paramètres."
            ) from exc
    async with _creation_lock:
        bases = await registry.list_affaires()
        if any(b["name"].casefold() == name.casefold() for b in bases):
            raise HTTPException(409, "Ce nom est déjà utilisé.")
        raw = (req.path or "").strip()
        try:
            path = corpus.folder(raw) if raw else corpus.create_folder()
        except (OSError, ValueError, RuntimeError) as exc:
            raise HTTPException(
                400,
                "Dossier inaccessible. Vérifiez le chemin sous la racine documentaire et les droits.",
            ) from exc
        for item in bases:
            if not corpus.available(item["path"]):
                continue
            existing = corpus.folder(item["path"])
            if path.is_relative_to(existing) or existing.is_relative_to(path):
                if not raw:
                    path.rmdir()
                raise HTTPException(
                    409, "Ce dossier recoupe une base existante. Choisissez des dossiers distincts."
                )
        base = await registry.create_affaire(
            name, path=str(path), **({"site_url": site} if site else {})
        )
    if watcher and not site:
        watcher.watch(base["id"], str(path))
    if site:
        # Le planificateur peut avoir vu la nouvelle base dès la validation SQL.
        if indexer.get_status(base["id"])["state"] == "idle":
            indexer.queue_site(base["id"])
            schedule(base["id"], refresh_site=True)
    else:
        schedule(base["id"])
    return base


@app.post("/affaires/{aid}/rescan")
async def rescan(aid: str, force: bool = False):
    base = await get_base(aid)
    if base.get("site_url"):
        if not config.WEB_SITES_ENABLED:
            raise HTTPException(403, "La synchronisation des sites est désactivée.")
        if indexer.get_status(aid).get("state") in {"crawling", "indexing"}:
            raise HTTPException(409, "La synchronisation est déjà en cours.")
        indexer.queue_site(aid)
        schedule(aid, refresh_site=True)
        return JSONResponse({"status": "pending"}, status_code=202)
    result = await indexer.reindex_affaire(aid, force=force)
    if "error" in result:
        raise HTTPException(503, result["error"])
    return result


def _inventory(path: str, state: dict) -> list:
    docs = []
    for name, mtime in sorted(indexer._scan(path).items()):
        try:
            size = corpus.document(path, name).stat().st_size
        except (OSError, ValueError):
            continue
        docs.append({"name": name, "size": size, "indexed": state.get(name) == mtime})
    return docs


@app.get("/affaires/{aid}/documents")
async def documents(aid: str):
    base = await get_base(aid)
    if base.get("site_url"):
        return {"documents": await siteindex.documents(aid)}
    state = await registry.load_index_state(aid)
    return {"documents": await asyncio.to_thread(_inventory, base["path"], state)}


@app.post("/affaires/{aid}/documents", status_code=202)
async def upload(aid: str, file: UploadFile):
    base = await get_base(aid)
    if base.get("site_url"):
        raise HTTPException(409, "Utilisez une base de fichiers pour cet import.")
    if not file.size:
        raise HTTPException(400, "Le document est vide.")
    if file.size > config.MAX_UPLOAD_MB * 1024**2:
        raise HTTPException(413, f"Limite par document : {config.MAX_UPLOAD_MB} Mo.")
    try:
        await asyncio.to_thread(corpus.save_upload, base["path"], file.filename or "", file.file)
    except FileExistsError as exc:
        raise HTTPException(
            409, "Un fichier de ce nom existe déjà. Renommez-le avant l’import."
        ) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except OSError as exc:
        raise HTTPException(
            409, "Écriture impossible. Vérifiez l’espace libre et les droits sur le dossier."
        ) from exc
    schedule(aid, delay=0.5)
    return {"name": file.filename, "status": "pending"}


@app.get("/affaires/{aid}/file")
async def get_file(aid: str, rel: str):
    base = await get_base(aid)
    if base.get("site_url"):
        raise HTTPException(404, "Ouvrez la page originale depuis les sources.")
    try:
        target = corpus.document(base["path"], rel)
    except (ValueError, OSError) as exc:
        raise HTTPException(404, "Document introuvable.") from exc
    disposition = "inline" if target.suffix.lower() == ".pdf" else "attachment"
    return FileResponse(target, filename=target.name, content_disposition_type=disposition)


@app.delete("/affaires/{aid}")
async def delete_affaire(aid: str):
    base = await registry.get_affaire(aid)
    if not base:
        raise HTTPException(404, "Base introuvable.")
    lock = indexer._reindex_lock(aid)
    if base.get("site_url") and lock.locked():
        raise HTTPException(409, "Attendez la fin de la synchronisation pour supprimer ce site.")
    if watcher:
        watcher.unwatch(aid)
    async with lock:
        await delete_affaire_points(aid)
        await registry.delete_affaire(aid)
    return {"deleted": aid}


@app.get("/affaires/{aid}/context")
async def get_context(aid: str):
    base = await get_base(aid)
    return {"content": ctx.read_context(base["path"])}


@app.put("/affaires/{aid}/context")
async def put_context(aid: str, req: ContextRequest):
    base = await get_base(aid)
    try:
        ctx.write_context(base["path"], req.content)
    except (ValueError, OSError) as exc:
        raise HTTPException(409, "Écriture de la note impossible.") from exc
    return {"saved": True}


@app.post("/affaires/{aid}/context/regenerate")
async def regenerate_context(aid: str):
    base = await get_base(aid)
    # Réutiliser les extraits déjà indexés pour éviter un second OCR.
    async with db.pool.connection() as conn:
        cur = await conn.execute(
            "SELECT DISTINCT ON (source) source, text FROM chunks WHERE affaire = %s "
            "ORDER BY source, id LIMIT 50",
            (aid,),
        )
        parts = [f"### {name}\n{text}" for name, text in await cur.fetchall()]
    if not parts:
        raise HTTPException(400, "Aucun document indexé à résumer.")
    try:
        content = await ctx.generate_context(base["name"], base["path"], "\n\n".join(parts))
    except (ValueError, OSError, KeyError, httpx.HTTPError) as exc:
        raise HTTPException(
            503, "Génération impossible. Vérifiez le modèle et les droits d’écriture."
        ) from exc
    return {"content": content}


@app.get("/conversations")
async def get_conversations(request: Request):
    items = await convs.list_conversations(owner=request.state.user.owner)
    ids = {aid for item in items for aid in item["grounding"]}
    allowed = await assistant.available_bases(request, ids)
    return {"conversations": [item for item in items if set(item["grounding"]).issubset(allowed)]}


@app.post("/conversations")
async def create_conversation(request: Request, req: ConversationCreate):
    await assistant.selection(request, req.grounding or [])
    conversation = await convs.create_conversation(
        req.title or "Nouvelle conversation",
        owner=request.state.user.owner,
        grounding=req.grounding,
        user_id=request.state.user.user_id,
    )
    if not conversation:
        raise HTTPException(401, "Compte indisponible.")
    return conversation


@app.get("/conversations/{cid}")
async def get_conversation(request: Request, cid: str):
    c = await convs.get_conversation(cid, owner=request.state.user.owner)
    if not c:
        raise HTTPException(404, "Conversation introuvable.")
    await assistant.selection(request, c["grounding"], c)
    return c


@app.put("/conversations/{cid}")
async def update_conversation(request: Request, cid: str, req: ConversationCreate):
    previous = await get_conversation(request, cid)
    grounding = previous["grounding"] if req.grounding is None else req.grounding
    if req.grounding is not None:
        await assistant.selection(request, grounding, previous)
    c = await convs.save_conversation(
        cid, title=req.title, grounding=grounding, owner=request.state.user.owner
    )
    if not c:
        raise HTTPException(409, "La conversation a changé. Rechargez votre historique.")
    return c


@app.delete("/conversations/{cid}")
async def delete_conversation(request: Request, cid: str):
    await get_conversation(request, cid)
    if not await convs.delete_conversation(cid, owner=request.state.user.owner):
        raise HTTPException(404, "Conversation introuvable.")
    return {"deleted": cid}


class NoCacheStaticFiles(StaticFiles):
    async def get_response(self, path, scope):
        resp = await super().get_response(path, scope)
        resp.headers["Cache-Control"] = "no-cache"
        return resp


app.mount(
    "/",
    NoCacheStaticFiles(directory=Path(__file__).parent / "frontend", html=True),
    name="frontend",
)
