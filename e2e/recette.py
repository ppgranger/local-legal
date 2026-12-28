"""Recette locale sur trois documents fictifs. Laisser la base disponible pour Chrome."""

import http.client
import json
import re
import sys
import time
import unicodedata
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from deploy.manage import read_config  # noqa: E402

NAME = "Recette · Réservation des salles"
FOLDER = "recette-salles"
QUESTIONS = [
    (
        "Pour 65 places assises, quelle salle convient et combien de jours à l’avance faut-il déposer la demande ? Citez le fichier.",
        [r"tilleuls", r"\b(?:30|trente)\s+jours?\b"],
        "reservation_salles.md",
        None,
    ),
    (
        "Combien de micros sont disponibles dans la salle des Tilleuls ? Citez le fichier.",
        [r"\b(?:3|trois)\b", r"micro"],
        "equipement.csv",
        None,
    ),
    (
        "Quelle référence donner au retrait des clés des Tilleuls ? Citez la page du PDF.",
        [r"\blilas[\s‐‑–—-]*742\b"],
        "cles.pdf",
        1,
    ),
    (
        "Quand doit-on rendre les clés après la manifestation ? Citez la page du PDF.",
        [
            r"\b(?:premier|1er)\s+jour\s+ouvré\b",
            r"\bavant\s+(?:(?:10|dix)\s*h(?:eures?|\s*00)?(?!\w|\s*\d)|10\s*:\s*00\b)",
        ],
        "cles.pdf",
        2,
    ),
]


def prepare(cfg):
    root = Path(cfg["CORPUS_DIR"]).resolve()
    target = root / FOLDER
    if root != (ROOT / "data/corpus").resolve() or target.is_symlink():
        raise RuntimeError("La recette nécessite le dossier local data/corpus du projet.")
    files = {ROOT / "examples/reservation_salles.md"}
    files.update(ROOT / "examples" / FOLDER / name for name in ("cles.pdf", "equipement.csv"))
    target.mkdir(exist_ok=True)
    names = {path.name for path in files}
    if any(item.name not in names and item.name != ".DS_Store" for item in target.iterdir()):
        raise RuntimeError("Le dossier de test contient d’autres fichiers. Aucune indexation.")
    for src in files:
        dest = target / src.name
        if dest.is_symlink() or (dest.exists() and dest.read_bytes() != src.read_bytes()):
            raise RuntimeError(f"Fichier de recette modifié, aucun remplacement de {dest.name}.")
        if not dest.exists():
            with dest.open("xb") as file:
                file.write(src.read_bytes())
    return names


def index_documents(request, names):
    bases = request("GET", "/affaires", admin=True)["affaires"]
    base = next((b for b in bases if b["name"] == NAME), None)
    existing = base is not None
    if not existing:
        base = request("POST", "/affaires", {"name": NAME, "path": FOLDER}, admin=True)
    if base["path"] != f"/documents/{FOLDER}":
        raise RuntimeError("Une autre base porte déjà ce nom. Aucune question envoyée.")
    aid = base["id"]
    print("Indexation des trois pièces et OCR des deux pages…")
    # La création déclenche déjà une indexation. Aux lancements suivants, rejouer l’OCR.
    path = f"/affaires/{aid}/rescan" + ("?force=true" if existing else "")
    report = request("POST", path, admin=True)
    # En cas d’échec, l’inventaire peut encore montrer la dernière version indexée.
    if report["failed"]:
        raise RuntimeError("Échec de réindexation de " + ", ".join(report["failed"]) + ".")
    docs = request("GET", f"/affaires/{aid}/documents")["documents"]
    if {d["name"] for d in docs} != names or not all(d["indexed"] for d in docs):
        raise RuntimeError("Indexation incomplète. Consultez la base dans l’interface.")
    return aid


def plain(text):
    text = unicodedata.normalize("NFKC", text).replace("\\_", "_")
    return text.replace("*", "").replace("`", "")


