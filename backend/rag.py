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

import contextlib

import psycopg

import config
import db
import embeddings
import extract
import passages

pool = db.pool


def _vec(v: list[float]) -> str:
    """Sérialise le vecteur au format attendu par PostgreSQL."""
    return "[" + ",".join(str(float(x)) for x in v) + "]"


# L’API historique reste disponible pour les traitements par lots.
chunk_text = passages.chunk_text
chunk_document = passages.chunk_document
document_segments = passages.document_segments


async def delete_source(affaire: str, source: str) -> None:
    """Retirer de la base indiquée tous les passages d’une source."""
    async with pool.connection() as conn:
        await conn.execute(
            "DELETE FROM chunks WHERE affaire = %s AND source = %s",
            (affaire, source),
        )


async def index_document(
    text: str,
    source: str,
    affaire: str,
    page_offsets: list[int] | None = None,
    replace: bool = True,
    *,
    connection: psycopg.AsyncConnection | None = None,
    title: str = "",
) -> int:
    """Encode et indexe un document par lots de passages.

    Args:
        text: Texte extrait de la pièce.
        source: Chemin relatif ou adresse de la page copiée.
        affaire: Identifiant de la base documentaire.
        page_offsets: Positions initiales des pages, si la pièce est paginée.
        replace: Retire les passages précédents de la même source.
        connection: Connexion partagée pour publier un lot atomiquement.
        title: Contexte ajouté lors du calcul du vecteur uniquement.

    Returns:
        Nombre de passages effectivement indexés.

    Raises:
        ValueError: Le document est vide ou dépasse la limite de passages.
    """
    segments = document_segments(text, page_offsets)
    if not segments or len(segments) > 25000:
        raise ValueError("Nombre de passages non pris en charge.")
    # Un seul lot de vecteurs reste en mémoire.
    batch_size = min(256, config.EMBED_BATCH_SIZE * config.EMBED_CONCURRENCY)
    scope = (
        pool.connection()
        if connection is None
        else contextlib.nullcontext(connection)
    )
    async with scope as conn, conn.cursor() as cur:
        if replace:
            await cur.execute(
                "DELETE FROM chunks WHERE affaire = %s AND source = %s",
                (affaire, source),
            )
        for start in range(0, len(segments), batch_size):
            batch = segments[start : start + batch_size]
            # Le titre donne du contexte aux passages éloignés de l'en-tête.
            # Le passage cité reste le texte original, sans ajout.
            vectors = await embeddings.embed_passages(
                [f"{title}\n{chunk}" if title else chunk for chunk, _ in batch]
            )
            rows = [
                (
                    affaire,
                    source,
                    chunk,
                    extract.page_of(offset, page_offsets),
                    _vec(vector),
                )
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
    SELECT id, full_match,
           rank() OVER (ORDER BY full_match DESC, rank DESC) AS rk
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
           COALESCE(1.0 / (%(k)s + vec.rk), 0) +
           COALESCE(1.0 / (%(k)s + lex.rk), 0) AS rrf
    FROM vec FULL OUTER JOIN lex ON vec.id = lex.id
)
SELECT c.source, c.affaire, c.text, c.page,
       1 - (c.embedding <=> %(qv)s::vector) AS score, p.title
FROM fused f JOIN chunks c ON c.id = f.id
LEFT JOIN site_pages p ON p.affaire = c.affaire AND p.url = c.source
ORDER BY f.full_match DESC, f.rrf DESC, score DESC, c.id
LIMIT %(top_k)s
"""


def _search_hit(
    source: str,
    affaire: str,
    text: str,
    page: int | None,
    score: float,
    title: str | None = None,
) -> passages.SearchHit:
    hit: passages.SearchHit = {
        "source": source,
        "affaire": affaire,
        "text": text,
        "page": page,
        "score": float(score),
    }
    if title:
        hit["title"] = title
    return hit


async def search(
    query: str, affaires: list[str] | None = None, top_k: int = 5
) -> list[passages.SearchHit]:
    """Recherche des passages par similarité et correspondance lexicale.

    La recherche vectorielle retrouve les reformulations par distance cosinus.
    La recherche lexicale classe les passages avec `ts_rank_cd`. Elle privilégie
    la requête complète (`strict`) puis accepte les correspondances partielles
    en remplaçant les ET par des OU (`relaxed`). Une exclusion explicite, par
    exemple « salle -concert », désactive cet élargissement.

    Les deux scores ont des échelles différentes. La fusion additionne donc
    `1 / (RRF_K + rang)` pour chaque classement où figure le passage. Les
    correspondances complètes gardent la priorité sur cette somme pour qu’une
    référence précise trouvée uniquement dans le texte reste visible.

    Args:
        query: Question à rechercher par les deux méthodes.
        affaires: Bases autorisées. Une liste vide ne renvoie rien.
            La valeur None recherche dans toutes les bases.
        top_k: Nombre maximal de passages à retourner.

    Returns:
        Passages classés. Le champ score indique la similarité cosinus,
        y compris pour un passage trouvé par la seule recherche lexicale.
        Il sert à départager les ex æquo après la fusion.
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
        # Depuis pgvector 0.8, le parcours itératif complète ce lot.
        if affaires and db.HNSW_ITERATIVE_SCAN:
            await conn.execute(
                "SET LOCAL hnsw.iterative_scan = 'relaxed_order'"
            )
        cur = await conn.execute(sql, params)
        rows = await cur.fetchall()
    return [_search_hit(*row) for row in rows]


async def delete_affaire_points(affaire: str) -> None:
    """Supprimer tous les passages d’une base lors de son retrait."""
    async with pool.connection() as conn:
        await conn.execute("DELETE FROM chunks WHERE affaire = %s", (affaire,))


async def affaire_stats(ids: list[str]) -> dict[str, dict[str, int]]:
    """Compte les pièces et passages en une seule requête."""
    if not ids:
        return {}
    async with pool.connection() as conn:
        cur = await conn.execute(
            "SELECT affaire, count(DISTINCT source), count(*) FROM chunks "
            "WHERE affaire = ANY(%s) GROUP BY affaire",
            (ids,),
        )
        return {
            aid: {"documents": docs, "chunks": chunks}
            for aid, docs, chunks in await cur.fetchall()
        }


async def lexical_search(
    query: str, affaires: list[str], top_k: int = 8
) -> list[passages.SearchHit]:
    """Recherche lexicale de secours si les vecteurs sont indisponibles."""
    if not affaires:
        return []
    async with pool.connection() as conn:
        cur = await conn.execute(
            """
            WITH q AS (
                SELECT websearch_to_tsquery(%s::regconfig, %s) AS terms
            )
            SELECT c.source, c.affaire, c.text, c.page,
                   ts_rank_cd(c.tsv, q.terms) AS score, p.title
            FROM chunks c CROSS JOIN q
            LEFT JOIN site_pages p
              ON p.affaire = c.affaire AND p.url = c.source
            WHERE c.affaire = ANY(%s) AND c.tsv @@ q.terms
            ORDER BY score DESC, c.id LIMIT %s
            """,
            (config.FTS_CONFIG, query, affaires, top_k),
        )
        return [_search_hit(*row) for row in await cur.fetchall()]
