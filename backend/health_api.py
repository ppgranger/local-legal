"""Sondes du processus et état des services locaux."""

import fastapi
from fastapi import responses

import config
import runtime

router = fastapi.APIRouter()


# Déclarer HEAD avant le montage de l’interface à la racine. Sans route
# explicite, les sondes HEAD aboutissent au gestionnaire de fichiers statiques.
@router.head("/health")
@router.get("/health")
async def health() -> dict[str, str]:
    """Confirme que le processus répond."""
    return {"status": "ok"}


@router.head("/health/ready")
@router.get("/health/ready")
async def ready() -> responses.JSONResponse:
    """Indique si les dépendances du service sont disponibles."""
    info = await runtime.readiness()
    return responses.JSONResponse(info, 200 if info["status"] == "ok" else 503)


@router.get("/status")
async def status() -> dict[str, object]:
    """Expose au client les capacités de son installation."""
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
