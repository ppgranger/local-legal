#!/usr/bin/env bash
# Compatible avec les outils POSIX et le Bash fourni avec macOS.
set -euo pipefail
cd "$(dirname "$0")"
export PATH="/opt/homebrew/bin:/usr/local/bin:/Applications/Docker.app/Contents/Resources/bin:$PATH"

install_prerequisites=false
for option in "$@"; do
  case "$option" in
    --with-prerequisites) install_prerequisites=true ;;
    plan|status|doctor|stop|uninstall|--help|-h) install_prerequisites=false; break ;;
  esac
done

has_python() {
  command -v python3 >/dev/null && python3 -c 'import sys; sys.exit(sys.version_info < (3, 9))' 2>/dev/null
}

if "$install_prerequisites"; then
  case "$(uname -s)" in
    Darwin)
      if ! command -v brew >/dev/null; then
        echo "Installez Homebrew depuis https://brew.sh/ puis relancez." >&2
        exit 1
      fi
      has_python || brew install python
      if ! command -v docker >/dev/null && [ ! -d /Applications/Docker.app ]; then
        brew install --cask docker-desktop
      fi
      if ! command -v ollama >/dev/null; then
        brew install ollama
      elif brew list --formula ollama >/dev/null 2>&1 && [ -n "$(brew outdated --quiet ollama)" ]; then
        echo "Mise à jour du moteur Ollama géré par Homebrew."
        brew upgrade ollama
        brew services restart ollama
      fi
      ;;
    Linux)
      # shellcheck disable=SC1091
      . /etc/os-release
      case "$ID" in
        debian|ubuntu) ;;
        *) echo "Sur $ID, installez Python 3.9+ et Docker Engine avec Compose v2, puis relancez sans --with-prerequisites." >&2; exit 1 ;;
      esac
      admin=()
      if [ "$(id -u)" -ne 0 ]; then admin=(sudo); fi
      if ! has_python || ! command -v docker >/dev/null; then
        "${admin[@]}" apt-get update
        "${admin[@]}" apt-get install -y python3 ca-certificates curl
      fi
      if ! command -v docker >/dev/null; then
        echo "Ajout du dépôt signé Docker pour $ID $VERSION_CODENAME."
        "${admin[@]}" install -m 0755 -d /etc/apt/keyrings
        "${admin[@]}" curl -fsSL "https://download.docker.com/linux/$ID/gpg" -o /etc/apt/keyrings/docker.asc
        "${admin[@]}" chmod a+r /etc/apt/keyrings/docker.asc
        echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/$ID $VERSION_CODENAME stable" |
          "${admin[@]}" tee /etc/apt/sources.list.d/docker.list >/dev/null
        "${admin[@]}" apt-get update
        "${admin[@]}" apt-get install -y --no-remove docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
        "${admin[@]}" systemctl enable --now docker
      elif ! docker compose version >/dev/null 2>&1; then
        "${admin[@]}" apt-get update
        if apt-cache show docker-compose-plugin >/dev/null 2>&1; then
          "${admin[@]}" apt-get install -y --no-remove docker-compose-plugin
        elif apt-cache show docker-compose-v2 >/dev/null 2>&1; then
          "${admin[@]}" apt-get install -y --no-remove docker-compose-v2
        else
          echo "Installez le module Compose v2 pour votre distribution, puis relancez." >&2
          exit 1
        fi
      fi
      if ! docker info >/dev/null 2>&1 && [ "$(id -u)" -ne 0 ]; then
        set -- "$@" --sudo-docker
      fi
      ;;
  esac
fi

if ! has_python; then
  echo "Python 3.9 ou supérieur est nécessaire. Sur Debian/Ubuntu et macOS (Homebrew), relancez avec --with-prerequisites." >&2
  exit 1
fi
exec python3 -B deploy/manage.py "$@"
