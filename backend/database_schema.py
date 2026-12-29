"""Création et mise à niveau du schéma PostgreSQL, sans gestion du pool."""

import logging

import psycopg

import config
import directory_store
import personal_store

log = logging.getLogger(__name__)


def _version_ge(version: str, target: tuple[int, ...]) -> bool:
    try:
        parts = tuple(int(x) for x in version.split(".")[: len(target)])
    except (ValueError, AttributeError):
        return False
    return parts >= target


async def _legacy_chunk_count(conn: psycopg.AsyncConnection) -> int:
    """Nombre de vecteurs déjà présents, 0 si la table n'existe pas encore."""
    cur = await conn.execute("SELECT to_regclass('public.chunks')")
    relation = await cur.fetchone()
    if not relation or relation[0] is None:
        return 0
    cur = await conn.execute("SELECT count(*) FROM chunks")
    row = await cur.fetchone()
    if not row:
        raise RuntimeError("Décompte des passages indisponible.")
    return int(row[0])


async def guard_embedding_model(conn: psycopg.AsyncConnection) -> bool:
    """Empêche de comparer des vecteurs calculés avec des modèles incompatibles.

    Au changement de modèle ou de dimension, supprimer la table des passages
    et vider les dates d’indexation. La nouvelle table utilise la dimension
    requise. Les originaux et les copies locales des sites permettent de
    reconstruire les passages. Renvoie True si la reconstruction est requise.
    """
    await conn.execute(
        "CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT)"
    )
    cur = await conn.execute(
        "SELECT key, value FROM meta WHERE key IN ('embed_model','embed_dim')"
    )
    stored: dict[str, str] = dict(await cur.fetchall())
    prev_model, prev_dim = stored.get("embed_model"), stored.get("embed_dim")
    now_model, now_dim = config.EMBED_MODEL, str(config.EMBED_DIM)

    changed = prev_model is not None and (prev_model, prev_dim) != (
        now_model,
        now_dim,
    )
    # Base antérieure au garde-fou : rien n'est enregistré, donc on ignore quel
    # modèle a produit les vecteurs déjà présents. Les supposer compatibles
    # serait précisément la corruption silencieuse qu'on veut éviter — on purge.
    legacy = prev_model is None and await _legacy_chunk_count(conn) > 0

    purged = False
    if changed or legacy:
        if changed:
            log.warning(
                "modèle d'embedding changé (%s/%s → %s/%s) "
                "— purge de l'index vectoriel, "
                "les affaires seront réindexées automatiquement",
                prev_model,
                prev_dim,
                now_model,
                now_dim,
            )
        else:
            log.warning(
                "index vectoriel d'origine inconnue (base "
                "antérieure au suivi du modèle) "
                "— purge par sécurité, les affaires "
                "seront réindexées automatiquement"
            )
        await conn.execute("DROP TABLE IF EXISTS chunks")
        await conn.execute("TRUNCATE index_state")
        purged = True

    for key, value in (("embed_model", now_model), ("embed_dim", now_dim)):
        await conn.execute(
            "INSERT INTO meta (key, value) VALUES (%s, %s) "
            "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value",
            (key, value),
        )
    return purged


async def _init_vectors(conn: psycopg.AsyncConnection) -> None:
    """Reconstruit les index si le profil de vectorisation a changé."""
    # `index_state` doit exister avant le garde-fou (qui la vide au besoin).
    await conn.execute(
        """
        CREATE TABLE IF NOT EXISTS index_state (
            affaire TEXT NOT NULL,
            source  TEXT NOT NULL,
            mtime   DOUBLE PRECISION NOT NULL,
            PRIMARY KEY (affaire, source)
        )
        """
    )
    await guard_embedding_model(conn)

    await conn.execute(
        f"""
        CREATE TABLE IF NOT EXISTS chunks (
            id        BIGSERIAL PRIMARY KEY,
            affaire   TEXT NOT NULL,
            source    TEXT NOT NULL,
            text      TEXT NOT NULL,
            embedding vector({config.EMBED_DIM}) NOT NULL
        )
        """
    )
    # n° de page d'origine du passage (citations cliquables) — ajouté après
    # coup pour les bases déjà créées ; NULL pour les formats non paginés.
    await conn.execute(
        "ALTER TABLE chunks ADD COLUMN IF NOT EXISTS page INTEGER"
    )
    # Index lexical (canal plein texte de la recherche hybride, cf. rag.search).
    # Colonne GÉNÉRÉE : PostgreSQL la remplit seul à l'insertion comme sur les
    # lignes déjà présentes — l'indexeur n'a rien à écrire, et elle ne peut pas
    # se désynchroniser du texte. to_tsvector(regconfig, text) est immutable,
    # ce qui est la condition pour une colonne générée.
    await conn.execute(
        "ALTER TABLE chunks ADD COLUMN IF NOT EXISTS tsv tsvector "
        f"GENERATED ALWAYS AS (to_tsvector('{config.FTS_CONFIG}', text)) STORED"
    )
    await conn.execute(
        "CREATE INDEX IF NOT EXISTS chunks_tsv_gin ON chunks USING gin (tsv)"
    )
    await conn.execute(
        "CREATE INDEX IF NOT EXISTS chunks_affaire_idx ON chunks (affaire)"
    )
    await conn.execute(
        "CREATE INDEX IF NOT EXISTS chunks_source_idx "
        "ON chunks (affaire, source)"
    )
    await conn.execute(
        "CREATE INDEX IF NOT EXISTS chunks_embedding_hnsw ON chunks "
        "USING hnsw (embedding vector_cosine_ops)"
    )


