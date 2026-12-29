"""Vérifie les démarches, formulaires et références des réponses."""

import socket
from unittest import mock

import api_helpers
import httpx
import pytest

import assistant
import config
import conversations
import sitecrawl
import verifier

ROOM_QUESTION = (
    "comment louer une salle pour une assemblée générale de copropriété ?"
)
ROOM_URL = "https://exemple.fr/services/demande/"


def room_page():
    page = sitecrawl._Page(preview=True)
    page.feed(
        """<title>Réserver une salle municipale</title><main>
        <nav>Nos services</nav><h1>Réserver une salle municipale</h1>
        <p>Les particuliers et associations peuvent demander une salle.</p>
        <p class="publication">Mis à jour le 14/10/2026</p>
        <p>Prévoyez un délai d’<strong>un mois</strong> pour le
        traitement de votre demande.</p>
        <p><strong>Le dépôt du formulaire ne vaut pas réservation.</strong>
        Le service des salles vous recontactera pour préciser les modalités.</p>
        <h2>Demande de salle</h2>
        <form id="dossier_17" action="/envoi">
        <legend>Votre demande de salle</legend>
        <input type="text"><input type="hidden" value="secret"></form>
        <form id="vote" class="usefulness_survey"><input><input>
        <input></form></main>"""
    )
    page.close()
    return page.document(ROOM_URL)


def mock_web_draft(monkeypatch, draft):
    async def generate(messages):
        assert "[Web 1]" in messages[-1]["content"]
        yield draft

    monkeypatch.setattr(assistant, "_tokens", mock.Mock(side_effect=generate))
    monkeypatch.setattr(config, "VERIFY_ENABLED", True)
    audit = mock.AsyncMock(
        return_value={"ok": True, "verdict": "APPROVED", "issues": []}
    )
    monkeypatch.setattr(verifier, "verify", audit)
    return audit


async def test_direct_booking_audits_draft_and_saves_cited_form_in_history(
    client, monkeypatch, web
):
    await api_helpers.login(client, api_helpers.READER)
    room = room_page()
    others = [
        {
            "title": title,
            "text": f"{title}\nRéserver une salle municipale",
            "url": ROOM_URL + str(i),
        }
        for i, title in enumerate(
            ("Accueil des habitants", "Vie locale", "Déménagement")
        )
    ]
    read = mock.AsyncMock(return_value=[*others, room])
    monkeypatch.setattr(sitecrawl, "read_pages", read)
    monkeypatch.setattr(config, "WEB_SITES_ENABLED", True)
    draft = (
        "Prévoyez un mois de traitement. La demande "
        "ne vaut pas réservation [Web 1]."
    )
    audit = mock_web_draft(monkeypatch, draft)
    monkeypatch.setattr(
        conversations,
        "get_conversation",
        mock.AsyncMock(return_value={"messages": [], "grounding": []}),
    )
    saved = mock.AsyncMock(return_value=True)
    monkeypatch.setattr(conversations, "append_turn", saved)
    events = await api_helpers.chat_events(
        client,
        {
            "message": ROOM_QUESTION,
            "web_query": "site:exemple.fr",
            "affaires": [],
            "conversation_id": "c1",
        },
    )
    read.assert_awaited_once_with("https://exemple.fr/", preview=True)
    message = saved.await_args.args[2][1]
    answer = "".join(e["text"] for e in events if e["type"] == "token")
    assert message["content"] == answer
    assert not message["warnings"] and not any(
        e["type"] == "warning" for e in events
    )
    assert len(message["sources"]) == 1
    source = message["sources"][0]
    assert (
        source["url"] == ROOM_URL
        and source["form_url"] == ROOM_URL + "#dossier_17"
    )
    assert "secret" not in repr(events) and "/envoi" not in repr(events)
    assistant._tokens.assert_called_once()
    audit.assert_awaited_once_with(ROOM_QUESTION, mock.ANY, draft)
    extracts = audit.await_args.args[1]
    assert extracts in assistant._tokens.call_args.args[0][-1]["content"]
    assert (
        "un mois pour le traitement" in extracts
        and "ne vaut pas réservation" in extracts
    )
    assert "vous recontactera" in extracts
    assert (
        answer
        == draft + "\n\nFormulaire de réservation : " + source["form_url"]
    )
    assert message["verdict"] == next(
        e for e in events if e["type"] == "verdict"
    )
    assert message["verdict"]["verdict"] == "APPROVED"
    web.assert_not_awaited()


