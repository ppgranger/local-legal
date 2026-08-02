#!/bin/bash
#
# local-legal — désinstallation (macOS).
#
# Retire la stack Docker de local-legal. Les étapes destructives (données,
# modèles) sont OPTIONNELLES et demandent confirmation. Ce script ne touche
# JAMAIS à Docker Desktop ni à Homebrew (ils peuvent servir à d'autres projets).

set -uo pipefail
cd "$(dirname "$0")"
PROJECT_DIR="$(pwd)"

BOLD=$'\033[1m'; DIM=$'\033[2m'; GREEN=$'\033[32m'; YELLOW=$'\033[33m'
BLUE=$'\033[34m'; RESET=$'\033[0m'
step() { printf "\n${BOLD}${BLUE}▶ %s${RESET}\n" "$1"; }
ok()   { printf "  ${GREEN}✓${RESET} %s\n" "$1"; }
info() { printf "  ${DIM}%s${RESET}\n" "$1"; }
ask()  { printf "${YELLOW}%s${RESET} [o/N] " "$1"; read -r r; [ "$r" = "o" ] || [ "$r" = "O" ]; }

printf "${BOLD}⚖️  local-legal — désinstallation${RESET}\n"
printf "${DIM}%s${RESET}\n" "$PROJECT_DIR"

# ── 1. Conteneurs ────────────────────────────────────────────────────────────
step "Arrêt de la stack"
if docker info >/dev/null 2>&1; then
  if ask "Supprimer AUSSI la base (vecteurs, affaires, conversations) ? Irréversible."; then
    docker compose down -v && ok "Conteneurs + volume de données supprimés"
  else
    docker compose down && ok "Conteneurs arrêtés (données conservées dans le volume pg_data)"
  fi
else
  info "Docker n'est pas démarré — rien à arrêter côté conteneurs."
fi

# ── 2. Modèles Ollama (optionnel) ────────────────────────────────────────────
step "Modèles Ollama"
if command -v ollama >/dev/null 2>&1; then
  if ask "Supprimer les modèles téléchargés (mistral-small3.2 + bge-m3, ~16 Go) ?"; then
    ollama rm mistral-small3.2 >/dev/null 2>&1 && ok "mistral-small3.2 supprimé" || info "mistral-small3.2 déjà absent"
    ollama rm bge-m3 >/dev/null 2>&1 && ok "bge-m3 supprimé" || info "bge-m3 déjà absent"
    # nomic-embed-text n'est plus utilisé ; on nettoie les anciennes installations.
    ollama rm nomic-embed-text >/dev/null 2>&1 && ok "nomic-embed-text (obsolète) supprimé" || true
  else
    info "Modèles conservés."
  fi
  if ask "Arrêter le service Ollama ?"; then
    brew services stop ollama >/dev/null 2>&1 && ok "Service Ollama arrêté" || info "Service Ollama déjà arrêté"
  fi
else
  info "Ollama n'est pas installé — rien à faire."
fi

step "Terminé"
info "Docker Desktop et Homebrew n'ont pas été touchés (désinstallez-les à la main si besoin)."
info "Les fichiers 'local-legal.md' déposés dans vos dossiers d'affaires sont restés en place."
echo
read -r -p "Appuyez sur Entrée pour fermer cette fenêtre…" _
