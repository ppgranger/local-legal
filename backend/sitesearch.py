"""Classement des pages déjà lues, sans accès réseau."""

import collections
import re
import unicodedata
from collections.abc import Iterator, Sequence, Set
from typing import NamedTuple, NotRequired, TypedDict
from urllib import parse

import passages
import site_urls

type _Score = tuple[int, int]
type _Hit = dict[str, str]
type _Rank = tuple[_Score, _Hit]


class IndexedPage(TypedDict):
    """Copie locale d’une page dont le titre peut compléter la recherche."""

    affaire: str
    url: str
    title: str
    text: str
    matches: int
    form_url: NotRequired[str]
    document_url: NotRequired[str]


type _Page = IndexedPage | dict[str, str]


class _Intent(NamedTuple):
    wanted: set[str]
    actions: set[str]
    subjects: set[str]


_COMMON = set(
    "afin alors avec avoir cette ces comment dans des "
    "doit donc elle est etre faire faut "
    "les leur mais mes moi mon nos notre nous par pas "
    "peut peux plus pour pourquoi quand "
    "que quel quelle quelles quels qui quoi sans ses "
    "sont sur tout une vos votre vous".split()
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
_ACTIONS = {
    "inscription",
    "reservation",
    "demande",
    "renouvellement",
    "declaration",
    "paiement",
}
_QUALIFIERS = set(
    "enfant fille fils bebe petit petite garcon "
    "famille puis souhaite souhaiterais besoin "
    "voudrai doit dois etape demarche procedure "
    "modalite dossier formulaire document piece "
    "necessaire fournir justificatif contact tarif "
    "prix cout horaire date delai lieu".split()
)
_INSTRUCTION = re.compile(
    r"\b(?:complet(?:er|ez)|rempli(?:r|ssez)|transmett(?:re|ez)|"
    r"telecharg(?:er|ez)|"
    r"depos(?:er|ez)|adress(?:er|ez)|envoy(?:er|ez)|fournir|rendez-vous)\b"
)
_PROMOTION = re.compile(
    r"\b(?:newsletter|reseaux sociaux|lettre d.information|"
    r"instagram|facebook)\b"
)


def _fold(text: str) -> str:
    # Garder les séparateurs, notamment l’apostrophe typographique.
    return re.sub(
        r"[\u0300-\u036f]", "", unicodedata.normalize("NFKD", text.casefold())
    )


def _words(text: str) -> Iterator[str]:
    for word in re.findall(r"[^\W_]+", _fold(text)):
        if word in _COMMON or (len(word) < 3 and not word.isdigit()):
            continue
        term = word.removesuffix("s") if len(word) > 4 else word
        yield _SYNONYMS.get(term, term)


def title_terms(title: str) -> list[str]:
    """Normalise les termes du titre, y compris les synonymes métier."""
    return sorted(set(_words(title)))


def query_terms(question: str) -> tuple[list[str], list[str], list[str]]:
    """Fournit les termes, actions et sujets destinés à la recherche SQL."""
    wanted, actions, subjects = _intent(question)
    return sorted(wanted), sorted(actions), sorted(subjects)


def _intent(question: str, url: str | None = None) -> _Intent:
    wanted = set(_words(question))
    actions = wanted & _ACTIONS
    subjects = wanted - actions - _QUALIFIERS
    # Le nom de la commune est souvent repris dans tous les titres. Il ne
    # suffit pas à lui seul pour apparier une demande à un service.
    if url and actions:
        host_terms = set(_words(parse.urlsplit(url).hostname or ""))
        if subjects - host_terms:
            subjects -= host_terms
            wanted -= host_terms
    # « ma fille » et « mon fils » n'identifient pas le service demandé.
    if actions and subjects:
        wanted -= {"enfant", "fils", "fille", "bebe", "garcon", "puis"}
    return _Intent(wanted, actions, subjects)


def _relevant(
    actions: set[str],
    subjects: set[str],
    title: set[str],
    body: Set[str],
    text: str,
) -> bool:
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
        and not subjects.intersection(
            {"newsletter", "reseaux", "lettre", "instagram", "facebook"}
        )
    ):
        return False
    return True


def filter_results(question: str, hits: list[_Hit]) -> list[_Hit]:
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


