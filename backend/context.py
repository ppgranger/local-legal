"""
The per-case memo file, `local-legal.md`.

It sits at the root of the case folder and is:
- generated on first indexing (the model summarising the documents),
- never rewritten by indexing afterwards — the lawyer's edits stand,
- regenerated only when explicitly asked for,
- injected into the prompt of every conversation grounded on that case.

The header and the prompt below stay in French: they're written into a French
lawyer's file and read by a French-facing model, so they're product text rather
than code comments.
"""

import os

import config
import httpx
from affaires import CONTEXT_FILENAME

OLLAMA_HOST = config.OLLAMA_HOST
CHAT_MODEL = config.CHAT_MODEL

_HEADER = """<!--
Fichier de contexte de l'affaire, généré automatiquement par local-legal à partir
des pièces du dossier. Vous pouvez le MODIFIER librement : vos ajouts sont
conservés et servent de mémoire à l'assistant. Il ne sera pas réécrit
automatiquement (seulement sur régénération explicite depuis l'interface).
-->

"""

_PROMPT = """À partir des extraits de pièces d'un dossier juridique ci-dessous, rédige une note de synthèse de contexte en français, destinée à cadrer un assistant sur cette affaire.

Structure attendue (Markdown) :
# {name}
## Parties
## Objet du litige
## Faits et chronologie
## Points de droit en jeu
## Pièces au dossier

Reste factuel, concis, uniquement d'après les extraits fournis. N'invente rien : si une rubrique n'est pas documentée, indique « Non documenté dans les pièces ».

Pièces :
{corpus}
"""


def context_path(affaire_path: str) -> str:
    return os.path.join(affaire_path, CONTEXT_FILENAME)


def read_context(affaire_path: str) -> str:
    p = context_path(affaire_path)
    if os.path.exists(p):
        with open(p, encoding="utf-8") as f:
            return f.read()
    return ""


def write_context(affaire_path: str, content: str) -> None:
    with open(context_path(affaire_path), "w", encoding="utf-8") as f:
        f.write(content)


async def generate_context(affaire_name: str, affaire_path: str, corpus: str) -> str:
    """Ask the model for the memo, then write it to the case folder."""
    # Cap what we feed in — the context window isn't infinite.
    corpus = corpus[:24000]
    prompt = _PROMPT.format(name=affaire_name, corpus=corpus)

    async with httpx.AsyncClient(timeout=300) as client:
        resp = await client.post(
            f"{OLLAMA_HOST}/api/chat",
            json={
                "model": CHAT_MODEL,
                "messages": [{"role": "user", "content": prompt}],
                "stream": False,
            },
        )
        resp.raise_for_status()
        body = resp.json()["message"]["content"]

    content = _HEADER + body.strip() + "\n"
    write_context(affaire_path, content)
    return content
