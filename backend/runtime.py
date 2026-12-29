"""État réel des services locaux. Aucun téléchargement implicite."""

import asyncio
import json
from collections.abc import AsyncIterator
from typing import Any

import httpx

import chat_types
import config
import db


def _tag(name: str) -> str:
    return name if ":" in name else name + ":latest"


async def models() -> set[str] | None:
    """Retourne les modèles exclusivement locaux ou None en cas de panne."""
    try:
        async with httpx.AsyncClient(timeout=3, trust_env=False) as client:
            response = await client.get(f"{config.OLLAMA_HOST}/api/tags")
            response.raise_for_status()
            local: set[str] = set()
            remote: set[str] = set()
            for entry in response.json()["models"]:
                is_remote = entry.get("remote_host") or entry.get(
                    "remote_model"
                )
                (remote if is_remote else local).add(_tag(entry["name"]))
            return local - remote
    except (httpx.HTTPError, KeyError, ValueError, TypeError, AttributeError):
        return None


async def refresh() -> set[str] | None:
    """Adapte le profil aux modèles présents sans lancer de téléchargement."""
    tags = await models()
    if tags is not None:
        config.apply_profile(
            await asyncio.to_thread(config.model_profile, tags)
        )
    return tags


def require_local(model: str, tags: set[str] | None) -> None:
    """Refuse tout envoi si le modèle local demandé ne peut être confirmé."""
    if tags is None or _tag(model) not in tags:
        # Le client peut alors se rabattre sur la recherche SQL.
        raise httpx.RequestError(
            "Modèle local absent ou impossible à confirmer."
        )


async def chat_payload(
    messages: list[chat_types.Message],
    *,
    stream: bool = False,
    verify: bool = False,
) -> dict[str, Any]:
    """Revérifie le modèle à chaque appel car sa cible peut changer."""
    tags = await models()
    if tags is not None and _tag(config.CHAT_MODEL) not in tags:
        config.apply_profile(
            await asyncio.to_thread(config.model_profile, tags)
        )
    payload = config.chat_payload(messages, stream=stream, verify=verify)
    require_local(payload["model"], tags)
    return payload


async def readiness() -> dict[str, bool | str | None]:
    """Rassemble les indicateurs de disponibilité du service."""
    database, tags = await asyncio.gather(db.ping(), refresh())

    def present(name: str | None) -> bool:
        return bool(name and _tag(name) in (tags or ()))

    chat = present(config.CHAT_MODEL)
    embed = present(config.EMBED_MODEL)
    verifier = not config.VERIFY_ENABLED or present(config.VERIFY_MODEL)
    return {
        "status": "ok"
        if database and chat and embed and verifier
        else "degraded",
        "database": database,
        "ollama": tags is not None,
        "chat_model": config.CHAT_MODEL,
        "chat_installed": chat,
        "embed_model": config.EMBED_MODEL,
        "embed_installed": embed,
        "verify_installed": verifier,
        "verify_model": config.VERIFY_MODEL if config.VERIFY_ENABLED else None,
    }


async def tokens(messages: list[chat_types.Message]) -> AsyncIterator[str]:
    """Diffuse les fragments locaux et rejette toute fin de flux prématurée."""
    async with httpx.AsyncClient(timeout=300, trust_env=False) as client:
        async with client.stream(
            "POST",
            f"{config.OLLAMA_HOST}/api/chat",
            json=await chat_payload(messages, stream=True),
        ) as response:
            response.raise_for_status()
            async for line in response.aiter_lines():
                if not line.strip():
                    continue
                obj = json.loads(line)
                if obj.get("error"):
                    raise ValueError("Échec du modèle")
                token = obj.get("message", {}).get("content", "")
                if token:
                    yield token
                if obj.get("done"):
                    if obj.get("done_reason") == "length":
                        raise ValueError("Réponse incomplète")
                    return
            raise ValueError("Réponse interrompue")


async def complete(
    messages: list[chat_types.Message],
    *,
    verify: bool = False,
    truncate: bool | None = None,
    limit: int | None = None,
) -> str:
    """Obtient une réponse complète du modèle local, hors diffusion.

    Args:
        messages: Messages à soumettre au modèle.
        verify: Sélectionne le modèle de vérification et impose le format JSON.
        truncate: Autorise la troncature des entrées. None conserve le défaut.
        limit: Borne à température nulle pour les contrôles courts.

    Returns:
        Le contenu textuel de la réponse complète.

    Raises:
        httpx.HTTPError: Le modèle local est indisponible.
        ValueError: La réponse est interrompue, tronquée ou mal formée.
    """
    body = await chat_payload(messages, verify=verify)
    if truncate is not None:
        body["truncate"] = truncate
    if verify:
        body["format"] = "json"
    if limit is not None:
        options = body["options"]
        options["num_predict"] = min(options["num_predict"], limit)
        options["temperature"] = 0
    async with httpx.AsyncClient(timeout=300, trust_env=False) as client:
        resp = await client.post(f"{config.OLLAMA_HOST}/api/chat", json=body)
        resp.raise_for_status()
        result = resp.json()
        if (
            not isinstance(result, dict)
            or result.get("error")
            or result.get("done") is not True
            or result.get("done_reason") == "length"
        ):
            raise ValueError("Réponse du modèle incomplète.")
        message = result.get("message")
        content = message.get("content") if isinstance(message, dict) else None
        if not isinstance(content, str):
            raise ValueError("Réponse du modèle illisible.")
        return content
