"""Stockage des bases documentaires et des conversations dans PostgreSQL.

Le registre des bases (`affaires`), la copie des pages (`site_pages`), les passages
et leurs vecteurs (`chunks`), les dates des fichiers (`index_state`) et le profil
d’indexation (`meta`) permettent de retrouver les sources d’une réponse.
Les échanges (`conversations`) et le texte de leurs pièces (`conversation_attachments`)
restent séparés de l’index partagé.

Les originaux partagés, notes de contexte et clés nominatives restent sur disque.
Les comptes e-mail, groupes et documents personnels sont gérés dans PostgreSQL.
Au démarrage, init() ouvre le groupe de connexions partagé, prépare le schéma et
migre, si nécessaire, les anciens fichiers JSON."""

import json
import logging

import config
import directory_store
import personal_store
from psycopg_pool import AsyncConnectionPool

log = logging.getLogger(__name__)

pool = AsyncConnectionPool(config.DATABASE_URL, open=False, min_size=1, max_size=8)

# Renseigné au démarrage : True si pgvector ≥ 0.8 (support de l'iterative index
# scan, qui corrige le rappel des recherches HNSW filtrées par affaire).
HNSW_ITERATIVE_SCAN: bool = False


def _version_ge(version: str, target: tuple[int, ...]) -> bool:
    try:
        parts = tuple(int(x) for x in version.split(".")[: len(target)])
    except (ValueError, AttributeError):
        return False
    return parts >= target


async def _legacy_chunk_count(conn) -> int:
    """Nombre de vecteurs déjà présents, 0 si la table n'existe pas encore."""
    cur = await conn.execute("SELECT to_regclass('public.chunks')")
    if (await cur.fetchone())[0] is None:
        return 0
    cur = await conn.execute("SELECT count(*) FROM chunks")
    return (await cur.fetchone())[0]


async def _guard_embedding_model(conn) -> bool:
    """Empêche de comparer des vecteurs calculés avec des modèles incompatibles.

    Au changement de modèle ou de dimension, supprimer la table des passages
    et vider les dates d’indexation. La nouvelle table aura la dimension requise.
    Les documents sur disque et les copies locales des sites servent à reconstruire
    les passages. Renvoie True si la reconstruction est nécessaire.
    """
    await conn.execute("CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT)")
    cur = await conn.execute("SELECT key, value FROM meta WHERE key IN ('embed_model','embed_dim')")
    stored = dict(await cur.fetchall())
    prev_model, prev_dim = stored.get("embed_model"), stored.get("embed_dim")
    now_model, now_dim = config.EMBED_MODEL, str(config.EMBED_DIM)

    changed = prev_model is not None and (prev_model, prev_dim) != (now_model, now_dim)
    # Base antérieure au garde-fou : rien n'est enregistré, donc on ignore quel
    # modèle a produit les vecteurs déjà présents. Les supposer compatibles
    # serait précisément la corruption silencieuse qu'on veut éviter — on purge.
    legacy = prev_model is None and await _legacy_chunk_count(conn) > 0

    purged = False
    if changed or legacy:
        if changed:
            log.warning(
                "modèle d'embedding changé (%s/%s → %s/%s) — purge de l'index vectoriel, "
                "les affaires seront réindexées automatiquement",
                prev_model,
                prev_dim,
                now_model,
                now_dim,
            )
        else:
            log.warning(
                "index vectoriel d'origine inconnue (base antérieure au suivi du modèle) "
                "— purge par sécurité, les affaires seront réindexées automatiquement"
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


async def init() -> None:
    """Ouvre le pool, crée le schéma (tables + index HNSW), migre les JSON."""
    global HNSW_ITERATIVE_SCAN
    await pool.open()
    async with pool.connection() as conn:
        await conn.execute("CREATE EXTENSION IF NOT EXISTS vector")

        cur = await conn.execute("SELECT extversion FROM pg_extension WHERE extname = 'vector'")
        row = await cur.fetchone()
        if row:
            HNSW_ITERATIVE_SCAN = _version_ge(row[0], (0, 8))
            log.info(
                "pgvector %s (iterative scan : %s)",
                row[0],
                "oui" if HNSW_ITERATIVE_SCAN else "non",
            )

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
        await _guard_embedding_model(conn)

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
        await conn.execute("ALTER TABLE chunks ADD COLUMN IF NOT EXISTS page INTEGER")
        # Index lexical (canal plein texte de la recherche hybride, cf. rag.search).
        # Colonne GÉNÉRÉE : PostgreSQL la remplit seul à l'insertion comme sur les
        # lignes déjà présentes — l'indexeur n'a rien à écrire, et elle ne peut pas
        # se désynchroniser du texte. to_tsvector(regconfig, text) est immutable,
        # ce qui est la condition pour une colonne générée.
        await conn.execute(
            "ALTER TABLE chunks ADD COLUMN IF NOT EXISTS tsv tsvector "
            f"GENERATED ALWAYS AS (to_tsvector('{config.FTS_CONFIG}', text)) STORED"
        )
        await conn.execute("CREATE INDEX IF NOT EXISTS chunks_tsv_gin ON chunks USING gin (tsv)")
        await conn.execute("CREATE INDEX IF NOT EXISTS chunks_affaire_idx ON chunks (affaire)")
        await conn.execute(
            "CREATE INDEX IF NOT EXISTS chunks_source_idx ON chunks (affaire, source)"
        )
        await conn.execute(
            "CREATE INDEX IF NOT EXISTS chunks_embedding_hnsw ON chunks "
            "USING hnsw (embedding vector_cosine_ops)"
        )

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
        await conn.execute("ALTER TABLE affaires ADD COLUMN IF NOT EXISTS site_url TEXT")
        await conn.execute(
            "ALTER TABLE affaires ADD COLUMN IF NOT EXISTS site_synced_at TIMESTAMPTZ"
        )
        # La copie locale survit à la reconstruction de chunks en cas de changement de modèle.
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
            "CREATE INDEX IF NOT EXISTS site_pages_titles_gin ON site_pages USING gin (title_terms)"
        )
        # Les anciens parcours limités à 30 pages ne sont pas des synchronisations complètes.
        await conn.execute(
            """WITH first_upgrade AS (
                   INSERT INTO meta (key, value) VALUES ('full_site_crawl', '1')
                   ON CONFLICT DO NOTHING RETURNING key
               )
               UPDATE affaires SET site_synced_at = NULL
               WHERE site_url IS NOT NULL AND EXISTS (SELECT 1 FROM first_upgrade)"""
        )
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
            "ALTER TABLE conversations ADD COLUMN IF NOT EXISTS owner TEXT NOT NULL DEFAULT 'legacy'"
        )
        # Avant le verrouillage, grounding ne décrivait que la dernière sélection.
        # Une ancienne conversation peut contenir des extraits d'autres bases.
        # Conserver ces archives sans les attribuer à la dernière sélection.
        await conn.execute(
            "ALTER TABLE conversations ADD COLUMN IF NOT EXISTS scope_verified BOOLEAN NOT NULL DEFAULT FALSE"
        )
        await conn.execute(
            "CREATE INDEX IF NOT EXISTS conversations_owner_updated ON conversations (owner, updated_at DESC)"
        )
        await conn.execute(
            """
            CREATE TABLE IF NOT EXISTS conversation_attachments (
                conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
                id              TEXT NOT NULL,
                name            TEXT NOT NULL,
                size_bytes      BIGINT NOT NULL,
                content         TEXT NOT NULL,
                page_offsets    INTEGER[],
                PRIMARY KEY (conversation_id, id)
            )
            """
        )
        await conn.execute("CREATE INDEX IF NOT EXISTS affaires_name ON affaires (lower(name))")
        await directory_store.init(conn)
        await personal_store.init(conn)

    await _migrate_json()


