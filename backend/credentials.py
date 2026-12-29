"""Identification par adresse e-mail et mots de passe Argon2id.

Le calcul des empreintes s’exécute hors de la boucle réseau et sans réserver de
connexion à PostgreSQL. Un nombre limité de tâches se partage la mémoire.
"""

import asyncio
import functools
import secrets

import argon2
import email_validator
from argon2 import exceptions

import db
import directory_store

_hasher = argon2.PasswordHasher(type=argon2.Type.ID)
_password_slots = asyncio.Semaphore(2)


class PasswordError(ValueError):
    """Le mot de passe ne respecte pas les règles du compte."""


def normalize_email(value: str) -> str:
    """Normalise le courriel sans faire de requête DNS."""
    result = email_validator.validate_email(
        value.strip(), check_deliverability=False, test_environment=True
    )
    return result.normalized.casefold()


def validate_password(password: str) -> None:
    """Vérifie la longueur à la création ou au changement du mot de passe."""
    if not (15 <= len(password) <= 256 and password.strip()):
        raise PasswordError("Utilisez un mot de passe de 15 à 256 caractères.")


async def hash_password(password: str) -> str:
    """Calcule l’empreinte Argon2id d’un mot de passe déjà validé."""
    async with _password_slots:
        return await asyncio.to_thread(_hasher.hash, password)


@functools.cache
def _dummy_hash() -> str:
    return _hasher.hash(secrets.token_urlsafe(32))


def _verify(digest: str | None, password: str) -> bool:
    # Même calcul pour les comptes absents, suspendus ou actifs. La première
    # vérification prépare l’empreinte factice quelle que soit l’adresse.
    fallback = _dummy_hash()
    try:
        return _hasher.verify(digest or fallback, password) and bool(digest)
    except (exceptions.InvalidHashError, exceptions.VerificationError):
        return False


async def _check(email: str, password: str) -> directory_store.Row | None:
    async with db.pool.connection() as conn:
        account = await directory_store.credentials_for(conn, email)
    digest = account["password_hash"] if account else None
    async with _password_slots:
        valid = await asyncio.to_thread(_verify, digest, password)
    return account if valid else None


async def resolve(uid: str, version: int) -> directory_store.Row | None:
    """Recharge les droits de la session, y compris les groupes modifiés."""
    async with db.pool.connection() as conn:
        return await directory_store.identity(conn, uid, version)


async def authenticate(email: str, password: str) -> directory_store.Row | None:
    """Authentifie un compte en confirmant sa version après vérification.

    Args:
        email: Adresse fournie à la connexion.
        password: Mot de passe saisi, sans retrait des espaces.

    Returns:
        L’identité et les droits courants ou None lorsque la connexion échoue.
    """
    try:
        address = normalize_email(email)
    except email_validator.EmailNotValidError:
        address = ""
    account = await _check(address, password)
    if not account:
        return None
    async with db.pool.connection() as conn:
        return await directory_store.record_login(
            conn,
            account["id"],
            account["version"],
        )


async def change_password(
    uid: str,
    version: int,
    email: str,
    current: str,
    password: str,
) -> bool:
    """Vérifie l’ancien mot de passe et révoque toutes les sessions.

    Args:
        uid: Identifiant du compte connecté.
        version: Version de la session au début de la requête.
        email: Adresse du titulaire.
        current: Mot de passe à vérifier.
        password: Nouveau mot de passe validé.

    Returns:
        False si le compte ou sa version a changé pendant le calcul.

    Raises:
        PasswordError: Le mot de passe actuel est incorrect ou inchangé.
    """
    account = await _check(email, current)
    if not account:
        raise PasswordError("Mot de passe actuel incorrect.")
    if account["id"] != uid or account["version"] != version:
        return False
    if password == current:
        raise PasswordError(
            "Choisissez un mot de passe différent du précédent.",
        )
    digest = await hash_password(password)
    async with db.pool.connection() as conn:
        return await directory_store.change_password(conn, uid, version, digest)
