"""Indexation et recherche hybride dans les bases documentaires de Public AI.

Ollama calcule les vecteurs en local via `embeddings.py`. PostgreSQL combine
un index HNSW de pgvector pour la recherche par similarité cosinus et un index
GIN pour la recherche en texte intégral. Ce second index aide à retrouver les
références précises, comme un numéro de dossier, une date ou un montant.

Chaque ligne de `chunks` associe un passage (`text`) à sa base (`affaire`),
à sa source (chemin relatif du fichier ou URL de la page copiée) et à sa page
pour un PDF. Elle contient aussi le vecteur `embedding` de dimension
`config.EMBED_DIM` et la colonne `tsv` calculée à partir du texte.
"""

import re
from contextlib import nullcontext

import config
import db
import embeddings
from db import pool
from extract import page_of


def _vec(v: list[float]) -> str:
    """Sérialiser le vecteur au format `[...]` pour la conversion SQL `::vector`."""
    return "[" + ",".join(str(float(x)) for x in v) + "]"


def _window(
    text: str, base: int = 0, chunk_size: int = 800, overlap: int = 150
) -> list[tuple[str, int]]:
    """Découper par fenêtre glissante et associer à chaque passage sa position absolue."""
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
    """Découper le texte par fenêtre glissante sans tenir compte de sa structure."""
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
    text: str, chunk_size: int = 800, overlap: int = 150, max_section: int = 1200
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


async def delete_source(affaire: str, source: str) -> None:
    """Retirer de la base indiquée tous les passages d’une source."""
    async with pool.connection() as conn:
        await conn.execute(
            "DELETE FROM chunks WHERE affaire = %s AND source = %s", (affaire, source)
        )


def document_segments(text: str, page_offsets: list[int] | None) -> list[tuple[str, int]]:
    """Éviter qu’un passage attribué à une page contienne du texte de la suivante."""
    if not page_offsets:
        return chunk_document(text)
    ends = [*page_offsets[1:], len(text)]
    return [
        (chunk, start + offset)
        for start, end in zip(page_offsets, ends, strict=True)
        for chunk, offset in chunk_document(text[start:end])
    ]


async def index_document(
    text: str,
    source: str,
    affaire: str,
    page_offsets: list[int] | None = None,
    replace: bool = True,
    *,
    connection=None,
    title: str = "",
) -> int:
    """Découper, encoder et indexer un document. Renvoyer le nombre de passages.

    Les positions de début de page dans `page_offsets` permettent de rattacher
    chaque passage à sa page. Par défaut, la nouvelle version remplace les
    passages de la même source dans la base. Fournir `connection` pour publier
    plusieurs documents dans une même transaction.
    """
    segments = document_segments(text, page_offsets)
    if not segments or len(segments) > 25000:
        raise ValueError("Nombre de passages non pris en charge.")
    # Un seul lot de vecteurs reste en mémoire.
    batch_size = min(256, config.EMBED_BATCH_SIZE * config.EMBED_CONCURRENCY)
    scope = pool.connection() if connection is None else nullcontext(connection)
    async with scope as conn, conn.cursor() as cur:
        if replace:
            await cur.execute(
                "DELETE FROM chunks WHERE affaire = %s AND source = %s", (affaire, source)
            )
        for start in range(0, len(segments), batch_size):
            batch = segments[start : start + batch_size]
            # Le titre donne du contexte aux passages éloignés de l'en-tête.
            # Le passage cité reste le texte original, sans ajout.
            vectors = await embeddings.embed_passages(
                [f"{title}\n{chunk}" if title else chunk for chunk, _ in batch]
            )
            rows = [
                (affaire, source, chunk, page_of(offset, page_offsets), _vec(vector))
                for (chunk, offset), vector in zip(batch, vectors, strict=True)
            ]
            await cur.executemany(
                "INSERT INTO chunks (affaire, source, text, page, embedding) "
                "VALUES (%s, %s, %s, %s, %s::vector)",
                rows,
            )
    return len(segments)


