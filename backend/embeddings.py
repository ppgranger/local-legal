"""
Local embedding engine (Ollama).

Embeddings are computed by the same native Ollama instance that serves the chat
model, so they run on the Mac's Metal GPU — Docker Desktop does not expose the
GPU to containers, so anything running in-process here would be CPU-bound.
One runtime, one place to manage models, no torch in the image.

The default model is `bge-m3`: multilingual, strong on French legal text, and it
needs no query/passage prefixes. Prefixes remain configurable so a model that
does need them (E5 family) can be swapped in without touching this code.
"""

import asyncio

import config
import httpx


async def _embed_one(text: str, client: httpx.AsyncClient) -> list[float]:
    """One text, one request (`/api/embeddings`, legacy endpoint).

    Measured faster than the batch endpoint for a SINGLE text (149 ms vs 173 ms
    median), which is exactly the search path — so the query keeps using it.
    """
    resp = await client.post(
        f"{config.OLLAMA_HOST}/api/embeddings",
        json={"model": config.EMBED_MODEL, "prompt": text},
    )
    resp.raise_for_status()
    return resp.json()["embedding"]


async def _embed_batch(texts: list[str], client: httpx.AsyncClient) -> list[list[float]]:
    """One request for MANY texts (`/api/embed`, batch endpoint). Order preserved.

    Ollama embeds the whole batch in a single forward pass, which amortises the
    per-request overhead that dominated indexing. Measured on real chunks (655
    characters on average): 5.3 chunks/s one-by-one against 28.7 chunks/s in
    batches of 128 — indexing was 98.4 % embedding time, so the whole pipeline
    follows. On 100 000 chunks that is 5.3 hours down to under an hour.
    """
    resp = await client.post(
        f"{config.OLLAMA_HOST}/api/embed",
        json={"model": config.EMBED_MODEL, "input": texts},
    )
    resp.raise_for_status()
    return resp.json()["embeddings"]


async def embed_passages(texts: list[str]) -> list[list[float]]:
    """Embed documents for indexing. Order is preserved.

    Batches are sent in parallel: the batch amortises per-request overhead, the
    parallelism keeps the GPU busy while a response travels back.
    """
    if not texts:
        return []
    prefix = config.EMBED_PASSAGE_PREFIX
    size = max(1, config.EMBED_BATCH_SIZE)
    lots = [texts[i : i + size] for i in range(0, len(texts), size)]
    sem = asyncio.Semaphore(config.EMBED_CONCURRENCY)
    async with httpx.AsyncClient(timeout=600) as client:

        async def one_batch(lot: list[str]) -> list[list[float]]:
            async with sem:
                return await _embed_batch([prefix + t for t in lot], client)

        done = await asyncio.gather(*(one_batch(lot) for lot in lots))
    return [vector for lot in done for vector in lot]


async def embed_query(text: str) -> list[float]:
    """Embed a search query — single text, single request (cf. _embed_one)."""
    async with httpx.AsyncClient(timeout=120) as client:
        return await _embed_one(config.EMBED_QUERY_PREFIX + text, client)
