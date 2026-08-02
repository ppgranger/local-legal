"""
All configuration in one place.

Every environment variable is read here, once, rather than scattered across
modules. The defaults assume you're running the backend natively; in a container
docker-compose overrides what it needs to.
"""

import os
from pathlib import Path

# --- Models / Ollama --------------------------------------------------------
# Ollama serves everything, generation and embeddings both. It runs natively
# because it's the only component that can reach the Metal GPU — Docker Desktop
# doesn't pass it through.
OLLAMA_HOST: str = os.environ.get("OLLAMA_HOST", "http://localhost:11434")
CHAT_MODEL: str = os.environ.get("CHAT_MODEL", "mistral-small3.2")

# --- Embeddings -------------------------------------------------------------
# The `bge-m3` Ollama tag serves BAAI/bge-m3 (567M params, 8192-token window).
#
# Picked over multilingual-e5-base and -large after benchmarking all three on 30
# questions across 1119 real chunks. Ranking was a tie with e5-large (P@10 off by
# 0.017 in bge-m3's favour, Wilcoxon p=0.389). The score *scale* is what decided
# it: a question with no answer in the corpus scores 0.45 here versus 0.82 with
# either E5 — their contrastive training squashes the range whatever the model
# size. We need the score to mean something, because the grounding guard has to
# be able to say "nothing found".
#
# Ollama's quantisation costs nothing here: GGUF F16 and fp32 produce the same
# vectors (median cosine 1.0000, worst 0.9998) and the same top hit 30 times
# out of 30.
EMBED_MODEL: str = os.environ.get("EMBED_MODEL", "bge-m3")
EMBED_DIM: int = int(os.environ.get("EMBED_DIM", "1024"))  # must match the model
# bge-m3 wants no prefix. E5 models do, and asymmetric ones at that
# ("query: " / "passage: ") — set these if you switch.
EMBED_QUERY_PREFIX: str = os.environ.get("EMBED_QUERY_PREFIX", "")
EMBED_PASSAGE_PREFIX: str = os.environ.get("EMBED_PASSAGE_PREFIX", "")
# Indexing sends texts to Ollama in batches (/api/embed), several batches at a
# time. Per-request overhead used to dominate indexing: 5.3 chunks/s one by one
# against 28.7 in batches of 128, on real chunks. Search only ever embeds one
# text, so it stays on /api/embeddings, which is faster for a single input
# (149ms vs 173ms).
EMBED_BATCH_SIZE: int = int(os.environ.get("EMBED_BATCH_SIZE", "128"))
EMBED_CONCURRENCY: int = int(os.environ.get("EMBED_CONCURRENCY", "4"))

# --- Vector store (PostgreSQL + pgvector) -----------------------------------
DATABASE_URL: str = os.environ.get(
    "DATABASE_URL", "postgresql://local_legal:local_legal@localhost:5432/local_legal"
)

# --- On-disk state (registry, conversations, index_state) -------------------
DATA_DIR: Path = Path(
    os.environ.get("LOCAL_LEGAL_DATA", Path(__file__).resolve().parent.parent / "data")
)

# Root that case folders must live under. Empty means no restriction, so a case
# can point at any readable directory. Set it (to the firm's "Cases" folder, say)
# to stop anyone indexing ~/.ssh or /.
INDEX_ROOT: str = os.environ.get("LOCAL_LEGAL_ROOT", "").strip()

# --- Indexing / RAG ---------------------------------------------------------
# How many past messages get replayed into the prompt. Caps context growth on a
# long conversation.
MAX_HISTORY_MESSAGES: int = int(os.environ.get("MAX_HISTORY_MESSAGES", "20"))

# --- Hybrid search (lexical + vector) ---------------------------------------
# PostgreSQL dictionary for the lexical channel; it drives stemming and stop
# words. "french" turns "prescriptions" into "prescript", so a plural question
# still finds a singular article. It has to stay the same between indexing (the
# generated column) and search, or nothing matches any more.
FTS_CONFIG: str = os.environ.get("FTS_CONFIG", "french")
# Candidates kept per channel before fusion. Too low and a passage that only one
# channel ranks well never surfaces; too high and you sort for nothing.
SEARCH_CANDIDATES: int = int(os.environ.get("SEARCH_CANDIDATES", "40"))
# Damping constant for reciprocal rank fusion. 60 is the value from the original
# paper (Cormack et al., 2009). It stops the very top ranks from dominating, so
# the two channels agreeing counts for more than one isolated first place.
RRF_K: int = int(os.environ.get("RRF_K", "60"))

# --- Verification pass (a second agent auditing the draft answer) -----------
# When on, every draft is audited by a separate verifier before it's shown or
# stored; anything it flags gets revised and audited again.
VERIFY_ENABLED: bool = os.environ.get("VERIFY_ENABLED", "true").lower() not in (
    "0",
    "false",
    "no",
)
# Revise + re-audit rounds before giving up (0 = audit only, never revise).
VERIFY_MAX_REVISIONS: int = int(os.environ.get("VERIFY_MAX_REVISIONS", "1"))
# Verifier model. Defaults to the chat model so only one gets loaded.
VERIFY_MODEL: str = os.environ.get("VERIFY_MODEL", CHAT_MODEL)


# --- Légifrance grounding (local-legal-ref, optional) -----------------------
# Public French law — codes and case law — served by the separate local-legal-ref
# project over a local REST API. Nothing leaves the machine, and nothing
# confidential is involved either way since the corpus is public. The two
# projects run the same embedding model (bge-m3) but keep separate vector
# stores, and their vectors are never compared: the merge happens at the text
# level.
LEGALREF_URL: str = os.environ.get("LEGALREF_URL", "http://host.docker.internal:8001")
# Search is always hybrid and there is no mode to set, because the catalogue only
# offers fully indexed sources — a partial index is never queried. The guard sits
# on selection rather than on search, where it can be checked instead of guessed.
#
# The timeout is generous because the first hybrid call loads the reference
# service's embedding model: 17.3s cold, then 2.5-5.3s warm. At 15s the first
# search after a restart timed out every time, and a timeout reaches the user as
# "no extracts" — indistinguishable from a code that had nothing to say.
LEGALREF_TIMEOUT: float = float(os.environ.get("LEGALREF_TIMEOUT", "45"))
# The source catalogue only changes when something is reindexed, but the UI polls
# it constantly to notice whether the service is up. Uncached that's a GROUP BY
# over a million-plus decisions on every poll.
LEGALREF_BASES_TTL: float = float(os.environ.get("LEGALREF_BASES_TTL", "60"))
# Extracts pulled into the context per selected source. Raising it buys very
# little: measured on 15 questions with a known governing article, the article
# lands in the top 5 for 12 of them and in the top 20 for 12 as well.
LEGALREF_LIMIT: int = int(os.environ.get("LEGALREF_LIMIT", "5"))

# --- Watching case folders --------------------------------------------------
# fsevents (native macOS, instant) | polling (container, periodic rescan)
WATCH_MODE: str = os.environ.get("WATCH_MODE", "fsevents")
WATCH_POLL_INTERVAL: float = float(os.environ.get("WATCH_POLL_INTERVAL", "15"))

# --- HTTP -------------------------------------------------------------------
# The backend serves the frontend, so they share an origin and CORS isn't needed.
# Only open it up if you want to call the API from somewhere else.
CORS_ORIGINS: list[str] = [
    o.strip() for o in os.environ.get("CORS_ORIGINS", "*").split(",") if o.strip()
]
