"""
Couche RAG de local-legal — recherche hybride sur PostgreSQL + pgvector.

- les embeddings sont calculés en local par Ollama (voir embeddings.py) —
  aucun appel réseau externe ;
- ils sont stockés dans PostgreSQL (extension pgvector), avec un index HNSW
  (cosinus) pour une recherche approximative rapide qui passe à l'échelle ;
- le MÊME PostgreSQL porte l'index lexical (tsvector/GIN). Le juridique vit
  autant d'identifiants exacts (n° de requête, ECLI, article, date, montant)
  que de sens : la recherche purement sémantique passe à côté des premiers,
  puisqu'un numéro n'a pas de voisinage sémantique. Les deux classements sont
  fusionnés par Reciprocal Rank Fusion (cf. search()).

Chaque ligne de la table `chunks` porte : affaire (id), source (fichier),
text (le passage), page, embedding (vector, dimension = config.EMBED_DIM) et
tsv (colonne générée, index lexical). La recherche peut être restreinte à une
ou plusieurs affaires via un simple filtre SQL.
"""

import re

import config
import db
import embeddings
from db import pool
from extract import page_of


def _vec(v: list[float]) -> str:
    """Formatte un vecteur pour pgvector (littéral '[...]', casté ::vector en SQL)."""
    return "[" + ",".join(str(float(x)) for x in v) + "]"


def _window(
    text: str, base: int = 0, chunk_size: int = 800, overlap: int = 150
) -> list[tuple[str, int]]:
    """Fenêtre glissante → [(chunk, offset absolu dans le texte d'origine)]."""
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
    """Fenêtre glissante simple (primitive de secours quand aucune structure
    juridique n'est détectée)."""
    return [c for c, _ in _window(text, 0, chunk_size, overlap)]


# Marqueurs de structure d'un document juridique français, en début de ligne :
# articles, considérants, moyens, motifs, paragraphes/alinéas numérotés, titres.
_BOUNDARY = re.compile(
    r"^(?:"
    r"#{1,6}\s+"  # titres markdown
    r"|Article\s+(?:premier|\d+)"  # Article 5, Article premier
    r"|ARTICLE\s+\d+"
    r"|Art\.\s*\d+"
    r"|§\s*\d+"  # § 12
    r"|Consid[ée]rant\b"  # Considérant que…
    r"|(?:Mais\s+)?[Aa]ttendu\s+qu[e']"  # Attendu que / Mais attendu qu'
    r"|Sur\s+le(?:s)?\s+\w+"  # Sur le premier moyen…
    r"|PAR\s+CES\s+MOTIFS"
    r"|D[ÉE]CIDE\b"
    r"|\d{1,3}[.)]\s"  # 1.  / 12)
    r"|[IVXLC]{1,4}[.)]\s"  # I.  / IV)
    r")",
    re.MULTILINE,
)


def _sections(text: str) -> list[tuple[str, int]]:
    """Découpe le texte aux frontières juridiques → [(section, offset)]."""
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
    """Découpage structuré (article/alinéa/considérant…) → [(chunk, offset)].

    - regroupe les petites sections consécutives jusqu'à ~chunk_size ;
    - conserve intacte une section de taille raisonnable (≤ max_section) — un
      article n'est pas coupé au milieu ;
    - ne rabat sur la fenêtre glissante que pour les blocs trop longs ;
    - l'offset permet de retrouver la page d'origine (citations cliquables).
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
    """Supprime les chunks d'un fichier donné dans une affaire (réindexation
    idempotente : on remplace au lieu de dupliquer)."""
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
    """Chunk (découpage juridique), embed et insère un document. `page_offsets`
    (offsets de début de page) permet d'attacher un n° de page à chaque chunk
    pour les citations cliquables. Retourne le nombre de chunks."""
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


# Requête hybride : deux classements indépendants fusionnés par Reciprocal Rank
# Fusion. Voir search() pour le raisonnement ; les %(noms)s sont liés par psycopg.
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
    """Recherche HYBRIDE → les `top_k` passages les plus pertinents. Si `affaires`
    est fourni, restreint la recherche à ces affaires.

    Deux canaux indépendants, puis fusion :

    1. VECTORIEL (cosinus, HNSW) — capte le sens, donc reformuler la question
       fonctionne. Mais il est aveugle aux identifiants exacts : un numéro de
       requête, un ECLI, un montant n'ont pas de voisinage sémantique.
    2. LEXICAL (tsvector/GIN) — capte la forme exacte. En deux paliers : les
       passages contenant TOUS les termes (`strict`) passent devant, les autres
       sont classés par ts_rank_cd sur la variante relâchée en OU. Sans ce
       palier, un terme fréquent noierait le terme rare qui, lui, discrimine.
       La négation (« -aveu ») désactive la relâche : l'exclusion est un choix
       explicite de l'utilisateur, on la respecte telle quelle.

    Fusion par RECIPROCAL RANK FUSION : on additionne 1/(k+rang) de chaque canal.
    On fusionne des RANGS et non des scores, parce qu'une distance cosinus et un
    ts_rank_cd ne vivent pas sur la même échelle et qu'aucune normalisation
    n'est stable d'une question à l'autre. Un passage trouvé par les DEUX canaux
    remonte donc au-dessus d'un passage dominant un seul classement.

    Une correspondance INTÉGRALE (`full_match`, tous les termes présents) passe
    cependant avant la fusion. C'est le correctif d'un défaut connu du RRF : un
    passage vu par un seul canal y est dilué, or c'est exactement le cas d'un
    identifiant exact, absent du canal vectoriel par nature. Mesuré sur le
    corpus, ce palier ne se déclenche quasiment jamais sur une question en
    langue naturelle (les mots outils empêchent le « tous les termes ») et se
    déclenche sur une recherche par référence — soit précisément le cas visé.
    À l'intérieur du palier, le classement reste le RRF, donc le sens tranche.

    `score` reste la similarité cosinus, y compris pour un passage remonté par le
    seul canal lexical : c'est une mesure interprétable et comparable d'une
    requête à l'autre, contrairement au score RRF qui n'est qu'un ordinal.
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
        # Recherche filtrée par affaire : sans iterative scan, HNSW cherche les
        # top-k GLOBAUX puis filtre → on peut rater des passages de l'affaire.
        # pgvector ≥ 0.8 sait élargir la recherche jusqu'à obtenir assez de
        # résultats après filtre.
        if affaires and db.HNSW_ITERATIVE_SCAN:
            await conn.execute("SET LOCAL hnsw.iterative_scan = 'relaxed_order'")
        cur = await conn.execute(sql, params)
        rows = await cur.fetchall()
    return [
        {"source": r[0], "affaire": r[1], "text": r[2], "page": r[3], "score": float(r[4])}
        for r in rows
    ]


async def delete_affaire_points(affaire: str) -> None:
    """Supprime tous les chunks d'une affaire (à la suppression d'affaire)."""
    async with pool.connection() as conn:
        await conn.execute("DELETE FROM chunks WHERE affaire = %s", (affaire,))


async def affaire_stats(affaire: str) -> dict:
    """Compte documents (sources distinctes) et chunks d'une affaire."""
    async with pool.connection() as conn:
        cur = await conn.execute(
            "SELECT source, COUNT(*) FROM chunks WHERE affaire = %s GROUP BY source",
            (affaire,),
        )
        rows = await cur.fetchall()
    files = sorted(r[0] for r in rows)
    return {"documents": len(files), "chunks": sum(r[1] for r in rows), "files": files}
