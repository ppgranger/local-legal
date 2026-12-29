"""Diagnostique le service sans lire les documents ni modifier la base."""

import asyncio
import math
import re
import subprocess
import time

import httpx
import psycopg

import config
import embeddings
import runtime
import verifier

SAMPLE = "Document fictif. Le code de la salle de réunion est AZUR."


async def database() -> bool:
    """Teste pgvector au moyen d’une requête en lecture seule."""
    with psycopg.connect(
        config.DATABASE_URL,
        connect_timeout=5,
        options="-c default_transaction_read_only=on -c statement_timeout=5000",
    ) as conn:
        return conn.execute(
            "SELECT vector_dims('[1,0]'::vector) FROM "
            "pg_extension WHERE extname='vector'"
        ).fetchone() == (2,)


async def ocr() -> bool:
    """Vérifie la présence de Poppler et du français dans Tesseract."""

    def run(*cmd: str) -> str:
        return subprocess.check_output(
            cmd, timeout=10, stderr=subprocess.STDOUT, text=True
        )

    run("pdfinfo", "-v")
    run("pdftoppm", "-v")
    return "fra" in run("tesseract", "--list-langs").splitlines()


async def embedding() -> bool:
    """Contrôle la taille et la validité du vecteur d’une phrase fictive."""
    vector = await embeddings.embed_query(SAMPLE)
    return (
        len(vector) == config.EMBED_DIM
        and any(vector)
        and all(map(math.isfinite, vector))
    )


async def generation() -> bool:
    """Vérifie que le modèle restitue un code fourni dans la question."""
    prompt = SAMPLE + " Répondez uniquement par le code de la salle."
    payload = await runtime.chat_payload([{"role": "user", "content": prompt}])
    payload["options"]["temperature"] = 0
    if not payload.get("think"):
        payload["options"]["num_predict"] = 96
    async with httpx.AsyncClient(trust_env=False, timeout=180) as client:
        response = await client.post(
            f"{config.OLLAMA_HOST}/api/chat", json=payload
        )
        response.raise_for_status()
        result = response.json()
        if (
            result.get("error")
            or result.get("done") is False
            or result.get("done_reason") == "length"
        ):
            return False
        return bool(re.search(r"\bazur\b", result["message"]["content"], re.I))


async def verification() -> bool:
    """Demande au vérificateur de confirmer une réponse sourcée."""
    verdict = await verifier.verify(
        "Quel est le code de la salle de réunion ?",
        f"[Source: notice.txt p.1]\n{SAMPLE}",
        "Le code de la salle de réunion est AZUR (notice.txt, p.1).",
    )
    return verdict["ok"] and verdict["verdict"] == "APPROVED"


async def main() -> int:
    """Affiche les diagnostics et renvoie un code non nul en cas d’échec."""
    tags = await runtime.refresh() or set()
    failed = False
    probes = [
        ("PostgreSQL et pgvector en lecture seule", database, None),
        ("Tesseract français et Poppler", ocr, None),
        (
            f"Indexation en {config.EMBED_DIM} dimensions",
            embedding,
            config.EMBED_MODEL,
        ),
        ("Réponse Mistral sur texte fictif", generation, config.CHAT_MODEL),
    ]
    if config.VERIFY_ENABLED:
        probes.append(
            (
                "Vérification d’une réponse sourcée fictive",
                verification,
                config.VERIFY_MODEL,
            )
        )
    for label, probe, model in probes:
        start = time.monotonic()
        print(label, end="… ", flush=True)
        if model and (model if ":" in model else model + ":latest") not in tags:
            print("modèle local absent ou Ollama indisponible")
            failed = True
            continue
        try:
            ok = await probe()
        except Exception:
            # Les erreurs des pilotes peuvent contenir une URL privée ou des
            # identifiants.
            ok = False
        failed |= not ok
        print(f"{'OK' if ok else 'ÉCHEC'} ({time.monotonic() - start:.1f} s)")
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