def cites(answer, file, page):
    name = rf"(?<![\w.-]){re.escape(file)}(?![\w-]|\.\w)"
    if page is None:
        return bool(re.search(name, answer, re.I))
    # La page doit qualifier ce fichier, dans un sens ou dans l’autre.
    number = rf"\bp(?:age)?\.?\s*{page}\b"
    after = rf"""{name}[\s,·:()\[\]«»"'–—-]+(?:(?:à la|voir)\s+)?{number}"""
    before = (
        rf"{number}(?:\s+d[ue]\s+(?:(?:document|fichier|pdf)\s+)?|\s*[:(–—-]\s*)"
        rf"""[«"']?\s*{name}"""
    )
    return bool(re.search(rf"{after}|{before}", answer, re.I))


def check_answer(events, aid, patterns, file, page):
    answer, sources, verdict, hybrid = "", [], None, False
    for event in events:
        kind = event["type"]
        if kind == "error":
            raise RuntimeError(event["text"])
        if kind == "token":
            answer += event["text"]
        elif kind == "revised":
            answer = event["text"]
        elif kind == "sources":
            sources = event["sources"]
        elif kind == "retrieval":
            hybrid = any(p.get("mode") == "hybrid" for p in event["probes"])
        elif kind == "verdict":
            verdict = event["verdict"]

    def contains_facts(text):
        return all(re.search(pattern, text, re.I) for pattern in patterns)

    content = plain(answer)
    expected = f"{file} p. {page}" if page else file
    passages = [s for s in sources if s["source"] == file and s.get("page") == page]
    errors = []
    if not events or events[-1]["type"] != "done":
        errors.append("Flux de réponse incomplet.")
    if not hybrid:
        errors.append("Recherche hybride non confirmée.")
    if not passages:
        errors.append(f"Aucun extrait de {expected}.")
    elif page and not any(contains_facts(plain(s.get("excerpt", ""))) for s in passages):
        errors.append(f"Informations attendues absentes du texte reconnu sur {expected}.")
    if any(s["affaire"] != aid for s in sources):
        errors.append("Extrait provenant d’une autre base documentaire.")
    if not cites(content, file, page):
        errors.append(f"Citation manquante ou incorrecte pour {expected}.")
    if not contains_facts(content):
        errors.append("Réponse incomplète ou incorrecte au regard du document de test.")
    if verdict != "APPROVED":
        errors.append("Le vérificateur n’a pas approuvé la réponse.")
    print(answer, "\nSource attendue", expected, "• Verdict", verdict or "absent")
    for error in errors:
        print("  —", error)
    return not errors


def main():
    cfg = read_config()
    port = int(cfg["APP_PORT"])

    def request(method, path, body=None, admin=False):
        token = cfg["LOCAL_LEGAL_ADMIN_TOKEN" if admin else "LOCAL_LEGAL_USER_TOKEN"]
        headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=600)
        try:
            conn.request(method, path, json.dumps(body) if body is not None else None, headers)
            response = conn.getresponse()
            if response.status not in (200, 201):
                raise RuntimeError(f"{path} a renvoyé HTTP {response.status}.")
            if path == "/chat":
                return [json.loads(line) for line in response if line.strip()]
            return json.load(response)
        finally:
            conn.close()

    ready = request("GET", "/health/ready")
    if ready.get("status") != "ok" or not ready.get("verify_model"):
        raise RuntimeError("Vérifiez les modèles et activez la vérification des réponses.")
    print("Génération", ready["chat_model"], "• Indexation", ready["embed_model"])
    aid = index_documents(request, prepare(cfg))
    passed = 0
    for question, patterns, file, page in QUESTIONS:
        print("\n", question)
        start = time.monotonic()
        events = request("POST", "/chat", {"message": question, "affaires": [aid]})
        ok = check_answer(events, aid, patterns, file, page)
        print("OK" if ok else "À contrôler", f"({time.monotonic() - start:.1f} s)")
        passed += int(ok)
    print(
        f"\n{passed}/{len(QUESTIONS)} réponses validées. Ouvrez http://127.0.0.1:{port} dans Chrome."
    )
    return int(passed != len(QUESTIONS))


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, KeyError, ValueError, RuntimeError, http.client.HTTPException) as exc:
        sys.exit(f"Recette interrompue — {exc}")
