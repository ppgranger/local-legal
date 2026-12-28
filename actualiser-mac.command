#!/bin/bash
# Appliquer le code local à une installation existante, sans actualiser les poids.
set -euo pipefail
if [[ -t 0 && "$0" = /* ]]; then
  trap 'read -r -p "Entrée pour fermer la fenêtre…" _ || true' EXIT
fi
cd "$(dirname "$0")" || exit 1
if [ ! -f .env ]; then
  echo "Installez d’abord Public AI avec install.command ou recette-mac.command." >&2
  exit 1
fi
echo "Public AI — Reconstruction locale. Les documents et les réglages sont conservés."
export PYTHONUNBUFFERED=1
if [ -L test-results ]; then
  echo "Le dossier test-results ne doit pas être un lien symbolique." >&2
  exit 1
fi
mkdir -p -m 700 test-results
log=$(mktemp "$PWD/test-results/actualiser-mac.log.XXXXXX")
echo "Journal privé — $log"
./install.command install 2>&1 | tee "$log"
echo "Actualisez la page dans votre navigateur et reconnectez-vous."
