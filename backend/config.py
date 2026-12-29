"""Configuration commune à l'API native et aux conteneurs."""

import os
import pathlib
import re
from collections.abc import Sequence
from typing import Any

import hardware

OLLAMA_HOST = os.getenv("OLLAMA_HOST", "http://127.0.0.1:11434").rstrip("/")
MODEL_CHOICE = os.getenv("CHAT_MODEL") or "auto"
VERIFY_CHOICE = hardware.verification_choice(os.environ)
VERIFY_ENABLED = VERIFY_CHOICE is not None
WEB_SEARCH_ENABLED = os.getenv("WEB_SEARCH_ENABLED", "true").lower() in {
    "1",
    "true",
    "yes",
}
WEB_SITES_ENABLED = os.getenv("WEB_SITES_ENABLED", "true").lower() in {
    "1",
    "true",
    "yes",
}


PROFILE: hardware.Profile
CHAT_MODEL: str
NUM_CTX: int
VERIFY_MODEL: str | None
VERIFY_NUM_CTX: int | None


def model_profile(installed: set[str] | None = None) -> hardware.Profile:
    """Dimensionne le profil en tenant compte des modèles disponibles."""
    return hardware.profile(
        MODEL_CHOICE,
        installed=installed,
        verify_model=VERIFY_CHOICE if VERIFY_ENABLED else None,
    )


def apply_profile(profile: hardware.Profile) -> None:
    """Synchronise les trois usages du modèle après lecture des tags locaux."""
    global PROFILE, CHAT_MODEL, NUM_CTX, VERIFY_MODEL, VERIFY_NUM_CTX
    PROFILE = profile
    CHAT_MODEL = profile["chat_model"]
    VERIFY_MODEL = profile["verify_model"]
    VERIFY_NUM_CTX = profile["verify_num_ctx"]
    NUM_CTX = profile["num_ctx"]


apply_profile(model_profile())


def chat_payload(
    messages: Sequence[dict[str, str]],
    *,
    stream: bool = False,
    verify: bool = False,
) -> dict[str, Any]:
    """Construit la requête Ollama du rédacteur ou du vérificateur."""
    if verify and (not VERIFY_ENABLED or not VERIFY_MODEL):
        raise ValueError("Vérification désactivée.")
    model, context = (
        (VERIFY_MODEL, VERIFY_NUM_CTX) if verify else (CHAT_MODEL, NUM_CTX)
    )
    if model is None or context is None:
        raise ValueError("Aucun modèle de vérification configuré.")
    opts = hardware.chat_options(model, context)
    opts["options"].update(temperature=0.1, num_predict=min(2048, context // 4))
    return {"model": model, "messages": messages, "stream": stream, **opts}


EMBED_MODEL = os.getenv("EMBED_MODEL", "bge-m3")
if "cloud" in EMBED_MODEL.lower() or "/" in EMBED_MODEL:
    raise ValueError(
        "EMBED_MODEL doit désigner un modèle local du registre Ollama."
    )
EMBED_DIM = int(os.getenv("EMBED_DIM", "1024"))
EMBED_QUERY_PREFIX = os.getenv("EMBED_QUERY_PREFIX", "")
EMBED_PASSAGE_PREFIX = os.getenv("EMBED_PASSAGE_PREFIX", "")
EMBED_BATCH_SIZE = max(1, int(os.getenv("EMBED_BATCH_SIZE", "32")))
EMBED_CONCURRENCY = max(1, int(os.getenv("EMBED_CONCURRENCY", "1")))

DATABASE_URL = os.getenv(
    "DATABASE_URL",
    "postgresql://local_legal:local_legal@localhost:5432/local_legal",
)
DATA_DIR = pathlib.Path(
    os.getenv("LOCAL_LEGAL_DATA")
    or pathlib.Path(__file__).resolve().parents[1] / "data"
)
INDEX_ROOT = str(
    pathlib.Path(os.getenv("LOCAL_LEGAL_ROOT") or DATA_DIR / "corpus")
    .expanduser()
    .resolve()
)
MAX_UPLOAD_MB = max(1, int(os.getenv("MAX_UPLOAD_MB", "50")))
MAX_HISTORY_MESSAGES = int(os.getenv("MAX_HISTORY_MESSAGES", "20"))
FTS_CONFIG = os.getenv("FTS_CONFIG", "french")
if not re.fullmatch(r"[a-z_]+", FTS_CONFIG):
    raise ValueError("Dictionnaire de recherche invalide.")
SEARCH_CANDIDATES = int(os.getenv("SEARCH_CANDIDATES", "40"))
RRF_K = int(os.getenv("RRF_K", "60"))

VERIFY_MAX_REVISIONS = max(
    0, min(3, int(os.getenv("VERIFY_MAX_REVISIONS", "1")))
)
WATCH_MODE = os.getenv("WATCH_MODE", "native")
WATCH_POLL_INTERVAL = max(1.0, float(os.getenv("WATCH_POLL_INTERVAL", "15")))

ORGANIZATION_NAME = os.getenv("ORGANIZATION_NAME") or "Service documentaire"
ADMIN_TOKEN = os.getenv("LOCAL_LEGAL_ADMIN_TOKEN", "")
USER_TOKEN = os.getenv("LOCAL_LEGAL_USER_TOKEN", "")
ALLOW_SHARED_READER = os.getenv("ALLOW_SHARED_READER", "true").lower() in {
    "1",
    "true",
    "yes",
}
COOKIE_SECURE = os.getenv("COOKIE_SECURE", "").lower() in ("1", "true", "yes")
