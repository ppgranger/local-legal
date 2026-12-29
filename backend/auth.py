"""Sessions opaques en mémoire, révocables et limitées à douze heures."""

import dataclasses
import secrets
import time

import accounts
import config
import credentials
import fastapi
import pydantic
from fastapi import responses
from starlette.middleware import base

router = fastapi.APIRouter()
_COOKIE = "ll_session"
_BROWSER = "ll_browser"
_TTL = 12 * 3600


@dataclasses.dataclass(frozen=True)
class Identity:
    """Identité d’une session et périmètre de ses bases documentaires."""

    role: str
    owner: str
    key_id: str
    bases: frozenset[str] | None = None
    user_id: str | None = None
    version: int = 0
    name: str = ""
    email: str = ""
    must_change_password: bool = False

    def allows(self, aid: str) -> bool:
        """Indique si la base demandée est dans le périmètre de lecture."""
        return self.bases is None or aid in self.bases


def _member(row: dict) -> Identity:
    return Identity(
        role=row["role"],
        owner="user:" + row["id"],
        key_id="",
        user_id=row["id"],
        version=row["version"],
        name=row["name"],
        email=row["email"],
        must_change_password=row["must_change_password"],
        bases=None if row["bases"] is None else frozenset(row["bases"]),
    )


def _personal(row: dict) -> Identity:
    allowed = row.get("bases")
    # Un changement de périmètre masque les anciennes conversations.
    scope = "*" if allowed is None else ",".join(sorted(set(allowed)))
    owner = "account:" + row["id"] + ":" + accounts.fingerprint(scope)
    return Identity(
        row["role"],
        owner,
        row["digest"],
        None if allowed is None else frozenset(allowed),
    )


_sessions: dict[str, tuple[float, Identity]] = {}
_failures: dict[str, list[float]] = {}


def validate_settings() -> None:
    """Contrôle les clés de démarrage et le fichier des comptes historiques."""
    if (
        len(config.ADMIN_TOKEN) < 32
        or (config.USER_TOKEN and len(config.USER_TOKEN) < 32)
        or config.ADMIN_TOKEN == config.USER_TOKEN
    ):
        message = "Utilisez des clés distinctes d’au moins 32 caractères."
        raise RuntimeError(message)
    accounts.read(config.DATA_DIR / "accounts.json")


def _identify(token: str, browser: str) -> Identity | None:
    if not token:
        return None
    digest = accounts.fingerprint(token)
    for role, expected in (
        ("admin", config.ADMIN_TOKEN),
        ("user", config.USER_TOKEN),
    ):
        if role == "user" and not config.ALLOW_SHARED_READER:
            continue
        if not expected:
            continue
        if secrets.compare_digest(accounts.fingerprint(expected), digest):
            owner = role + ":" + accounts.fingerprint(browser)
            return Identity(role, owner, "")
    for row in accounts.read(config.DATA_DIR / "accounts.json").values():
        if secrets.compare_digest(row["digest"], digest):
            return _personal(row)
    return None


async def current(request: fastapi.Request) -> Identity | None:
    """Revalide la session et ses droits pour la requête en cours."""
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
        if user.user_id:
            # Les changements de groupes prennent effet sans reconnexion.
            row = await credentials.resolve(user.user_id, user.version)
            if row and sid in _sessions:
                return _member(row)
        elif not user.key_id or any(
            _personal(row) == user
            for row in accounts.read(config.DATA_DIR / "accounts.json").values()
        ):
            return user
    _sessions.pop(sid, None)
    return None


def session_info(user: Identity | None) -> dict:
    """Retourne les informations de session affichables par le navigateur."""
    return {
        "authenticated": bool(user),
        "role": user.role if user else None,
        "auth_required": True,
        "organization": config.ORGANIZATION_NAME,
        "user_id": user.user_id if user else None,
        "name": user.name if user else "",
        "email": user.email if user else "",
        "must_change_password": bool(user and user.must_change_password),
    }


@router.get("/session")
async def session(request: fastapi.Request) -> dict:
    """Renseigne le navigateur sur la session et le nom de la collectivité."""
    return session_info(await current(request))


class KeyLogin(pydantic.BaseModel):
    """Connexion par clé générale ou nominative."""

    model_config = pydantic.ConfigDict(extra="forbid")
    token: pydantic.SecretStr = pydantic.Field(min_length=1, max_length=512)


class PasswordLogin(pydantic.BaseModel):
    """Connexion nominative par adresse e-mail et mot de passe."""

    model_config = pydantic.ConfigDict(extra="forbid")
    email: str = pydantic.Field(min_length=1, max_length=320)
    password: pydantic.SecretStr = pydantic.Field(min_length=1, max_length=256)


def _reserve_attempt(ip: str, now: float) -> None:
    """Inclut les calculs Argon2 en cours dans le plafond par adresse."""
    for host in list(_failures):
        attempts = [t for t in _failures[host] if now - t < 60]
        if attempts:
            _failures[host] = attempts
        else:
            del _failures[host]
    if len(_failures.get(ip, [])) >= 15:
        raise fastapi.HTTPException(
            429,
            "Trop de tentatives. Réessayez dans une minute.",
        )
    _failures.setdefault(ip, []).append(now)


@router.post("/session")
async def login(
    data: KeyLogin | PasswordLogin,
    request: fastapi.Request,
    response: fastapi.Response,
) -> dict:
    """Valide les identifiants et remplace la session du navigateur."""
    now = time.monotonic()
    ip = request.client.host if request.client else "local"
    _reserve_attempt(ip, now)
    browser = request.cookies.get(_BROWSER) or secrets.token_urlsafe(32)
    if isinstance(data, PasswordLogin):
        row = await credentials.authenticate(
            data.email,
            data.password.get_secret_value(),
        )
        user = _member(row) if row else None
    else:
        user = _identify(data.token.get_secret_value().strip(), browser)
    if user is None:
        message = (
            "Adresse e-mail ou mot de passe incorrect."
            if isinstance(data, PasswordLogin)
            else "Clé d’accès incorrecte."
        )
        raise fastapi.HTTPException(401, message)
    attempts = _failures.get(ip, [])
    if now in attempts:
        attempts.remove(now)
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
    response.set_cookie(
        _COOKIE,
        sid,
        httponly=True,
        secure=secure,
        samesite="strict",
        max_age=_TTL,
    )
    response.set_cookie(
        _BROWSER,
        browser,
        httponly=True,
        secure=secure,
        samesite="strict",
        max_age=365 * 86400,
    )
    return session_info(user)


@router.delete("/session")
async def logout(request: fastapi.Request, response: fastapi.Response) -> dict:
    """Ferme la session courante et retire les cookies du navigateur."""
    _sessions.pop(request.cookies.get(_COOKIE, ""), None)
    response.delete_cookie(_COOKIE)
    response.delete_cookie(_BROWSER)
    return session_info(None)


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
    public = {
        "/",
        "/index.html",
        "/app.js",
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
    if path not in public:
        user = await current(request)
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
