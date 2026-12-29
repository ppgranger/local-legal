"""Règles de sélection communes à la recherche et aux fils privés."""

import fastapi

import catalog
import conversations


async def available_bases(
    request: fastapi.Request, ids: set[str]
) -> dict[str, catalog.AvailableBase]:
    """Restreint les bases aux droits et dossiers encore disponibles."""
    if not ids:
        return {}
    registry: catalog.Catalog = request.app.state.catalog
    return {
        a["id"]: a
        for a in await registry.list_bases()
        if a["id"] in ids
        and request.state.user.allows(a["id"])
        and catalog.available(a)
    }


async def selection(
    request: fastapi.Request,
    ids: list[str],
    convo: conversations.Conversation | None = None,
) -> list[catalog.AvailableBase]:
    """Masque tout fil lié à une base inaccessible, titre compris."""
    selected = list(dict.fromkeys(ids))
    previous = set(convo["grounding"]) if convo else set()
    by_id = await available_bases(request, previous.union(selected))
    if not previous.issubset(by_id):
        raise fastapi.HTTPException(404, "Conversation introuvable.")
    if not all(aid in by_id for aid in selected):
        raise fastapi.HTTPException(
            404, "Une base sélectionnée est introuvable ou inaccessible."
        )
    if (previous or (convo and convo.get("messages"))) and previous != set(
        selected
    ):
        raise fastapi.HTTPException(
            409, "Ouvrez une nouvelle conversation pour changer de bases."
        )
    return [by_id[aid] for aid in selected]
