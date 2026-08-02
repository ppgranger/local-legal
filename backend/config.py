"""
Configuration centralisée de local-legal.

Toutes les variables d'environnement sont lues ici, une seule fois, plutôt que
dispersées dans les modules. Les valeurs par défaut correspondent à un lancement
en local (backend natif) ; en conteneur, docker-compose surcharge ce qu'il faut.
"""

import os
from pathlib import Path

# --- Modèles / Ollama -------------------------------------------------------
# Ollama (natif) sert TOUT : génération et embeddings. C'est le seul composant
# qui accède au GPU Metal, donc le seul endroit où faire tourner un modèle.
OLLAMA_HOST: str = os.environ.get("OLLAMA_HOST", "http://localhost:11434")
CHAT_MODEL: str = os.environ.get("CHAT_MODEL", "mistral-small3.2")

# --- Embeddings -------------------------------------------------------------
# Le tag Ollama `bge-m3` sert BAAI/bge-m3 (567 M paramètres, fenêtre 8192).
# Retenu après mesure face à multilingual-e5-base et -large, sur 30 questions et
# 1119 chunks réels : le CLASSEMENT est à égalité avec e5-large (écart P@10 de
# +0.017 en sa faveur, Wilcoxon p=0.389, non significatif), mais l'ÉCHELLE des
# scores les sépare. Une question sans réponse dans le corpus sort à 0.45 avec
# bge-m3 contre 0.82 avec E5 — dont l'entraînement contrastif comprime l'échelle
# quelle que soit la taille (e5-large a le même écart tassé qu'e5-base). Un score
# qui ne distingue pas le pertinent du hors-sujet ne fonde aucun seuil, et le
# garde-fou de grounding doit pouvoir dire « je n'ai rien trouvé ».
# La quantification d'Ollama est gratuite : GGUF F16 et fp32 donnent les mêmes
# vecteurs (cosinus médian 1.0000, minimum 0.9998), même tête de classement 30/30.
EMBED_MODEL: str = os.environ.get("EMBED_MODEL", "bge-m3")
EMBED_DIM: int = int(os.environ.get("EMBED_DIM", "1024"))  # dimension de bge-m3
# bge-m3 n'attend aucun préfixe. Les modèles E5, si, et de façon ASYMÉTRIQUE
# (« query: » / « passage: ») : les renseigner ici en cas de bascule.
EMBED_QUERY_PREFIX: str = os.environ.get("EMBED_QUERY_PREFIX", "")
EMBED_PASSAGE_PREFIX: str = os.environ.get("EMBED_PASSAGE_PREFIX", "")
# Indexation : textes envoyés par LOT à Ollama (/api/embed), et lots calculés en
# parallèle. Le lot amortit le coût par requête, qui dominait l'indexation —
# mesuré sur chunks réels : 5,3 chunks/s un par un contre 28,7 par lots de 128.
# La recherche, elle, n'embarque qu'un texte et reste sur /api/embeddings, plus
# rapide dans ce cas (149 ms contre 173 ms).
EMBED_BATCH_SIZE: int = int(os.environ.get("EMBED_BATCH_SIZE", "128"))
EMBED_CONCURRENCY: int = int(os.environ.get("EMBED_CONCURRENCY", "4"))

# --- Base vectorielle (PostgreSQL + pgvector) -------------------------------
DATABASE_URL: str = os.environ.get(
    "DATABASE_URL", "postgresql://local_legal:local_legal@localhost:5432/local_legal"
)

# --- État sur disque (registre, conversations, index_state) -----------------
DATA_DIR: Path = Path(
    os.environ.get("LOCAL_LEGAL_DATA", Path(__file__).resolve().parent.parent / "data")
)

# Racine autorisée pour les dossiers d'affaires. Vide = aucune restriction (une
# affaire peut pointer vers n'importe quel dossier lisible). Renseigner un chemin
# (ex. le dossier "Dossiers" du cabinet) pour empêcher d'indexer ~/.ssh, / , etc.
INDEX_ROOT: str = os.environ.get("LOCAL_LEGAL_ROOT", "").strip()

# --- Indexation / RAG -------------------------------------------------------
# Nombre max de messages d'historique réinjectés dans le prompt (évite de
# dépasser la fenêtre de contexte sur une longue conversation).
MAX_HISTORY_MESSAGES: int = int(os.environ.get("MAX_HISTORY_MESSAGES", "20"))

