"""Parcours Chromium du serveur isolé avec PostgreSQL."""

import json
import os
import re
import uuid
from email import parser
from email import policy

import pytest
from playwright import sync_api


@pytest.fixture(scope="module")
def browser():
    with sync_api.sync_playwright() as playwright:
        instance = playwright.chromium.launch()
        yield instance
        instance.close()


def sign_in(page: sync_api.Page, token: str, role: str):
    sync_api.expect(page.locator("#sign-in [data-org]")).to_have_text(
        os.environ["ORGANIZATION_NAME"]
    )
    page.locator("#with-key").click()
    page.locator("#key").fill(token)
    page.get_by_role("button", name="Se connecter").click()
    sync_api.expect(page.locator("#input")).to_be_visible()
    sync_api.expect(page.locator("#role")).to_have_text(role)
    sync_api.expect(page.locator("#base-count")).to_have_text(
        re.compile(r"\d+")
    )


def navigate(page: sync_api.Page, action: str, mobile: bool):
    if mobile:
        sync_api.expect(page.locator("#sidebar")).to_be_hidden()
        page.locator("#show-sidebar").click()
    sync_api.expect(page.locator("#sidebar")).to_be_visible()
    page.locator(action).click()


@pytest.mark.parametrize("mobile", [False, True], ids=["desktop", "mobile"])
def test_chat_attachment(browser: sync_api.Browser, mobile: bool):
    """Un lecteur résume une pièce et la retrouve dans son fil."""
    viewport = (
        {"width": 390, "height": 844}
        if mobile
        else {"width": 1440, "height": 900}
    )
    context = browser.new_context(
        viewport=viewport, is_mobile=mobile, has_touch=mobile
    )
    page = context.new_page()
    page.set_default_timeout(10_000)
    text = "Les inscriptions ferment le 12 avril."
    name = "Calendrier des inscriptions aux activités municipales.txt"
    file = {"name": name, "mimeType": "text/plain", "buffer": text.encode()}
    ref = {"id": "piece-test", "name": name, "size": len(file["buffer"])}
    thread = {"id": "fil-test", "title": name, "grounding": []}
    source = {
        "kind": "attachment",
        "source": name,
        "page": None,
        "excerpt": text,
    }
    stream = [
        {"type": "sources", "sources": [source]},
        {"type": "token", "text": text},
        {"type": "attachment", "attachment": ref},
        {"type": "done"},
    ]

    def respond(route):
        route.fulfill(
            content_type="application/x-ndjson",
            body="".join(json.dumps(event) + "\n" for event in stream),
        )

    try:
        page.route(
            "**/affaires", lambda route: route.fulfill(json={"affaires": []})
        )
        page.route(
            "**/conversations",
            lambda route: route.fulfill(
                json=thread
                if route.request.method == "POST"
                else {"conversations": [thread]}
            ),
        )
        page.route("**/chat/attachment", respond)
        page.route("**/chat", respond)
        page.goto(os.environ["E2E_URL"])
        sign_in(page, os.environ["LOCAL_LEGAL_USER_TOKEN"], "Lecteur")
        with page.expect_file_chooser() as picker:
            page.get_by_role("button", name="Joindre un document").click()
        picker.value.set_files(file)
        sync_api.expect(page.locator("#attachment-name")).to_have_text(name)
        page.locator("#remove-attachment").click()
        sync_api.expect(page.locator("#attachment-preview")).to_be_hidden()
        page.locator("#attachment-file").set_input_files(file)
        page.locator("#summarize-attachment").click()
        sync_api.expect(page.locator("#input")).to_have_value(
            re.compile("Résumez")
        )
        with page.expect_request("**/chat/attachment") as sent:
            page.locator("#send").click()
        request = sent.value
        header = "Content-Type: " + request.headers["content-type"] + "\r\n\r\n"
        multipart = parser.BytesParser(policy=policy.default).parsebytes(
            header.encode() + request.post_data_buffer
        )
        parts = {
            part.get_param(
                "name", header="content-disposition"
            ): part.get_payload(decode=True)
            for part in multipart.iter_parts()
        }
        assert parts["file"] == file["buffer"]
        payload = json.loads(parts["payload"])
        assert (
            payload["conversation_id"] == thread["id"]
            and payload["affaires"] == []
        )
        assert (
            "attachment_id" not in payload and "Résumez" in payload["message"]
        )
        sync_api.expect(page.locator(".attached-file")).to_be_enabled()
        page.locator(".sources summary").click()
        sync_api.expect(page.locator(".source")).to_contain_text("Pièce jointe")
        sync_api.expect(page.locator(".source")).to_contain_text(text)
        sync_api.expect(page.locator(".source a")).to_have_count(0)
        assert page.evaluate(
            "document.documentElement.scrollWidth <= window.innerWidth"
        )
        messages = [
            {"role": "user", "content": payload["message"], "attachment": ref},
            {"role": "assistant", "content": text, "sources": [source]},
        ]
        page.route(
            "**/conversations/fil-test",
            lambda route: route.fulfill(json={**thread, "messages": messages}),
        )
        navigate(page, "#new", mobile)
        sync_api.expect(page.locator("#attachment-preview")).to_be_hidden()
        navigate(page, ".open-conversation", mobile)
        sync_api.expect(page.locator("#attachment-name")).to_have_text(name)
        page.locator("#remove-attachment").click()
        page.locator(".attached-file").click()
        page.locator("#input").fill("Quelle est la date limite ?")
        with page.expect_request("**/chat") as followup:
            page.locator("#send").click()
        assert followup.value.post_data_json["attachment_id"] == ref["id"]
        sync_api.expect(page.locator(".response .copy")).to_have_count(2)
    finally:
        context.close()


