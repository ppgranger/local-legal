"""Routes HTTP et validation des comptes, des groupes et du journal."""

import contextlib
from collections.abc import AsyncIterator
from typing import Annotated, Literal

import email_validator
import fastapi
import pydantic

import credentials
import directory_service
import directory_store

router = fastapi.APIRouter()
Id = Annotated[str, pydantic.Field(pattern=r"^[a-zA-Z0-9._-]{1,64}$")]
Ids = Annotated[list[Id], pydantic.Field(max_length=10000)]


class Input(pydantic.BaseModel):
    """Refuse les champs inattendus et les conversions implicites."""

    model_config = pydantic.ConfigDict(extra="forbid", strict=True)


class NewPassword(Input):
    """Mot de passe proposé à la création ou lors d’un changement."""

    password: pydantic.SecretStr

    @pydantic.field_validator("password")
    @classmethod
    def validate_password(
        cls,
        password: pydantic.SecretStr,
    ) -> pydantic.SecretStr:
        """Traduit un refus sans inclure le secret dans la réponse."""
        try:
            credentials.validate_password(password.get_secret_value())
        except credentials.PasswordError as error:
            raise fastapi.HTTPException(400, str(error)) from error
        return password


class ResetPassword(NewPassword):
    """Mot de passe attribué par un administrateur."""

    must_change_password: bool = True


class ChangePassword(NewPassword):
    """Changement demandé par le titulaire du compte."""

    current_password: pydantic.SecretStr = pydantic.Field(
        min_length=1,
        max_length=256,
    )


class Access(Input):
    """Nom et accès directs aux bases documentaires."""

    name: Annotated[
        str,
        pydantic.StringConstraints(
            strip_whitespace=True,
            min_length=1,
            max_length=120,
        ),
    ]
    all_bases: bool = False
    bases: Ids = pydantic.Field(default_factory=list)

    @pydantic.field_validator("name")
    @classmethod
    def clean_name(cls, name: str) -> str:
        """Réserve les noms à une seule ligne."""
        if not name.isprintable():
            raise fastapi.HTTPException(400, "Saisissez le nom sur une ligne.")
        return name


class User(Access):
    """Champs modifiables d’une fiche utilisateur."""

    email: str = pydantic.Field(max_length=254)
    role: Literal["user", "admin"] = "user"
    active: bool = True
    groups: Ids = pydantic.Field(default_factory=list)

    @pydantic.field_validator("email")
    @classmethod
    def normalize_email(cls, value: str) -> str:
        """Applique les mêmes règles à l’inscription et à la connexion."""
        try:
            return credentials.normalize_email(value)
        except email_validator.EmailNotValidError as error:
            raise fastapi.HTTPException(
                400,
                "Adresse e-mail invalide.",
            ) from error


class CreateUser(User, ResetPassword):
    """Profil et mot de passe initial."""


class Group(Access):
    """Fiche d’un groupe et liste de ses membres."""

    description: Annotated[
        str,
        pydantic.StringConstraints(
            strip_whitespace=True,
            max_length=500,
            pattern=r"^[^\x00]*$",
        ),
    ] = ""
    members: Ids = pydantic.Field(default_factory=list)


async def _require_admin(request: fastapi.Request) -> None:
    if request.state.user.role != "admin":
        raise fastapi.HTTPException(403, "Accès réservé à l’administration.")


admin = fastapi.APIRouter(
    prefix="/admin",
    dependencies=[fastapi.Depends(_require_admin)],
)


def _directory(request: fastapi.Request) -> directory_service.Directory:
    service: directory_service.Directory = request.app.state.directory
    return service


@contextlib.asynccontextmanager
async def _write(
    request: fastapi.Request,
) -> AsyncIterator[directory_store.Editor]:
    """Traduit les refus d’écriture de l’annuaire en réponses HTTP."""
    try:
        async with _directory(request).edit(request.state.user) as editor:
            yield editor
    except directory_service.RevokedError as error:
        raise fastapi.HTTPException(401, "Session révoquée.") from error
    except directory_store.NotFoundError as error:
        raise fastapi.HTTPException(404, str(error)) from error
    except directory_service.ConflictError as error:
        raise fastapi.HTTPException(409, str(error)) from error
    except directory_service.InvalidAccessError as error:
        raise fastapi.HTTPException(
            400, "Compte, groupe ou base introuvable. Actualisez la liste."
        ) from error


