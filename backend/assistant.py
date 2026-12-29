"""Recherche locale et génération sourcée. La réponse est diffusée en NDJSON."""

import asyncio
import functools
import json
import logging
import re
from collections.abc import AsyncIterator, Sequence

import fastapi
import httpx
import pydantic
from fastapi import responses
from starlette import datastructures

import attachments
import base_access
import catalog
import chat_flow
import chat_prompt
import chat_sources
import chat_types
import chat_utils
import config
import context
import conversations
import personal_library
import rag
import runtime
import sitecrawl
import siteindex
import sitesearch
import verifier
import websearch

router = fastapi.APIRouter()
log = logging.getLogger(__name__)
_tokens = runtime.tokens


class Query(pydantic.BaseModel):
    """Question locale limitée aux bases accessibles de la sélection."""

    message: str = pydantic.Field(min_length=1, max_length=4000)
    affaires: list[str] = pydantic.Field(min_length=1, max_length=100)

    @pydantic.field_validator("message")
    @classmethod
    def validate_message(cls, text: str) -> str:
        """Refuse une question vide ou incompatible avec PostgreSQL."""
        if not text.strip() or "\0" in text:
            raise ValueError("Saisissez une question.")
        return text.strip()


class ChatRequest(Query):
    """Question et sources demandées pour un tour de conversation."""

    affaires: list[str] = pydantic.Field(max_length=100)
    web_query: str | None = pydantic.Field(
        default=None, min_length=1, max_length=300
    )
    history: list[dict[str, object]] = pydantic.Field(
        default_factory=list, max_length=200
    )
    conversation_id: str | None = pydantic.Field(
        default=None, min_length=1, pattern=r"^[^\x00]+$"
    )
    attachment_id: str | None = pydantic.Field(
        default=None, min_length=1, max_length=64, pattern=r"^[^\x00]+$"
    )
    personal_document_id: str | None = pydantic.Field(
        default=None, min_length=1, max_length=64, pattern=r"^[^\x00]+$"
    )

    @pydantic.field_validator("web_query")
    @classmethod
    def public_terms(cls, value: str | None) -> str | None:
        """Contrôle les termes destinés au moteur de recherche public."""
        if value is not None and (not value.isprintable() or not value.strip()):
            raise ValueError(
                "Saisissez des termes de recherche publics sur une seule ligne."
            )
        return value.strip() if value else None


async def retrieve(
    query: Query, limit: int, *, bases: Sequence[catalog.AvailableBase] = ()
) -> chat_types.SearchResult:
    """Combine passages et copies de sites avec repli lexical hors ligne."""
    site_ids = [b["id"] for b in bases if b.get("site_url")]
    mode = "hybrid"
    count = max(24, limit) if site_ids else limit
    try:
        results = await rag.search(
            query.message, affaires=query.affaires, top_k=count
        )
    except httpx.HTTPError:
        mode = "lexical"
        results = await rag.lexical_search(
            query.message, query.affaires, top_k=count
        )
    if site_ids:
        pages = await siteindex.candidates(site_ids, query.message, results)
        results = await asyncio.to_thread(
            sitesearch.local_results, query.message, results, pages, limit
        )
    return {"mode": mode, "sources": chat_sources.local_sources(results)}


@router.post("/search")
async def search(query: Query, request: fastapi.Request) -> dict[str, object]:
    """Recherche les extraits sans solliciter le modèle de rédaction."""
    bases = await base_access.selection(request, query.affaires)
    return dict(await retrieve(query, 12, bases=bases))


def _event(kind: str, **data: object) -> str:
    return json.dumps({"type": kind, **data}, ensure_ascii=False) + "\n"


def _direct_site(query: str | None) -> str | None:
    """Réserve la navigation directe à un domaine ou à un lien isolé."""
    if not query or not re.fullmatch(
        r"(?:site:|https://)\S*", query, flags=re.IGNORECASE | re.ASCII
    ):
        return None
    if not config.WEB_SITES_ENABLED:
        raise fastapi.HTTPException(
            403,
            "La consultation directe de sites est désactivée sur ce serveur.",
        )
    try:
        url = (
            "https://" + query[5:]
            if query.lower().startswith("site:")
            else query
        )
        return sitecrawl.normalize_url(url)
    except ValueError:
        raise fastapi.HTTPException(
            422,
            "Indiquez un domaine public ou une rubrique, "
            "par exemple site:exemple.fr/services/.",
        ) from None


