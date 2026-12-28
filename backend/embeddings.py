"""Encodage local des documents et des requêtes via Ollama /api/embed."""

import asyncio

import config
import httpx
import runtime


def _usable(vector) -> bool:
    # La distance cosinus exige un vecteur non nul de la dimension de l’index.
    # La comparaison avec la borne float32 de pgvector exclut aussi NaN et ±inf.
    return (
        isinstance(vector, list)
        and len(vector) == config.EMBED_DIM
        and any(vector)
        and all(type(value) in (float, int) and abs(value) <= 3.402823466e38 for value in vector)
    )


async def _embed_batch(texts: list[str], client: httpx.AsyncClient) -> list[list[float]]:
    """Encoder un lot de textes en un appel à `/api/embed`, dans l’ordre d’entrée.

    Regrouper les passages réduit le nombre de requêtes à Ollama. Lors d’un
    essai sur des passages de 655 caractères en moyenne, l’encodage représentait
    98,4 % du temps d’indexation. Le débit est passé de 5,3 passages par seconde
    en envoi individuel à 28,7 par lots de 128. Ces mesures dépendent du modèle,
    du matériel et des documents.
    """
    runtime.require_local(config.EMBED_MODEL, await runtime.models())
    resp = await client.post(
        f"{config.OLLAMA_HOST}/api/embed",
        json={"model": config.EMBED_MODEL, "input": texts},
    )
    resp.raise_for_status()
    try:
        vectors = resp.json()["embeddings"]
    except (TypeError, ValueError, KeyError) as exc:
        raise httpx.DecodingError("Réponse du modèle d’indexation illisible.") from exc
    if (
        not isinstance(vectors, list)
        or len(vectors) != len(texts)
        or not all(_usable(vector) for vector in vectors)
    ):
        # Valider chaque lot avant de regrouper les résultats. Un vecteur manquant
        # décalerait l’association entre les passages et les vecteurs du lot suivant.
        raise httpx.DecodingError("Lot de vecteurs incomplet ou incompatible avec l’index.")
    return vectors


async def embed_passages(texts: list[str]) -> list[list[float]]:
    """Encoder les passages pour l’indexation en conservant leur ordre.

    `EMBED_BATCH_SIZE` fixe la taille maximale des lots. `EMBED_CONCURRENCY`
    limite le nombre d’envois simultanés pour cet appel. `asyncio.gather`
    restitue les lots dans leur ordre initial, même si les réponses se croisent.
    """
    if not texts:
        return []
    prefix = config.EMBED_PASSAGE_PREFIX
    size = max(1, config.EMBED_BATCH_SIZE)
    lots = [texts[i : i + size] for i in range(0, len(texts), size)]
    sem = asyncio.Semaphore(config.EMBED_CONCURRENCY)
    async with httpx.AsyncClient(trust_env=False, timeout=600) as client:

        async def one_batch(lot: list[str]) -> list[list[float]]:
            async with sem:
                return await _embed_batch([prefix + t for t in lot], client)

        done = await asyncio.gather(*(one_batch(lot) for lot in lots))
    return [vector for lot in done for vector in lot]


async def embed_query(text: str) -> list[float]:
    """Encoder une requête avec son préfixe de recherche via `/api/embed`."""
    async with httpx.AsyncClient(trust_env=False, timeout=120) as client:
        return (await _embed_batch([config.EMBED_QUERY_PREFIX + text], client))[0]
