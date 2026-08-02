"""
Independent verification agent.

After the drafting model produces an answer, a separate "verifier" agent audits
it adversarially against the provided source extracts. The verifier does not
trust the draft: it assumes every claim is wrong until an extract proves it.
Flagged answers are handed to a "reviser" pass and re-audited, up to a bounded
number of rounds. The design is fail-safe: any parsing/verification failure
yields a non-APPROVED verdict, never a false "verified" stamp.

The verifier is instructed in French (Mistral is strongest in French and the
audited material is French legal text), but emits an English-keyed JSON verdict
for robust parsing. Ollama's `format: "json"` constrains the output to valid JSON.
"""

import json
import logging
import re

import config
import httpx
from chat_utils import split_reasoning

log = logging.getLogger(__name__)

_VALID_VERDICTS = {"APPROVED", "REVISE", "REJECT"}
_VALID_SEVERITIES = {"critical", "major", "minor"}

# --- System prompts (French; JSON schema uses English keys) -----------------

VERIFIER_SYSTEM = """Tu es un AGENT DE VÉRIFICATION indépendant et adversarial. Ta seule mission : contrôler la réponse produite par un premier assistant juridique, SANS lui faire confiance. Tu pars du principe que chaque affirmation est FAUSSE tant qu'un extrait fourni ne la prouve pas. Tu ne réécris jamais la réponse : tu la juges.

On te donne trois éléments : la QUESTION de l'utilisateur, les EXTRAITS de sources fournis (pièces du dossier et éventuels résultats web), et la RÉPONSE à vérifier.

Contrôle la réponse sur ces critères, sans complaisance :
1. FIDÉLITÉ AUX SOURCES — chaque affirmation de fait ou de droit doit être soutenue par un extrait fourni. Toute affirmation non étayée par les extraits est un défaut (hallucination), même juridiquement plausible.
2. EXACTITUDE DES CITATIONS — la pièce (et la page « p.N ») citée soutient réellement l'affirmation. Une citation qui ne correspond pas est un défaut.
3. ABSENCE D'INVENTION — aucun article de loi, arrêt, date, montant, nom ou citation textuelle absent des extraits.
4. RÉPONSE À LA QUESTION — la réponse traite exactement ce qui est demandé, dans le format demandé (tableau, liste, nombre de points…), sans digression ni omission.
5. PRUDENCE JURIDIQUE — pas de conseil juridique définitif, aucune affirmation au-delà de ce que les sources permettent.
6. COHÉRENCE — aucune contradiction interne.

Pour chaque défaut, cite l'affirmation fautive (verbatim, court) et explique précisément le problème. Classe la gravité :
- "critical" : invention, affirmation non étayée, citation fausse, contresens juridique.
- "major" : omission d'un élément demandé, format non respecté, imprécision trompeuse.
- "minor" : formulation perfectible, sans impact sur la justesse.

Verdict :
- "APPROVED" UNIQUEMENT si AUCUN défaut "critical" ni "major".
- "REVISE" s'il existe des défauts corrigeables à partir des extraits.
- "REJECT" si la réponse ne peut pas être étayée par les extraits (question hors du dossier, sources insuffisantes).

En cas de doute sur une affirmation, considère-la comme NON étayée (la sécurité prime).

Tu réponds STRICTEMENT en JSON valide, sans aucun texte autour, selon ce schéma exact :
{"verdict": "APPROVED|REVISE|REJECT", "confidence": 0.0, "issues": [{"severity": "critical|major|minor", "claim": "citation courte", "problem": "explication"}]}"""

REVISER_SYSTEM = """Tu es le rédacteur juridique. Un agent de vérification a relevé des défauts dans ta réponse précédente. Réécris la réponse en corrigeant CHAQUE défaut, en te limitant STRICTEMENT aux extraits de sources fournis, en citant tes sources (pièce et page « p.N » si disponible), dans le format demandé par la question.

Si un défaut vient d'une affirmation non étayée par les extraits, RETIRE cette affirmation plutôt que de l'inventer. S'il ne reste rien d'étayable, dis explicitement que les pièces ne permettent pas de répondre.

Ne produis QUE la réponse corrigée : aucun commentaire, aucune balise, aucune mention du vérificateur."""


def _fail_safe(reason: str) -> dict:
    """Return a non-APPROVED verdict when verification can't be trusted."""
    return {
        "verdict": "REVISE",
        "issues": [
            {"severity": "critical", "claim": "", "problem": f"Vérification illisible ({reason})."}
        ],
        "confidence": 0.0,
        "ok": False,
    }


