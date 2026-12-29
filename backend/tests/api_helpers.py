"""Données fictives, connexion et lecture des flux pour les tests ASGI."""

import json

import httpx

ADMIN = "a" * 43
READER = "b" * 43


HIT = {
    "source": "plan.txt",
    "page": None,
    "text": "Un dossier complet.",
    "score": 0.8,
    "affaire": "b1",
}
QUERY = {"message": "Quel dossier préparer ?", "affaires": ["b1"]}
WEB_HIT = {
    "title": "Notice publique",
    "url": "https://example.org/notice",
    "snippet": "La notice publique décrit le formulaire.",
}
WEB_QUERY = "formulaire urbanisme"


async def login(client: httpx.AsyncClient, key: str = ADMIN) -> dict:
    """Ouvre une session de test et vérifie les attributs du cookie."""
    r = await client.post("/session", json={"token": key})
    assert r.status_code == 200 and r.json()["authenticated"]
    assert key not in r.text and key not in r.headers["set-cookie"]
    assert all(
        flag in r.headers["set-cookie"].lower()
        for flag in ("httponly", "samesite=strict", "secure")
    )
    return r.json()


async def chat_events(client: httpx.AsyncClient, payload: dict) -> list[dict]:
    """Recueille un flux complet et valide sa terminaison sans erreur."""
    response = await client.post("/chat", json=payload)
    assert response.status_code == 200
    events = [json.loads(line) for line in response.text.splitlines()]
    assert events[-1]["type"] == "done"
    assert not any(e["type"] == "error" for e in events)
    return events
