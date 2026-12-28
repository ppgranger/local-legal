#!/usr/bin/env bash
# Développement natif. L'installation standard utilise le lanceur à la racine.
set -euo pipefail
cd "$(dirname "$0")"
: "${DATABASE_URL:?Indiquez une base PostgreSQL avec pgvector accessible au processus.}"
: "${LOCAL_LEGAL_ADMIN_TOKEN:?Définissez un jeton d’administration aléatoire.}"
PYTHON="${PYTHON:-python3}"
[ -d .venv ] || "$PYTHON" -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
export LOCAL_LEGAL_DATA="${LOCAL_LEGAL_DATA:-$(cd .. && pwd)/data}"
export LOCAL_LEGAL_ROOT="${LOCAL_LEGAL_ROOT:-$LOCAL_LEGAL_DATA/corpus}"
mkdir -p "$LOCAL_LEGAL_ROOT"
exec .venv/bin/python -m uvicorn app:app --host 127.0.0.1 --port "${APP_PORT:-8000}"
