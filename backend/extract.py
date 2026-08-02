"""
Extraction de texte brut à partir des formats d'un dossier juridique :
texte, PDF (avec OCR de secours), Word.

Tout se fait en local :
- PDF « natifs » (couche texte) → pypdf
- PDF scannés (images) → OCR local via Tesseract (langue française)
- .docx → python-docx

Aucune donnée n'est envoyée à un service externe.
"""

import io
import logging
from pathlib import Path

log = logging.getLogger(__name__)

# Extensions prises en charge par le sélecteur de dossier de l'admin.
SUPPORTED = {".txt", ".md", ".pdf", ".docx"}

# En-dessous de ce nombre de caractères extraits d'un PDF, on considère qu'il
# s'agit d'un scan sans vraie couche texte et on bascule sur l'OCR.
_OCR_THRESHOLD = 40

# Résolution de rastérisation pour l'OCR (compromis qualité / vitesse).
_OCR_DPI = 200


def _pdf_text_pages(data: bytes) -> list[str]:
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(data))
    return [(page.extract_text() or "") for page in reader.pages]


def _pdf_ocr_pages(data: bytes, progress=None) -> list[str]:
    """OCR local d'un PDF scanné. Nécessite Tesseract (langue fra) + Poppler.
    `progress(page, total)` est appelé après chaque page (pour le suivi)."""
    import pytesseract
    from pdf2image import convert_from_bytes

    images = convert_from_bytes(data, dpi=_OCR_DPI)
    total = len(images)
    pages = []
    for i, img in enumerate(images):
        pages.append(pytesseract.image_to_string(img, lang="fra"))
        if progress:
            progress(i + 1, total)
    return pages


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

    if ext in (".txt", ".md"):
        return data.decode("utf-8", errors="ignore"), None

    if ext == ".pdf":
        pages = _pdf_text_pages(data)
        # PDF scanné (peu ou pas de texte natif) → OCR de secours.
        if sum(len(p.strip()) for p in pages) < _OCR_THRESHOLD:
            try:
                pages = _pdf_ocr_pages(data, progress=progress)
            except Exception as e:
                # OCR indisponible (Tesseract/Poppler absents) : on renvoie ce
                # qu'on a plutôt que d'échouer tout le lot.
                log.warning("OCR indisponible pour %s : %s", filename, e)
        full, offsets = _join_pages(pages)
        return full, offsets

    if ext == ".docx":
        import docx

        document = docx.Document(io.BytesIO(data))
        return "\n".join(p.text for p in document.paragraphs), None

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
