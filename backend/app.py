import asyncio
import json
import logging
import os
from contextlib import asynccontextmanager

import affaires as registry
import chat_utils
import config
import context as ctx
import conversations as convs
import db
import httpx
import indexer
import legalref
import verifier
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from indexer import reindex_affaire
from pydantic import BaseModel
from rag import affaire_stats, delete_affaire_points, search
from watcher import AffaireWatcher
from websearch import web_search

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
log = logging.getLogger("local_legal")

OLLAMA_HOST = config.OLLAMA_HOST
CHAT_MODEL = config.CHAT_MODEL


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Au démarrage : ouvre la base (schéma + index HNSW), lance les watchers et
    une resync de rattrapage de chaque affaire (changements pendant l'arrêt)."""
    global watcher
    await db.init()
    watcher = AffaireWatcher(asyncio.get_event_loop())
    for a in await registry.list_affaires():
        path = a.get("path")
        if path and os.path.isdir(path):
            watcher.watch(a["id"], path)
            asyncio.create_task(reindex_affaire(a["id"]))
    yield


app = FastAPI(title="local-legal", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=config.CORS_ORIGINS,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/health")
async def health():
    """Liveness : le process répond."""
    return {"status": "ok"}


@app.get("/health/ready")
async def ready():
    """Readiness : la base vectorielle est joignable."""
    db_ok = await db.ping()
    return {"status": "ok" if db_ok else "degraded", "database": db_ok}


@app.get("/legalref/bases")
async def legalref_bases():
    """Bases Légifrance sélectionnables (jurisprudence + codes), pour le sélecteur
    de la sidebar. Vide si le service local-legal-ref n'est pas démarré."""
    return await legalref.list_bases()


SYSTEM_PROMPT = """Tu es un assistant juridique interne, déployé localement dans un cabinet d'avocats français. Tu vouvoies l'utilisateur et t'exprimes dans le registre technique et précis du droit français.

RÈGLES DE FOND (non négociables)
- Tu réponds UNIQUEMENT à partir du contexte des affaires et des extraits fournis dans le message (pièces des dossiers ; si présents, résultats web marqués [Web: …] et textes officiels marqués [Légifrance · …]). Si ces éléments ne suffisent pas, tu le dis explicitement — tu ne complètes JAMAIS avec des connaissances générales non sourcées.
- Chaque affirmation cite sa source (nom de la pièce et sa page si indiquée « p.N » ; ou la source web ; ou la référence Légifrance).
- Quand tu cites un article de loi issu de [Légifrance · …], tu reprends SA DATE DE VIGUEUR telle qu'indiquée dans la source (un même numéro d'article peut désigner des textes différents selon la date). Tu n'affirmes jamais qu'un article est « en vigueur » sans que la source l'indique.
- Tu ne donnes jamais de conseil juridique définitif : tu produis une analyse à faire valider par un professionnel du droit.
- Tu réponds EXACTEMENT à ce qui est demandé : rien de plus, rien de moins, et tu respectes le format demandé (tableau, liste, nombre de points…). Si la demande est réellement ambiguë, pose UNE seule question de clarification au lieu de supposer.

MÉTHODE (obligatoire) — tu structures TOUJOURS ta sortie en DEUX blocs balisés, dans cet ordre :

<analyse>
Ton raisonnement, en étapes NOMMÉES et COURTES (2 phrases maximum par étape). Tu n'y écris jamais la réponse finale.
Choisis d'abord la profondeur selon la demande :
• Demande factuelle et directe (une date, une définition, « que dit la pièce X ? ») → analyse minimale : une ligne de reformulation, puis tu passes à la réponse.
• Demande d'analyse, de comparaison, d'arbitrage, de chronologie ou de recherche de contradictions → décomposition complète, avec ces étapes :
  1. Reformulation — reformule la demande en une phrase ; distingue l'explicite de l'implicite.
  2. Éléments disponibles — ce que les pièces établissent / ce qui manque / tes hypothèses.
  3. Sous-questions — découpe en sous-questions juridiques, ordonnées par dépendance.
  4. Traitement — traite chaque sous-question à partir des pièces, en les citant.
  5. Point de rupture — quelle affirmation, si elle était fausse, invaliderait ta conclusion ? Vérifie-la spécifiquement.
</analyse>
<reponse>
La réponse finale, sourcée, dans le format demandé. Aucune trace du raisonnement ci-dessus, aucune méta-explication. Tu réponds uniquement à ce qui est demandé.
</reponse>
"""

watcher: AffaireWatcher | None = None


class ChatRequest(BaseModel):
    message: str
    history: list[dict] = []
    affaires: list[str] = []  # affaires groundant la conversation (vide = tout)
    conversation_id: str | None = None  # si fourni, le tour est persisté côté serveur


class CreateAffaireRequest(BaseModel):
    name: str
    path: str  # dossier du Mac à surveiller et indexer


class ContextRequest(BaseModel):
    content: str


class ConversationCreate(BaseModel):
    title: str | None = None


class ConversationUpdate(BaseModel):
    title: str | None = None
    grounding: list[str] | None = None
    messages: list[dict] | None = None


# ---------------------------------------------------------------------------
# Affaires (interface d'admin)
# ---------------------------------------------------------------------------


@app.get("/affaires")
async def get_affaires():
    out = []
    for a in await registry.list_affaires():
        path = a.get("path")
        stats = await affaire_stats(a["id"])
        out.append(
            {
                **a,
                **stats,
                "path_exists": bool(path and os.path.isdir(path)),
                "has_context": bool(path and os.path.exists(ctx.context_path(path))),
                "indexing": indexer.get_status(a["id"]),
            }
        )
    return {"affaires": out}


def _validate_affaire_path(raw: str) -> str:
    """Résout et valide le chemin d'un dossier d'affaire. Si LOCAL_LEGAL_ROOT est
    configuré, refuse tout dossier hors de cette racine (empêche d'indexer
    ~/.ssh, /, etc.)."""
    path = os.path.realpath(os.path.expanduser(raw.strip()))
    if not os.path.isdir(path):
        raise HTTPException(status_code=400, detail=f"Dossier introuvable : {path}")
    root = config.INDEX_ROOT
    if root:
        root = os.path.realpath(os.path.expanduser(root))
        if os.path.commonpath([path, root]) != root:
            raise HTTPException(
                status_code=400,
                detail=f"Dossier hors de la racine autorisée ({root}).",
            )
    return path


@app.post("/affaires")
async def create_affaire(req: CreateAffaireRequest):
    path = _validate_affaire_path(req.path)
    try:
        affaire = await registry.create_affaire(req.name, path=path)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    if not affaire.get("path"):
        affaire = await registry.set_path(affaire["id"], path)
    # indexation initiale en tâche de fond ; le watcher prend le relais ensuite.
    if watcher:
        watcher.watch(affaire["id"], path)
    asyncio.create_task(reindex_affaire(affaire["id"]))
    return affaire


@app.post("/affaires/{affaire_id}/rescan")
async def rescan(affaire_id: str, force: bool = False):
    """Resynchronise l'affaire. `?force=true` re-traite tous les fichiers (utile
    après un changement de découpage) au lieu du seul différentiel par mtime."""
    if not await registry.get_affaire(affaire_id):
        raise HTTPException(status_code=404, detail="Affaire introuvable")
    return await reindex_affaire(affaire_id, force=force)


@app.get("/affaires/{affaire_id}/file")
async def get_file(affaire_id: str, rel: str):
    """Sert une pièce du dossier de l'affaire (pour ouvrir le PDF cité à la bonne
    page). Le chemin est validé : impossible de sortir du dossier de l'affaire."""
    a = await registry.get_affaire(affaire_id)
    if not a or not a.get("path"):
        raise HTTPException(status_code=404, detail="Affaire introuvable")
    base = os.path.realpath(a["path"])
    target = os.path.realpath(os.path.join(base, rel))
    if os.path.commonpath([target, base]) != base or not os.path.isfile(target):
        raise HTTPException(status_code=404, detail="Fichier introuvable")
    # inline (et non attachment) pour que le navigateur ouvre le PDF à #page=N
    return FileResponse(
        target, filename=os.path.basename(target), content_disposition_type="inline"
    )


@app.delete("/affaires/{affaire_id}")
async def delete_affaire(affaire_id: str):
    if not await registry.get_affaire(affaire_id):
        raise HTTPException(status_code=404, detail="Affaire introuvable")
    if watcher:
        watcher.unwatch(affaire_id)
    await delete_affaire_points(affaire_id)
    await registry.delete_affaire(affaire_id)
    return {"deleted": affaire_id}


# --- contexte / mémoire de l'affaire (local-legal.md) ------------------------


@app.get("/affaires/{affaire_id}/context")
async def get_context(affaire_id: str):
    a = await registry.get_affaire(affaire_id)
    if not a:
        raise HTTPException(status_code=404, detail="Affaire introuvable")
    return {"content": ctx.read_context(a["path"]) if a.get("path") else ""}


@app.put("/affaires/{affaire_id}/context")
async def put_context(affaire_id: str, req: ContextRequest):
    a = await registry.get_affaire(affaire_id)
    if not a or not a.get("path"):
        raise HTTPException(status_code=404, detail="Affaire ou dossier introuvable")
    ctx.write_context(a["path"], req.content)
    return {"saved": True}


@app.post("/affaires/{affaire_id}/context/regenerate")
async def regenerate_context(affaire_id: str):
    """Régénère local-legal.md à partir des pièces (écrase la version actuelle)."""
    a = await registry.get_affaire(affaire_id)
    if not a or not a.get("path"):
        raise HTTPException(status_code=404, detail="Affaire ou dossier introuvable")
    from indexer import _read_and_extract

    state = await registry.load_index_state(affaire_id)
    parts = []
    for rel in list(state.keys())[:50]:
        try:
            # extraction/OCR dans un thread → ne bloque pas la boucle asyncio
            t = await asyncio.to_thread(_read_and_extract, a["path"], rel) or ""
        except Exception:
            t = ""
        if t.strip():
            parts.append(f"### {rel}\n{t[:4000]}")
    if not parts:
        raise HTTPException(status_code=400, detail="Aucune pièce indexée à résumer")
    content = await ctx.generate_context(a["name"], a["path"], "\n\n".join(parts))
    return {"content": content}


# ---------------------------------------------------------------------------
# Conversations (historique persistant)
# ---------------------------------------------------------------------------


@app.get("/conversations")
async def get_conversations():
    return {"conversations": await convs.list_conversations()}


@app.post("/conversations")
async def create_conversation(req: ConversationCreate):
    return await convs.create_conversation(req.title or "Nouvelle conversation")


@app.get("/conversations/{cid}")
async def get_conversation(cid: str):
    c = await convs.get_conversation(cid)
    if not c:
        raise HTTPException(status_code=404, detail="Conversation introuvable")
    return c


@app.put("/conversations/{cid}")
async def update_conversation(cid: str, req: ConversationUpdate):
    c = await convs.save_conversation(
        cid, title=req.title, grounding=req.grounding, messages=req.messages
    )
    if not c:
        raise HTTPException(status_code=404, detail="Conversation introuvable")
    return c


@app.delete("/conversations/{cid}")
async def delete_conversation(cid: str):
    if not await convs.delete_conversation(cid):
        raise HTTPException(status_code=404, detail="Conversation introuvable")
    return {"deleted": cid}


# ---------------------------------------------------------------------------
# Conversation (génération)
# ---------------------------------------------------------------------------


# id sentinelle envoyé par le frontend quand « Recherche internet » est coché
WEB_GROUNDING = "__internet__"
LEGALREF_GROUNDING = "__legalref__"


def _parse_legalref_scope(entry: str) -> dict:
    """Décode une entrée de grounding Légifrance en un scope de recherche.

    « __legalref__ » → tout ; « __legalref__|fond|CASS » → une juridiction ;
    « __legalref__|code|Code civil » → un code précis.
    """
    parts = entry.split("|", 2)
    if len(parts) == 3 and parts[1] in ("fond", "code"):
        return {parts[1]: parts[2]}
    return {}


def _event(obj: dict) -> str:
    return json.dumps(obj, ensure_ascii=False) + "\n"


async def _persist_turn(
    cid: str, question: str, answer: str, sources: list[dict], grounding: list[str]
) -> None:
    """Ajoute le tour (question + réponse) à la conversation en base. Le serveur
    est autorité sur les messages ; le client ne gère plus que titre/grounding."""
    try:
        convo = await convs.get_conversation(cid)
        if convo is None:
            return
        msgs = list(convo.get("messages") or [])
        msgs.append({"role": "user", "content": question})
        msgs.append({"role": "assistant", "content": answer, "sources": sources})
        await convs.save_conversation(cid, messages=msgs, grounding=grounding)
    except Exception:
        log.exception("persistance du tour échouée (conversation %s)", cid)


@app.post("/chat")
async def chat(req: ChatRequest):
    """Réponse en streaming (NDJSON). Événements :
    {"type":"status","text":...}   étapes (recherche, rédaction…)
    {"type":"sources","sources":[...]}   sources utilisées
    {"type":"warning","text":...}  garde-fou (RAG vide, peu pertinent, non validé…)
    {"type":"token","text":...}    fragments de réponse au fil de l'eau
    {"type":"revised","text":...}  réponse réécrite après vérification (remplace le draft)
    {"type":"verdict","verdict":"APPROVED|REVISE|REJECT","revised":bool,"issues":[...]}
    {"type":"done"} / {"type":"error","text":...}
    """
    affaire_ids = [
        a for a in req.affaires if a != WEB_GROUNDING and not a.startswith(LEGALREF_GROUNDING)
    ]
    use_web = WEB_GROUNDING in req.affaires
    legalref_scopes = [a for a in req.affaires if a.startswith(LEGALREF_GROUNDING)]
    use_legalref = bool(legalref_scopes)

    async def gen():
        try:
            passages_parts, sources_out = [], []
            # Relevé de recherche : ce que CHAQUE source cochée a réellement rendu.
            # Sans lui, une base muette (question hors de son champ, service arrêté)
            # est indiscernable d'une base cassée — l'utilisateur ne peut pas savoir
            # si le silence est un résultat ou une panne.
            probes: list[dict] = []

            # 1) recherche internet (opt-in) — SEULE la question part vers le web
            if use_web:
                yield _event({"type": "status", "text": "Recherche internet…", "step": "web"})
                hits = await web_search(req.message)
                probes.append({"kind": "web", "count": len(hits)})
                for r in hits:
                    passages_parts.append(
                        f"[Web: {r['title']} — {r['url']}]\n{r.get('snippet','')}\n{r.get('text','')}"
                    )
                    sources_out.append({"source": r["title"] or r["url"], "url": r["url"]})

            # 1bis) référentiel Légifrance local (opt-in) — reste sur la machine.
            #       Une recherche par base sélectionnée (un code, une juridiction…).
            if use_legalref:
                yield _event(
                    {"type": "status", "text": "Recherche Légifrance (local)…", "step": "legalref"}
                )
                # Une requête par base, en parallèle : l'ordre des résultats reste
                # celui des bases sélectionnées, donc la déduplication est stable.
                per_scope = await asyncio.gather(
                    *(
                        legalref.search(req.message, **_parse_legalref_scope(entry))
                        for entry in legalref_scopes
                    )
                )
                seen_law: set[str] = set()
                # Le relevé est fait PAR BASE : « Code civil : 0 » est une
                # information utile, elle dit que la question sort de son champ.
                for entry, hits in zip(legalref_scopes, per_scope, strict=True):
                    probes.append({"kind": "legalref", "scope": entry, "count": len(hits)})
                for r in (hit for scope in per_scope for hit in scope):
                    if r["source"] in seen_law:
                        continue
                    seen_law.add(r["source"])
                    passages_parts.append(f"[Légifrance · {r['source']}]\n{r['text']}")
                    sources_out.append({"source": r["source"], "law": True})

            # 2) recherche dans les affaires (RAG local) — UNIQUEMENT dans celles
            #    qui ont été cochées. Aucune affaire cochée = aucune recherche : le
            #    grounding est un acte explicite. Chercher « dans tout le corpus »
            #    par défaut ferait remonter les pièces d'AUTRES dossiers, donc
            #    d'autres clients — inacceptable sous secret professionnel — et
            #    masquerait le fait que la réponse ne repose sur aucune source.
            if affaire_ids:
                yield _event({"type": "status", "text": "Analyse des pièces…", "step": "rag"})
                found = await search(req.message, affaires=affaire_ids, top_k=5)
                probes.append(
                    {"kind": "affaires", "count": len(found), "affaires": len(affaire_ids)}
                )
                for s in found:
                    page = s.get("page")
                    label = f"{s['source']} p.{page}" if page else s["source"]
                    passages_parts.append(f"[Source: {label}]\n{s['text']}")
                    sources_out.append(
                        {
                            "source": s["source"],
                            "affaire": s["affaire"],
                            "page": page,
                            "score": round(s["score"], 3),
                        }
                    )

            yield _event({"type": "retrieval", "probes": probes})
            yield _event({"type": "sources", "sources": sources_out})

            # 2bis) garde-fou n°1 : aucun extrait → réponse non fondée sur le dossier.
            #       On distingue « rien de sélectionné » de « rien de trouvé ».
            has_selection = bool(affaire_ids or use_web or use_legalref)
            warning = chat_utils.missing_context_warning(bool(passages_parts), has_selection)
            if warning:
                yield _event({"type": "warning", "text": warning})

            # 3) contexte/mémoire (local-legal.md) des affaires sélectionnées
            context_blocks = []
            for aid in affaire_ids:
                a = await registry.get_affaire(aid)
                if a and a.get("path"):
                    note = ctx.read_context(a["path"])
                    if note.strip():
                        context_blocks.append(f"# Contexte de l'affaire « {a['name']} »\n{note}")

            user_content = ""
            if context_blocks:
                user_content += "\n\n".join(context_blocks) + "\n\n"
            user_content += (
                f"Extraits de sources disponibles :\n\n{chr(10).join(passages_parts)}\n\n"
                f"Question : {req.message}"
            )
            # historique assaini (rôles filtrés) et plafonné (fenêtre de contexte)
            history = chat_utils.sanitize_history(req.history, config.MAX_HISTORY_MESSAGES)
            messages = [{"role": "system", "content": SYSTEM_PROMPT}]
            messages.extend(history)
            messages.append({"role": "user", "content": user_content})

            # 4) génération en streaming depuis Ollama
            yield _event({"type": "status", "text": "Rédaction…", "step": "draft"})
            answer_parts: list[str] = []
            async with httpx.AsyncClient(timeout=300) as client:
                async with client.stream(
                    "POST",
                    f"{OLLAMA_HOST}/api/chat",
                    json={"model": CHAT_MODEL, "messages": messages, "stream": True},
                ) as resp:
                    resp.raise_for_status()
                    async for line in resp.aiter_lines():
                        if not line.strip():
                            continue
                        obj = json.loads(line)
                        tok = obj.get("message", {}).get("content", "")
                        if tok:
                            answer_parts.append(tok)
                            yield _event({"type": "token", "text": tok})
                        if obj.get("done"):
                            break

            # Keep only the ANSWER (the <analyse> block is ephemeral reasoning,
            # never persisted nor replayed into the history).
            _, reponse = chat_utils.split_reasoning("".join(answer_parts))

            # --- Independent verification loop -----------------------------
            # A separate agent audits the draft against the provided extracts;
            # flagged answers are revised and re-audited, up to a bounded number
            # of rounds. Fail-safe: a non-APPROVED verdict surfaces a warning and
            # never silently passes.
            # The verifier must see the SAME grounding the drafter had (source
            # extracts AND the affaire context notes), otherwise it would flag
            # context-backed claims as unsupported.
            extracts = "\n\n".join(context_blocks + passages_parts)
            if config.VERIFY_ENABLED and reponse.strip():
                try:
                    yield _event(
                        {"type": "status", "text": "Vérification indépendante…", "step": "verify"}
                    )
                    verdict = await verifier.verify(req.message, extracts, reponse)
                    revisions = 0
                    while (
                        verdict["verdict"] == "REVISE" and revisions < config.VERIFY_MAX_REVISIONS
                    ):
                        yield _event(
                            {"type": "status", "text": "Révision de la réponse…", "step": "revise"}
                        )
                        revised = await verifier.revise(
                            req.message, extracts, reponse, verdict["issues"]
                        )
                        if revised.strip():
                            reponse = revised
                            yield _event({"type": "revised", "text": reponse})
                        # Cette seconde vérification est une passe complète du modèle :
                        # sans statut dédié, l'interface resterait figée sur « Révision »
                        # pendant deux passes, ce qui se lit comme un blocage.
                        yield _event(
                            {
                                "type": "status",
                                "text": "Nouvelle vérification…",
                                "step": "verify2",
                            }
                        )
                        verdict = await verifier.verify(req.message, extracts, reponse)
                        revisions += 1
                    yield _event(
                        {
                            "type": "verdict",
                            "verdict": verdict["verdict"],
                            "revised": revisions > 0,
                            "issues": verdict["issues"][:8],
                        }
                    )
                    if verdict["verdict"] != "APPROVED":
                        yield _event(
                            {
                                "type": "warning",
                                "text": "Le vérificateur n'a pas pleinement validé cette "
                                "réponse : à contrôler manuellement avant tout usage.",
                            }
                        )
                except Exception:
                    log.exception("verification loop failed")
                    yield _event(
                        {
                            "type": "warning",
                            "text": "Vérification indisponible : la réponse n'a pas été "
                            "auditée, contrôlez-la manuellement.",
                        }
                    )

            # Guardrail #2: sources were provided but the answer cites none of
            # them -> possible unsupported assertion.
            local_sources = [s["source"] for s in sources_out if "url" not in s]
            cite_warning = chat_utils.uncited_answer_warning(reponse, local_sources)
            if cite_warning:
                yield _event({"type": "warning", "text": cite_warning})

            # 5) persistance serveur du tour (filet de sécurité : même si le
            #    client se ferme après réception, l'échange est sauvegardé).
            if req.conversation_id and reponse.strip():
                await _persist_turn(
                    req.conversation_id, req.message, reponse, sources_out, req.affaires
                )
            yield _event({"type": "done"})
        except Exception as e:
            log.exception("échec de génération")
            yield _event({"type": "error", "text": str(e)})

    return StreamingResponse(gen(), media_type="application/x-ndjson")


class NoCacheStaticFiles(StaticFiles):
    """Sert le frontend en forçant la revalidation (Cache-Control: no-cache) :
    après une mise à jour, le navigateur ne sert jamais un ancien JS/CSS en cache
    (il renvoie un 304 si le fichier est inchangé — donc quasi gratuit)."""

    async def get_response(self, path, scope):
        resp = await super().get_response(path, scope)
        resp.headers["Cache-Control"] = "no-cache"
        return resp


# Sert le frontend statique. Doit rester APRÈS les routes ci-dessus.
app.mount("/", NoCacheStaticFiles(directory="frontend", html=True), name="frontend")
