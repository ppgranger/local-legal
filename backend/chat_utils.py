"""
Helpers purs autour du chat (aucune I/O) — testables sans base ni Ollama.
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
    """Garde-fou n°1 (avant génération) : la réponse ne s'appuiera sur aucun extrait.

    Deux situations bien distinctes, qu'il serait trompeur de confondre :

    - RIEN N'A ÉTÉ SÉLECTIONNÉ → aucune recherche n'a même été lancée. La réponse
      vient du modèle seul. Le grounding est un acte EXPLICITE : sans sélection,
      on ne fouille pas « tout le corpus », car cela mélangerait les pièces de
      dossiers — donc de clients — sans rapport, et laisserait croire à une
      réponse documentée. L'utilisateur doit savoir qu'il est en mode brut.
    - QUELQUE CHOSE A ÉTÉ SÉLECTIONNÉ, MAIS RIEN N'A ÉTÉ TROUVÉ → la recherche a
      bien eu lieu et n'a rien remonté (question hors dossier, référentiel arrêté…).

    NB : on n'utilise volontairement PAS de seuil de similarité. Avec bge-m3
    l'écart pertinent/hors-sujet est net (mesuré sur le corpus réel : ~0.65
    contre ~0.40), mais le score absolu dépend trop de la formulation de la
    question pour qu'un seuil fixe soit fiable — il laisserait passer du bruit
    sur une question vague et couperait du pertinent sur une question précise.
    Ce sont l'absence d'extrait (ici), le garde-fou « réponse non citée » et la
    vérification adversariale qui jouent ce rôle de filtre.
    """
    if has_passages:
        return None
    if not has_selection:
        return (
            "Aucune source sélectionnée : cette réponse provient du modèle seul, sans "
            "aucun appui documentaire. Cochez une affaire ou une base Légifrance dans "
            "le panneau de gauche pour l'étayer."
        )
    return (
        "Aucun extrait pertinent trouvé dans les sources sélectionnées : la réponse "
        "ne s'appuie pas sur le dossier et doit être vérifiée avec prudence."
    )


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
        "La réponse ne cite explicitement aucune pièce du dossier : vérifiez "
        "qu'elle est bien étayée par les sources listées ci-dessous."
    )
