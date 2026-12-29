"""Contrôle le découpage des sources en passages."""

import rag


def test_empty_and_blank():
    assert rag.chunk_text("") == []
    assert rag.chunk_text("   \n\t ") == []


def test_short_text_single_chunk():
    assert rag.chunk_text("bonjour") == ["bonjour"]


def test_long_text_is_split_within_size():
    chunks = rag.chunk_text("a" * 2000, chunk_size=800, overlap=150)
    assert len(chunks) > 1
    assert all(len(c) <= 800 for c in chunks)


def test_consecutive_chunks_overlap():
    text = "".join(str(i % 10) for i in range(2000))
    chunks = rag.chunk_text(text, chunk_size=800, overlap=150)
    # Le paramètre overlap fixe le nombre de caractères partagés entre deux
    # passages.
    assert chunks[0][-150:] == chunks[1][:150]


# --- découpage juridique (chunk_document) -----------------------------------


def test_chunk_document_returns_text_and_offsets():
    text = (
        "Article 1\nLe locataire paie le loyer.\nArticle "
        "2\nLe bailleur entretient."
    )
    out = rag.chunk_document(text)
    assert out and all(
        isinstance(c, str) and isinstance(off, int) for c, off in out
    )
    # Chaque position de départ doit se trouver dans le texte d’origine.
    for _c, off in out:
        assert 0 <= off < len(text)


def test_chunk_document_splits_on_articles():
    # deux articles assez longs pour ne pas être regroupés
    a1 = "Article 1\n" + "clause locative alpha. " * 40
    a2 = "Article 2\n" + "clause bailleur beta. " * 40
    out = rag.chunk_document(a1 + "\n" + a2)
    joined = " ".join(c for c, _ in out)
    assert "Article 1" in joined and "Article 2" in joined
    # Aucun passage ne doit réunir les deux articles.
    assert not any("Article 1" in c and "Article 2" in c for c, _ in out)


def test_chunk_document_offsets_increase():
    text = "\n".join(
        f"Article {i}\n" + "texte de la clause. " * 30 for i in range(1, 6)
    )
    offs = [off for _, off in rag.chunk_document(text)]
    assert offs == sorted(offs)


def test_chunk_document_fallback_plain_text():
    # pas de marqueur juridique → découpage par fenêtre, non vide
    out = rag.chunk_document("a" * 3000)
    assert len(out) > 1
    assert all(c for c, _ in out)


def test_chunks_always_belong_to_one_page():
    assert rag.document_segments("Page 1\n\n\n\nPage 3", [0, 8, 10]) == [
        ("Page 1", 0),
        ("Page 3", 10),
    ]
