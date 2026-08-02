from extract import SUPPORTED, extract_pages, extract_text, page_of


def test_txt():
    assert extract_text("note.txt", b"bonjour") == "bonjour"


def test_markdown():
    assert extract_text("readme.md", b"# Titre") == "# Titre"


def test_unsupported_returns_none():
    assert extract_text("photo.png", b"\x89PNG\r\n") is None


def test_docx(tmp_path):
    from docx import Document

    p = tmp_path / "piece.docx"
    doc = Document()
    doc.add_paragraph("Première ligne")
    doc.add_paragraph("Seconde ligne")
    doc.save(p)

    text = extract_text("piece.docx", p.read_bytes())
    assert "Première ligne" in text
    assert "Seconde ligne" in text


def test_supported_extensions():
    assert {".txt", ".md", ".pdf", ".docx"} <= SUPPORTED


# --- pagination / n° de page ------------------------------------------------


def test_extract_pages_txt_has_no_pagination():
    text, offsets = extract_pages("note.txt", b"bonjour")
    assert text == "bonjour"
    assert offsets is None  # formats non paginés → pas d'offsets


def test_page_of_maps_offset_to_page():
    offsets = [0, 100, 250]  # 3 pages
    assert page_of(0, offsets) == 1
    assert page_of(50, offsets) == 1
    assert page_of(100, offsets) == 2
    assert page_of(300, offsets) == 3


def test_page_of_none_when_not_paginated():
    assert page_of(42, None) is None
    assert page_of(42, []) is None