def _searches(
    req: ChatRequest, bases: Sequence[catalog.AvailableBase], site: str | None
) -> list[chat_flow.Search]:
    """Prépare seulement les recherches autorisées pour cette question."""
    searches = []
    if req.affaires:

        async def local() -> chat_types.Evidence:
            found = await retrieve(req, 5, bases=bases)
            sources = found["sources"]
            return chat_types.Evidence(
                sources,
                {
                    "kind": "affaires",
                    "count": len(sources),
                    "affaires": len(bases),
                    "mode": found["mode"],
                },
            )

        searches.append(
            chat_flow.Search("rag", "Recherche dans les documents…", local)
        )
    if req.web_query:
        label = (
            "Consultation du site…" if site else "Recherche Web sur DuckDuckGo…"
        )
        public = functools.partial(
            chat_sources.public_sources,
            req.message,
            req.web_query,
            site,
            websearch.web_search,
        )
        searches.append(chat_flow.Search("web", label, public))
    return searches


def _fallback(web_query: str | None, site: str | None) -> str:
    if site:
        return (
            "Dans Web, indiquez directement la rubrique à consulter, par "
            "exemple « site:exemple.fr/services/ », ou essayez des mots-clés "
            "publics sur DuckDuckGo."
        )
    if web_query:
        message = "Réessayez plus tard ou sélectionnez une base documentaire."
        if config.WEB_SITES_ENABLED:
            message += (
                " Pour consulter un site directement, saisissez "
                "« site:exemple.fr » seul dans Web."
            )
        return message
    return chat_utils.NO_EXTRACTS


async def _save(
    req: ChatRequest,
    owner: str,
    attachment: chat_types.Attachment | None,
    answer: chat_flow.Answer,
) -> chat_types.Event | None:
    """Enregistre le tour et sa copie privée dans une même transaction."""
    if req.conversation_id is None:
        return None
    question: dict[str, object] = {"role": "user", "content": req.message}
    if req.web_query:
        question["web_query"] = req.web_query
    if attachment:
        question["attachment"] = {
            "id": attachment["id"],
            "name": attachment["name"],
            "size": attachment["size"],
        }
    reply: dict[str, object] = {
        "role": "assistant",
        "content": answer.text,
        "sources": answer.sources,
        "warnings": answer.warnings,
        "verdict": answer.verdict,
        "probes": answer.probes,
    }
    options: dict[str, chat_types.Attachment] = {}
    if attachment and not req.attachment_id:
        options["attachment"] = attachment
    saved = await conversations.append_turn(
        req.conversation_id, owner, [question, reply], req.affaires, **options
    )
    if not saved:
        return {
            "type": "warning",
            "text": (
                "La conversation a été supprimée ou sa sélection a changé. "
                "Cet échange n’a pas été enregistré."
            ),
        }
    if attachment:
        return {"type": "attachment", "attachment": question["attachment"]}
    return None


async def _generate(
    req: ChatRequest,
    bases: Sequence[catalog.AvailableBase],
    history: Sequence[dict[str, object]],
    owner: str,
    *,
    site: str | None = None,
    attachment: chat_types.Attachment | None = None,
) -> AsyncIterator[str]:
    """Assemble les services de la requête et sérialise chaque événement."""
    review = None
    if config.VERIFY_ENABLED:
        review = chat_flow.Review(
            verifier.verify, verifier.try_revise, config.VERIFY_MAX_REVISIONS
        )
    prompt = chat_prompt.Builder(
        req.message,
        bases,
        history,
        attachment,
        config.NUM_CTX,
        config.MAX_HISTORY_MESSAGES,
        context.read_context,
    )
    save = None
    if req.conversation_id:
        save = functools.partial(_save, req, owner, attachment)
    flow = chat_flow.Flow(
        searches=_searches(req, bases, site),
        prompt=prompt,
        draft=_tokens,
        review=review,
        save=save,
        fallback=_fallback(req.web_query, site),
    )
    async for event in flow.events():
        yield json.dumps(event, ensure_ascii=False) + "\n"


