"""Lecture locale des pièces d’un fil, sans dépôt dans les bases partagées."""

import asyncio
import re
import unicodedata
import uuid
from collections.abc import Iterator

import fastapi
from starlette import datastructures

import chat_types
import config
import corpus
import extract

# Le volume du texte d’une archive peut largement dépasser la taille de l’envoi.
MAX_TEXT = 2_000_000
_read_slots = asyncio.Semaphore(2)


async def read(upload: datastructures.UploadFile) -> chat_types.Attachment:
    """Extrait la pièce en limitant son volume et le nombre de lectures."""
    name = upload.filename or ""
    if not upload.size:
        raise fastapi.HTTPException(400, "Le document est vide.")
    if upload.size > config.MAX_UPLOAD_MB * 1024**2:
        raise fastapi.HTTPException(
            413, f"Limite par document : {config.MAX_UPLOAD_MB} Mo."
        )
    try:
        corpus.validate_upload_name(name)
    except ValueError as exc:
        raise fastapi.HTTPException(400, str(exc)) from exc

    async with _read_slots:
        try:
            result = await asyncio.to_thread(
                extract.extract_pages, name, await upload.read()
            )
        except Exception as exc:
            # Les erreurs de décodage peuvent exposer du contenu privé.
            raise fastapi.HTTPException(
                400,
                "Document illisible. Vérifiez le format "
                "et la protection par mot de passe.",
            ) from exc
    # Une couche texte PDF peut contenir des NUL, interdits en PostgreSQL.
    text = result[0].replace("\0", " ") if result else ""
    if result is None or not text.strip():
        raise fastapi.HTTPException(
            400,
            "Aucun texte lisible dans ce document. "
            "Vérifiez le fichier ou le scan.",
        )
    if len(text) > MAX_TEXT:
        raise fastapi.HTTPException(
            413,
            "Le texte dépasse 2 millions de caractères. Scindez le document.",
        )
    return {
        "id": uuid.uuid4().hex,
        "name": name,
        "size": upload.size,
        "text": text,
        "offsets": result[1],
    }


def label(source: chat_types.Source) -> str:
    """Construit le repère de la pièce avec son numéro de page éventuel."""
    page = f" p.{source['page']}" if source["page"] else ""
    return f"[Source: {source['source']}{page} · Pièce jointe]"


def _words(text: str) -> set[str]:
    folded = unicodedata.normalize("NFKD", text.casefold())
    folded = re.sub(r"[\u0300-\u036f]", "", folded)
    return set(re.findall(r"[^\W_]{4,}|\d+", folded))


def _pieces(text: str, length: int) -> Iterator[str]:
    """Découpe sans recouvrement en privilégiant les fins de phrase."""
    start = 0
    while start < len(text):
        end = start + length
        if end < len(text):
            for boundary in ("\n", ". ", " "):
                cut = text.rfind(boundary, start + length // 2, end)
                if cut > start:
                    end = cut + 1
                    break
        piece = text[start:end].strip()
        if piece:
            yield piece
        start = end


def _pages(document: chat_types.Attachment) -> list[chat_types.Source]:
    text, offsets = document["text"], document["offsets"]
    starts = offsets or [0]
    pages: list[chat_types.Source] = []
    for i, start in enumerate(starts):
        end = starts[i + 1] if i + 1 < len(starts) else len(text)
        excerpt = text[start:end].strip()
        if excerpt:
            pages.append(
                {
                    "kind": "attachment",
                    "source": document["name"],
                    "page": i + 1 if offsets else None,
                    "excerpt": excerpt,
                }
            )

    return pages


def _cost(source: chat_types.Source) -> int:
    return len(label(source)) + len(source["excerpt"]) + 3


def select_sources(
    document: chat_types.Attachment, question: str, budget: int
) -> tuple[list[chat_types.Source], bool]:
    """Retient les passages adaptés à la question et à la place disponible.

    Args:
        document: Texte de la pièce et positions de ses pages.
        question: Demande de l’agent, avec une éventuelle référence de page.
        budget: Nombre de caractères disponibles, repères inclus.

    Returns:
        Les passages dans l’ordre du document et un indicateur de sélection.

    Raises:
        ValueError: L’espace disponible ne suffit pas pour citer la pièce.
    """
    pages = _pages(document)
    if sum(map(_cost, pages)) <= budget:
        return pages, False

    # Pour une synthèse sans mots-clés, éviter de ne transmettre que le début.
    # Les questions ciblées peuvent retrouver un passage omis au tour précédent.
    overhead = max(len(label(p)) + 3 for p in pages)
    if budget <= overhead:
        raise ValueError("Contexte insuffisant pour inclure la pièce jointe.")
    size = min(900, max(160, budget // 4 - overhead), budget - overhead)
    pieces: list[chat_types.Source] = [
        {**page, "excerpt": part}
        for page in pages
        for part in _pieces(page["excerpt"], size)
    ]
    return _rank(pieces, question, budget, size, overhead), True


def _rank(
    pieces: list[chat_types.Source],
    question: str,
    budget: int,
    size: int,
    overhead: int,
) -> list[chat_types.Source]:
    wanted = _words(question)
    requested = {
        int(n)
        for n in re.findall(r"\b(?:page|p\.)\s*(\d{1,6})\b", question, re.I)
    }
    scores = [
        len(wanted & _words(p["excerpt"]))
        + (len(wanted) + 1 if p["page"] in requested else 0)
        for p in pieces
    ]
    ranked = sorted(range(len(pieces)), key=scores.__getitem__, reverse=True)
    chosen: set[int] = set()

    def include(i: int) -> None:
        nonlocal budget
        length = _cost(pieces[i])
        if i not in chosen and length <= budget:
            chosen.add(i)
            budget -= length

    slots = max(1, budget // (size + overhead))
    for i in ranked[: max(1, slots // 2)]:
        if scores[i]:
            include(i)
    # Répartir les autres extraits, y compris les premières et dernières pages.
    remaining = max(1, slots - len(chosen))
    for i in range(remaining):
        include(round(i * (len(pieces) - 1) / max(1, remaining - 1)))
    for i in ranked:
        if budget < overhead:
            break
        include(i)
    return [pieces[i] for i in sorted(chosen)]