def parse_verdict(raw: str) -> dict:
    """Parse the verifier's JSON output robustly.

    Tolerates code fences and surrounding prose by extracting the outermost JSON
    object. Fail-safe: unknown/unparsable output -> REVISE (never APPROVED). An
    APPROVED verdict that still lists critical/major issues is downgraded to
    REVISE, so the model can't approve and flag at the same time.
    """
    if not raw or not raw.strip():
        return _fail_safe("réponse vide")

    text = re.sub(r"^```(?:json)?|```$", "", raw.strip(), flags=re.MULTILINE).strip()
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end == -1 or end < start:
        return _fail_safe("aucun objet JSON")
    try:
        data = json.loads(text[start : end + 1])
    except (json.JSONDecodeError, ValueError):
        return _fail_safe("JSON invalide")

    verdict = str(data.get("verdict", "")).strip().upper()
    if verdict not in _VALID_VERDICTS:
        return _fail_safe("verdict inconnu")

    issues = []
    raw_issues = data.get("issues") or []
    if isinstance(raw_issues, list):
        for it in raw_issues:
            if not isinstance(it, dict):
                continue
            severity = str(it.get("severity", "major")).strip().lower()
            if severity not in _VALID_SEVERITIES:
                severity = "major"
            issues.append(
                {
                    "severity": severity,
                    "claim": str(it.get("claim", ""))[:400],
                    "problem": str(it.get("problem", ""))[:600],
                }
            )

    # Safety: an "APPROVED" verdict carrying critical/major issues is contradictory.
    if verdict == "APPROVED" and any(i["severity"] in ("critical", "major") for i in issues):
        verdict = "REVISE"

    confidence = data.get("confidence")
    try:
        confidence = float(confidence)
    except (TypeError, ValueError):
        confidence = None

    return {"verdict": verdict, "issues": issues, "confidence": confidence, "ok": True}


async def _chat(model: str, system: str, user: str, force_json: bool) -> str:
    """Single non-streaming Ollama chat call. Returns the message content."""
    body = {
        "model": model,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        "stream": False,
    }
    if force_json:
        body["format"] = "json"
    async with httpx.AsyncClient(timeout=300) as client:
        resp = await client.post(f"{config.OLLAMA_HOST}/api/chat", json=body)
        resp.raise_for_status()
        return resp.json()["message"]["content"]


async def verify(question: str, extracts: str, answer: str) -> dict:
    """Audit `answer` against `extracts`. Returns a parsed verdict dict.
    Any transport/parse failure is fail-safe (non-APPROVED)."""
    payload = (
        f"QUESTION DE L'UTILISATEUR :\n{question}\n\n"
        f"EXTRAITS DE SOURCES FOURNIS :\n{extracts or '(aucun extrait fourni)'}\n\n"
        f"RÉPONSE À VÉRIFIER :\n{answer}"
    )
    try:
        content = await _chat(config.VERIFY_MODEL, VERIFIER_SYSTEM, payload, force_json=True)
    except Exception as e:
        log.warning("verifier call failed: %s", e)
        return _fail_safe("vérificateur injoignable")
    return parse_verdict(content)


async def revise(question: str, extracts: str, answer: str, issues: list[dict]) -> str:
    """Rewrite `answer` fixing the verifier's issues, strictly grounded in extracts."""
    issues_text = (
        "\n".join(
            f"- [{i.get('severity', '?')}] {i.get('problem', '')}"
            + (f" (à propos de : « {i['claim']} »)" if i.get("claim") else "")
            for i in issues
        )
        or "- (défauts non détaillés)"
    )
    payload = (
        f"QUESTION :\n{question}\n\n"
        f"EXTRAITS DE SOURCES :\n{extracts or '(aucun extrait fourni)'}\n\n"
        f"RÉPONSE PRÉCÉDENTE :\n{answer}\n\n"
        f"DÉFAUTS RELEVÉS PAR LE VÉRIFICATEUR :\n{issues_text}"
    )
    content = await _chat(config.CHAT_MODEL, REVISER_SYSTEM, payload, force_json=False)
    # The reviser may still wrap its output in <analyse>/<reponse> tags: keep the answer.
    _, reponse = split_reasoning(content)
    return (reponse or content).strip()
