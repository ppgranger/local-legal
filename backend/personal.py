"""Routes de la bibliothèque de documents personnels."""

from typing import Annotated, Any
from urllib import parse

import fastapi

import attachments
import config
import personal_library
import personal_store
import sessions

router = fastapi.APIRouter(prefix="/me/documents")
DocId = Annotated[str, fastapi.Path(max_length=64, pattern=r"^[^\x00]+$")]


def _library(request: fastapi.Request) -> personal_library.Library:
    library: personal_library.Library = request.app.state.library
    return library


def _account_id(request: fastapi.Request) -> str:
    """Réserve l’espace privé aux comptes authentifiés par e-mail."""
    user: sessions.Identity = request.state.user
    if not user.user_id or user.owner != "user:" + user.user_id:
        raise fastapi.HTTPException(
            403,
            "Connectez-vous par e-mail pour utiliser cet espace.",
        )
    return user.user_id


@router.get("")
async def list_documents(request: fastapi.Request) -> dict[str, Any]:
    """Renvoie la liste privée et les limites de stockage du compte."""
    uid = _account_id(request)
    library = _library(request)
    items = await library.inventory(uid)
    return {
        "documents": items,
        "used_bytes": sum(item["size"] for item in items),
        "quota_bytes": library.quota_bytes,
        "max_documents": library.max_documents,
        "max_upload_bytes": config.MAX_UPLOAD_MB * 1024**2,
    }


@router.post("", status_code=201)
async def upload(
    request: fastapi.Request,
    file: fastapi.UploadFile,
) -> personal_store.Summary:
    """Enregistre le fichier et son texte sous le compte de l’expéditeur.

    Args:
        request: Requête contenant l’identité de la session.
        file: Original fourni dans le champ multipart file.

    Returns:
        Les métadonnées du document créé.

    Raises:
        fastapi.HTTPException: Accès refusé, fichier invalide, espace plein
            ou nom déjà utilisé.
    """
    uid = _account_id(request)
    # Partager la validation et l’OCR des pièces jointes sans conserver de
    # connexion PostgreSQL pendant une lecture potentiellement longue.
    doc = await attachments.read(file)
    await file.seek(0)
    try:
        return await _library(request).add(
            uid, request.state.user.version, doc, await file.read()
        )
    except personal_library.SessionExpiredError as error:
        raise fastapi.HTTPException(401, "Session expirée.") from error
    except personal_library.QuotaExceededError as error:
        raise fastapi.HTTPException(
            413,
            "Espace personnel plein. Supprimez un document puis réessayez.",
        ) from error
    except personal_library.DuplicateNameError as error:
        raise fastapi.HTTPException(
            409,
            "Nom déjà utilisé. Renommez le fichier avant de l’importer.",
        ) from error


@router.get("/{doc_id}/file")
async def download(
    request: fastapi.Request,
    doc_id: DocId,
) -> fastapi.Response:
    """Télécharge l’original privé sans l’afficher dans le navigateur."""
    uid = _account_id(request)
    original = await _library(request).original(uid, doc_id)
    if not original:
        raise fastapi.HTTPException(404, "Document introuvable.")
    name, data = original
    disposition = "attachment; filename*=UTF-8''" + parse.quote(name, safe="")
    return fastapi.Response(
        content=data,
        media_type="application/octet-stream",
        headers={"Content-Disposition": disposition},
    )


@router.delete("/{doc_id}", status_code=204)
async def delete(request: fastapi.Request, doc_id: DocId) -> None:
    """Supprime le fichier uniquement si le compte en est propriétaire."""
    uid = _account_id(request)
    if not await _library(request).delete(uid, doc_id):
        raise fastapi.HTTPException(404, "Document introuvable.")
