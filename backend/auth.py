"""Sessions opaques en mémoire, révocables et limitées à douze heures."""

import secrets
from typing import TypedDict

import fastapi
import pydantic

import accounts
import config
import credentials
import directory_store
import sessions

router = fastapi.APIRouter()
_COOKIE = "ll_session"
_BROWSER = "ll_browser"


def _member(row: directory_store.Row) -> sessions.Identity:
    return sessions.Identity(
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


def _personal(row: accounts.KeyAccount) -> sessions.Identity:
    allowed = row.get("bases")
    # Un changement de périmètre masque les anciennes conversations.
    scope = "*" if allowed is None else ",".join(sorted(set(allowed)))
    owner = "account:" + row["id"] + ":" + accounts.fingerprint(scope)
    return sessions.Identity(
        row["role"],
        owner,
        row["digest"],
        None if allowed is None else frozenset(allowed),
    )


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


def _identify(token: str, browser: str) -> sessions.Identity | None:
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
            return sessions.Identity(role, owner, "")
    for row in accounts.read(config.DATA_DIR / "accounts.json").values():
        if secrets.compare_digest(row["digest"], digest):
            return _personal(row)
    return None


async def current(request: fastapi.Request) -> sessions.Identity | None:
    """Revalide la session et ses droits pour la requête en cours."""
    auth = request.headers.get("authorization", "")
    if auth:
        scheme, _, key = auth.partition(" ")
        return _identify(key, "api") if scheme.lower() == "bearer" else None
    sid = request.cookies.get(_COOKIE, "")
    store: sessions.Store = request.app.state.sessions
    user = store.get(sid)
    if not user:
        return None
    if user.user_id:
        row = await credentials.resolve(user.user_id, user.version)
        if row and store.get(sid) is user:
            return _member(row)
    elif not user.key_id or any(
        _personal(row) == user
        for row in accounts.read(config.DATA_DIR / "accounts.json").values()
    ):
        return user
    store.revoke(sid)
    return None


class SessionInfo(TypedDict):
    """Informations publiques d’une session, sans identifiant de cookie."""

    authenticated: bool
    role: str | None
    auth_required: bool
    organization: str
    user_id: str | None
    name: str
    email: str
    must_change_password: bool


def session_info(user: sessions.Identity | None) -> SessionInfo:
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
async def session(request: fastapi.Request) -> SessionInfo:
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


@router.post("/session")
async def login(
    data: KeyLogin | PasswordLogin,
    request: fastapi.Request,
    response: fastapi.Response,
) -> SessionInfo:
    """Valide les identifiants et remplace la session du navigateur."""
    attempts: sessions.LoginAttempts = request.app.state.attempts
    ip = request.client.host if request.client else "local"
    started = attempts.reserve(ip)
    if started is None:
        raise fastapi.HTTPException(
            429,
            "Trop de tentatives. Réessayez dans une minute.",
        )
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
    attempts.success(ip, started)
    store: sessions.Store = request.app.state.sessions
    sid = store.replace(request.cookies.get(_COOKIE, ""), user)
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
        max_age=sessions.TTL,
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
async def logout(
    request: fastapi.Request, response: fastapi.Response
) -> SessionInfo:
    """Ferme la session courante et retire les cookies du navigateur."""
    request.app.state.sessions.revoke(request.cookies.get(_COOKIE, ""))
    response.delete_cookie(_COOKIE)
    response.delete_cookie(_BROWSER)
    return session_info(None)
