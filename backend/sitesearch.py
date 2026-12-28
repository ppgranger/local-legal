"""Classement local des pages déjà lues. La question ne détermine aucun accès réseau."""

import re
import unicodedata
from collections import Counter
from urllib.parse import unquote, urlsplit

import sitecrawl
from rag import chunk_text

_COMMON = set(
    "afin alors avec avoir cette ces comment dans des doit donc elle est etre faire faut "
    "les leur mais mes moi mon nos notre nous par pas peut peux plus pour pourquoi quand "
    "que quel quelle quelles quels qui quoi sans ses sont sur tout une vos votre vous".split()
)


_BOOKING = {"reservation", "salle"}
_APPLICANTS = {
    "association": {"association", "associatif", "associative"},
    "entreprise": {"entreprise", "professionnel", "professionnelle"},
    "copropriete": {"copropriete", "coproprietaire", "syndic"},
    "particulier": {"particulier"},
}
_SYNONYMS = {
    **dict.fromkeys(("location", "louer", "reserver"), "reservation"),
    **dict.fromkeys(
        (
            "inscrire",
            "inscri",  # « inscris » après suppression du s
            "inscrit",
            "inscrite",
            "inscrivez",
            "preinscription",
            "preinscrire",
        ),
        "inscription",
    ),
    "renouveler": "renouvellement",
    "demander": "demande",
    "obtenir": "demande",
    "declarer": "declaration",
    "payer": "paiement",
}
_ACTIONS = {"inscription", "reservation", "demande", "renouvellement", "declaration", "paiement"}
_QUALIFIERS = set(
    "enfant fille fils bebe petit petite garcon famille puis souhaite souhaiterais besoin "
    "voudrai doit dois etape demarche procedure modalite dossier formulaire document piece "
    "necessaire fournir justificatif contact tarif prix cout horaire date delai lieu".split()
)
_INSTRUCTION = re.compile(
    r"\b(?:complet(?:er|ez)|rempli(?:r|ssez)|transmett(?:re|ez)|telecharg(?:er|ez)|"
    r"depos(?:er|ez)|adress(?:er|ez)|envoy(?:er|ez)|fournir|rendez-vous)\b"
)
_PROMOTION = re.compile(
    r"\b(?:newsletter|reseaux sociaux|lettre d.information|instagram|facebook)\b"
)


def _fold(text):
    # Retirer les accents en gardant les séparateurs, notamment l’apostrophe typographique.
    return re.sub(r"[\u0300-\u036f]", "", unicodedata.normalize("NFKD", text.casefold()))


def _words(text):
    for word in re.findall(r"[^\W_]+", _fold(text)):
        if word in _COMMON or (len(word) < 3 and not word.isdigit()):
            continue
        term = word.removesuffix("s") if len(word) > 4 else word
        yield _SYNONYMS.get(term, term)


def title_terms(title):
    """Les termes normalisés permettent de retrouver « inscrire » dans « inscription »."""
    return sorted(set(_words(title)))


def query_terms(question):
    wanted, actions, subjects = _intent(question)
    return sorted(wanted), sorted(actions), sorted(subjects)


def _intent(question, url=None):
    wanted = set(_words(question))
    actions = wanted & _ACTIONS
    subjects = wanted - actions - _QUALIFIERS
    # Le nom de la commune est souvent repris dans tous les titres. Il ne
    # suffit pas à lui seul pour apparier une demande à un service.
    if url and actions:
        host_terms = set(_words(urlsplit(url).hostname or ""))
        if subjects - host_terms:
            subjects -= host_terms
            wanted -= host_terms
    # « ma fille » et « mon fils » n'identifient pas le service demandé.
    if actions and subjects:
        wanted -= {"enfant", "fils", "fille", "bebe", "garcon", "puis"}
    return wanted, actions, subjects


def _relevant(actions, subjects, title, body, text):
    if not actions or not subjects:
        return True
    terms = title | body
    if not subjects & terms:
        return False
    # Une mention de crèche sans inscription, ou un abonnement sans crèche,
    # ne suffit pas pour expliquer comment déposer un dossier.
    if "inscription" in actions and "inscription" not in terms:
        return False
    if (
        not subjects & title
        and _PROMOTION.search(_fold(text))
        and not subjects.intersection({"newsletter", "reseaux", "lettre", "instagram", "facebook"})
    ):
        return False
    return True


