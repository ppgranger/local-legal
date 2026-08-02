#!/usr/bin/env bash
# Lance le backend local-legal en NATIF. Il surveille les dossiers d'affaires
# via fsevents, parle à Ollama (GPU Metal) et stocke les vecteurs dans
# PostgreSQL + pgvector (index HNSW).
#
# Prérequis :
#   docker compose up -d                # PostgreSQL + pgvector
#   brew services start ollama          # LLM + embeddings
#   brew install tesseract tesseract-lang poppler   # OCR des PDF scannés
set -euo pipefail
cd "$(dirname "$0")"

PYTHON="${PYTHON:-python3.12}"

if [ ! -d .venv ]; then
  "$PYTHON" -m venv .venv
fi
source .venv/bin/activate
pip install --quiet --upgrade pip
pip install --quiet -r requirements.txt

export OLLAMA_HOST="${OLLAMA_HOST:-http://localhost:11434}"
export CHAT_MODEL="${CHAT_MODEL:-mistral-small3.2}"
# Pas d'EMBED_MODEL : le défaut vient de config.py (bge-m3). Génération ET
# embeddings sont servis par Ollama, déjà natif — donc déjà sur GPU Metal.
export LOCAL_LEGAL_DATA="${LOCAL_LEGAL_DATA:-$(cd .. && pwd)/data}"
export DATABASE_URL="${DATABASE_URL:-postgresql://local_legal:local_legal@localhost:5432/local_legal}"

echo "Backend local-legal → http://localhost:8000  (data: $LOCAL_LEGAL_DATA)"
exec uvicorn app:app --host 0.0.0.0 --port 8000
