"""
The RAG layer: hybrid search over PostgreSQL + pgvector.

Embeddings are computed locally by Ollama (see embeddings.py), so nothing goes
out over the network. They live in PostgreSQL through pgvector, behind a cosine
HNSW index for fast approximate search that scales.

The same PostgreSQL also carries the lexical index (tsvector/GIN). Law runs on
exact identifiers as much as on meaning: a docket number, an ECLI, an article
number, a date, an amount. Purely semantic search misses all of those, because a
number has no semantic neighbourhood. The two rankings are merged with reciprocal
rank fusion, see search().

Each row of `chunks` holds: affaire (case id), source (file), text (the passage),
page, embedding (vector of config.EMBED_DIM) and tsv (a generated column, the
lexical index). A search can be narrowed to one or more cases with a plain SQL
filter.
"""

import re

import config
import db
import embeddings
from db import pool
from extract import page_of


def _vec(v: list[float]) -> str:
    """Format a vector for pgvector: a '[...]' literal, cast to ::vector in SQL."""
    return "[" + ",".join(str(float(x)) for x in v) + "]"


def _window(
    text: str, base: int = 0, chunk_size: int = 800, overlap: int = 150
) -> list[tuple[str, int]]:
    """Sliding window, returning [(chunk, absolute offset in the original text)]."""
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


def chunk_text(text: str, chunk_size: int = 800, overlap: int = 150) -> list[str]:
    """Plain sliding window. The fallback when no legal structure is detected."""
    return [c for c, _ in _window(text, 0, chunk_size, overlap)]


