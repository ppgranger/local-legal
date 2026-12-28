"""Gestion hors ligne de clés individuelles. Seule leur empreinte est conservée."""

import argparse
import hashlib
import json
import os
import re
import secrets
import tempfile
from pathlib import Path


def fingerprint(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


def read(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    if not isinstance(data, dict):
        raise ValueError("Format des comptes invalide.")
    for name, row in data.items():
        if not re.fullmatch(r"[a-z0-9._-]{1,64}", name) or not isinstance(row, dict):
            raise ValueError("Identifiant de compte invalide.")
        if row.get("role") not in {"user", "admin"} or not re.fullmatch(
            "[0-9a-f]{64}", row.get("digest", "")
        ):
            raise ValueError("Rôle ou empreinte de compte invalide.")
        if not re.fullmatch(r"[a-z0-9._-]{1,64}", row.get("id", "")):
            raise ValueError("Identifiant interne de compte invalide.")
        if row.get("bases") is not None:
            if (
                row["role"] != "user"
                or not isinstance(row["bases"], list)
                or not all(re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", aid) for aid in row["bases"])
            ):
                raise ValueError("Liste de bases invalide.")
    return data


def write(path: Path, data: dict):
    path.parent.mkdir(exist_ok=True, parents=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, mode="w", delete=False) as handle:
        json.dump(data, handle, indent=2)
    os.replace(handle.name, path)


def main():
    parser = argparse.ArgumentParser(description="Gérer les accès individuels au service.")
    parser.add_argument("action", choices=["add", "rotate", "remove", "list"])
    parser.add_argument("name", nargs="?")
    parser.add_argument("--role", choices=["admin", "user"], default="user")
    parser.add_argument(
        "--base", action="append", help="Autoriser seulement cette base par identifiant. Répétable."
    )
    args = parser.parse_args()
    if args.base and (
        args.action != "add"
        or args.role != "user"
        or not all(re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", aid) for aid in args.base)
    ):
        parser.error("--base attend un identifiant valide lors de la création d’un lecteur.")

    path = (
        Path(os.getenv("LOCAL_LEGAL_DATA") or Path(__file__).resolve().parents[1] / "data")
        / "accounts.json"
    )
    data = read(path)
    name = args.name
    if args.action == "list":
        for ident, row in data.items():
            print(
                ident,
                row["role"],
                "toutes les bases" if row.get("bases") is None else ", ".join(row["bases"]),
            )
        return
    if not name or not re.fullmatch(r"[a-z0-9._-]{1,64}", name):
        parser.error("Identifiant attendu (a-z, 0-9, point, tiret ou soulignement).")
    if args.action == "add" and name in data:
        parser.error("Compte déjà présent. Utiliser rotate pour renouveler la clé.")
    if args.action != "add" and name not in data:
        parser.error("Compte introuvable.")
    if args.action == "remove":
        del data[name]
        write(path, data)
        return
    key = secrets.token_urlsafe(32)
    previous = data.get(name, {})
    data[name] = {
        "role": previous.get("role", args.role),
        "id": previous.get("id", secrets.token_hex(16)),
        "digest": fingerprint(key),
        "bases": previous.get("bases", args.base),
    }
    write(path, data)
    print("Clé individuelle à transmettre par un canal sécurisé (affichée une seule fois)")
    print(key)


if __name__ == "__main__":
    main()
