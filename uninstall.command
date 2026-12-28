#!/bin/bash
cd "$(dirname "$0")" || exit 1
./install.sh uninstall "$@"
result=$?
if [ -t 0 ]; then read -r -p "Entrée pour fermer la fenêtre…" _; fi
exit "$result"
