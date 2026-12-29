"""Recette locale sur trois documents fictifs réutilisables."""

from __future__ import annotations

import http.client
import pathlib
import re
import sys
import time
import typing
import unicodedata
from collections.abc import Mapping, Sequence

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from deploy import environment
from e2e import acceptance_client

ROOT = pathlib.Path(__file__).resolve().parents[1]
NAME = "Recette · Réservation des salles"
FOLDER = "recette-salles"
QUESTIONS: list[tuple[str, list[str], str, int | None]] = [
    (
        "Pour 65 places assises, quelle salle convient et combien de "
        "jours à l’avance faut-il déposer la demande ? Citez le fichier.",
        [r"tilleuls", r"\b(?:30|trente)\s+jours?\b"],
        "reservation_salles.md",
        None,
    ),
    (
        "Combien de micros sont disponibles dans "
        "la salle des Tilleuls ? Citez le fichier.",
        [r"\b(?:3|trois)\b", r"micro"],
        "equipement.csv",
        None,
    ),
    (
        "Quelle référence donner au retrait des "
        "clés des Tilleuls ? Citez la page du PDF.",
        [r"\blilas[\s‐‑–—-]*742\b"],
        "cles.pdf",
        1,
    ),
    (
        "Quand doit-on rendre les clés après la "
        "manifestation ? Citez la page du PDF.",
        [
            r"\b(?:premier|1er)\s+jour\s+ouvré\b",
            r"\bavant\s+(?:(?:10|dix)\s*h(?:eures?|\s*00)?"
            r"(?!\w|\s*\d)|10\s*:\s*00\b)",
        ],
        "cles.pdf",
        2,
    ),
]


class IndexRequest(typing.Protocol):
    """Opérations JSON nécessaires à la préparation de la base de recette."""

    def __call__(
        self,
        method: str,
        path: str,
        body: dict[str, object] | None = None,
        *,
        admin: bool = False,
    ) -> acceptance_client.Payload:
        """Transmet une opération au service documentaire."""
        ...


def prepare(cfg: Mapping[str, str]) -> set[str]:
    """Copie les seuls exemples attendus sans écraser un fichier existant."""
    root = pathlib.Path(cfg["CORPUS_DIR"]).resolve()
    target = root / FOLDER
    if root != (ROOT / "data/corpus").resolve() or target.is_symlink():
        raise RuntimeError(
            "La recette nécessite le dossier local data/corpus du projet."
        )
    files = {ROOT / "examples/reservation_salles.md"}
    files.update(
        ROOT / "examples" / FOLDER / name
        for name in ("cles.pdf", "equipement.csv")
    )
    target.mkdir(exist_ok=True)
    names = {path.name for path in files}
    if any(
        item.name not in names and item.name != ".DS_Store"
        for item in target.iterdir()
    ):
        raise RuntimeError(
            "Le dossier de test contient d’autres fichiers. Aucune indexation."
        )
    for src in files:
        dest = target / src.name
        if dest.is_symlink() or (
            dest.exists() and dest.read_bytes() != src.read_bytes()
        ):
            raise RuntimeError(
                "Fichier de recette modifié, "
                f"aucun remplacement de {dest.name}."
            )
        if not dest.exists():
            with dest.open("xb") as file:
                file.write(src.read_bytes())
    return names


def index_documents(request: IndexRequest, names: set[str]) -> str:
    """Prépare la base de recette et vérifie son inventaire après lecture."""
    bases = request("GET", "/affaires", admin=True)["affaires"]
    base: dict[str, str] | acceptance_client.Payload | None = next(
        (b for b in bases if b["name"] == NAME), None
    )
    existing = base is not None
    if base is None:
        base = request(
            "POST", "/affaires", {"name": NAME, "path": FOLDER}, admin=True
        )
    if base["path"] != f"/documents/{FOLDER}":
        raise RuntimeError(
            "Une autre base porte déjà ce nom. Aucune question envoyée."
        )
    aid = base["id"]
    print("Indexation des trois pièces et OCR des deux pages…")
    # La création déclenche déjà une indexation. Aux lancements suivants,
    # rejouer l’OCR.
    path = f"/affaires/{aid}/rescan" + ("?force=true" if existing else "")
    report = request("POST", path, admin=True)
    # En cas d’échec, l’inventaire peut encore montrer la dernière version
    # indexée.
    if report["failed"]:
        raise RuntimeError(
            "Échec de réindexation de " + ", ".join(report["failed"]) + "."
        )
    docs = request("GET", f"/affaires/{aid}/documents")["documents"]
    if {d["name"] for d in docs} != names or not all(
        d["indexed"] for d in docs
    ):
        raise RuntimeError(
            "Indexation incomplète. Consultez la base dans l’interface."
        )
    return aid


