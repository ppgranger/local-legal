"""Recette d’une installation Compose neuve et temporaire."""

from __future__ import annotations

import argparse
import http.client
import json
import os
import pathlib
import ssl
import sys
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from deploy import environment
from e2e import acceptance_client


def check_frontend(client: http.client.HTTPConnection) -> None:
    """Vérifie la page et ses ressources avant toute connexion."""
    root = pathlib.Path(__file__).resolve().parents[1]
    frontend = root / "backend" / "frontend"
    client.request("GET", "/")
    response = client.getresponse()
    assert response.status == 200, ("Accueil", response.status)
    assert response.read() == (frontend / "index.html").read_bytes()
    for asset in sorted(frontend.iterdir()):
        if asset.suffix not in {".js", ".css", ".svg", ".html"}:
            continue
        client.request("GET", "/" + asset.name)
        response = client.getresponse()
        assert response.status == 200, (asset.name, response.status)
        assert response.read() == asset.read_bytes(), asset.name


def check_tls() -> None:
    """Vérifie la connexion par adresse IP sans SNI.

    Le certificat doit provenir de l’autorité attendue et mentionner l’IP
    dans son extension SAN.
    """
    context = ssl.create_default_context(cafile="local-legal-ca.crt")
    client = http.client.HTTPSConnection(
        "127.0.0.1", 8443, timeout=10, context=context
    )
    try:
        check_frontend(client)
        client.request("GET", "/health")
        response = client.getresponse()
        assert response.status == 200 and json.load(response)["status"] == "ok"
        client.request("GET", "/health/ready")
        response = client.getresponse()
        # Ce test démarre uniquement la base de données, le serveur et la
        # passerelle.
        assert response.status == 503 and json.load(response)["database"]
        client.request(
            "POST",
            "/session",
            json.dumps({"token": os.environ["LOCAL_LEGAL_ADMIN_TOKEN"]}),
            {
                "Content-Type": "application/json",
                "Origin": "https://127.0.0.1:8443",
            },
        )
        response = client.getresponse()
        assert response.status == 200 and json.load(response)["role"] == "admin"
        cookies = response.headers.get_all("Set-Cookie", [])
        assert len(cookies) == 2 and all("secure" in c.lower() for c in cookies)
    finally:
        client.close()


def _index(client: acceptance_client.Client) -> str:
    """Vérifie les autorisations puis attend l’indexation de l’exemple."""
    assert not client.request("GET", "/affaires", expected=(200,))[
        "affaires"
    ], "Le test requiert une instance neuve."
    entry: dict[str, object] = {"name": "Accueil", "path": "accueil"}
    client.request("POST", "/affaires", entry, expected=(403,))
    base = client.request(
        "POST",
        "/affaires",
        entry,
        admin=True,
        expected=(201,),
    )["id"]
    for _ in range(120):
        docs = client.request(
            "GET",
            f"/affaires/{base}/documents",
            expected=(200,),
        )["documents"]
        if len(docs) == 1 and docs[0]["indexed"]:
            return base
        time.sleep(2)
    raise RuntimeError("Le document de recette n’a pas été indexé.")


def check_inference() -> None:
    """Contrôle le classement hybride et la réponse du moteur local."""
    config = environment.read_config(pathlib.Path(".env"))
    client = acceptance_client.Client.from_config(config)
    base = _index(client)
    query: dict[str, object] = {
        "affaires": [base],
        "message": (
            "Quel est le nom de la salle d’accueil ? Citez le nom du fichier."
        ),
    }
    result = client.request("POST", "/search", query, expected=(200,))
    assert result["mode"] == "hybrid"
    assert result["sources"][0]["source"] == "consigne.txt"
    assert "CYPRÈS" in result["sources"][0]["excerpt"]
    answer = acceptance_client.Answer.from_events(client.chat(query))
    assert answer.complete and answer.verdict is not None
    assert answer.sources[0]["source"] == "consigne.txt"
    assert answer.sources[0]["affaire"] == base
    text = answer.text.casefold()
    assert "cyprès" in text and "consigne" in text, answer.text
    print(
        "Indexation, permissions, recherche hybride et "
        "réponse Mistral sourcée validées."
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("test", choices=["tls", "inference"])
    if parser.parse_args().test == "tls":
        check_tls()
    else:
        check_inference()
