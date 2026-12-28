"""Extraction locale du texte et des tableaux. Les PDF conservent leur pagination."""

import io
import logging
from pathlib import Path
from zipfile import ZipFile

log = logging.getLogger(__name__)

# Extensions prises en charge par le sélecteur de dossier de l'admin.
SUPPORTED = {".txt", ".md", ".pdf", ".docx", ".odt", ".csv", ".xlsx"}

# En-dessous de ce nombre de caractères extraits d'une page, on considère qu'il
# s'agit d'un scan sans vraie couche texte et on bascule sur l'OCR.
_OCR_THRESHOLD = 40

# Résolution de rastérisation pour l'OCR (compromis qualité / vitesse).
_OCR_DPI = 200


def _pdf_text_pages(data: bytes) -> list[str]:
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(data))
    return [(page.extract_text() or "") for page in reader.pages]


def _ocr_page(data: bytes, number: int) -> str:
    """Ne charger qu'une image à la fois, y compris pour les registres volumineux."""
    import pytesseract
    from pdf2image import convert_from_bytes

    images = convert_from_bytes(
        data, dpi=_OCR_DPI, first_page=number, last_page=number, size=2600, timeout=60
    )
    with images[0] as img:
        return pytesseract.image_to_string(img, lang="fra", timeout=90)


def _join_pages(pages: list[str]) -> tuple[str, list[int]]:
    """Concatène les pages et renvoie (texte complet, offsets de début de page).
    offsets[i] = position (en caractères) où commence la page i dans le texte."""
    full = ""
    offsets: list[int] = []
    for i, p in enumerate(pages):
        offsets.append(len(full))
        full += p
        if i < len(pages) - 1:
            full += "\n\n"
    return full, offsets


def extract_pages(filename: str, data: bytes, progress=None) -> tuple[str, list[int] | None] | None:
    """Extraction avec pagination. Renvoie (texte, offsets_de_page) où
    offsets_de_page permet de retrouver le n° de page d'un passage (pour les
    citations cliquables). offsets vaut None pour les formats non paginés
    (txt/md/docx). Renvoie None si le format n'est pas géré."""
    ext = Path(filename).suffix.lower()

    if ext in (".txt", ".md", ".csv"):
        if b"\0" in data:
            raise ValueError("Fichier binaire ou encodage non pris en charge.")
        try:
            return data.decode("utf-8-sig"), None
        except UnicodeDecodeError:
            return data.decode("cp1252", errors="replace"), None

    if ext == ".pdf":
        pages = _pdf_text_pages(data)
        # Un registre peut mélanger pages natives, scans et annexes numérisées.
        for i, original in enumerate(pages):
            if len(original.strip()) >= _OCR_THRESHOLD:
                continue
            try:
                recognized = _ocr_page(data, i + 1)
                if len(recognized.strip()) > len(original.strip()):
                    pages[i] = recognized
            except Exception as exc:
                log.warning("OCR indisponible page %d (%s)", i + 1, type(exc).__name__)
            if progress:
                progress(i + 1, len(pages))
        full, offsets = _join_pages(pages)
        return full, offsets

    if ext in {".docx", ".xlsx", ".odt"}:
        with ZipFile(io.BytesIO(data)) as archive:
            if sum(f.file_size for f in archive.infolist()) > 128 * 1024**2:
                raise ValueError("Document décompressé trop volumineux.")
            if ext == ".odt":
                from defusedxml.ElementTree import fromstring

                root = fromstring(archive.read("content.xml"))
                return "\n".join(
                    "".join(p.itertext()) for p in root.iter() if p.tag.endswith(("}p", "}h"))
                ), None

    if ext == ".xlsx":
        import openpyxl

        book = openpyxl.load_workbook(
            io.BytesIO(data), read_only=True, data_only=True, keep_links=False
        )
        lines = []
        try:
            for sheet in book:
                if sheet.sheet_state != "visible":
                    continue
                if (sheet.max_column or 0) * (sheet.max_row or 0) > 2_000_000:
                    raise ValueError("Feuille trop volumineuse.")
                has_values = False
                for row in sheet.iter_rows(values_only=True):
                    if not any(value is not None and str(value).strip() for value in row):
                        continue
                    if not has_values:
                        lines.append("# " + sheet.title)
                        has_values = True
                    lines.append(" | ".join("" if value is None else str(value) for value in row))
            return "\n".join(lines), None
        finally:
            book.close()

    if ext == ".docx":
        import docx

        document = docx.Document(io.BytesIO(data))
        lines = []
        for element in document.iter_inner_content():
            if isinstance(element, docx.table.Table):
                for row in element.rows:
                    cells = [c.text for c in row.cells]
                    if any(value.strip() for value in cells):
                        lines.append(" | ".join(cells))
            else:
                lines.append(element.text)
        return "\n".join(lines), None

    return None


def extract_text(filename: str, data: bytes, progress=None) -> str | None:
    """Renvoie le texte extrait, ou None si le format n'est pas géré.
    `progress(page, total)` est appelé pendant l'OCR d'un PDF scanné."""
    r = extract_pages(filename, data, progress=progress)
    return r[0] if r is not None else None


def page_of(offset: int, page_offsets: list[int] | None) -> int | None:
    """N° de page (1-indexé) d'un passage situé à `offset`, ou None si non paginé."""
    if not page_offsets:
        return None
    import bisect

    return bisect.bisect_right(page_offsets, offset)