def filter_results(question, hits):
    """Appliquer le même seuil aux extraits publics, sans suivre leurs liens."""
    _, actions, subjects = _intent(question)
    if not actions or not subjects:
        return hits
    return [
        hit
        for hit in hits
        if _relevant(
            actions,
            subjects,
            set(_words(hit["title"])),
            set(_words(hit["snippet"])),
            hit["snippet"],
        )
    ]


def _form_on_page(page):
    """Un lien ne peut viser que la page consultée, éventuellement avec son ancre HTML."""
    url, marker, anchor = page.get("form_url", "").partition("#")
    if url != page["url"] or (
        marker and not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.:-]{0,127}", anchor)
    ):
        return False
    try:
        return sitecrawl.normalize_url(url) == url
    except ValueError:
        return False


def _registration_document(page, subjects):
    url = page.get("document_url")
    if not url:
        return None
    try:
        if (
            sitecrawl.normalize_url(url) != url
            or urlsplit(url).netloc != urlsplit(page["url"]).netloc
        ):
            return None
    except ValueError:
        return None
    name = unquote(urlsplit(url).path.rsplit("/", 1)[-1])
    words = set(_words(name))
    if (
        name.lower().endswith(".pdf")
        and "inscription" in words
        and subjects & words
        and re.search(r"\bpre[-_ ]?inscription", _fold(name).replace("_", "-"))
    ):
        return url
    return None


def _applicants(words):
    return {name for name, variants in _APPLICANTS.items() if words & variants}


def _booking_results(ranked, wanted):
    """Le titre peut omettre le public précisé dans le chemin de la rubrique."""
    applicants = _applicants(wanted)
    candidates = []
    for score, hit in ranked:
        path = unquote(urlsplit(hit["url"]).path)
        audience = _applicants(set(_words(hit["title"] + " " + path)))
        if applicants and audience and not applicants & audience:
            continue
        candidates.append((score, hit, audience))
    # Pour une même démarche préférer le formulaire destiné au demandeur,
    # ou à défaut le formulaire général. Garder les autres pièces utiles.
    forms = [audience for _, hit, audience in candidates if hit.get("form_url")]
    specific = any(applicants & audience for audience in forms)
    general = any(not audience for audience in forms)
    selected = []
    for score, hit, audience in candidates:
        if hit.get("form_url"):
            if specific and not applicants & audience:
                continue
            if not specific and general and audience:
                continue
        selected.append((score, hit))
    return selected


def _procedure_text(text, actions):
    """Garder la consigne et les listes qui la suivent, au-delà d'une fenêtre de 800 caractères."""
    lines = text.splitlines(keepends=True)
    for i, line in enumerate(lines):
        if len(line) > 450:
            continue
        folded = _fold(line)
        if not (_INSTRUCTION.search(folded) and actions.intersection(_words(line))):
            continue
        if _PROMOTION.search(folded) or not re.search(r"\b(formulaire|dossier|demande)\b", folded):
            continue
        start = i - 1 if i and len(lines[i - 1]) < 140 and lines[i - 1].strip().endswith("?") else i
        # La fin d'une liste ou d'un paragraphe doit rester lisible dans l'extrait.
        excerpt = "".join(lines[start:])
        if len(excerpt) > 2600:
            excerpt = excerpt[:2600].rsplit("\n", 1)[0]
        return excerpt.strip()
    return None