async def _init_catalog(conn: psycopg.AsyncConnection) -> None:
    """Conserve les copies de sites en dehors de l’index vectoriel."""
    await conn.execute(
        """
        CREATE TABLE IF NOT EXISTS affaires (
            id         TEXT PRIMARY KEY,
            name       TEXT NOT NULL,
            path       TEXT,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """
    )
    await conn.execute(
        "ALTER TABLE affaires ADD COLUMN IF NOT EXISTS site_url TEXT"
    )
    await conn.execute(
        "ALTER TABLE affaires ADD COLUMN IF NOT "
        "EXISTS site_synced_at TIMESTAMPTZ"
    )
    # La copie locale survit à la reconstruction de chunks en cas de
    # changement de modèle.
    await conn.execute(
        """
        CREATE TABLE IF NOT EXISTS site_pages (
            affaire TEXT NOT NULL REFERENCES affaires(id) ON DELETE CASCADE,
            url     TEXT NOT NULL,
            title   TEXT NOT NULL,
            texte   TEXT NOT NULL,
            PRIMARY KEY (affaire, url)
        )
        """
    )
    await conn.execute(
        """ALTER TABLE site_pages
            ADD COLUMN IF NOT EXISTS form_url TEXT,
            ADD COLUMN IF NOT EXISTS document_url TEXT,
            ADD COLUMN IF NOT EXISTS fingerprint TEXT,
            ADD COLUMN IF NOT EXISTS title_terms TEXT[]"""
    )
    await conn.execute(
        "CREATE INDEX IF NOT EXISTS site_pages_titles_gin "
        "ON site_pages USING gin (title_terms)"
    )
    # Les anciens parcours limités à 30 pages ne sont pas des
    # synchronisations complètes.
    await conn.execute(
        """WITH first_upgrade AS (
               INSERT INTO meta (key, value) VALUES ('full_site_crawl', '1')
               ON CONFLICT DO NOTHING RETURNING key
           )
           UPDATE affaires SET site_synced_at = NULL
           WHERE site_url IS NOT NULL
             AND EXISTS (SELECT 1 FROM first_upgrade)"""
    )
    await conn.execute(
        "CREATE INDEX IF NOT EXISTS affaires_name ON affaires (lower(name))"
    )


async def _init_history(conn: psycopg.AsyncConnection) -> None:
    """Crée les fils privés et conserve les archives sans droits vérifiés."""
    await conn.execute(
        """
        CREATE TABLE IF NOT EXISTS conversations (
            id         TEXT PRIMARY KEY,
            title      TEXT NOT NULL,
            grounding  JSONB NOT NULL DEFAULT '[]',
            messages   JSONB NOT NULL DEFAULT '[]',
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """
    )

    # Les conversations historiques restent privées jusqu’à migration explicite.
    await conn.execute(
        "ALTER TABLE conversations ADD COLUMN IF NOT EXISTS "
        "owner TEXT NOT NULL DEFAULT 'legacy'"
    )
    # Avant le verrouillage, grounding ne décrivait que la dernière sélection.
    # Une ancienne conversation peut contenir des extraits d'autres bases.
    # Conserver ces archives sans les attribuer à la dernière sélection.
    await conn.execute(
        "ALTER TABLE conversations ADD COLUMN IF NOT EXISTS "
        "scope_verified BOOLEAN NOT NULL DEFAULT FALSE"
    )
    await conn.execute(
        "CREATE INDEX IF NOT EXISTS conversations_owner_updated "
        "ON conversations (owner, updated_at DESC)"
    )
    await conn.execute(
        """
        CREATE TABLE IF NOT EXISTS conversation_attachments (
            conversation_id TEXT NOT NULL
                REFERENCES conversations(id) ON DELETE CASCADE,
            id              TEXT NOT NULL,
            name            TEXT NOT NULL,
            size_bytes      BIGINT NOT NULL,
            content         TEXT NOT NULL,
            page_offsets    INTEGER[],
            PRIMARY KEY (conversation_id, id)
        )
        """
    )


async def initialize(conn: psycopg.AsyncConnection) -> bool:
    """Installe le schéma et indique si pgvector gère le parcours itératif."""
    await conn.execute("CREATE EXTENSION IF NOT EXISTS vector")

    cur = await conn.execute(
        "SELECT extversion FROM pg_extension WHERE extname = 'vector'"
    )
    row = await cur.fetchone()
    iterative_scan = False
    if row:
        iterative_scan = _version_ge(row[0], (0, 8))
        log.info(
            "pgvector %s (iterative scan : %s)",
            row[0],
            "oui" if iterative_scan else "non",
        )

    await _init_vectors(conn)
    await _init_catalog(conn)
    await _init_history(conn)
    await directory_store.init(conn)
    await personal_store.init(conn)
    return iterative_scan
