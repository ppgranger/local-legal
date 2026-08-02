"""
Charge le corpus d'exemple (data/corpus) comme une affaire « Corpus général »,
via l'API du backend. L'indexation passe toujours par l'API HTTP (le backend est
le seul à écrire dans la base).

Prérequis : le backend doit tourner (docker compose up -d, ou ./backend/run.sh).
Usage      : python ingest.py
"""

import json
import os
import urllib.error
import urllib.request
from pathlib import Path

API = os.environ.get("API", "http://localhost:8000")
CORPUS_DIR = os.path.abspath(
    str(os.environ.get("CORPUS_DIR", Path(__file__).resolve().parent.parent / "data" / "corpus"))
)
NAME = "Corpus général"


def main() -> None:
    try:
        with urllib.request.urlopen(API + "/affaires") as r:
            existing = next((a for a in json.load(r)["affaires"] if a["name"] == NAME), None)
    except urllib.error.URLError:
        print(f"❌ Backend injoignable sur {API}. Lance d'abord ./backend/run.sh")
        return

    if existing and existing.get("path") == CORPUS_DIR:
        urllib.request.urlopen(
            urllib.request.Request(API + f"/affaires/{existing['id']}/rescan", method="POST")
        )
        print(f"Affaire « {NAME} » déjà présente — resynchronisée.")
        return

    if existing:
        # affaire présente mais non liée au bon dossier : on la recrée proprement
        urllib.request.urlopen(
            urllib.request.Request(API + f"/affaires/{existing['id']}", method="DELETE")
        )

    data = json.dumps({"name": NAME, "path": CORPUS_DIR}).encode()
    req = urllib.request.Request(
        API + "/affaires",
        data=data,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req):
            print(
                f"Affaire « {NAME} » créée sur {CORPUS_DIR}. "
                f"Indexation en cours (voir l'onglet « Affaires »)."
            )
    except urllib.error.HTTPError as e:
        print("Erreur:", e.read().decode())


if __name__ == "__main__":
    main()