def _form_on_page(page: _Page) -> bool:
    """Limite la cible à la page consultée, avec une éventuelle ancre."""
    url, marker, anchor = page.get("form_url", "").partition("#")
    if url != page["url"] or (
        marker
        and not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.:-]{0,127}", anchor)
    ):
        return False
    try:
        return site_urls.normalize_url(url) == url
    except ValueError:
        return False


def _registration_document(page: _Page, subjects: set[str]) -> str | None:
    url = page.get("document_url")
    if not url:
        return None
    try:
        if (
            site_urls.normalize_url(url) != url
            or parse.urlsplit(url).netloc != parse.urlsplit(page["url"]).netloc
        ):
            return None
    except ValueError:
        return None
    name = parse.unquote(parse.urlsplit(url).path.rsplit("/", 1)[-1])
    words = set(_words(name))
    if (
        name.lower().endswith(".pdf")
        and "inscription" in words
        and subjects & words
        and re.search(r"\bpre[-_ ]?inscription", _fold(name).replace("_", "-"))
    ):
        return url
    return None


def _applicants(words: set[str]) -> set[str]:
    return {name for name, variants in _APPLICANTS.items() if words & variants}


def _booking_results(ranked: list[_Rank], wanted: set[str]) -> list[_Rank]:
    """Le titre peut omettre le public précisé dans le chemin de la rubrique."""
    applicants = _applicants(wanted)
    candidates = []
    for score, hit in ranked:
        path = parse.unquote(parse.urlsplit(hit["url"]).path)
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


def _procedure_text(text: str, actions: set[str]) -> str | None:
    """Conserve ensemble la consigne et la liste qui la suit."""
    lines = text.splitlines(keepends=True)
    for i, line in enumerate(lines):
        if len(line) > 450:
            continue
        folded = _fold(line)
        if not (
            _INSTRUCTION.search(folded) and actions.intersection(_words(line))
        ):
            continue
        if _PROMOTION.search(folded) or not re.search(
            r"\b(formulaire|dossier|demande)\b", folded
        ):
            continue
        start = (
            i - 1
            if i
            and len(lines[i - 1]) < 140
            and lines[i - 1].strip().endswith("?")
            else i
        )
        # Ne pas tronquer la dernière ligne de l’extrait.
        excerpt = "".join(lines[start:])
        if len(excerpt) > 2600:
            excerpt = excerpt[:2600].rsplit("\n", 1)[0]
        return excerpt.strip()
    return None


def _best_passage(
    intent: _Intent, title: set[str], chunks: list[str]
) -> tuple[_Score, str]:
    best, snippet = (0, 0), ""
    for chunk in chunks:
        counts = collections.Counter(
            word for word in _words(chunk) if word in intent.wanted
        )
        if not _relevant(
            intent.actions, intent.subjects, title, counts.keys(), chunk
        ):
            continue
        score = (len(counts), sum(min(n, 3) for n in counts.values()))
        if not snippet or score > best:
            best, snippet = score, chunk
    return best, snippet


def _rank_page(page: _Page, intent: _Intent) -> _Rank | None:
    wanted, actions, subjects = intent
    title_matches = wanted.intersection(_words(page["title"]))
    booking = _BOOKING <= title_matches and _form_on_page(page)
    dedicated = bool(actions & title_matches and subjects & title_matches)
    procedure = None
    if (
        dedicated
        and not booking
        and not wanted.intersection({"tarif", "prix", "cout", "horaire"})
    ):
        procedure = _procedure_text(page["text"], actions)
    # Conserver ensemble les modalités qui précèdent le formulaire.
    chunks = (
        [procedure]
        if procedure
        else passages.chunk_text(
            page["text"], chunk_size=1500 if booking else 800
        )
    )
    best, snippet = _best_passage(intent, title_matches, chunks)
    if not snippet or not (best[0] or title_matches):
        return None
    hit = {"title": page["title"], "url": page["url"], "snippet": snippet}
    if "affaire" in page:
        hit["affaire"] = page["affaire"]
    if booking:
        hit["form_url"] = page["form_url"]
    if "inscription" in title_matches and dedicated:
        document = _registration_document(page, subjects)
        if document:
            hit["document_url"] = document
    bonus = 2 * len(title_matches) + int(booking or bool(procedure))
    return (best[0] + bonus, best[1]), hit


