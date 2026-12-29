"""Traitement des échanges sans accès au stockage ni à Ollama."""

import re
from collections.abc import Sequence

import chat_types

NO_EXTRACTS = (
    "Aucun extrait trouvé. Vérifiez l’indexation "
    "ou sélectionnez une autre base."
)

_ALLOWED_ROLES = {"user", "assistant"}

_ANALYSE_RE = re.compile(r"<analyse>(.*?)</analyse>", re.DOTALL | re.IGNORECASE)
_REPONSE_RE = re.compile(r"<reponse>(.*?)</reponse>", re.DOTALL | re.IGNORECASE)
_TAG_RE = re.compile(r"</?(?:analyse|reponse)>", re.IGNORECASE)


def split_reasoning(raw: str) -> tuple[str, str]:
    """Sépare l’analyse éphémère de la réponse à conserver.

    Returns:
        L’analyse et la réponse, séparées si le modèle fournit les balises
        attendues. Sans balise, le texte complet reste dans la réponse.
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


def sanitize_history(
    history: Sequence[object], max_messages: int
) -> list[chat_types.Message]:
    """Ne conserve que les messages utilisateur et assistant non vides.

    Args:
        history: Historique non fiable provenant du navigateur ou du stockage.
        max_messages: Nombre de messages récents à conserver. Une valeur
            négative conserve tous les messages valides.

    Returns:
        Chaque message réduit à son rôle et son contenu.
    """
    clean: list[chat_types.Message] = []
    for m in history:
        if not isinstance(m, dict):
            continue
        role = m.get("role")
        content = m.get("content")
        if (
            isinstance(role, str)
            and role in _ALLOWED_ROLES
            and isinstance(content, str)
            and content.strip()
        ):
            clean.append({"role": role, "content": content})
    if max_messages == 0:
        return []
    if max_messages > 0:
        clean = clean[-max_messages:]  # négatif = pas de plafond
    return clean


def missing_context_warning(
    has_passages: bool, has_selection: bool = True
) -> str | None:
    """Signale une absence de source ou de sélection."""
    if has_passages:
        return None
    if not has_selection:
        return (
            "Sélectionnez une base documentaire. "
            "La réponse du modèle seul est désactivée."
        )
    return NO_EXTRACTS


def uncited_answer_warning(answer: str, source_names: list[str]) -> str | None:
    """Repère les réponses sans marqueur de source, de page ou de fichier."""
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
        "La réponse ne cite pas de source reconnue. "
        "Vérifiez les noms des documents et les extraits ci-dessous."
    )


def form_link(answer: str, sources: list[chat_types.Source]) -> str:
    """Renvoie le lien si les pages citées comportent un seul formulaire."""
    forms = []
    for source in sources:
        if source.get("provider") != "direct" and source.get("kind") != "site":
            continue
        if f"[{source['source']}]" not in answer:
            continue
        if url := source.get("form_url"):
            forms.append(("Formulaire de réservation", url))
        if url := source.get("document_url"):
            forms.append(("Formulaire de pré-inscription", url))
    if len(forms) != 1:
        return ""
    label, url = forms[0]
    return f"\n\n{label} : {url}"
