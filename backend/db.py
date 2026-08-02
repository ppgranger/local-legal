"""
Base de données unique (PostgreSQL) — le seul magasin d'état de local-legal.

Tout le persistant vit ici, dans une seule base ACID :
- `chunks`         : les vecteurs (pgvector, index HNSW cosinus) ;
- `affaires`       : le registre des affaires ;
- `index_state`    : les mtimes des fichiers indexés (resync incrémentale) ;
- `conversations`  : l'historique des conversations.

Le pool de connexions est partagé par tous les modules (rag, affaires,
conversations). Il est ouvert au démarrage via init(), qui crée aussi le schéma
et migre une éventuelle ancienne base fichier (data/*.json) vers PostgreSQL.
"""

import json
import logging

import config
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
    """Empêche la cohabitation de deux espaces vectoriels incompatibles.

    Des vecteurs produits par un modèle A sont du BRUIT face à une requête
    encodée par un modèle B : la similarité cosinus n'a plus aucun sens. Changer
    `EMBED_MODEL` sans purger corromprait donc la recherche en silence — le pire
    des modes de défaillance pour un assistant juridique.

    On mémorise le couple (modèle, dimension) en base et, s'il a changé, on
    supprime `chunks` (la dimension d'une colonne vector(N) n'étant pas
    modifiable en place, DROP couvre uniformément les deux cas) puis on vide
    `index_state` pour que le watcher réindexe tout.

    C'est sûr : `chunks` et `index_state` sont des données DÉRIVÉES, toujours
    reconstructibles depuis les pièces sources. Retourne True si une purge a eu
    lieu (le contenu est alors réindexé automatiquement).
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

    await _migrate_json()


async def ping() -> bool:
    """Vérifie que la base répond (health check /health/ready)."""
    try:
        async with pool.connection() as conn:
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