def rank_pages(question: str, pages: list[dict], limit: int = 4) -> list[dict]:
    """Un passage par page. Favoriser les titres pertinents et les termes distincts."""
    wanted, actions, subjects = _intent(question, pages[0]["url"] if pages else None)
    if not wanted:
        return []
    ranked = []
    for page in pages:
        title_matches = wanted.intersection(_words(page["title"]))
        booking = _BOOKING <= title_matches and _form_on_page(page)
        dedicated = bool(actions & title_matches and subjects & title_matches)
        document = None
        if "inscription" in title_matches and dedicated:
            document = _registration_document(page, subjects)
        procedure = None
        if (
            dedicated
            and not booking
            and not wanted.intersection({"tarif", "prix", "cout", "horaire"})
        ):
            procedure = _procedure_text(page["text"], actions)
        best, snippet = (0, 0), ""
        # Conserver ensemble les modalités qui précèdent le formulaire.
        chunks = (
            [procedure]
            if procedure
            else chunk_text(page["text"], chunk_size=1500 if booking else 800)
        )
        for chunk in chunks:
            counts = Counter(w for w in _words(chunk) if w in wanted)
            if not _relevant(actions, subjects, title_matches, counts.keys(), chunk):
                continue
            score = (len(counts), sum(min(n, 3) for n in counts.values()))
            if not snippet or score > best:
                best, snippet = score, chunk
        if snippet and (best[0] or title_matches):
            hit = {"title": page["title"], "url": page["url"], "snippet": snippet}
            if "affaire" in page:
                hit["affaire"] = page["affaire"]
            if booking:
                hit["form_url"] = page["form_url"]
            if document:
                hit["document_url"] = document
            score = (best[0] + 2 * len(title_matches) + int(booking or bool(procedure)), best[1])
            ranked.append((score, hit))
    ranked.sort(key=lambda item: item[0], reverse=True)
    if _BOOKING <= wanted:
        ranked = _booking_results(ranked, wanted)
    # Une mention isolée dans un annuaire ne complète pas une démarche dédiée.
    # Conserver les pages concurrentes ayant elles-mêmes un titre ou un contenu précis.
    minimum = 1
    if ranked and actions and ranked[0][0][0] >= 5:
        if "document_url" in ranked[0][1]:
            minimum = 5
        elif "form_url" in ranked[0][1] or "inscription" in actions:
            minimum = max(3, ranked[0][0][0] // 2)
    unique = {}
    for score, hit in ranked:
        if score[0] >= minimum:
            unique.setdefault((hit.get("affaire"), hit["snippet"]), hit)
    return list(unique.values())[:limit]


def local_results(question, rows, pages, limit):
    """Fusionner les résultats hybrides avec les titres et les formulaires vérifiés."""
    if not pages:
        return rows[:limit]
    indexed = {(p["affaire"], p["url"]): p for p in pages}
    first = {}
    for i, row in enumerate(rows):
        first.setdefault((row["affaire"], row["source"]), (i, row))
    terms, actions, subjects = _intent(question)
    procedure = bool(actions)
    hits = rank_pages(question, pages, limit=len(pages))
    # Pour une démarche, éviter de compléter un formulaire vérifié avec un
    # événement qui ne mentionne que l'assemblée ou le lieu de réunion.
    if procedure and any(h.get("form_url") or h.get("document_url") for h in hits):
        applicants = _applicants(subjects)
        hits = [
            h
            for h in hits
            if (actions & set(_words(h["title"])) and subjects & set(_words(h["title"])))
            or applicants & _applicants(set(_words(h["snippet"])))
        ]
    ranked = []
    selected = set()
    for i, hit in enumerate(hits):
        key = hit["affaire"], hit["url"]
        page = indexed[key]
        position, row = first.get(key, (len(rows), {}))
        if not procedure and not page["matches"]:
            continue
        selected.add(key)
        if procedure:
            priority = i
        else:
            # Laisser le passage sémantique classé par RRF, sauf si le titre
            # apporte une correspondance supplémentaire à la question.
            priority = position - len(rows) * page["matches"] / max(1, len(terms))
        ranked.append(
            (
                priority,
                {
                    "affaire": key[0],
                    "source": key[1],
                    "title": hit["title"],
                    "page": None,
                    "score": row.get("score", 0.0),
                    "text": hit["snippet"] if procedure else row.get("text", hit["snippet"]),
                    **{k: hit[k] for k in ("form_url", "document_url") if k in hit},
                },
            )
        )
    for i, row in enumerate(rows):
        key = row["affaire"], row["source"]
        if key in selected or (procedure and key in indexed):
            continue
        ranked.append((i, row))
    ranked.sort(key=lambda pair: pair[0])
    return [row for _, row in ranked[:limit]]