# Structural markers of a French legal document, at the start of a line: articles,
# recitals, grounds, reasons, numbered paragraphs, headings.
_BOUNDARY = re.compile(
    r"^(?:"
    r"#{1,6}\s+"  # markdown headings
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
    """Split the text at legal boundaries, returning [(section, offset)]."""
    starts = [m.start() for m in _BOUNDARY.finditer(text)]
    bounds = sorted(set([0, *starts]))
    secs: list[tuple[str, int]] = []
    for i, s in enumerate(bounds):
        e = bounds[i + 1] if i + 1 < len(bounds) else len(text)
        if text[s:e].strip():
            secs.append((text[s:e], s))
    return secs


def chunk_document(
    text: str, chunk_size: int = 800, overlap: int = 150, max_section: int = 1200
) -> list[tuple[str, int]]:
    """Structure-aware chunking (article, paragraph, recital), as [(chunk, offset)].

    Consecutive small sections are packed together up to roughly chunk_size. A
    section of reasonable length (<= max_section) is kept whole, so an article is
    never cut in half. Only oversized blocks fall back to the sliding window. The
    offset is what lets a citation point back to the right page.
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


async def delete_source(affaire: str, source: str) -> None:
    """Drop one file's chunks within a case.

    This is what makes reindexing idempotent: we replace rather than duplicate.
    """
    async with pool.connection() as conn:
        await conn.execute(
            "DELETE FROM chunks WHERE affaire = %s AND source = %s", (affaire, source)
        )


async def index_document(
    text: str,
    source: str,
    affaire: str,
    page_offsets: list[int] | None = None,
    replace: bool = True,
) -> int:
    """Chunk, embed and insert one document. Returns the number of chunks.

    `page_offsets` (where each page starts) is what attaches a page number to
    every chunk, so citations can link straight to it.
    """
    if replace:
        await delete_source(affaire, source)
    segments = chunk_document(text)
    vectors = await embeddings.embed_passages([c for c, _ in segments])
    rows = [
        (affaire, source, c, page_of(off, page_offsets), _vec(v))
        for (c, off), v in zip(segments, vectors, strict=True)
    ]
    if rows:
        async with pool.connection() as conn:
            async with conn.cursor() as cur:
                await cur.executemany(
                    "INSERT INTO chunks (affaire, source, text, page, embedding) "
                    "VALUES (%s, %s, %s, %s, %s::vector)",
                    rows,
                )
    return len(rows)


# The hybrid query: two independent rankings merged by reciprocal rank fusion.
# See search() for the reasoning. The %(name)s placeholders are bound by psycopg.
_SEARCH_SQL = """
WITH q AS (
    SELECT s AS strict,
           CASE WHEN position('!' in s::text) > 0 THEN s
                ELSE replace(s::text, '&', '|')::tsquery END AS relaxed
    FROM websearch_to_tsquery(%(fts)s, %(query)s) AS s
),
vec AS (
    SELECT id, row_number() OVER (ORDER BY dist) AS rk
    FROM (
        SELECT id, embedding <=> %(qv)s::vector AS dist
        FROM chunks {where}
        ORDER BY dist LIMIT %(pool)s
    ) t
),
lex AS (
    SELECT id, full_match, row_number() OVER (ORDER BY full_match DESC, rank DESC) AS rk
    FROM (
        SELECT c.id,
               (c.tsv @@ q.strict) AS full_match,
               ts_rank_cd(c.tsv, CASE WHEN c.tsv @@ q.strict THEN q.strict
                                      ELSE q.relaxed END) AS rank
        FROM chunks c, q
        WHERE c.tsv @@ q.relaxed {and_where}
        ORDER BY full_match DESC, rank DESC LIMIT %(pool)s
    ) t
),
fused AS (
    SELECT COALESCE(vec.id, lex.id) AS id,
           COALESCE(lex.full_match, false) AS full_match,
           COALESCE(1.0 / (%(k)s + vec.rk), 0) + COALESCE(1.0 / (%(k)s + lex.rk), 0) AS rrf
    FROM vec FULL OUTER JOIN lex ON vec.id = lex.id
)
SELECT c.source, c.affaire, c.text, c.page,
       1 - (c.embedding <=> %(qv)s::vector) AS score
FROM fused f JOIN chunks c ON c.id = f.id
ORDER BY f.full_match DESC, f.rrf DESC, score DESC
LIMIT %(top_k)s
"""


async def search(query: str, affaires: list[str] | None = None, top_k: int = 5) -> list[dict]:
    """Hybrid search for the `top_k` most relevant passages, optionally narrowed
    to a list of cases.

    Two independent channels, then a merge.

    The **vector** channel (cosine, HNSW) catches meaning, so rephrasing the
    question still works. It is blind to exact identifiers though: a docket
    number, an ECLI, an amount have no semantic neighbourhood.

    The **lexical** channel (tsvector/GIN) catches exact form, in two tiers.
    Passages containing every term (`strict`) come first; the rest are ranked by
    ts_rank_cd on a relaxed OR variant. Without that tier a common term would
    drown out the rare one that actually discriminates. A negation ("-aveu")
    disables the relaxation: excluding something is an explicit choice by the
    user, and we take it literally.

    The merge is reciprocal rank fusion: sum 1/(k+rank) across channels. We fuse
    ranks rather than scores, because a cosine distance and a ts_rank_cd do not
    live on the same scale and no normalisation stays stable from one question to
    the next. A passage found by both channels therefore outranks one that
    dominates a single ranking.

    A full match (every term present) is promoted above the fusion, however. That
    corrects a known weakness of RRF: a passage seen by only one channel gets
    diluted, which is exactly what happens to an exact identifier, absent from the
    vector channel by construction. Measured on the corpus, this tier almost never
    fires on a natural-language question, since function words prevent "every term
    present", and does fire on a search by reference, which is precisely the case
    it targets. Inside the tier the ordering is still RRF, so meaning decides.

    `score` stays the cosine similarity, even for a passage surfaced by the
    lexical channel alone. It is interpretable and comparable across queries,
    unlike the RRF score, which is only an ordinal.
    """
    qv = _vec(await embeddings.embed_query(query))
    where = "WHERE affaire = ANY(%(affaires)s)" if affaires else ""
    and_where = "AND c.affaire = ANY(%(affaires)s)" if affaires else ""
    params = {
        "qv": qv,
        "query": query,
        "fts": config.FTS_CONFIG,
        "pool": max(config.SEARCH_CANDIDATES, top_k),
        "k": config.RRF_K,
        "top_k": top_k,
        "affaires": list(affaires) if affaires else None,
    }
    sql = _SEARCH_SQL.format(where=where, and_where=and_where)
    async with pool.connection() as conn:
        # When filtering by case, HNSW would otherwise fetch the global top-k and
        # only then filter, which can miss passages belonging to the case.
        # pgvector 0.8+ can widen the search until enough survive the filter.
        if affaires and db.HNSW_ITERATIVE_SCAN:
            await conn.execute("SET LOCAL hnsw.iterative_scan = 'relaxed_order'")
        cur = await conn.execute(sql, params)
        rows = await cur.fetchall()
    return [
        {"source": r[0], "affaire": r[1], "text": r[2], "page": r[3], "score": float(r[4])}
        for r in rows
    ]


async def delete_affaire_points(affaire: str) -> None:
    """Drop every chunk of a case, when the case itself is deleted."""
    async with pool.connection() as conn:
        await conn.execute("DELETE FROM chunks WHERE affaire = %s", (affaire,))


async def affaire_stats(affaire: str) -> dict:
    """Count a case's documents (distinct sources) and chunks."""
    async with pool.connection() as conn:
        cur = await conn.execute(
            "SELECT source, COUNT(*) FROM chunks WHERE affaire = %s GROUP BY source",
            (affaire,),
        )
        rows = await cur.fetchall()
    files = sorted(r[0] for r in rows)
    return {"documents": len(files), "chunks": sum(r[1] for r in rows), "files": files}
