"""Routes de l’espace personnel et préparation des pièces de conversation."""

import uuid
from typing import Annotated, Any
from urllib import parse

import attachments
import config
import db
import fastapi
import personal_store

router = fastapi.APIRouter(prefix="/me/documents")
DocId = Annotated[str, fastapi.Path(max_length=64, pattern=r"^[^\x00]+$")]
MAX_DOCUMENTS = 200
QUOTA_BYTES = 500 * 1024**2


def _account_id(request: fastapi.Request) -> str:
    """Réserve l’espace privé aux comptes authentifiés par e-mail."""
    user = request.state.user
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
    async with db.pool.connection() as conn:
        items = await personal_store.inventory(conn, uid)
    return {
        "documents": items,
        "used_bytes": sum(item["size"] for item in items),
        "quota_bytes": QUOTA_BYTES,
        "max_documents": MAX_DOCUMENTS,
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
    async with db.pool.connection() as conn:
        usage = await personal_store.lock_usage(
            conn,
            uid,
            request.state.user.version,
        )
        if usage is None:
            raise fastapi.HTTPException(401, "Session expirée.")
        count, total = usage
        if count >= MAX_DOCUMENTS or total + doc["size"] > QUOTA_BYTES:
            raise fastapi.HTTPException(
                413,
                "Espace personnel plein. Supprimez un document puis réessayez.",
            )
        await file.seek(0)
        item = await personal_store.insert(conn, uid, doc, await file.read())
        if item is None:
            raise fastapi.HTTPException(
                409,
                "Nom déjà utilisé. Renommez le fichier avant de l’importer.",
            )
        return item


@router.get("/{doc_id}/file")
async def download(
    request: fastapi.Request,
    doc_id: DocId,
) -> fastapi.Response:
    """Télécharge l’original privé sans l’afficher dans le navigateur."""
    uid = _account_id(request)
    async with db.pool.connection() as conn:
        original = await personal_store.original(conn, uid, doc_id)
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
    async with db.pool.connection() as conn:
        if not await personal_store.delete(conn, uid, doc_id):
            raise fastapi.HTTPException(404, "Document introuvable.")


async def attachment(owner: str, doc_id: str) -> dict[str, Any]:
    """Prépare une copie du texte avec un nouvel identifiant propre au fil."""
    async with db.pool.connection() as conn:
        doc = await personal_store.text_for_chat(conn, owner, doc_id)
    if not doc:
        raise fastapi.HTTPException(404, "Document introuvable.")
    return {"id": uuid.uuid4().hex, **doc}
