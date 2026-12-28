"""Tests d’intégration de la recherche hybride (rag.search) sur PostgreSQL.

La recherche vectorielle peut mal classer une référence exacte, par exemple un
numéro de requête, un identifiant ECLI, un numéro d’article ou un nom propre.
Le passage attendu reçoit ici la plus faible similarité vectorielle du corpus.
Seule la recherche lexicale peut donc le placer en tête.

Les vecteurs simulés permettent d’exécuter ces tests sans Ollama. Les passages
ont un identifiant de base réservé au test et sont supprimés à la fin. Hors
intégration continue, les tests sont ignorés si PostgreSQL est inaccessible.
"""

import config
import db
import embeddings
import pytest
import pytest_asyncio
from rag import search

AFFAIRE = "test-hybrid-search"

# La similarité cosinus avec la question vaut 1 pour _NEAR et 0 pour _FAR.
# Le vecteur du passage contenant la référence est orthogonal à celui de la question.
_NEAR = [1.0] + [0.0] * (config.EMBED_DIM - 1)
_FAR = [0.0, 1.0] + [0.0] * (config.EMBED_DIM - 2)


def _vec(v):
    return "[" + ",".join(str(x) for x in v) + "]"


# (source, texte, vecteur)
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
    assert "title" not in hits[0]
    assert hits[0]["score"] == pytest.approx(0.0, abs=1e-6)  # _FAR ⟂ _NEAR


async def test_affaire_filter_isolates_the_corpus():
    """Le filtre par affaire s'applique aux DEUX canaux (une fuite lexicale
    exposerait les pièces d'une autre affaire)."""
    hits = await search("requête", affaires=[AFFAIRE], top_k=10)
    assert hits
    assert {h["source"] for h in hits} <= {s for s, _, _ in _FIXTURES}


async def test_lexical_fallback_limits_access():
    from rag import lexical_search

    hits = await lexical_search("Brusco", [AFFAIRE])
    assert len(hits) == 1 and hits[0]["source"] == "brusco.pdf"
    assert "title" not in hits[0]
    assert await lexical_search("Brusco", ["absent"]) == []
    assert await search("Brusco", affaires=[]) == []