def _minimum_score(ranked: list[_Rank], actions: set[str]) -> int:
    """Écarte les mentions isolées en présence d’une démarche dédiée."""
    if not ranked or not actions or ranked[0][0][0] < 5:
        return 1
    score, hit = ranked[0]
    if "document_url" in hit:
        return 5
    if "form_url" in hit or "inscription" in actions:
        return max(3, score[0] // 2)
    return 1


def rank_pages(
    question: str, pages: Sequence[_Page], limit: int = 4
) -> list[_Hit]:
    """Classe les pages par titre et par nombre de termes distincts.

    Args:
        question: Question utilisée localement pour calculer les scores.
        pages: Copies autorisées, déjà chargées en mémoire.
        limit: Nombre maximal d’extraits distincts.

    Returns:
        Au plus un passage par page, avec ses éventuels liens de démarche.
    """
    intent = _intent(question, pages[0]["url"] if pages else None)
    if not intent.wanted:
        return []
    ranked = [rank for page in pages if (rank := _rank_page(page, intent))]
    ranked.sort(key=lambda item: item[0], reverse=True)
    if _BOOKING <= intent.wanted:
        ranked = _booking_results(ranked, intent.wanted)
    minimum = _minimum_score(ranked, intent.actions)
    unique: dict[tuple[str | None, str], _Hit] = {}
    for score, hit in ranked:
        if score[0] >= minimum:
            unique.setdefault((hit.get("affaire"), hit["snippet"]), hit)
    return list(unique.values())[:limit]


def _procedure_hits(hits: list[_Hit], intent: _Intent) -> list[_Hit]:
    """Évite d’accoler un événement hors sujet à un formulaire vérifié."""
    if not intent.actions or not any(
        h.get("form_url") or h.get("document_url") for h in hits
    ):
        return hits
    applicants = _applicants(intent.subjects)
    matching = []
    for hit in hits:
        title = set(_words(hit["title"]))
        if (intent.actions & title and intent.subjects & title) or (
            applicants & _applicants(set(_words(hit["snippet"])))
        ):
            matching.append(hit)
    return matching


def local_results(
    question: str,
    rows: list[passages.SearchHit],
    pages: list[IndexedPage],
    limit: int,
) -> list[passages.SearchHit]:
    """Fusionne les résultats hybrides avec les titres et liens vérifiés."""
    if not pages:
        return rows[:limit]
    indexed = {(p["affaire"], p["url"]): p for p in pages}
    first: dict[tuple[str, str], tuple[int, passages.SearchHit]] = {}
    for i, row in enumerate(rows):
        first.setdefault((row["affaire"], row["source"]), (i, row))
    intent = _intent(question)
    procedure = bool(intent.actions)
    hits = _procedure_hits(
        rank_pages(question, pages, limit=len(pages)), intent
    )
    ranked: list[tuple[float, passages.SearchHit]] = []
    selected = set()
    for i, hit in enumerate(hits):
        key = hit["affaire"], hit["url"]
        page = indexed[key]
        position, original = first.get(key, (len(rows), None))
        if not procedure and not page["matches"]:
            continue
        selected.add(key)
        if procedure:
            priority = float(i)
        else:
            # Laisser le passage sémantique classé par RRF, sauf si le titre
            # apporte une correspondance supplémentaire à la question.
            priority = position - len(rows) * page["matches"] / max(
                1, len(intent.wanted)
            )
        result: passages.SearchHit = {
            "affaire": key[0],
            "source": key[1],
            "title": hit["title"],
            "page": None,
            "score": original.get("score", 0.0) if original else 0.0,
            "text": (
                hit["snippet"]
                if procedure or not original
                else original.get("text", hit["snippet"])
            ),
        }
        if "form_url" in hit:
            result["form_url"] = hit["form_url"]
        if "document_url" in hit:
            result["document_url"] = hit["document_url"]
        ranked.append((priority, result))
    for i, row in enumerate(rows):
        key = row["affaire"], row["source"]
        if key in selected or (procedure and key in indexed):
            continue
        ranked.append((i, row))
    ranked.sort(key=lambda pair: pair[0])
    return [row for _, row in ranked[:limit]]
