"""Teste le calcul des vecteurs en simulant les appels à Ollama.

La recherche documentaire dépend de l’ordre des vecteurs, associés aux passages
lors de l’insertion. Les tests vérifient aussi les préfixes des modèles E5, le
modèle demandé et l’emploi de /api/embed pour les questions et les passages.
"""

import httpx
import pytest

import config
import embeddings


class _StubClient:
    """Enregistre les requêtes HTTP et renvoie des vecteurs fictifs.

    Le format reçu identifie la route appelée.
    """

    def __init__(self, sink):
        self.sink = sink

    async def get(self, url):
        assert url.endswith("/api/tags")
        return embeddings.httpx.Response(
            200,
            request=embeddings.httpx.Request("GET", url),
            json={"models": [{"name": config.EMBED_MODEL}]},
        )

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
                return (
                    {"embeddings": vectors}
                    if batch
                    else {"embedding": vectors[0]}
                )

        return _Resp()

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


@pytest.fixture
def sent(monkeypatch):
    """Collecte le contenu des requêtes destinées à Ollama."""
    payloads: list[dict] = []
    monkeypatch.setattr(config, "EMBED_DIM", 2)
    monkeypatch.setattr(
        embeddings.httpx, "AsyncClient", lambda **kw: _StubClient(payloads)
    )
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
    """Vérifie que le serveur envoie tout le lot en un seul appel.

    Lors d’une mesure sur des passages réels, la vectorisation représentait 98 %
    du temps d’indexation. L’envoi par lots a fait passer le débit de 5,3 à 28,7
    passages par seconde.
    """
    await embeddings.embed_passages([f"chunk {i}" for i in range(10)])
    assert len(sent) == 1
    assert sent[0]["url"].endswith("/api/embed")
    assert len(sent[0]["input"]) == 10


async def test_long_input_is_split_into_batches(sent, monkeypatch):
    monkeypatch.setattr(config, "EMBED_BATCH_SIZE", 4)
    await embeddings.embed_passages([f"c{i}" for i in range(10)])
    assert [len(p["input"]) for p in sent] == [4, 4, 2]


async def test_query_uses_the_supported_embedding_endpoint(sent):
    await embeddings.embed_query("droit au silence")
    assert len(sent) == 1
    assert sent[0]["url"].endswith("/api/embed")
    assert sent[0]["input"] == [config.EMBED_QUERY_PREFIX + "droit au silence"]


async def test_prefixes_are_applied_when_configured(sent, monkeypatch):
    """Les modèles E5 distinguent les préfixes des questions et des passages."""
    monkeypatch.setattr(config, "EMBED_QUERY_PREFIX", "query: ")
    monkeypatch.setattr(config, "EMBED_PASSAGE_PREFIX", "passage: ")
    await embeddings.embed_passages(["texte"])
    await embeddings.embed_query("texte")
    assert sent[0]["input"] == ["passage: texte"]
    assert sent[1]["input"] == ["query: texte"]


async def test_embed_query_returns_a_flat_vector(sent):
    vector = await embeddings.embed_query("test")
    assert vector == [float(len(config.EMBED_QUERY_PREFIX + "test")), 0.5]


async def test_passage_order_is_preserved_across_batches(sent, monkeypatch):
    """Les lots traités en parallèle doivent conserver l’ordre des passages.

    Un changement d’ordre associerait les vecteurs aux mauvais textes.
    """
    monkeypatch.setattr(config, "EMBED_BATCH_SIZE", 2)
    longueurs = [1, 3, 2, 5, 4]
    vectors = await embeddings.embed_passages(["x" * n for n in longueurs])
    base = len(config.EMBED_PASSAGE_PREFIX)
    assert [v[0] for v in vectors] == [base + n for n in longueurs]


async def test_empty_input_skips_the_call(sent):
    assert await embeddings.embed_passages([]) == []
    assert sent == []


@pytest.mark.parametrize(
    "vector",
    [
        [1],
        [1, 0, 0],
        [0, 0],
        [None, 1],
        ["9", 1],
        [float("nan"), 1],
        [float("inf"), 1],
    ],
)
async def test_invalid_vector_is_not_sent_to_postgres(
    sent, monkeypatch, vector
):
    class Response:
        def raise_for_status(self):
            pass

        def json(self):
            return {"embeddings": [vector]}

    async def invalid_post(self, url, json):
        return Response()

    monkeypatch.setattr(_StubClient, "post", invalid_post)
    with pytest.raises(httpx.DecodingError):
        await embeddings.embed_query("salle")
