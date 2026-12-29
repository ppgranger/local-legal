"""Vérifie le classement des pages d’un site copié localement."""

import pytest

import sitesearch


def page(title, text, slug=""):
    return {"title": title, "url": f"https://exemple.fr/{slug}", "text": text}


def test_site_ranking_handles_elisions_accents_plurals_and_long_pages():
    relevant = page(
        "Démarches",
        "Autres services. " * 120
        + "Les dossiers d’inscription à l’école sont ouverts.",
    )
    hits = sitesearch.rank_pages(
        "Quelles sont les inscriptions pour l'ecole ?", [relevant]
    )
    assert len(hits) == 1
    assert "à l’école" in hits[0]["snippet"]
    assert len(hits[0]["snippet"]) <= 800


def test_ranking_prefers_titles_and_removes_duplicates_and_irrelevant_hits():
    primary = page(
        "Location de salles",
        "Envoyez le formulaire pour réserver une salle.",
        "salles",
    )
    pages = [
        page("Annuaire", "Adresse de la salle polyvalente.", "annuaire"),
        page("Accueil", primary["text"]),
        primary,
        page("Transports", "Le prochain bus part à midi.", "bus"),
    ]
    hits = sitesearch.rank_pages(
        "Comment louer une salle pour une assemblée ?", pages
    )
    assert [hit["title"] for hit in hits] == ["Location de salles", "Annuaire"]
    assert sitesearch.rank_pages("Comment faire ?", pages) == []
    more = [page(f"Salle {i}", f"Salle numéro {i}.", i) for i in range(10)]
    assert len(sitesearch.rank_pages("Salle", more)) == 4


QUESTION = "Comment puis-je réserver une salle municipale ?"
BOOKING = page(
    "Location de salles",
    "Le délai de traitement des demandes de salle est de trois semaines.\n"
    "Le formulaire ne vaut pas réservation.",
    "services/salles/",
)
BOOKING["form_url"] = BOOKING["url"] + "#demande"


def test_booking_prefers_form_but_keeps_another_specific_page():
    rules = page(
        "Location de salle", "Le règlement des salles est affiché.", "reglement"
    )
    other = page("Enfance", "Les réservations sont closes.", "enfance")
    hits = sitesearch.rank_pages(QUESTION, [other, rules, BOOKING])
    assert [h["url"] for h in hits] == [BOOKING["url"], rules["url"]]
    assert hits[0]["form_url"] == BOOKING["form_url"]
    assert hits[0]["snippet"] == BOOKING["text"]


def test_booking_respects_audience_even_if_absent_from_page_title():
    specific = page(
        "Réservation d’une salle municipale",
        "Les associations peuvent réserver une salle avec une convention.",
        "vie-associative/reservation-dune-salle-par-une-association/",
    )
    specific["form_url"] = specific["url"] + "#form"
    pages = [specific, BOOKING]
    question = (
        "Comment louer une salle pour une assemblée générale de copropriété ?"
    )
    [hit] = sitesearch.rank_pages(question, pages)
    assert hit["form_url"] == BOOKING["form_url"]
    assert not sitesearch.rank_pages(question, [specific])
    assert sitesearch.rank_pages(QUESTION, pages)[0]["url"] == BOOKING["url"]
    [hit] = sitesearch.rank_pages(
        "Comment louer une salle pour mon association ?", pages
    )
    assert hit["form_url"] == specific["form_url"]


@pytest.mark.parametrize(
    "target",
    [
        "http://exemple.fr/services/salles/",
        "https://exemple.fr/envoi/",
        "https://ailleurs.fr/formulaire/",
        BOOKING["url"] + "#demande?externe",
        BOOKING["url"] + "#form\n#faux",
    ],
)
def test_form_link_requires_the_same_page_and_a_plain_fragment(target):
    p = {**BOOKING, "form_url": target}
    assert "form_url" not in sitesearch.rank_pages(QUESTION, [p])[0]


@pytest.mark.parametrize(
    "question",
    [
        "Comment inscrire ma fille à la creche ?",
        "Où inscrire mon fils en crèche à Exemple ?",
        "Comment inscrire mon enfant à la crèche ?",
    ],
)
def test_registration_distinguishes_the_service_from_the_town_and_verb(
    question,
):
    child = page(
        "Inscription en crèche – Ville Exemple",
        "Nos établissements de petite enfance.\n"
        * 90
        + "Remplissez le formulaire de pré-inscription "
        "et envoyez-le au service concerné.\n"
        "Par courriel : service@exemple.fr\n"
        "À tout moment après l’arrivée de l’enfant.\n"
        "Déposez le dossier avant le 4 mai 2029.",
        "enfance/inscription/",
    )
    child["document_url"] = (
        "https://exemple.fr/documents/pre-inscription-creche.pdf"
    )
    other = [
        page(
            "Accueil – Ville Exemple",
            "Inscrivez-vous aux actualités de la ville.",
            "actus/",
        ),
        page(
            "Inscription à l'école – Ville Exemple",
            "Inscription après la crèche.",
            "ecole/",
        ),
        page(
            "Vie locale",
            "Inscription à la newsletter. Informations sur les crèches.",
            "lettre/",
        ),
    ]
    [hit] = sitesearch.rank_pages(question, [*other, child])
    assert (
        hit["url"] == child["url"]
        and "Nos établissements" not in hit["snippet"]
    )
    assert hit["document_url"] == child["document_url"]
    assert (
        "service@exemple.fr" in hit["snippet"]
        and "4 mai 2029" in hit["snippet"]
    )


def test_registration_links_must_match_the_subject_and_origin():
    p = page(
        "Inscription en crèche",
        "Inscription possible à la crèche par formulaire.",
        "service/",
    )
    for target in [
        "https://autre.fr/pre-inscription-creche.pdf",
        "https://exemple.fr/pre-inscription-ecole.pdf",
        "https://exemple.fr/pre-inscription-creche.pdf?token=abc",
        "https://exemple.fr/pre-inscription-creche.html",
    ]:
        [hit] = sitesearch.rank_pages(
            "Comment inscrire mon enfant en crèche ?",
            [{**p, "document_url": target}],
        )
        assert "document_url" not in hit


def test_other_procedures_and_explicit_newsletter_requests_keep_their_sources():
    transport = page(
        "Renouvellement du pass transport",
        "Les horaires des transports.\n"
        * 80
        + "Remplissez le dossier de renouvellement.\n"
        "Envoyez votre attestation au guichet.",
    )
    news = page(
        "Newsletter",
        "Inscrivez-vous à la newsletter de votre ville.",
        "newsletter/",
    )
    [hit] = sitesearch.rank_pages(
        "Comment renouveler mon pass transport ?", [news, transport]
    )
    assert "Envoyez votre attestation" in hit["snippet"]
    assert (
        sitesearch.rank_pages(
            "Comment m’inscrire à la newsletter ?", [news, transport]
        )[0]["url"]
        == news["url"]
    )
