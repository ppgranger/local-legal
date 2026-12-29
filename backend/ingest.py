"""Inscrit un dossier du serveur en préservant les bases existantes."""

from __future__ import annotations

import argparse
import getpass
import json
import os
import urllib.error
import urllib.request
from collections.abc import Callable
from typing import TypedDict


class _Response(TypedDict, total=False):
    id: str
    name: str
    affaires: list[_Response]


class DuplicateBaseError(ValueError):
    """Le serveur connaît déjà cette base sous le même nom."""


def register(
    name: str,
    path: str,
    call: Callable[[str, dict[str, str] | None], _Response],
) -> _Response:
    """Enregistre le dossier après vérification des noms existants.

    Args:
        name: Nom affiché dans l’interface.
        path: Chemin relatif à la racine documentaire du serveur.
        call: Requête au catalogue. Un corps absent indique une consultation.

    Returns:
        Métadonnées de la nouvelle base.

    Raises:
        DuplicateBaseError: Une base porte le même nom, sans égard à la casse.
    """
    for base in call("/affaires", None)["affaires"]:
        if base["name"].casefold() == name.casefold():
            raise DuplicateBaseError(
                f"Base déjà présente ({base['id']}). "
                "Synchronisez-la depuis l’interface."
            )
    return call("/affaires", {"name": name, "path": path})


def _client(
    api: str, token: str
) -> Callable[[str, dict[str, str] | None], _Response]:
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def call(endpoint: str, data: dict[str, str] | None = None) -> _Response:
        req = urllib.request.Request(
            api + endpoint,
            data=json.dumps(data).encode() if data is not None else None,
            headers={
                "Authorization": "Bearer " + token,
                "Content-Type": "application/json",
            },
        )
        with opener.open(req, timeout=60) as response:
            result: _Response = json.load(response)
            return result

    return call


def main() -> None:
    """Crée une base locale à partir des arguments de la ligne de commande."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("name", nargs="?", default="Corpus général")
    parser.add_argument(
        "path",
        nargs="?",
        default=".",
        help="Chemin relatif à la racine du serveur",
    )
    parser.add_argument(
        "--port", type=int, default=int(os.getenv("APP_PORT", "8000"))
    )
    args = parser.parse_args()
    token = os.getenv("LOCAL_LEGAL_ADMIN_TOKEN") or getpass.getpass(
        "Clé d’administration : "
    )
    api = f"http://127.0.0.1:{args.port}"
    try:
        result = register(args.name, args.path, _client(api, token))
        print(
            f"Base {result['name']} enregistrée ({result['id']}). "
            "Suivez l’indexation dans le navigateur."
        )
    except DuplicateBaseError as error:
        parser.exit(1, f"{error}\n")
    except urllib.error.HTTPError as error:
        parser.exit(
            1,
            f"Erreur HTTP {error.code}. "
            "Vérifiez la clé, le nom et le dossier dans l’interface.\n",
        )
    except OSError:
        parser.exit(
            1,
            f"Service indisponible sur {api}. Vérifiez le statut du serveur.\n",
        )


if __name__ == "__main__":
    main()