# --- Recherche hybride (lexical + vectoriel) --------------------------------
# Dictionnaire PostgreSQL du canal lexical : il gouverne la racinisation et les
# mots vides. « french » traite « prescriptions » → « prescript », donc une
# question au pluriel retrouve un article au singulier. Doit rester identique
# entre l'indexation (colonne générée) et la recherche, sinon plus rien ne matche.
FTS_CONFIG: str = os.environ.get("FTS_CONFIG", "french")
# Candidats retenus par canal avant fusion. Trop bas, un passage bien classé par
# un seul des deux canaux ne remonte jamais ; trop haut, on paie du tri pour rien.
SEARCH_CANDIDATES: int = int(os.environ.get("SEARCH_CANDIDATES", "40"))
# Constante d'amortissement du Reciprocal Rank Fusion. 60 est la valeur de
# l'article d'origine (Cormack et al., 2009) : elle empêche les tout premiers
# rangs d'écraser la fusion, donc un accord entre les deux canaux pèse plus
# lourd qu'une première place isolée.
RRF_K: int = int(os.environ.get("RRF_K", "60"))

# --- Verification loop (independent second agent auditing the draft answer) --
# When enabled, every draft answer is audited by a separate "verifier" agent
# before being shown/persisted; flagged answers are revised and re-audited.
VERIFY_ENABLED: bool = os.environ.get("VERIFY_ENABLED", "true").lower() not in (
    "0",
    "false",
    "no",
)
# Max number of revise+re-audit rounds before giving up (0 = audit only, no revise).
VERIFY_MAX_REVISIONS: int = int(os.environ.get("VERIFY_MAX_REVISIONS", "1"))
# Model used by the verifier (defaults to the chat model; only one is loaded).
VERIFY_MODEL: str = os.environ.get("VERIFY_MODEL", CHAT_MODEL)


# --- Grounding Légifrance (référentiel local-legal-ref, optionnel) ----------
# Source de droit PUBLIC (codes + jurisprudence) exposée par le projet séparé
# local-legal-ref via une API REST LOCALE. Reste sur la machine : aucune donnée
# de dossier ne circule (le corpus est public, pas de secret professionnel en
# jeu). La fusion avec le RAG des affaires se fait au niveau du TEXTE : les deux
# projets servent le même modèle (bge-m3) mais chacun sa base vectorielle, et
# leurs vecteurs ne sont jamais comparés entre eux.
LEGALREF_URL: str = os.environ.get("LEGALREF_URL", "http://host.docker.internal:8001")
# La recherche est TOUJOURS hybride, et il n'y a plus de réglage de mode : le
# catalogue ne propose que des bases entièrement vectorisées, donc l'index partiel
# n'est jamais interrogé. Le garde-fou est passé du moment de la RECHERCHE à celui
# de la SÉLECTION — là où il est vérifiable plutôt que deviné.
# Délai maximal d'une recherche Légifrance. L'hybride charge le modèle d'embedding
# du référentiel au PREMIER appel : mesuré à 17,3 s à froid, puis 2,5 à 5,3 s à
# chaud. À 15 s, la première recherche suivant un démarrage expirait donc
# systématiquement — et un délai dépassé se présente à l'avocat comme « aucun
# extrait », indiscernable d'un code qui n'aurait rien à dire.
LEGALREF_TIMEOUT: float = float(os.environ.get("LEGALREF_TIMEOUT", "45"))
# Le catalogue des bases (codes + juridictions) ne change qu'à une réindexation,
# mais l'interface le rappelle en boucle pour détecter la présence du service.
# Sans cache il coûte un GROUP BY sur >1 M de décisions à chaque sondage.
LEGALREF_BASES_TTL: float = float(os.environ.get("LEGALREF_BASES_TTL", "60"))
LEGALREF_LIMIT: int = int(os.environ.get("LEGALREF_LIMIT", "5"))

# --- Surveillance des dossiers d'affaires -----------------------------------
# fsevents (natif macOS, instantané) | polling (conteneur, re-scan périodique)
WATCH_MODE: str = os.environ.get("WATCH_MODE", "fsevents")
WATCH_POLL_INTERVAL: float = float(os.environ.get("WATCH_POLL_INTERVAL", "15"))

# --- HTTP -------------------------------------------------------------------
# Le frontend est servi par le backend (même origine) ; CORS ouvert seulement si
# on veut appeler l'API depuis une autre origine. Restreignable via CORS_ORIGINS.
CORS_ORIGINS: list[str] = [
    o.strip() for o in os.environ.get("CORS_ORIGINS", "*").split(",") if o.strip()
]
