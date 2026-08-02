"""Tests for the embedding engine (Ollama-backed).

Ollama itself is stubbed — these tests must run without a running Ollama. What
they pin is the contract the rest of the RAG relies on: order preservation
(vectors are zipped with their chunks at insert time), prefix handling (needed
if an E5-family model is ever swapped in), the model actually requested, and the
split between the two Ollama endpoints — batch for indexing, single for queries,
which is a measured performance choice, not an accident.
"""

import config
import embeddings
import pytest


class _StubClient:
    """Stands in for httpx.AsyncClient: records payloads, returns fake vectors.

    Serves both endpoints, so a test can assert which one was used.
    """

    def __init__(self, sink):
        self.sink = sink

    async def post(self, url, json):
        self.sink.append({"url": url, **json})
        batch = url.endswith("/api/embed")
        texts = json["input"] if batch else [json["prompt"]]
        vectors = [[float(len(t)), 0.5] for t in texts]

        class _Resp:
            @staticmethod
            def raise_for_status():
                return None

            @staticmethod
            def json():
                return {"embeddings": vectors} if batch else {"embedding": vectors[0]}

        return _Resp()

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


@pytest.fixture
def sent(monkeypatch):
    """Captures the payloads that would have been sent to Ollama."""
    payloads: list[dict] = []
    monkeypatch.setattr(embeddings.httpx, "AsyncClient", lambda **kw: _StubClient(payloads))
    return payloads


def _texts(payload: dict) -> list[str]:
    return payload.get("input") or [payload["prompt"]]


async def test_passages_are_embedded_with_the_configured_model(sent):
    await embeddings.embed_passages(["premier", "second"])
    assert [p["model"] for p in sent] == [config.EMBED_MODEL] * len(sent)
    envoyes = {t for p in sent for t in _texts(p)}
    assert envoyes == {
        config.EMBED_PASSAGE_PREFIX + "premier",
        config.EMBED_PASSAGE_PREFIX + "second",
    }


async def test_indexing_uses_the_batch_endpoint(sent):
    """Un seul appel pour tout un lot : c'est ce qui fait passer l'indexation de
    5,3 à 28,7 chunks/s (mesuré sur chunks réels), et elle est à 98 % embedding."""
    await embeddings.embed_passages([f"chunk {i}" for i in range(10)])
    assert len(sent) == 1
    assert sent[0]["url"].endswith("/api/embed")
    assert len(sent[0]["input"]) == 10


async def test_long_input_is_split_into_batches(sent, monkeypatch):
    monkeypatch.setattr(config, "EMBED_BATCH_SIZE", 4)
    await embeddings.embed_passages([f"c{i}" for i in range(10)])
    assert [len(p["input"]) for p in sent] == [4, 4, 2]


async def test_query_uses_the_single_endpoint(sent):
    """La recherche n'embarque qu'un texte, où le point d'entrée unitaire est
    plus rapide que le lot (149 ms contre 173 ms)."""
    await embeddings.embed_query("droit au silence")
    assert len(sent) == 1
    assert sent[0]["url"].endswith("/api/embeddings")
    assert sent[0]["prompt"] == config.EMBED_QUERY_PREFIX + "droit au silence"


async def test_prefixes_are_applied_when_configured(sent, monkeypatch):
    """bge-m3 needs no prefix, but an E5 swap must still be honoured — the
    asymmetry is what makes those models work."""
    monkeypatch.setattr(config, "EMBED_QUERY_PREFIX", "query: ")
    monkeypatch.setattr(config, "EMBED_PASSAGE_PREFIX", "passage: ")
    await embeddings.embed_passages(["texte"])
    await embeddings.embed_query("texte")
    assert sent[0]["input"] == ["passage: texte"]
    assert sent[1]["prompt"] == "query: texte"


async def test_embed_query_returns_a_flat_vector(sent):
    vector = await embeddings.embed_query("test")
    assert vector == [float(len(config.EMBED_QUERY_PREFIX + "test")), 0.5]


async def test_passage_order_is_preserved_across_batches(sent, monkeypatch):
    """Les vecteurs sont appariés aux chunks à l'insertion : un réordonnancement
    ici rattacherait silencieusement chaque passage au mauvais texte. Le découpage
    en lots parallèles rend ce risque réel — d'où ce test sur plusieurs lots."""
    monkeypatch.setattr(config, "EMBED_BATCH_SIZE", 2)
    longueurs = [1, 3, 2, 5, 4]
    vectors = await embeddings.embed_passages(["x" * n for n in longueurs])
    base = len(config.EMBED_PASSAGE_PREFIX)
    assert [v[0] for v in vectors] == [base + n for n in longueurs]


async def test_empty_input_skips_the_call(sent):
    assert await embeddings.embed_passages([]) == []
    assert sent == []