@pytest.mark.parametrize("mobile", [False, True], ids=["desktop", "mobile"])
def test_reference_rendering(browser: sync_api.Browser, mobile: bool):
    """L’historique conserve les extraits de la recherche directe."""
    viewport = (
        {"width": 390, "height": 844}
        if mobile
        else {"width": 1440, "height": 900}
    )
    context = browser.new_context(
        viewport=viewport, is_mobile=mobile, has_touch=mobile
    )
    page = context.new_page()
    page.set_default_timeout(10_000)
    markdown = (
        "# Réservation des salles municipales\n\n## Dépôt de la demande\n\n"
        "- **Formulaire** signé\n- Justificatif\n\n"
        '<img src="/image-interdite">\n![photo](/photo-interdite)'
    )
    plain = "# Numéro du dossier\n**Référence brute**"
    sources = [
        {
            "affaire": "salles",
            "source": "reservation_salles.md",
            "excerpt": markdown,
        },
        {"affaire": "salles", "source": "dossier.txt", "excerpt": plain},
    ]
    chat = {"id": "recette", "title": "Réservation", "grounding": ["salles"]}
    answer = {
        "role": "assistant",
        "content": "Pièces à fournir",
        "sources": sources,
    }
    # Ces données garantissent un affichage reproductible, même sans modèle
    # ni fichier indexé.
    fixtures = {
        "/status": {"status": "ok"},
        "/affaires": {
            "affaires": [{"id": "salles", "name": "Salles", "documents": 2}]
        },
        "/conversations": {"conversations": [chat]},
        "/conversations/recette": {**chat, "messages": [answer]},
        "/search": {"mode": "lexical", "sources": sources},
    }
    try:
        for path, data in fixtures.items():
            page.route(
                "**" + path,
                lambda route, *, data=data: route.fulfill(json=data),
            )
        page.goto(os.environ["E2E_URL"])
        sign_in(page, os.environ["LOCAL_LEGAL_USER_TOKEN"], "Lecteur")
        for view in ("#thread .sources", "#results"):
            if view == "#thread .sources":
                navigate(page, ".open-conversation", mobile)
                page.locator("#thread .sources summary").click()
            else:
                navigate(page, "#search", mobile)
                page.locator("#query").fill("Réservation")
                page.locator("#lookup-form [type=submit]").click()
            cards = page.locator(view).locator(".source")
            sync_api.expect(cards).to_have_count(2)
            sync_api.expect(
                cards.first.get_by_role("link", name="reservation_salles.md")
            ).to_have_attribute(
                "href", "/affaires/salles/file?rel=reservation_salles.md"
            )
            excerpt = cards.first.locator(".md")
            sync_api.expect(excerpt.get_by_role("heading")).to_have_text(
                ["Réservation des salles municipales", "Dépôt de la demande"]
            )
            sync_api.expect(excerpt.locator("ul li")).to_have_text(
                ["Formulaire signé", "Justificatif"]
            )
            sync_api.expect(excerpt.locator("strong")).to_have_text(
                "Formulaire"
            )
            sync_api.expect(excerpt.locator("img, script, a")).to_have_count(0)
            sync_api.expect(excerpt).to_contain_text(
                '<img src="/image-interdite">'
            )
            sync_api.expect(cards.last).to_contain_text(plain)
            sync_api.expect(cards.last.locator("h3, h4, strong")).to_have_count(
                0
            )
    finally:
        context.close()


