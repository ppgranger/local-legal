#!/bin/bash
# Test local sur les seules pièces fictives livrées avec l'application.
set -euo pipefail
trap 'if [ -t 0 ]; then read -r -p "Entrée pour fermer la fenêtre…" _ || true; fi' EXIT
cd "$(dirname "$0")" || exit 1
export PATH="/opt/homebrew/bin:/usr/local/bin:/Applications/Docker.app/Contents/Resources/bin:$PATH"
export PYTHONUNBUFFERED=1

run_recette() {
  if [ -f .env ]; then
    ./install.command status || ./install.command start || return 1
  else
    model=auto
    if [ -f "$HOME/.ollama/models/manifests/registry.ollama.ai/library/mistral-small3.2/latest" ]; then
      model=mistral-small3.2:latest
    fi
    # Le volume d'une ancienne version peut encore exister malgré l'absence de .env.
    # En cas d'interruption le gestionnaire reprend le nom et les secrets en attente.
    set -- install --local --model "$model"
    if [ ! -f .env.pending.tmp ]; then
      set -- "$@" --project-name local-legal-recette
    fi
    ./install.command "$@" || return 1
  fi
  result=0
  ./install.command doctor || result=1
  python3 -B -u e2e/recette.py || result=1
  return "$result"
}

# Un fichier privé par essai, hors du dossier des documents et des montages Docker.
if [ -L test-results ]; then
  echo "Le dossier test-results ne doit pas être un lien symbolique." >&2
  exit 1
fi
mkdir -p -m 700 test-results
log=$(mktemp "$PWD/test-results/recette-mac.log.XXXXXX")
echo "Journal privé de cette recette — $log"
if run_recette 2>&1 | tee "$log"; then
  echo "Tous les contrôles ont réussi."
else
  echo "Échec de la recette. Consultez le journal privé $log" >&2
  exit 1
fi
