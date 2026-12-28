"""Sessions opaques en mémoire, révocables et limitées à douze heures."""

import secrets
import time
from dataclasses import dataclass

import accounts
import config
from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

router = APIRouter()
_COOKIE = "ll_session"
_BROWSER = "ll_browser"
_TTL = 12 * 3600


@dataclass(frozen=True)
class Identity:
    role: str
    owner: str
    key_id: str
    bases: frozenset[str] | None = None

    def allows(self, aid: str):
        return self.bases is None or aid in self.bases


def _personal(row: dict) -> Identity:
    allowed = row.get("bases")
    # Les anciennes conversations restent inaccessibles si les habilitations changent.
    scope = "*" if allowed is None else ",".join(sorted(set(allowed)))
    owner = "account:" + row["id"] + ":" + accounts.fingerprint(scope)
    return Identity(
        row["role"], owner, row["digest"], None if allowed is None else frozenset(allowed)
    )


_sessions: dict[str, tuple[float, Identity]] = {}
_failures: dict[str, list[float]] = {}


def validate_settings():
    if (
        len(config.ADMIN_TOKEN) < 32
        or (config.USER_TOKEN and len(config.USER_TOKEN) < 32)
        or config.ADMIN_TOKEN == config.USER_TOKEN
    ):
        raise RuntimeError(
            "Définissez des clés d’accès distinctes d’au moins 32 caractères via l’installateur."
        )
    accounts.read(config.DATA_DIR / "accounts.json")


def _identify(token: str, browser: str) -> Identity | None:
    if not token:
        return None
    digest = accounts.fingerprint(token)
    for role, expected in (("admin", config.ADMIN_TOKEN), ("user", config.USER_TOKEN)):
        if expected and secrets.compare_digest(accounts.fingerprint(expected), digest):
            return Identity(role, role + ":" + accounts.fingerprint(browser), "")
    for row in accounts.read(config.DATA_DIR / "accounts.json").values():
        if secrets.compare_digest(row["digest"], digest):
            return _personal(row)
    return None


def current(request: Request) -> Identity | None:
    auth = request.headers.get("authorization", "")
    if auth:
        scheme, _, key = auth.partition(" ")
        return _identify(key, "api") if scheme.lower() == "bearer" else None
    sid = request.cookies.get(_COOKIE, "")
    item = _sessions.get(sid)
    if not item:
        return None
    expires, user = item
    if time.monotonic() < expires:
        if not user.key_id or any(
            _personal(row) == user
            for row in accounts.read(config.DATA_DIR / "accounts.json").values()
        ):
            return user
    _sessions.pop(sid, None)
    return None


def session_info(user: Identity | None):
    return {
        "authenticated": bool(user),
        "role": user.role if user else None,
        "auth_required": True,
        "organization": config.ORGANIZATION_NAME,
    }


@router.get("/session")
async def session(request: Request):
    return session_info(current(request))


class Login(BaseModel):
    token: str = Field(min_length=1, max_length=512)


@router.post("/session")
async def login(data: Login, request: Request, response: Response):
    now = time.monotonic()
    ip = request.client.host if request.client else "local"
    for host in list(_failures):
        attempts = [t for t in _failures[host] if now - t < 60]
        if attempts:
            _failures[host] = attempts
        else:
            del _failures[host]
    if len(_failures.get(ip, [])) >= 15:
        raise HTTPException(429, "Trop de tentatives. Réessayez dans une minute.")
    browser = request.cookies.get(_BROWSER) or secrets.token_urlsafe(32)
    user = _identify(data.token.strip(), browser)
    if user is None:
        _failures.setdefault(ip, []).append(now)
        raise HTTPException(401, "Clé d’accès incorrecte.")
    _failures.pop(ip, None)
    _sessions.pop(request.cookies.get(_COOKIE, ""), None)
    for key in [sid for sid, (expiry, _) in _sessions.items() if expiry <= now]:
        del _sessions[key]
    sid = secrets.token_urlsafe(32)
    _sessions[sid] = (now + _TTL, user)
    secure = (
        config.COOKIE_SECURE
        or request.url.scheme == "https"
        or request.headers.get("x-forwarded-proto") == "https"
    )
    response.set_cookie(_COOKIE, sid, httponly=True, secure=secure, samesite="strict", max_age=_TTL)
    response.set_cookie(
        _BROWSER, browser, httponly=True, secure=secure, samesite="strict", max_age=365 * 86400
    )
    return session_info(user)


@router.delete("/session")
async def logout(request: Request, response: Response):
    _sessions.pop(request.cookies.get(_COOKIE, ""), None)
    response.delete_cookie(_COOKIE)
    response.delete_cookie(_BROWSER)
    return session_info(None)


async def protect(request: Request, call_next):
    """Filtrer avant le décodage des pièces jointes. Les pages statiques restent publiques."""
    path = request.url.path
    writable = request.method not in {"GET", "HEAD", "OPTIONS"}
    origin = request.headers.get("origin")
    if writable and origin:
        host = request.headers.get("host")
        if (
            origin not in {f"https://{host}", f"http://{host}"}
            or request.headers.get("sec-fetch-site") == "cross-site"
        ):
            return JSONResponse({"detail": "Origine refusée."}, 403)
    public = {
        "/",
        "/index.html",
        "/app.js",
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
    if path not in public:
        user = current(request)
        if user is None:
            return JSONResponse({"detail": "Connexion requise."}, 401)
        if writable and path.startswith("/affaires") and user.role != "admin":
            return JSONResponse({"detail": "Accès réservé à l’administration."}, 403)
        parts = path.strip("/").split("/")
        if parts[0] == "affaires" and len(parts) > 1 and not user.allows(parts[1]):
            return JSONResponse({"detail": "Base introuvable."}, 404)
        request.state.user = user
    if writable:
        upload = path == "/chat/attachment" or (
            path.startswith("/affaires/") and path.endswith("/documents")
        )
        maximum = (config.MAX_UPLOAD_MB + 1 if upload else 2) * 1024**2
        length = request.headers.get("content-length")
        if (length is None and (upload or request.headers.get("transfer-encoding"))) or (
            length is not None and not length.isdecimal()
        ):
            return JSONResponse({"detail": "Longueur du contenu requise."}, 411)
        if int(length or 0) > maximum:
            return JSONResponse({"detail": "Requête trop volumineuse."}, 413)
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
        "img-src 'self' data:; object-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
    )
    response.headers.setdefault("Cache-Control", "no-store")
    return response
