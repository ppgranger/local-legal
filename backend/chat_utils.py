"""
Fonctions de traitement des échanges, testables sans base de données ni Ollama.
"""

import re

_ALLOWED_ROLES = {"user", "assistant"}

_ANALYSE_RE = re.compile(r"<analyse>(.*?)</analyse>", re.DOTALL | re.IGNORECASE)
_REPONSE_RE = re.compile(r"<reponse>(.*?)</reponse>", re.DOTALL | re.IGNORECASE)
_TAG_RE = re.compile(r"</?(?:analyse|reponse)>", re.IGNORECASE)


def split_reasoning(raw: str) -> tuple[str, str]:
    """Sépare le bloc <analyse> (raisonnement) du bloc <reponse> (réponse finale).

    Retourne (analyse, reponse). Robuste aux balises manquantes :
    - sans <reponse>…</reponse>, la réponse = tout ce qui suit </analyse> ;
    - sans aucune balise, tout est considéré comme la réponse.
    Sert à ne persister/afficher QUE la réponse (le raisonnement reste éphémère).
    """
    if not raw:
        return "", ""
    m = _ANALYSE_RE.search(raw)
    if m:
        analyse = m.group(1).strip()
        rest = raw[m.end() :]
    else:
        analyse, rest = "", raw
    r = _REPONSE_RE.search(rest)
    reponse = r.group(1) if r else rest
    reponse = _TAG_RE.sub("", reponse).strip()
    return analyse, reponse


def sanitize_history(history: list[dict], max_messages: int) -> list[dict]:
    """Nettoie l'historique client avant de le réinjecter dans le prompt :

    - ne garde que les messages `user`/`assistant` bien formés (le rôle `system`
      est réservé au backend : un client ne doit pas pouvoir en injecter) ;
    - réduit chaque message à `{role, content}` (on jette `sources`, etc.) ;
    - plafonne aux `max_messages` derniers messages pour ne pas dépasser la
      fenêtre de contexte du modèle sur une longue conversation.
    """
    clean: list[dict] = []
    for m in history:
        if not isinstance(m, dict):
            continue
        role = m.get("role")
        content = m.get("content")
        if role in _ALLOWED_ROLES and isinstance(content, str) and content.strip():
            clean.append({"role": role, "content": content})
    if max_messages == 0:
        return []
    if max_messages > 0:
        clean = clean[-max_messages:]  # négatif = pas de plafond
    return clean


def missing_context_warning(has_passages: bool, has_selection: bool = True) -> str | None:
    if has_passages:
        return None
    if not has_selection:
        return "Sélectionnez une base documentaire. La réponse du modèle seul est désactivée."
    return "Aucun extrait trouvé. Vérifiez l’indexation ou sélectionnez une autre base."


def uncited_answer_warning(answer: str, source_names: list[str]) -> str | None:
    """Garde-fou n°2 (après génération) : des pièces ont été fournies au modèle,
    mais la réponse ne cite explicitement aucune d'elles → risque d'affirmation
    non étayée. Détection par présence d'un marqueur de citation ([Source…],
    « p.N ») ou du nom d'une pièce dans la réponse."""
    if not source_names:
        return None
    a = (answer or "").lower()
    if "[source" in a or " p." in a:
        return None
    for name in source_names:
        n = name.lower()
        if n in a or n.rsplit(".", 1)[0] in a:
            return None
    return (
        "La réponse ne cite aucun document. Vérifiez "
        "qu'elle est bien étayée par les sources listées ci-dessous."
    )