async def ping() -> bool:
    """Vérifie que la base répond (health check /health/ready)."""
    try:
        async with pool.connection(timeout=2) as conn:
            await conn.execute("SELECT 1")
        return True
    except Exception:
        return False


async def _count(conn, table: str) -> int:
    cur = await conn.execute(f"SELECT count(*) FROM {table}")
    return (await cur.fetchone())[0]


async def _migrate_json() -> None:
    """Migration unique de l'ancienne base fichier (data/*.json) → PostgreSQL.
    Ne s'exécute que si la table cible est vide et que les fichiers existent."""
    from psycopg.types.json import Jsonb

    async with pool.connection() as conn:
        migrated = await conn.execute("SELECT 1 FROM meta WHERE key = 'legacy_json_migrated'")
        if await migrated.fetchone():
            return
        # affaires.json
        aff_json = config.DATA_DIR / "affaires.json"
        if await _count(conn, "affaires") == 0 and aff_json.exists():
            data = json.loads(aff_json.read_text(encoding="utf-8"))
            for a in data.get("affaires", []):
                await conn.execute(
                    "INSERT INTO affaires (id, name, path, created_at) "
                    "VALUES (%s, %s, %s, %s) ON CONFLICT (id) DO NOTHING",
                    (a["id"], a["name"], a.get("path"), a.get("created_at")),
                )
            log.info("migré %d affaires depuis affaires.json", len(data.get("affaires", [])))

        # index_state/<id>.json
        is_dir = config.DATA_DIR / "index_state"
        if await _count(conn, "index_state") == 0 and is_dir.is_dir():
            for f in is_dir.glob("*.json"):
                state = json.loads(f.read_text(encoding="utf-8"))
                for source, mtime in state.items():
                    await conn.execute(
                        "INSERT INTO index_state (affaire, source, mtime) VALUES (%s, %s, %s) "
                        "ON CONFLICT (affaire, source) DO NOTHING",
                        (f.stem, source, mtime),
                    )
            log.info("migré l'index_state depuis %s", is_dir)

        # conversations/<id>.json
        conv_dir = config.DATA_DIR / "conversations"
        if await _count(conn, "conversations") == 0 and conv_dir.is_dir():
            n = 0
            for f in conv_dir.glob("*.json"):
                c = json.loads(f.read_text(encoding="utf-8"))
                await conn.execute(
                    "INSERT INTO conversations (id, title, grounding, messages, created_at, updated_at) "
                    "VALUES (%s, %s, %s, %s, %s, %s) ON CONFLICT (id) DO NOTHING",
                    (
                        c["id"],
                        c.get("title", "Sans titre"),
                        Jsonb(c.get("grounding", [])),
                        Jsonb(c.get("messages", [])),
                        c.get("created_at"),
                        c.get("updated_at"),
                    ),
                )
                n += 1
            if n:
                log.info("migré %d conversations depuis %s", n, conv_dir)
        # Ne pas recréer les données supprimées au prochain démarrage.
        await conn.execute(
            "INSERT INTO meta(key,value) VALUES ('legacy_json_migrated','yes') ON CONFLICT DO NOTHING"
        )
