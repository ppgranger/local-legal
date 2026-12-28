"""État réel des services locaux. Aucun téléchargement implicite depuis l'API."""

import asyncio

import config
import db
import httpx


def _tag(name: str) -> str:
    return name if ":" in name else name + ":latest"


async def models() -> set[str] | None:
    try:
        async with httpx.AsyncClient(timeout=3, trust_env=False) as client:
            response = await client.get(f"{config.OLLAMA_HOST}/api/tags")
            response.raise_for_status()
            local, remote = set(), set()
            for entry in response.json()["models"]:
                is_remote = entry.get("remote_host") or entry.get("remote_model")
                (remote if is_remote else local).add(_tag(entry["name"]))
            return local - remote
    except (httpx.HTTPError, KeyError, ValueError, TypeError, AttributeError):
        return None


async def refresh() -> set[str] | None:
    tags = await models()
    if tags is not None:
        config.apply_profile(await asyncio.to_thread(config.model_profile, tags))
    return tags


def require_local(model: str, tags: set[str] | None) -> None:
    if tags is None or _tag(model) not in tags:
        # Traiter cette erreur comme une panne réseau pour permettre le repli sur la recherche SQL.
        raise httpx.RequestError("Modèle local absent ou impossible à confirmer.")


async def chat_payload(messages: list, *, stream=False, verify=False) -> dict:
    """Revérifier chaque appel. Un alias local peut changer de cible au redémarrage d’Ollama."""
    tags = await models()
    if tags is not None and _tag(config.CHAT_MODEL) not in tags:
        config.apply_profile(await asyncio.to_thread(config.model_profile, tags))
    payload = config.chat_payload(messages, stream=stream, verify=verify)
    require_local(payload["model"], tags)
    return payload


async def readiness() -> dict:
    database, tags = await asyncio.gather(db.ping(), refresh())

    def present(name):
        return _tag(name) in (tags or ())

    chat = present(config.CHAT_MODEL)
    embed = present(config.EMBED_MODEL)
    verifier = not config.VERIFY_ENABLED or present(config.VERIFY_MODEL)
    return {
        "status": "ok" if database and chat and embed and verifier else "degraded",
        "database": database,
        "ollama": tags is not None,
        "chat_model": config.CHAT_MODEL,
        "chat_installed": chat,
        "embed_model": config.EMBED_MODEL,
        "embed_installed": embed,
        "verify_installed": verifier,
        "verify_model": config.VERIFY_MODEL if config.VERIFY_ENABLED else None,
    }