@pytest.mark.parametrize(
    ("question", "bases"),
    [
        (ROOM_QUESTION, []),
        (ROOM_QUESTION, ["b1"]),
        ("Comment louer une salle et à quel prix ?", []),
    ],
)
async def test_direct_booking_attaches_form_after_revision(
    client, monkeypatch, web, question, bases
):
    await api_helpers.login(client, api_helpers.READER)
    room = room_page()
    monkeypatch.setattr(
        sitecrawl, "read_pages", mock.AsyncMock(return_value=[room])
    )
    monkeypatch.setattr(config, "WEB_SITES_ENABLED", True)
    monkeypatch.setattr(config, "VERIFY_ENABLED", True)
    monkeypatch.setattr(config, "VERIFY_MAX_REVISIONS", 1)

    async def generate(messages):
        assert "Formulaire présent sur la page" in messages[-1]["content"]
        assert room["form_url"] not in messages[-1]["content"]
        yield "Réservation garantie [Web 1]."

    monkeypatch.setattr(assistant, "_tokens", generate)
    audit = mock.AsyncMock(
        side_effect=[
            {
                "ok": True,
                "verdict": "REVISE",
                "issues": [{"problem": "Aucune garantie."}],
            },
            {"ok": True, "verdict": "APPROVED", "issues": []},
        ]
    )
    monkeypatch.setattr(verifier, "verify", audit)
    revised = "La demande ne garantit pas la réservation [Web 1]."
    monkeypatch.setattr(
        verifier, "revise", mock.AsyncMock(return_value=revised)
    )
    events = await api_helpers.chat_events(
        client,
        {
            "message": question,
            "web_query": "site:exemple.fr",
            "affaires": bases,
        },
    )
    assert audit.await_count == 2
    assert [e["step"] for e in events if e["type"] == "status"][-4:] == [
        "draft",
        "verify",
        "revise",
        "verify2",
    ]
    assert next(e["text"] for e in events if e["type"] == "revised") == revised
    assert events[-2]["text"].endswith(
        "Formulaire de réservation : " + room["form_url"]
    )
    assert sum(room["form_url"] in e.get("text", "") for e in events) == 1


ENROL_QUESTION = "Comment inscrire ma fille à la creche ?"
ENROL_PATH = "/famille/enfance/inscription-en-creche/"
ENROL_PDF = "/files/formulaire-de-pre-inscription-en-creche.pdf"


