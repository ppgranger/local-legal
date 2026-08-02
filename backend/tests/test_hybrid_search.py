"""Integration tests for hybrid retrieval (rag.search) against a real PostgreSQL.

The point of the lexical channel is a failure the vector channel cannot fix: an
exact reference (application number, ECLI, article number, proper noun) has no
semantic neighbourhood, so a dense embedding ranks it near-randomly. These tests
pin that behaviour by making the correct passage the WORST possible vector match
— if it still comes first, only the lexical channel can be responsible.

Embeddings are stubbed (no Ollama needed, so CI can run these) and every fixture
row lives under a dedicated affaire id that is deleted afterwards, so the
developer's real index is never touched. Skipped when PostgreSQL is unavailable.
"""

import config
import db
import embeddings
import pytest
import pytest_asyncio
from rag import search

AFFAIRE = "test-hybrid-search"

# Deux directions orthogonales : similarité cosinus 1.0 contre 0.0. Le passage
# « pertinent lexicalement » est délibérément placé sur la direction opposée à
# la question, pour qu'aucun classement vectoriel ne puisse le remonter.
_NEAR = [1.0] + [0.0] * (config.EMBED_DIM - 1)
_FAR = [0.0, 1.0] + [0.0] * (config.EMBED_DIM - 2)


def _vec(v):
    return "[" + ",".join(str(x) for x in v) + "]"


# (source, texte, embedding)
_FIXTURES = [
    ("brusco.pdf", "Requête no 1466/07 introduite par M. Brusco contre la France.", _FAR),
    ("vo.pdf", "La requête porte sur la protection de la vie prénatale.", _NEAR),
    ("morice.pdf", "La requête concerne la liberté d'expression d'un avocat.", _NEAR),
    ("medvedyev.pdf", "La requête vise la privation de liberté en haute mer.", _NEAR),
]


@pytest_asyncio.fixture
async def corpus(db_ready):
    """Insère un mini-corpus isolé, puis le supprime — quoi qu'il arrive."""
    async with db.pool.connection() as conn:
        for source, text, vector in _FIXTURES:
            await conn.execute(
                "INSERT INTO chunks (affaire, source, text, page, embedding) "
                "VALUES (%s, %s, %s, 1, %s::vector)",
                (AFFAIRE, source, text, _vec(vector)),
            )
    try:
        yield
    finally:
        async with db.pool.connection() as conn:
            await conn.execute("DELETE FROM chunks WHERE affaire = %s", (AFFAIRE,))


@pytest.fixture
def stub_query_vector(monkeypatch):
    """La question est encodée sur la direction _NEAR (Ollama n'est pas requis)."""

    async def _embed_query(_text):
        return _NEAR

    monkeypatch.setattr(embeddings, "embed_query", _embed_query)


pytestmark = pytest.mark.usefixtures("corpus", "stub_query_vector")


async def test_exact_reference_wins_despite_worst_vector_score():
    """Le cas qui justifie la fonctionnalité : un numéro de requête.

    « 1466/07 » n'a aucun voisinage sémantique ; le passage qui le contient est
    ici le PLUS ÉLOIGNÉ vectoriellement. Il doit néanmoins arriver premier.
    """
    hits = await search("requête no 1466/07", affaires=[AFFAIRE], top_k=3)
    assert hits[0]["source"] == "brusco.pdf"
    # Et c'est bien un choix lexical : sa similarité cosinus est la pire du lot.
    assert hits[0]["score"] < min(h["score"] for h in hits[1:])


async def test_proper_noun_is_found():
    """Un nom propre est du lexique pur, pas du sens."""
    hits = await search("M. Brusco", affaires=[AFFAIRE], top_k=3)
    assert hits[0]["source"] == "brusco.pdf"


async def test_semantic_channel_still_ranks_when_nothing_matches_lexically():
    """Aucun terme commun avec le corpus : seul le vectoriel peut répondre.
    Non-régression — l'ajout du lexical ne doit pas casser la recherche de sens."""
    hits = await search("zzzz yyyy xxxx", affaires=[AFFAIRE], top_k=4)
    # Le vectoriel classe, il ne filtre pas : les trois passages proches passent
    # devant, l'orthogonal ferme la marche.
    assert "brusco.pdf" not in [h["source"] for h in hits[:3]]
    assert hits[3]["source"] == "brusco.pdf"
    assert hits[3]["score"] == pytest.approx(0.0, abs=1e-6)


async def test_partial_overlap_falls_back_to_or_semantics():
    """Aucun passage ne contient TOUS les termes → la variante relâchée (OU)
    prend le relais, au lieu de ne rien retourner."""
    hits = await search("requête liberté expression avocat prénatale", affaires=[AFFAIRE], top_k=4)
    assert hits, "la relâche en OU doit éviter le résultat vide"
    assert hits[0]["source"] == "morice.pdf"


async def test_score_stays_a_cosine_similarity():
    """`score` reste interprétable (et non un score RRF) même pour un passage
    remonté par le seul canal lexical."""
    hits = await search("1466/07", affaires=[AFFAIRE], top_k=1)
    assert hits[0]["source"] == "brusco.pdf"
    assert hits[0]["score"] == pytest.approx(0.0, abs=1e-6)  # _FAR ⟂ _NEAR


async def test_affaire_filter_isolates_the_corpus():
    """Le filtre par affaire s'applique aux DEUX canaux (une fuite lexicale
    exposerait les pièces d'une autre affaire)."""
    hits = await search("requête", affaires=[AFFAIRE], top_k=10)
    assert hits
    assert {h["source"] for h in hits} <= {s for s, _, _ in _FIXTURES}
