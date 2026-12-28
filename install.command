#!/bin/bash
cd "$(dirname "$0")" || exit 1
if [ "$#" -gt 0 ]; then exec ./install.sh "$@"; fi
# Le double-clic dans le Finder ouvre une session Terminal éphémère.
./install.sh install
result=$?
if [ "$result" != 0 ]; then
  echo "S'il manque des logiciels, lancez ./install.sh --with-prerequisites dans ce dossier."
fi
if [ -t 0 ]; then read -r -p "Entrée pour fermer la fenêtre…" _; fi
exit "$result"
