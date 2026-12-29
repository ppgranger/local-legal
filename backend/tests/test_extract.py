"""Vérifie la lecture des formats documentaires pris en charge."""

import zipfile

import docx
import openpyxl

import extract


def test_txt():
    assert extract.extract_text("note.txt", b"bonjour") == "bonjour"


def test_markdown():
    assert extract.extract_text("readme.md", b"# Titre") == "# Titre"


def test_unsupported_returns_none():
    assert extract.extract_text("photo.png", b"\x89PNG\r\n") is None


def test_docx(tmp_path):
    p = tmp_path / "piece.docx"
    doc = docx.Document()
    doc.add_paragraph("Première ligne")
    doc.add_paragraph("Seconde ligne")
    doc.save(p)

    text = extract.extract_text("piece.docx", p.read_bytes())
    assert "Première ligne" in text
    assert "Seconde ligne" in text


def test_supported_extensions():
    assert {".txt", ".md", ".pdf", ".docx"} <= extract.SUPPORTED


# --- pagination / n° de page ------------------------------------------------


def test_extract_pages_txt_has_no_pagination():
    text, offsets = extract.extract_pages("note.txt", b"bonjour")
    assert text == "bonjour"
    assert (
        offsets is None
    )  # Un format non paginé ne fournit aucune position de début de page.


def test_page_of_maps_offset_to_page():
    offsets = [0, 100, 250]  # 3 pages
    assert extract.page_of(0, offsets) == 1
    assert extract.page_of(50, offsets) == 1
    assert extract.page_of(100, offsets) == 2
    assert extract.page_of(300, offsets) == 3


def test_page_of_none_when_not_paginated():
    assert extract.page_of(42, None) is None
    assert extract.page_of(42, []) is None


def test_xlsx_and_csv(tmp_path):
    book = openpyxl.Workbook()
    book.active.append(["Dotation", 2500])
    path = tmp_path / "budget.xlsx"
    book.save(path)
    assert "Dotation | 2500" in extract.extract_text(
        path.name, path.read_bytes()
    )
    assert (
        extract.extract_text("budget.csv", "Montant;École".encode("cp1252"))
        == "Montant;École"
    )


def test_odt(tmp_path):
    path = tmp_path / "conseil.odt"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr(
            "content.xml",
            '<body xmlns:text="urn:test"><text:p>Compte '
            "<text:span>rendu</text:span></text:p></body>",
        )
    assert extract.extract_text(path.name, path.read_bytes()) == "Compte rendu"


def test_docx_includes_tables(tmp_path):
    doc = docx.Document()
    doc.add_table(1, 1).cell(0, 0).text = "Service urbanisme"
    path = tmp_path / "table.docx"
    doc.save(path)
    assert "Service urbanisme" in extract.extract_text(
        path.name, path.read_bytes()
    )


def test_mixed_pdf_preserves_pages_and_native_text(monkeypatch):
    native = "Procédure d’attribution des salles à des associations."
    monkeypatch.setattr(
        extract, "_pdf_text_pages", lambda data: [native, "", "Annexe"]
    )
    calls = []

    def ocr(data, number):
        calls.append(number)
        return "Texte numérisé" if number == 2 else ""

    monkeypatch.setattr(extract, "_ocr_page", ocr)
    text, offsets = extract.extract_pages("registre.pdf", b"fixture")
    assert calls == [2, 3]
    assert text == native + "\n\nTexte numérisé\n\nAnnexe"
    assert extract.page_of(text.index("Annexe"), offsets) == 3
