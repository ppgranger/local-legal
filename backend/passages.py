"""Découpage des textes administratifs par section et par page."""

import re
from typing import NotRequired, TypedDict


class SearchHit(TypedDict):
    """Passage retenu par la recherche vectorielle, lexicale ou par titre."""

    source: str
    affaire: str
    text: str
    page: int | None
    score: float
    title: NotRequired[str]
    form_url: NotRequired[str]
    document_url: NotRequired[str]


def _window(
    text: str, base: int = 0, chunk_size: int = 800, overlap: int = 150
) -> list[tuple[str, int]]:
    """Associe chaque fenêtre à sa position absolue dans le texte."""
    out: list[tuple[str, int]] = []
    start = 0
    n = len(text)
    while start < n:
        end = start + chunk_size
        piece = text[start:end].strip()
        if piece:
            out.append((piece, base + start))
        if end >= n:
            break
        start = end - overlap
    return out


def chunk_text(
    text: str, chunk_size: int = 800, overlap: int = 150
) -> list[str]:
    """Découpe le texte par fenêtre glissante sans analyser sa structure."""
    return [c for c, _ in _window(text, 0, chunk_size, overlap)]


# Repérer en début de ligne les titres, paragraphes numérotés et formules
# usuelles des textes administratifs et juridiques français.
_BOUNDARY = re.compile(
    r"^(?:"
    r"#{1,6}\s+"  # Titres Markdown
    r"|Article\s+(?:premier|\d+)"  # Article 5, Article premier
    r"|ARTICLE\s+\d+"
    r"|Art\.\s*\d+"
    r"|§\s*\d+"  # § 12
    r"|Consid[ée]rant\b"  # "Considérant que…"
    r"|(?:Mais\s+)?[Aa]ttendu\s+qu[e']"  # Attendu que / Mais attendu qu'
    r"|Sur\s+le(?:s)?\s+\w+"  # "Sur le premier moyen…"
    r"|PAR\s+CES\s+MOTIFS"
    r"|D[ÉE]CIDE\b"
    r"|\d{1,3}[.)]\s"  # 1.  / 12)
    r"|[IVXLC]{1,4}[.)]\s"  # I.  / IV)
    r")",
    re.MULTILINE,
)


def _sections(text: str) -> list[tuple[str, int]]:
    """Renvoyer chaque section avec la position de son début dans le texte."""
    starts = [m.start() for m in _BOUNDARY.finditer(text)]
    bounds = sorted(set([0, *starts]))
    secs: list[tuple[str, int]] = []
    for i, s in enumerate(bounds):
        e = bounds[i + 1] if i + 1 < len(bounds) else len(text)
        if text[s:e].strip():
            secs.append((text[s:e], s))
    return secs


def chunk_document(
    text: str,
    chunk_size: int = 800,
    overlap: int = 150,
    max_section: int = 1200,
) -> list[tuple[str, int]]:
    """Découper le document en passages en respectant les limites des sections.

    Regrouper les petites sections consécutives jusqu’à `chunk_size` caractères.
    Seuls les blocs dépassant `max_section` sont découpés par fenêtre glissante.
    La position de chaque passage permet de retrouver la page à citer.
    """
    packed: list[tuple[str, int]] = []
    buf, buf_off = "", None
    for sec, off in _sections(text):
        if buf_off is None:
            buf, buf_off = sec, off
        elif len(buf) + len(sec) <= chunk_size:
            buf += sec
        else:
            packed.append((buf, buf_off))
            buf, buf_off = sec, off
    if buf_off is not None and buf.strip():
        packed.append((buf, buf_off))

    out: list[tuple[str, int]] = []
    for block, off in packed:
        if len(block) <= max_section:
            out.append((block.strip(), off))
        else:
            out.extend(_window(block, off, chunk_size, overlap))
    return out


def document_segments(
    text: str, page_offsets: list[int] | None
) -> list[tuple[str, int]]:
    """Maintient chaque passage dans les limites de sa page."""
    if not page_offsets:
        return chunk_document(text)
    ends = [*page_offsets[1:], len(text)]
    return [
        (chunk, start + offset)
        for start, end in zip(page_offsets, ends, strict=True)
        for chunk, offset in chunk_document(text[start:end])
    ]
