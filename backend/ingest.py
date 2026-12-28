"""Inscrire un dossier du serveur, sans modifier ni supprimer une base préexistante."""

import argparse
import getpass
import json
import os
import urllib.error
import urllib.request


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("name", nargs="?", default="Corpus général")
    parser.add_argument(
        "path", nargs="?", default=".", help="Chemin relatif à la racine du serveur"
    )
    parser.add_argument("--port", type=int, default=int(os.getenv("APP_PORT", "8000")))
    args = parser.parse_args()
    token = os.getenv("LOCAL_LEGAL_ADMIN_TOKEN") or getpass.getpass("Clé d’administration : ")
    api = f"http://127.0.0.1:{args.port}"
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def call(endpoint, data=None):
        req = urllib.request.Request(
            api + endpoint,
            data=json.dumps(data).encode() if data is not None else None,
            headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"},
        )
        with opener.open(req, timeout=60) as response:
            return json.load(response)

    try:
        existing = next(
            (
                a
                for a in call("/affaires")["affaires"]
                if a["name"].casefold() == args.name.casefold()
            ),
            None,
        )
        if existing:
            parser.exit(
                1, f"Base déjà présente ({existing['id']}). Synchronisez-la depuis l’interface.\n"
            )
        result = call("/affaires", {"name": args.name, "path": args.path})
        print(
            f"Base {result['name']} enregistrée ({result['id']}). Suivez l’indexation dans le navigateur."
        )
    except urllib.error.HTTPError as error:
        parser.exit(
            1,
            f"Erreur HTTP {error.code}. Vérifiez la clé, le nom et le dossier dans l’interface.\n",
        )
    except OSError:
        parser.exit(1, f"Service indisponible sur {api}. Vérifiez le statut du serveur.\n")


if __name__ == "__main__":
    main()