@pytest.mark.parametrize("mobile", [False, True], ids=["desktop", "mobile"])
def test_document_library(browser: sync_api.Browser, mobile: bool):
    viewport = (
        {"width": 390, "height": 844}
        if mobile
        else {"width": 1440, "height": 900}
    )
    context = browser.new_context(
        viewport=viewport, is_mobile=mobile, has_touch=mobile, locale="fr-FR"
    )
    page = context.new_page()
    page.set_default_timeout(10_000)
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    name = "Délibérations " + uuid.uuid4().hex[:8]
    original = "Exemple de délibération pour le test de l’interface.".encode()
    try:
        page.goto(os.environ["E2E_URL"])
        sync_api.expect(page).to_have_title(
            "Public AI · Assistant documentaire"
        )
        sign_in(page, os.environ["LOCAL_LEGAL_ADMIN_TOKEN"], "Administrateur")
        # La gestion des documents doit rester disponible en l’absence d’Ollama.
        sync_api.expect(page.locator("#model .dot.bad")).to_be_visible()
        page.locator("#model").click()
        sync_api.expect(page.locator("#dialog")).to_contain_text("Indisponible")
        page.locator("#close").click()

        page.locator("#input").fill("Question interne à ne pas transmettre")
        page.locator("#web-toggle").click()
        sync_api.expect(page.locator("#web-query")).to_be_empty()
        page.locator("#web-query").fill("site:www.paris.fr")
        sync_api.expect(page.locator("#web-destination")).to_contain_text(
            "HTTPS"
        )
        page.locator("#web-form [type=submit]").click()
        sync_api.expect(page.locator("#web-terms")).to_have_text(
            "Lecture directe · site:www.paris.fr"
        )
        sync_api.expect(page.locator("#guide")).not_to_contain_text(
            "DuckDuckGo"
        )
        page.locator("#web-toggle").click()
        page.locator("#web-query").fill("horaires publics")
        sync_api.expect(page.locator("#web-destination")).to_contain_text(
            "DuckDuckGo"
        )
        page.locator("#web-form [type=submit]").click()
        sync_api.expect(page.locator("#web-terms")).to_contain_text(
            "horaires publics"
        )
        sync_api.expect(page.locator("#input")).to_have_value(
            "Question interne à ne pas transmettre"
        )
        page.locator("#remove-web").click()
        sync_api.expect(page.locator("#web-preview")).to_be_hidden()
        page.locator("#input").clear()

        navigate(page, "#library", mobile)
        sync_api.expect(page.locator(".reader-info")).to_be_hidden()
        page.locator("#create").click()
        page.locator("#base-name").fill(name)
        page.locator("[data-mode=site]").click()
        sync_api.expect(page.locator("#site-url")).to_be_visible()
        sync_api.expect(page.locator("#base-path")).to_be_disabled()
        page.locator("#site-url").fill("http://localhost/")
        page.locator("#create-base [type=submit]").click()
        sync_api.expect(page.locator("#modal-error")).to_contain_text("HTTPS")
        page.locator("[data-mode=folder]").click()
        sync_api.expect(page.locator("#base-path")).to_be_visible()
        page.locator("[data-mode=files]").click()
        sync_api.expect(page.locator("#site-url")).to_be_disabled()
        page.locator("#create-base [type=submit]").click()
        sync_api.expect(
            page.locator("#destination option:checked")
        ).to_have_text(name)
        page.locator("#files").set_input_files(
            {
                "name": "conseil.txt",
                "mimeType": "text/plain",
                "buffer": original,
            }
        )
        page.locator("#upload [type=submit]").click()
        sync_api.expect(page.locator("#dialog")).to_be_hidden()
        base = page.locator("#list article").filter(has_text=name)
        sync_api.expect(base).to_be_visible()
        sync_api.expect(base.locator("[data-action=upload]")).to_be_visible()
        assert page.evaluate(
            "document.documentElement.scrollWidth <= window.innerWidth"
        )

        navigate(page, "#search", mobile)
        sync_api.expect(page.locator("#lookup-name")).to_have_text(name)
        page.locator("#lookup .return").click()
        sync_api.expect(page.locator("#scope-name")).to_have_text(name)
        navigate(page, "#sign-out", mobile)
        sign_in(page, os.environ["LOCAL_LEGAL_USER_TOKEN"], "Lecteur")
        navigate(page, "#library", mobile)
        sync_api.expect(base).to_be_visible()
        sync_api.expect(page.locator("#create")).to_be_hidden()
        sync_api.expect(page.locator(".reader-info")).to_contain_text(
            "Accès en lecture"
        )
        sync_api.expect(base.locator("[data-action=upload]")).to_have_count(0)
        base.locator("[data-action=files]").click()
        document = page.get_by_role("link", name="conseil.txt")
        sync_api.expect(document).to_be_visible()
        # Lire le fichier via son lien en utilisant la session authentifiée
        # du navigateur.
        response = context.request.get(document.evaluate("link => link.href"))
        assert response.ok and response.body() == original
        assert not errors
    finally:
        context.close()