@router.post("/chat")
async def chat(
    req: ChatRequest, request: fastapi.Request
) -> responses.StreamingResponse:
    """Ouvre un échange sur une sélection explicite de sources."""
    if not (
        req.affaires
        or req.web_query
        or req.attachment_id
        or req.personal_document_id
    ):
        raise fastapi.HTTPException(
            422,
            "Joignez un document, sélectionnez une base "
            "ou ajoutez une recherche Web.",
        )
    return await _chat_response(req, request)


@router.post("/chat/attachment")
async def chat_attachment(
    request: fastapi.Request,
) -> responses.StreamingResponse:
    """Valide et ferme le fichier temporaire avant la rédaction."""
    # Limiter le nombre de parties dès le décodage. Le fichier temporaire est
    # fermé avant la rédaction, y compris si l’accès au fil est refusé.
    async with request.form(max_files=1, max_fields=1) as form:
        payload, file = form.get("payload"), form.get("file")
        if not isinstance(payload, str) or not isinstance(
            file, datastructures.UploadFile
        ):
            raise fastapi.HTTPException(
                422, "Une question et un document sont requis."
            )
        try:
            req = ChatRequest.model_validate_json(payload)
        except pydantic.ValidationError as exc:
            raise fastapi.HTTPException(
                422, "Vérifiez la question et les sources sélectionnées."
            ) from exc
        return await _chat_response(req, request, file)


async def _attachment(
    req: ChatRequest,
    request: fastapi.Request,
    file: datastructures.UploadFile | None,
) -> chat_types.Attachment | None:
    owner = request.state.user.owner
    if file:
        return await attachments.read(file)
    if req.personal_document_id:
        if not request.state.user.user_id:
            raise fastapi.HTTPException(
                403, "Un compte avec adresse e-mail est requis."
            )
        library: personal_library.Library = request.app.state.library
        doc = await library.copy_for_chat(owner, req.personal_document_id)
        if not doc:
            raise fastapi.HTTPException(404, "Document introuvable.")
        return doc
    if req.attachment_id and req.conversation_id:
        attachment = await conversations.get_attachment(
            req.conversation_id, owner, req.attachment_id
        )
        if not attachment:
            raise fastapi.HTTPException(
                404, "Pièce jointe introuvable dans cette conversation."
            )
        return attachment
    return None


async def _chat_response(
    req: ChatRequest,
    request: fastapi.Request,
    file: datastructures.UploadFile | None = None,
) -> responses.StreamingResponse:
    pieces = sum(
        bool(item)
        for item in (file, req.attachment_id, req.personal_document_id)
    )
    if pieces > 1:
        raise fastapi.HTTPException(
            422, "Joignez un seul document par question."
        )
    if pieces and not req.conversation_id:
        raise fastapi.HTTPException(
            422, "Une pièce jointe nécessite une conversation."
        )
    if req.web_query and not config.WEB_SEARCH_ENABLED:
        raise fastapi.HTTPException(
            403, "Recherche Web désactivée sur ce serveur."
        )
    site = _direct_site(req.web_query)
    owner = request.state.user.owner
    convo = None
    if req.conversation_id:
        convo = await conversations.get_conversation(
            req.conversation_id, owner=owner
        )
        if not convo:
            raise fastapi.HTTPException(404, "Conversation introuvable.")
    bases = await base_access.selection(request, req.affaires, convo)
    history = convo["messages"] if convo else req.history
    attachment = await _attachment(req, request, file)

    async def stream() -> AsyncIterator[str]:
        try:
            async for event in _generate(
                req, bases, history, owner, site=site, attachment=attachment
            ):
                yield event
        except httpx.HTTPError:
            yield _event(
                "error",
                text="Modèle indisponible. Vérifiez l’état du serveur "
                "ou utilisez la recherche d’extraits.",
            )
        except Exception:
            log.exception("Échec du traitement de la demande")
            yield _event(
                "error",
                text="La réponse n’a pas pu être terminée. Réessayez "
                "avec une question plus courte ou vérifiez l’état du serveur.",
            )

    return responses.StreamingResponse(
        stream(),
        media_type="application/x-ndjson",
        headers={"X-Accel-Buffering": "no"},
    )
