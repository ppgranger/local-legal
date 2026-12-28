"""Recette d’une installation Compose neuve et temporaire avec la bibliothèque standard Python."""

import argparse
import http.client
import json
import os
import ssl
import time
from pathlib import Path


def check_tls():
    """Vérifie la connexion par adresse IP sans SNI.

    Le certificat doit provenir de l’autorité attendue et mentionner l’adresse IP
    dans son extension SAN.
    """
    context = ssl.create_default_context(cafile="local-legal-ca.crt")
    client = http.client.HTTPSConnection("127.0.0.1", 8443, timeout=10, context=context)
    try:
        client.request("GET", "/health")
        response = client.getresponse()
        assert response.status == 200 and json.load(response)["status"] == "ok"
        client.request("GET", "/health/ready")
        response = client.getresponse()
        # Ce test démarre uniquement la base de données, le serveur et la passerelle.
        assert response.status == 503 and json.load(response)["database"]
        client.request(
            "POST",
            "/session",
            json.dumps({"token": os.environ["LOCAL_LEGAL_ADMIN_TOKEN"]}),
            {"Content-Type": "application/json", "Origin": "https://127.0.0.1:8443"},
        )
        response = client.getresponse()
        assert response.status == 200 and json.load(response)["role"] == "admin"
        cookies = response.headers.get_all("Set-Cookie", [])
        assert len(cookies) == 2 and all("secure" in c.lower() for c in cookies)
    finally:
        client.close()


def check_inference():
    # L’installateur écrit les valeurs sous forme de chaînes JSON.
    # Ne jamais afficher les clés ni les en-têtes des requêtes.
    config = dict(
        (key, json.loads(value))
        for line in Path(".env").read_text(encoding="utf-8").splitlines()
        if line.startswith(("LOCAL_LEGAL_ADMIN_TOKEN=", "LOCAL_LEGAL_USER_TOKEN=", "APP_PORT="))
        for key, value in [line.split("=", 1)]
    )

    def request(method, path, body=None, admin=False, expected=200):
        client = http.client.HTTPConnection("127.0.0.1", int(config["APP_PORT"]), timeout=600)
        key = config["LOCAL_LEGAL_ADMIN_TOKEN" if admin else "LOCAL_LEGAL_USER_TOKEN"]
        headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}
        try:
            client.request(method, path, json.dumps(body) if body else None, headers)
            response = client.getresponse()
            assert response.status == expected, f"{method} {path} — HTTP {response.status}"
            if path == "/chat":
                return [json.loads(line) for line in response if line.strip()]
            return json.load(response)
        finally:
            client.close()

    assert request("GET", "/affaires")["affaires"] == [], "Le test requiert une instance neuve."
    # L’intégration continue crée ce dossier dans une copie temporaire du dépôt.
    entry = {"name": "Accueil", "path": "accueil"}
    request("POST", "/affaires", entry, expected=403)
    base = request("POST", "/affaires", entry, admin=True, expected=201)["id"]
    for _ in range(120):
        docs = request("GET", f"/affaires/{base}/documents")["documents"]
        if len(docs) == 1 and docs[0]["indexed"]:
            break
        time.sleep(2)
    else:
        raise RuntimeError("Le document de recette n’a pas été indexé.")
    query = {
        "affaires": [base],
        "message": "Quel est le nom de la salle d’accueil ? Citez le nom du fichier.",
    }
    result = request("POST", "/search", query)
    assert result["mode"] == "hybrid" and result["sources"][0]["source"] == "consigne.txt"
    assert "CYPRÈS" in result["sources"][0]["excerpt"]
    events = request("POST", "/chat", query)
    assert events[-1]["type"] == "done" and not any(e["type"] == "error" for e in events)
    sources = next(e["sources"] for e in events if e["type"] == "sources")
    assert sources[0]["source"] == "consigne.txt" and sources[0]["affaire"] == base
    assert any(e["type"] == "verdict" for e in events)
    answer = ""
    for event in events:
        if event["type"] == "token":
            answer += event["text"]
        elif event["type"] == "revised":
            answer = event["text"]
    assert "cyprès" in answer.casefold() and "consigne" in answer.casefold(), answer
    print("Indexation, permissions, recherche hybride et réponse Mistral sourcée validées.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("test", choices=["tls", "inference"])
    if parser.parse_args().test == "tls":
        check_tls()
    else:
        check_inference()