def plain(text: str) -> str:
    """Normalise les caractères et retire l’emphase Markdown des citations."""
    text = unicodedata.normalize("NFKC", text).replace("\\_", "_")
    return text.replace("*", "").replace("`", "")


def cites(answer: str, file: str, page: int | None) -> bool:
    """Vérifie que la page et le fichier cités désignent la même source."""
    name = rf"(?<![\w.-]){re.escape(file)}(?![\w-]|\.\w)"
    if page is None:
        return bool(re.search(name, answer, re.I))
    # La page doit qualifier ce fichier, dans un sens ou dans l’autre.
    number = rf"\bp(?:age)?\.?\s*{page}\b"
    after = rf"""{name}[\s,·:()\[\]«»"'–—-]+(?:(?:à la|voir)\s+)?{number}"""
    before = (
        rf"{number}(?:\s+d[ue]\s+(?:(?:document|fichier|pdf)\s+)?"
        r"|\s*[:(–—-]\s*)"
        rf"""[«"']?\s*{name}"""
    )
    return bool(re.search(rf"{after}|{before}", answer, re.I))


def _contains_facts(text: str, patterns: Sequence[str]) -> bool:
    return all(re.search(pattern, text, re.I) for pattern in patterns)


def _source_errors(
    sources: Sequence[acceptance_client.Source],
    aid: str,
    patterns: Sequence[str],
    file: str,
    page: int | None,
) -> list[str]:
    """Compare les extraits au fichier, à la page et à la base attendus."""
    expected = f"{file} p. {page}" if page else file
    passages = [
        s for s in sources if s["source"] == file and s.get("page") == page
    ]
    errors = []
    if not passages:
        errors.append(f"Aucun extrait de {expected}.")
    elif page and not any(
        _contains_facts(plain(s.get("excerpt", "")), patterns) for s in passages
    ):
        errors.append(
            f"Informations attendues absentes du texte reconnu sur {expected}."
        )
    if any(s["affaire"] != aid for s in sources):
        errors.append("Extrait provenant d’une autre base documentaire.")
    return errors


def check_answer(
    events: Sequence[acceptance_client.Event],
    aid: str,
    patterns: Sequence[str],
    file: str,
    page: int | None,
) -> bool:
    """Compare une réponse aux faits, à la source et au verdict attendus.

    Args:
        events: Événements émis par le serveur pour la question.
        aid: Base documentaire de recette.
        patterns: Expressions régulières décrivant les faits attendus.
        file: Nom du document témoin.
        page: Page de l’extrait pour une pièce paginée.

    Returns:
        True si tous les contrôles du scénario ont réussi.
    """
    answer = acceptance_client.Answer.from_events(events)
    content = plain(answer.text)
    expected = f"{file} p. {page}" if page else file
    errors = []
    if not answer.complete:
        errors.append("Flux de réponse incomplet.")
    if not answer.hybrid:
        errors.append("Recherche hybride non confirmée.")
    errors.extend(_source_errors(answer.sources, aid, patterns, file, page))
    if not cites(content, file, page):
        errors.append(f"Citation manquante ou incorrecte pour {expected}.")
    if not _contains_facts(content, patterns):
        errors.append(
            "Réponse incomplète ou incorrecte au regard du document de test."
        )
    if answer.verdict != "APPROVED":
        errors.append("Le vérificateur n’a pas approuvé la réponse.")
    print(
        answer.text,
        "\nSource attendue",
        expected,
        "• Verdict",
        answer.verdict or "absent",
    )
    for error in errors:
        print("  —", error)
    return not errors


def main() -> int:
    """Lance les scénarios contre le serveur local configuré."""
    cfg = environment.read_config(ROOT / ".env")
    client = acceptance_client.Client.from_config(cfg)
    port = client.port
    ready = client.request("GET", "/health/ready")
    if ready.get("status") != "ok" or not ready.get("verify_model"):
        raise RuntimeError(
            "Vérifiez les modèles et activez la vérification des réponses."
        )
    print(
        "Génération", ready["chat_model"], "• Indexation", ready["embed_model"]
    )
    aid = index_documents(client.request, prepare(cfg))
    passed = 0
    for question, patterns, file, page in QUESTIONS:
        print("\n", question)
        start = time.monotonic()
        events = client.chat({"message": question, "affaires": [aid]})
        ok = check_answer(events, aid, patterns, file, page)
        print(
            "OK" if ok else "À contrôler", f"({time.monotonic() - start:.1f} s)"
        )
        passed += int(ok)
    print(
        f"\n{passed}/{len(QUESTIONS)} réponses validées. "
        f"Ouvrez http://127.0.0.1:{port} dans Chrome."
    )
    return int(passed != len(QUESTIONS))


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (
        OSError,
        KeyError,
        ValueError,
        RuntimeError,
        http.client.HTTPException,
    ) as exc:
        sys.exit(f"Recette interrompue — {exc}")