@pytest.mark.parametrize("mobile", [False, True], ids=["desktop", "mobile"])
def test_account_and_group(browser: sync_api.Browser, mobile: bool):
    """Vérifie les droits et documents privés dans deux sessions."""
    viewport = (
        {"width": 390, "height": 844}
        if mobile
        else {"width": 1280, "height": 840}
    )
    url = os.environ["E2E_URL"]
    admin, agent = (browser.new_page(viewport=viewport) for _ in range(2))
    suffix = uuid.uuid4().hex[:8]
    group, name = "Accueil " + suffix, "Alice " + suffix
    email = f"alice-{suffix}@example.test"
    password = uuid.uuid4().hex
    errors = []

    def remove(label):
        row = admin.locator("#dir-list tr").filter(has_text=label)
        row.locator("[data-edit]").click()
        admin.locator("[data-operation=delete]").click()
        admin.locator("#directory-confirm [type=submit]").click()
        sync_api.expect(row).to_have_count(0)

    def connect(secret):
        agent.locator("#email").fill(email)
        agent.locator("#password").fill(secret)
        agent.locator("#sign-in [type=submit]").click()

    try:
        for page in [admin, agent]:
            page.on("pageerror", lambda exc: errors.append(str(exc)))
            page.set_default_timeout(10000)
            page.goto(url)
        sign_in(admin, os.environ["LOCAL_LEGAL_ADMIN_TOKEN"], "Administrateur")
        navigate(admin, "#administration", mobile)
        admin.locator("[data-section=groups]").click()
        admin.locator("#admin-create").click()
        admin.locator("#dir-name").fill(group)
        admin.locator("#directory-form [name=all_bases]").check()
        admin.locator("#directory-form [type=submit]").click()
        sync_api.expect(admin.locator("#dir-list")).to_contain_text(group)

        admin.locator("[data-section=users]").click()
        admin.locator("#admin-create").click()
        admin.locator("#dir-name").fill(name)
        admin.locator("#dir-email").fill(email)
        admin.locator("#dir-generate").click()
        temporary = admin.locator("#dir-password").input_value()
        admin.locator("#directory-form label").filter(has_text=group).locator(
            "input"
        ).check()
        sync_api.expect(admin.locator(".dir-preview")).to_contain_text(
            "Toutes les bases"
        )
        admin.locator("#directory-form [type=submit]").click()
        row = admin.locator("#dir-list tr").filter(has_text=email)
        sync_api.expect(row).to_contain_text(group)
        assert admin.evaluate(
            "document.documentElement.scrollWidth <= innerWidth"
        )

        connect(temporary)
        sync_api.expect(agent.locator("#app")).to_be_hidden()
        agent.locator("#old-password").fill(temporary)
        agent.locator("#new-password").fill(password)
        agent.locator("#confirm-password").fill(password)
        agent.locator("#change-password [type=submit]").click()
        connect(password)
        sync_api.expect(agent.locator("#my-name")).to_have_text(name)
        sync_api.expect(agent.locator("#administration")).to_be_hidden()
        navigate(agent, "#my-documents", mobile)
        filename = f"Note-{suffix}.txt"
        with agent.expect_file_chooser() as picker:
            agent.locator("#personal-import").click()
        picker.value.set_files(
            {
                "name": filename,
                "mimeType": "text/plain",
                "buffer": b"Note de service interne.",
            }
        )
        sync_api.expect(agent.locator("#personal-list")).to_contain_text(
            filename
        )
        agent.locator("[data-personal=ask]").first.click()
        sync_api.expect(agent.locator("#attachment-name")).to_have_text(
            filename
        )
        sync_api.expect(agent.locator("#scope-name")).to_have_text(
            "Choisir les bases"
        )
        navigate(agent, "#my-documents", mobile)
        agent.locator("[data-personal=delete]").click()
        agent.locator("#personal-delete").click()
        sync_api.expect(agent.locator("#personal-list")).not_to_contain_text(
            filename
        )

        row.locator("[data-edit]").click()
        admin.locator("#directory-form [name=active]").uncheck()
        admin.locator("#directory-form [type=submit]").click()
        sync_api.expect(row).to_contain_text("Désactivé")
        agent.reload()
        sync_api.expect(agent.locator("#sign-in")).to_be_visible()
        remove(email)
        admin.locator("[data-section=groups]").click()
        remove(group)
        admin.locator("[data-section=audit]").click()
        sync_api.expect(admin.locator("#dir-list")).to_contain_text(email)
        assert not errors
    finally:
        agent.context.close()
        admin.context.close()