@pytest.mark.parametrize(
    "public_query", ["site:exemple.fr", "https://exemple.fr" + ENROL_PATH]
)
async def test_enrolment_finds_procedure_without_sending_the_question(
    client, monkeypatch, web, public_query
):
    await api_helpers.login(client, api_helpers.READER)
    monkeypatch.setattr(config, "WEB_SITES_ENABLED", True)
    draft = (
        "Envoyez le formulaire à enfance@exemple.fr "
        "avant le 12 avril 2028 [Web 1]."
    )
    audit = mock_web_draft(monkeypatch, draft)
    visits = []
    menu = "".join(
        f'<a href="/rubrique/{i}/">Service public</a>' for i in range(75)
    )
    home = (
        f'<nav>{menu}<a href="/ecole/">École</a><a '
        f'href="{ENROL_PATH}">Petite enfance</a></nav>'
        "<main>Découvrez les crèches sur Instagram et "
        "inscrivez-vous à la newsletter.</main>"
    )
    guide = (
        "<title>Inscription en crèche – Ville exemple</title><main>"
        + (
            "<p>Répertoire des crèches, conditions et "
            "tarifs des structures locales.</p>"
        )
        * 60
        + """<button aria-controls="procedure">Comment s'inscrire ?</button>
        <div id="procedure" aria-hidden="true">
        <p>Remplir le formulaire de pré-inscription puis l’envoyer</p>
        <ul><li>Par courriel : <a
        href="mailto:enfance@exemple.fr">enfance@exemple.fr</a></li>
        <li>Par courrier : Service de l’enfance</li></ul>
        <h4>Quand s’inscrire ?</h4>
        <ul><li>À partir du sixième mois.</li>
        <li>À tout moment après la naissance.</li></ul>
        <h4>Les photocopies à fournir</h4><ul>
        <li>Justificatif de domicile récent</li>
        <li>Acte de naissance</li></ul>
        <h4>Déposez le dossier avant le 12 avril 2028</h4>
        <a href="/files/annexe.pdf">Annexe</a>"""
        + f'<a href="{ENROL_PDF}">Télécharger</a></div></main>'
    )

    async def serve(request):
        assert (
            request.method == "GET"
            and not request.content
            and not request.url.query
        )
        assert request.headers["Host"] == "exemple.fr"
        path = request.url.path
        visits.append(path)
        if path == "/robots.txt":
            return httpx.Response(404)
        if path == "/":
            return httpx.Response(200, html=home)
        if path == ENROL_PATH:
            return httpx.Response(200, html=guide)
        return httpx.Response(
            200,
            html=(
                "<title>Inscription scolaire</title><main>Après "
                "la crèche, l'école.</main>"
            ),
        )

    original = httpx.AsyncClient
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *args: [
            (socket.AF_INET, socket.SOCK_STREAM, 0, "", ("93.184.216.34", 443))
        ],
    )
    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda **kw: original(transport=httpx.MockTransport(serve), **kw),
    )
    events = await api_helpers.chat_events(
        client,
        {"message": ENROL_QUESTION, "web_query": public_query, "affaires": []},
    )
    assert ENROL_PATH in visits[:4] and ENROL_PDF not in visits
    assert len(visits) <= 31
    if public_query.startswith("https://"):
        assert visits == ["/robots.txt", ENROL_PATH]
    [hit] = next(e["sources"] for e in events if e["type"] == "sources")
    assert hit["url"] == "https://exemple.fr" + ENROL_PATH
    assert hit["title"] == "Inscription en crèche – Ville exemple"
    assert hit["document_url"] == "https://exemple.fr" + ENROL_PDF
    answer = "".join(e["text"] for e in events if e["type"] == "token")
    assert (
        answer
        == draft + "\n\nFormulaire de pré-inscription : " + hit["document_url"]
    )
    assistant._tokens.assert_called_once()
    audit.assert_awaited_once_with(ENROL_QUESTION, mock.ANY, draft)
    extracts = audit.await_args.args[1]
    assert extracts in assistant._tokens.call_args.args[0][-1]["content"]
    assert all(
        fact in extracts and fact in hit["excerpt"]
        for fact in (
            "enfance@exemple.fr",
            "12 avril 2028",
            "après la naissance",
            "Acte de naissance",
        )
    )
    assert "newsletter" not in repr(events) and "Instagram" not in repr(events)
    assert (
        next(e["verdict"] for e in events if e["type"] == "verdict")
        == "APPROVED"
    )
    assert not any(e["type"] == "warning" for e in events)
    web.assert_not_awaited()


async def test_no_generation_from_a_newsletter_or_unrelated_registration(
    client, monkeypatch, web
):
    await api_helpers.login(client, api_helpers.READER)
    monkeypatch.setattr(config, "WEB_SITES_ENABLED", True)
    public = [
        {
            "url": "https://exemple.fr/infos",
            "title": "Actualités",
            "text": "Inscription à la newsletter. "
            "Suivez les crèches sur Instagram.",
        },
        {
            "url": "https://exemple.fr/ecole",
            "title": "Inscription scolaire",
            "text": "Procédure pour inscrire votre enfant à l’école.",
        },
    ]
    monkeypatch.setattr(
        sitecrawl, "read_pages", mock.AsyncMock(return_value=public)
    )
    web.return_value = [{**p, "snippet": p["text"]} for p in public]
    for query in (
        "site:exemple.fr",
        "inscriptions municipales site:exemple.fr",
    ):
        events = await api_helpers.chat_events(
            client,
            {"message": ENROL_QUESTION, "web_query": query, "affaires": []},
        )
        assert (
            next(e["sources"] for e in events if e["type"] == "sources") == []
        )
        assert any(e["type"] == "warning" for e in events)
    assistant._tokens.assert_not_called()
