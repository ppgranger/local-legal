#!/bin/bash
#
# local-legal — installeur tout-en-un pour macOS.
#
# Double-cliquez ce fichier (ou lancez-le depuis un Terminal). Il installe et
# démarre tout ce qu'il faut :
#   1. Homebrew            (si absent)
#   2. Docker Desktop      (cask, si absent) puis le démarre
#   3. Ollama              (moteur d'IA natif, GPU Metal) + les 2 modèles
#   4. la stack Docker     (backend FastAPI + PostgreSQL/pgvector)
#   5. ouvre l'interface   http://localhost:8000
#
# Le script est idempotent : le relancer ne casse rien, il reprend là où il faut.
# Rien n'est envoyé sur Internet hormis les téléchargements d'installation
# (Homebrew, Docker, Ollama, modèles).

set -euo pipefail

# ── Se placer dans le dossier du projet (là où vit ce script) ────────────────
cd "$(dirname "$0")"
PROJECT_DIR="$(pwd)"

# ── Jolis logs ───────────────────────────────────────────────────────────────
BOLD=$'\033[1m'; DIM=$'\033[2m'; GREEN=$'\033[32m'; YELLOW=$'\033[33m'
BLUE=$'\033[34m'; RED=$'\033[31m'; RESET=$'\033[0m'
step() { printf "\n${BOLD}${BLUE}▶ %s${RESET}\n" "$1"; }
ok()   { printf "  ${GREEN}✓${RESET} %s\n" "$1"; }
info() { printf "  ${DIM}%s${RESET}\n" "$1"; }
warn() { printf "  ${YELLOW}!${RESET} %s\n" "$1"; }
die()  { printf "\n${RED}✗ %s${RESET}\n" "$1" >&2; echo; read -r -p "Appuyez sur Entrée pour fermer…" _; exit 1; }

printf "${BOLD}⚖️  local-legal — installation${RESET}\n"
printf "${DIM}%s${RESET}\n" "$PROJECT_DIR"

# ── 0. Garde-fous plateforme ─────────────────────────────────────────────────
step "Vérifications système"
[ "$(uname -s)" = "Darwin" ] || die "Ce script est prévu pour macOS uniquement."
if [ "$(uname -m)" != "arm64" ]; then
  warn "Mac Intel détecté : ça peut marcher, mais le modèle par défaut (24B) sera lent."
  warn "Voir « Choix du modèle » dans le README pour un modèle plus léger."
fi
ok "macOS $(sw_vers -productVersion) sur $(uname -m)"

# ── 1. Homebrew ──────────────────────────────────────────────────────────────
step "Homebrew"
if ! command -v brew >/dev/null 2>&1; then
  # Charger le PATH si Homebrew est déjà installé mais absent du shell courant
  for candidate in /opt/homebrew/bin/brew /usr/local/bin/brew; do
    [ -x "$candidate" ] && eval "$("$candidate" shellenv)" && break
  done
fi
if ! command -v brew >/dev/null 2>&1; then
  info "Installation de Homebrew (peut demander votre mot de passe macOS)…"
  NONINTERACTIVE=1 /bin/bash -c \
    "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)" \
    || die "Échec de l'installation de Homebrew."
  for candidate in /opt/homebrew/bin/brew /usr/local/bin/brew; do
    [ -x "$candidate" ] && eval "$("$candidate" shellenv)" && break
  done
fi
command -v brew >/dev/null 2>&1 || die "Homebrew introuvable après installation."
ok "Homebrew $(brew --version | head -1 | awk '{print $2}')"

# ── 2. Docker Desktop ────────────────────────────────────────────────────────
step "Docker Desktop"
if ! command -v docker >/dev/null 2>&1 && [ ! -d "/Applications/Docker.app" ]; then
  info "Installation de Docker Desktop (~600 Mo)…"
  brew install --cask docker || die "Échec de l'installation de Docker Desktop."
fi
ok "Docker Desktop présent"

# Démarrer le daemon si nécessaire et attendre qu'il réponde
if ! docker info >/dev/null 2>&1; then
  info "Démarrage de Docker Desktop… (première fois : acceptez la fenêtre qui s'ouvre)"
  open -a Docker || die "Impossible de lancer Docker Desktop."
  printf "  ${DIM}Attente du daemon Docker"
  for _ in $(seq 1 90); do
    if docker info >/dev/null 2>&1; then break; fi
    printf "."; sleep 2
  done
  printf "${RESET}\n"
  docker info >/dev/null 2>&1 || die "Docker ne répond pas. Ouvrez Docker Desktop puis relancez ce script."
fi
ok "Daemon Docker opérationnel"

# ── 3. Ollama + modèles ──────────────────────────────────────────────────────
step "Ollama (moteur d'IA natif)"
command -v ollama >/dev/null 2>&1 || brew install ollama || die "Échec de l'installation d'Ollama."
brew services start ollama >/dev/null 2>&1 || true
# Attendre que l'API Ollama réponde
for _ in $(seq 1 30); do
  curl -fsS http://localhost:11434/api/tags >/dev/null 2>&1 && break
  sleep 1
done
ok "Ollama démarré"

pull_model() {
  local model="$1"
  if ollama list 2>/dev/null | awk '{print $1}' | grep -q "^${model}"; then
    ok "Modèle déjà présent : $model"
  else
    info "Téléchargement de $model (peut être long : plusieurs Go)…"
    ollama pull "$model" || die "Échec du téléchargement de $model."
    ok "Modèle installé : $model"
  fi
}
# Ollama sert TOUT (génération + embeddings), en natif pour le GPU Metal.
pull_model "mistral-small3.2"
pull_model "bge-m3"

# ── 4. Stack Docker (backend + base) ─────────────────────────────────────────
step "Stack local-legal (backend + PostgreSQL/pgvector)"
info "Construction et démarrage des conteneurs…"
docker compose up -d --build || die "Échec du démarrage de la stack Docker."

printf "  ${DIM}Attente du backend"
BACKEND_OK=0
for _ in $(seq 1 60); do
  if curl -fsS http://localhost:8000/health >/dev/null 2>&1; then BACKEND_OK=1; break; fi
  printf "."; sleep 2
done
printf "${RESET}\n"
[ "$BACKEND_OK" = "1" ] || die "Le backend n'a pas répondu à temps. Voir : docker compose logs -f backend"
ok "Backend en ligne"

# ── 5. Terminé ───────────────────────────────────────────────────────────────
step "Prêt 🎉"
ok "Interface : ${BOLD}http://localhost:8000${RESET}"
info "Arrêter   : docker compose stop   (dans $PROJECT_DIR)"
info "Relancer  : docker compose up -d"
info "Désinstaller : double-cliquez uninstall.command"
open "http://localhost:8000" || true

echo
read -r -p "Installation terminée. Appuyez sur Entrée pour fermer cette fenêtre…" _