# La fusion par rang réciproque (RRF) combine les deux classements indépendants.
# rank() donne le même poids aux ex æquo pour éviter qu’un ordre arbitraire
# annule l’avantage d’une meilleure correspondance lexicale.
# Psycopg lie les paramètres de la forme %(name)s.
_SEARCH_SQL = """
WITH q AS (
    SELECT s AS strict,
           CASE WHEN position('!' in s::text) > 0 THEN s
                ELSE replace(s::text, '&', '|')::tsquery END AS relaxed
    FROM websearch_to_tsquery(%(fts)s, %(query)s) AS s
),
vec AS (
    SELECT id, rank() OVER (ORDER BY dist) AS rk
    FROM (
        SELECT id, embedding <=> %(qv)s::vector AS dist
        FROM chunks {where}
        ORDER BY dist LIMIT %(pool)s
    ) t
),
lex AS (
    SELECT id, full_match, rank() OVER (ORDER BY full_match DESC, rank DESC) AS rk
    FROM (
        SELECT c.id,
               (c.tsv @@ q.strict) AS full_match,
               ts_rank_cd(c.tsv, CASE WHEN c.tsv @@ q.strict THEN q.strict
                                      ELSE q.relaxed END) AS rank
        FROM chunks c, q
        WHERE c.tsv @@ q.relaxed {and_where}
        ORDER BY full_match DESC, rank DESC, c.id LIMIT %(pool)s
    ) t
),
fused AS (
    SELECT COALESCE(vec.id, lex.id) AS id,
           COALESCE(lex.full_match, false) AS full_match,
           COALESCE(1.0 / (%(k)s + vec.rk), 0) + COALESCE(1.0 / (%(k)s + lex.rk), 0) AS rrf
    FROM vec FULL OUTER JOIN lex ON vec.id = lex.id
)
SELECT c.source, c.affaire, c.text, c.page,
       1 - (c.embedding <=> %(qv)s::vector) AS score, p.title
FROM fused f JOIN chunks c ON c.id = f.id
LEFT JOIN site_pages p ON p.affaire = c.affaire AND p.url = c.source
ORDER BY f.full_match DESC, f.rrf DESC, score DESC, c.id
LIMIT %(top_k)s
"""


def _search_hit(source, affaire, text, page, score, title=None) -> dict:
    hit = {"source": source, "affaire": affaire, "text": text, "page": page, "score": float(score)}
    if title:
        hit["title"] = title
    return hit


async def search(query: str, affaires: list[str] | None = None, top_k: int = 5) -> list[dict]:
    """Renvoyer au plus `top_k` passages par recherche hybride.

    `affaires` limite les deux recherches aux bases indiquées. Une liste vide
    ne renvoie aucun résultat. La valeur `None` autorise toutes les bases.

    La recherche vectorielle retrouve les reformulations par distance cosinus.
    La recherche lexicale classe les passages avec `ts_rank_cd`. Elle privilégie
    la requête complète (`strict`) puis accepte les correspondances partielles
    en remplaçant les ET par des OU (`relaxed`). Une exclusion explicite, par
    exemple « salle -concert », désactive cet élargissement.

    Les deux scores ont des échelles différentes. La fusion additionne donc
    `1 / (RRF_K + rang)` pour chaque classement où figure le passage. Les
    correspondances complètes gardent la priorité sur cette somme pour qu’une
    référence précise trouvée uniquement dans le texte reste visible.

    Le champ `score` renvoyé indique la similarité cosinus, y compris pour un
    passage trouvé par la seule recherche lexicale. Il sert à départager les
    ex æquo après la fusion.
    """
    if affaires == []:
        return []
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
        # Le filtrage par base peut éliminer une partie des candidats HNSW.
        # Depuis pgvector 0.8, le parcours itératif permet d’en chercher davantage.
        if affaires and db.HNSW_ITERATIVE_SCAN:
            await conn.execute("SET LOCAL hnsw.iterative_scan = 'relaxed_order'")
        cur = await conn.execute(sql, params)
        rows = await cur.fetchall()
    return [_search_hit(*row) for row in rows]


async def delete_affaire_points(affaire: str) -> None:
    """Supprimer tous les passages d’une base lors de son retrait."""
    async with pool.connection() as conn:
        await conn.execute("DELETE FROM chunks WHERE affaire = %s", (affaire,))


async def affaire_stats(ids: list[str]) -> dict[str, dict]:
    """Une seule requête pour le tableau de bord, sans charger tous les noms de fichiers."""
    if not ids:
        return {}
    async with pool.connection() as conn:
        cur = await conn.execute(
            "SELECT affaire, count(DISTINCT source), count(*) FROM chunks "
            "WHERE affaire = ANY(%s) GROUP BY affaire",
            (ids,),
        )
        return {
            aid: {"documents": docs, "chunks": chunks} for aid, docs, chunks in await cur.fetchall()
        }


async def lexical_search(query: str, affaires: list[str], top_k: int = 8) -> list[dict]:
    """Recherche PostgreSQL autonome si le calcul de vecteurs est indisponible."""
    if not affaires:
        return []
    async with pool.connection() as conn:
        cur = await conn.execute(
            """
            WITH q AS (
                SELECT websearch_to_tsquery(%s::regconfig, %s) AS terms
            )
            SELECT c.source, c.affaire, c.text, c.page, ts_rank_cd(c.tsv, q.terms) AS score, p.title
            FROM chunks c CROSS JOIN q
            LEFT JOIN site_pages p ON p.affaire = c.affaire AND p.url = c.source
            WHERE c.affaire = ANY(%s) AND c.tsv @@ q.terms
            ORDER BY score DESC, c.id LIMIT %s
            """,
            (config.FTS_CONFIG, query, affaires, top_k),
        )
        return [_search_hit(*row) for row in await cur.fetchall()]