@admin.get("/audit")
async def audit(
    request: fastapi.Request,
) -> dict[str, list[directory_store.Row]]:
    """Renvoie les dernières actions d’administration."""
    return {"events": await _directory(request).events()}


@admin.get("/users")
async def users(
    request: fastapi.Request,
) -> dict[str, list[directory_store.Row]]:
    """Liste les utilisateurs avec leurs habilitations directes."""
    return {"users": await _directory(request).users()}


@admin.post("/users", status_code=201)
async def create_user(
    request: fastapi.Request, data: CreateUser
) -> directory_store.Row:
    """Crée le compte sans transmettre le mot de passe au stockage."""
    digest = await credentials.hash_password(data.password.get_secret_value())
    profile = data.model_dump(exclude={"password"})
    async with _write(request) as editor:
        return await editor.create_user(profile, digest)


@admin.put("/users/{uid}")
async def update_user(
    uid: Id, request: fastapi.Request, data: User
) -> directory_store.Row:
    """Remplace une fiche, sans permettre de se retirer l’administration."""
    own_account = request.state.user.user_id == uid
    if own_account and (not data.active or data.role != "admin"):
        raise fastapi.HTTPException(
            409,
            "Vous devez conserver votre accès administrateur.",
        )
    async with _write(request) as editor:
        return await editor.update_user(uid, data.model_dump())


@admin.delete("/users/{uid}")
async def delete_user(uid: Id, request: fastapi.Request) -> dict[str, bool]:
    """Supprime le compte d’un autre utilisateur et ses données privées."""
    if request.state.user.user_id == uid:
        raise fastapi.HTTPException(
            409,
            "Vous ne pouvez pas supprimer votre propre compte.",
        )
    async with _write(request) as editor:
        await editor.delete_user(uid)
    return {"ok": True}


@admin.post("/users/{uid}/revoke")
async def revoke(uid: Id, request: fastapi.Request) -> dict[str, bool]:
    """Déconnecte le compte de tous les postes."""
    async with _write(request) as editor:
        await editor.revoke(uid)
    return {"ok": True}


@admin.post("/users/{uid}/password")
async def reset_password(
    uid: Id,
    request: fastapi.Request,
    data: ResetPassword,
) -> dict[str, bool]:
    """Attribue un nouveau mot de passe à un autre compte."""
    if request.state.user.user_id == uid:
        raise fastapi.HTTPException(
            409,
            "Utilisez le changement de mot de passe de votre profil.",
        )
    digest = await credentials.hash_password(data.password.get_secret_value())
    async with _write(request) as editor:
        await editor.reset_password(uid, digest, data.must_change_password)
    return {"ok": True}


@router.put("/me/password")
async def change_password(
    request: fastapi.Request,
    data: ChangePassword,
) -> dict[str, bool]:
    """Change le mot de passe de l’utilisateur connecté."""
    actor = request.state.user
    if not actor.user_id:
        raise fastapi.HTTPException(
            403,
            "Cette connexion utilise une clé d’accès.",
        )
    try:
        changed = await credentials.change_password(
            actor.user_id,
            actor.version,
            actor.email,
            data.current_password.get_secret_value(),
            data.password.get_secret_value(),
        )
    except credentials.PasswordError as error:
        raise fastapi.HTTPException(400, str(error)) from error
    if not changed:
        raise fastapi.HTTPException(401, "Session révoquée.")
    return {"ok": True}


@admin.get("/groups")
async def groups(
    request: fastapi.Request,
) -> dict[str, list[directory_store.Row]]:
    """Liste les groupes et leurs membres."""
    return {"groups": await _directory(request).groups()}


@admin.post("/groups", status_code=201)
async def create_group(
    request: fastapi.Request, data: Group
) -> directory_store.Row:
    """Crée un groupe et ses habilitations."""
    async with _write(request) as editor:
        return await editor.save_group(data.model_dump())


@admin.put("/groups/{gid}")
async def update_group(
    gid: Id, request: fastapi.Request, data: Group
) -> directory_store.Row:
    """Remplace la fiche du groupe, ses membres et ses habilitations."""
    async with _write(request) as editor:
        return await editor.save_group(data.model_dump(), gid)


@admin.delete("/groups/{gid}")
async def delete_group(gid: Id, request: fastapi.Request) -> dict[str, bool]:
    """Retire un groupe sans supprimer ses membres."""
    async with _write(request) as editor:
        await editor.delete_group(gid)
    return {"ok": True}


router.include_router(admin)
