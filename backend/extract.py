"""Extraction locale de texte paginé et de tableaux."""

import bisect
import io
import logging
import pathlib
import zipfile
from collections.abc import Callable
from typing import Protocol

import docx
import openpyxl
import pdf2image
import pypdf
from defusedxml import ElementTree
from pytesseract import pytesseract

type Progress = Callable[[int, int], None]
type Document = tuple[str, list[int] | None]

log = logging.getLogger(__name__)

# En-dessous de ce nombre de caractères extraits d'une page, on considère qu'il
# s'agit d'un scan sans vraie couche texte et on bascule sur l'OCR.
_OCR_THRESHOLD = 40

# Résolution de rastérisation pour l'OCR (compromis qualité / vitesse).
_OCR_DPI = 200


def _pdf_text_pages(data: bytes) -> list[str]:
    reader = pypdf.PdfReader(io.BytesIO(data))
    return [(page.extract_text() or "") for page in reader.pages]


class _Recognize(Protocol):
    """Interface du moteur OCR pour la reconnaissance en français."""

    def __call__(self, image: object, /, *, lang: str, timeout: int) -> str: ...


def _ocr_page(
    data: bytes,
    number: int,
    recognize: _Recognize = pytesseract.image_to_string,
) -> str:
    """Charge une seule image à la fois pour les registres volumineux."""
    images = pdf2image.convert_from_bytes(
        data,
        dpi=_OCR_DPI,
        first_page=number,
        last_page=number,
        size=2600,
        timeout=60,
    )
    with images[0] as img:
        return recognize(img, lang="fra", timeout=90)


def _join_pages(pages: list[str]) -> tuple[str, list[int]]:
    """Concatène les pages en mémorisant la position de leur premier signe."""
    offsets = []
    position = 0
    for page in pages:
        offsets.append(position)
        position += len(page) + 2
    return "\n\n".join(pages), offsets


def _plain(data: bytes, progress: Progress | None) -> Document:
    if b"\0" in data:
        raise ValueError("Fichier binaire ou encodage non pris en charge.")
    try:
        return data.decode("utf-8-sig"), None
    except UnicodeDecodeError:
        return data.decode("cp1252", errors="replace"), None


def _pdf(data: bytes, progress: Progress | None) -> Document:
    pages = _pdf_text_pages(data)
    for i, original in enumerate(pages):
        if len(original.strip()) >= _OCR_THRESHOLD:
            continue
        try:
            recognized = _ocr_page(data, i + 1)
            if len(recognized.strip()) > len(original.strip()):
                pages[i] = recognized
        except Exception as exc:
            log.warning(
                "OCR indisponible page %d (%s)", i + 1, type(exc).__name__
            )
        if progress:
            progress(i + 1, len(pages))
    return _join_pages(pages)


def _check_archive(archive: zipfile.ZipFile) -> None:
    if sum(f.file_size for f in archive.infolist()) > 128 * 1024**2:
        raise ValueError("Document décompressé trop volumineux.")


def _odt(data: bytes, progress: Progress | None) -> Document:
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        _check_archive(archive)
        root = ElementTree.fromstring(archive.read("content.xml"))
    lines = (
        "".join(p.itertext())
        for p in root.iter()
        if p.tag.endswith(("}p", "}h"))
    )
    return "\n".join(lines), None


def _xlsx(data: bytes, progress: Progress | None) -> Document:
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        _check_archive(archive)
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
                cells = ["" if value is None else str(value) for value in row]
                if not any(value.strip() for value in cells):
                    continue
                if not has_values:
                    lines.append("# " + sheet.title)
                    has_values = True
                lines.append(" | ".join(cells))
        return "\n".join(lines), None
    finally:
        book.close()


def _docx(data: bytes, progress: Progress | None) -> Document:
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        _check_archive(archive)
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


_READERS: dict[str, Callable[[bytes, Progress | None], Document]] = {
    ".txt": _plain,
    ".md": _plain,
    ".csv": _plain,
    ".pdf": _pdf,
    ".odt": _odt,
    ".docx": _docx,
    ".xlsx": _xlsx,
}
SUPPORTED = set(_READERS)


def extract_pages(
    filename: str, data: bytes, progress: Progress | None = None
) -> Document | None:
    """Extrait le texte en conservant la pagination des PDF.

    Args:
        filename: Nom de la pièce avec son extension.
        data: Contenu original.
        progress: Notification de progression de l’OCR (page et total).

    Returns:
        Le texte et les positions de début de page, ou None pour un format
        inconnu. La liste des positions vaut None pour un format non paginé.

    Raises:
        ValueError: Le fichier contient des données binaires inattendues ou
            dépasse la taille maximale.
    """
    reader = _READERS.get(pathlib.Path(filename).suffix.lower())
    return reader(data, progress) if reader else None


def extract_text(
    filename: str, data: bytes, progress: Progress | None = None
) -> str | None:
    """Renvoie le texte sans pagination, ou None si le format est inconnu."""
    result = extract_pages(filename, data, progress=progress)
    return result[0] if result is not None else None


def page_of(offset: int, page_offsets: list[int] | None) -> int | None:
    """Renvoie le numéro de page à partir de 1, ou None sans pagination."""
    if not page_offsets:
        return None
    return bisect.bisect_right(page_offsets, offset)
