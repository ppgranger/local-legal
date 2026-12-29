"""Accès HTTP à l’historique nominatif des conversations."""

import fastapi
import pydantic

import base_access
import conversations

router = fastapi.APIRouter()


class ConversationCreate(pydantic.BaseModel):
    """Titre et sélection de bases lors de la création ou du renommage."""

    title: str | None = None
    grounding: list[str] | None = pydantic.Field(default=None, max_length=100)


@router.get("/conversations")
async def get_conversations(
    request: fastapi.Request,
) -> dict[str, list[conversations.Summary]]:
    """Liste les fils dont toutes les bases restent accessibles."""
    items = await conversations.list_conversations(
        owner=request.state.user.owner
    )
    ids = {aid for item in items for aid in item["grounding"]}
    allowed = await base_access.available_bases(request, ids)
    return {
        "conversations": [
            item for item in items if set(item["grounding"]).issubset(allowed)
        ]
    }


@router.post("/conversations")
async def create_conversation(
    request: fastapi.Request, req: ConversationCreate
) -> conversations.Conversation:
    """Ouvre un fil pour le titulaire de la session."""
    await base_access.selection(request, req.grounding or [])
    conversation = await conversations.create_conversation(
        req.title or "Nouvelle conversation",
        owner=request.state.user.owner,
        grounding=req.grounding,
        user_id=request.state.user.user_id,
    )
    if not conversation:
        raise fastapi.HTTPException(401, "Compte indisponible.")
    return conversation


@router.get("/conversations/{cid}")
async def get_conversation(
    request: fastapi.Request, cid: str
) -> conversations.Conversation:
    """Vérifie le propriétaire puis les droits sur chaque base du fil."""
    c = await conversations.get_conversation(
        cid, owner=request.state.user.owner
    )
    if not c:
        raise fastapi.HTTPException(404, "Conversation introuvable.")
    await base_access.selection(request, c["grounding"], c)
    return c


@router.put("/conversations/{cid}")
async def update_conversation(
    request: fastapi.Request, cid: str, req: ConversationCreate
) -> conversations.Conversation:
    """Modifie le titre ou la sélection encore ajustable du fil."""
    previous = await get_conversation(request, cid)
    grounding = (
        previous["grounding"] if req.grounding is None else req.grounding
    )
    if req.grounding is not None:
        await base_access.selection(request, grounding, previous)
    c = await conversations.save_conversation(
        cid,
        title=req.title,
        grounding=grounding,
        owner=request.state.user.owner,
    )
    if not c:
        raise fastapi.HTTPException(
            409, "La conversation a changé. Rechargez votre historique."
        )
    return c


@router.delete("/conversations/{cid}")
async def delete_conversation(
    request: fastapi.Request, cid: str
) -> dict[str, str]:
    """Retire le fil du propriétaire après contrôle de ses droits."""
    await get_conversation(request, cid)
    if not await conversations.delete_conversation(
        cid, owner=request.state.user.owner
    ):
        raise fastapi.HTTPException(404, "Conversation introuvable.")
    return {"deleted": cid}
