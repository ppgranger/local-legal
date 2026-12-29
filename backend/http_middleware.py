"""Filtrage des requêtes avant lecture et en-têtes communs aux réponses."""

import fastapi
from fastapi import responses
from starlette.middleware import base

import auth
import config

_PUBLIC = frozenset(
    {
        "/",
        "/index.html",
        "/app.js",
        "/catalog.js",
        "/login.js",
        "/stream.js",
        "/history.js",
        "/api.js",
        "/admin.js",
        "/admin.css",
        "/personal.js",
        "/personal.css",
        "/render.js",
        "/styles.css",
        "/mairie.svg",
        "/icons.svg",
        "/logo.svg",
        "/favicon.ico",
        "/health",
        "/health/ready",
        "/session",
    }
)


def _check_size(request: fastapi.Request) -> fastapi.Response | None:
    """Vérifie la taille annoncée avant le décodage des pièces jointes."""
    path = request.url.path
    upload = path in {"/chat/attachment", "/me/documents"} or (
        path.startswith("/affaires/") and path.endswith("/documents")
    )
    maximum = (config.MAX_UPLOAD_MB + 1 if upload else 2) * 1024**2
    length = request.headers.get("content-length")
    required = upload or request.headers.get("transfer-encoding")
    invalid = length is not None and not length.isdecimal()
    if (length is None and required) or invalid:
        return responses.JSONResponse(
            {"detail": "Longueur du contenu requise."},
            411,
        )
    if int(length or 0) > maximum:
        return responses.JSONResponse(
            {"detail": "Requête trop volumineuse."},
            413,
        )
    return None


async def protect(
    request: fastapi.Request, call_next: base.RequestResponseEndpoint
) -> fastapi.Response:
    """Contrôle l’origine, la session et les droits avant le routage."""
    path = request.url.path
    writable = request.method not in {"GET", "HEAD", "OPTIONS"}
    origin = request.headers.get("origin")
    if writable and origin:
        host = request.headers.get("host")
        if (
            origin not in {f"https://{host}", f"http://{host}"}
            or request.headers.get("sec-fetch-site") == "cross-site"
        ):
            return responses.JSONResponse({"detail": "Origine refusée."}, 403)
    if path not in _PUBLIC:
        user = await auth.current(request)
        if user is None:
            return responses.JSONResponse({"detail": "Connexion requise."}, 401)
        if user.must_change_password and path != "/me/password":
            return responses.JSONResponse(
                {"detail": "Changez votre mot de passe pour continuer."}, 403
            )
        if writable and path.startswith("/affaires") and user.role != "admin":
            return responses.JSONResponse(
                {"detail": "Accès réservé à l’administration."},
                403,
            )
        parts = path.strip("/").split("/")
        base_route = parts[0] == "affaires" and len(parts) > 1
        if base_route and not user.allows(parts[1]):
            return responses.JSONResponse({"detail": "Base introuvable."}, 404)
        request.state.user = user
    if writable and (error := _check_size(request)) is not None:
        return error
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; script-src 'self'; "
        "style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
        "object-src 'none'; frame-ancestors 'none'; "
        "base-uri 'none'; form-action 'self'"
    )
    response.headers.setdefault("Cache-Control", "no-store")
    return response
