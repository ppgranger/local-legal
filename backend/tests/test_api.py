"""Contrats HTTP sur le transport ASGI réel, sans socket, PostgreSQL ou poids de modèle."""

import json
import socket
from unittest.mock import ANY, AsyncMock, Mock

import accounts
import affaires
import app
import assistant
import auth
import config
import conversations
import db
import httpx
import indexer
import pytest
import rag
import runtime
import sitecrawl
import verifier

ADMIN = "a" * 43
READER = "b" * 43


@pytest.fixture
async def client(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "ADMIN_TOKEN", ADMIN)
    monkeypatch.setattr(config, "USER_TOKEN", READER)
    monkeypatch.setattr(config, "DATA_DIR", tmp_path / "data")
    monkeypatch.setattr(config, "INDEX_ROOT", str(tmp_path / "corpus"))
    monkeypatch.setattr(auth, "_sessions", {})
    monkeypatch.setattr(auth, "_failures", {})
    folder = tmp_path / "corpus" / "urbanisme"
    folder.mkdir(parents=True)
    (folder / "plan.txt").write_text("Le dossier doit être complet.", encoding="utf-8")
    base = {"id": "b1", "name": "Urbanisme", "path": str(folder)}
    monkeypatch.setattr(affaires, "list_affaires", AsyncMock(return_value=[base]))
    monkeypatch.setattr(affaires, "get_affaire", AsyncMock(return_value=base))
    monkeypatch.setattr(affaires, "load_index_state", AsyncMock(return_value={}))
    monkeypatch.setattr(app, "affaire_stats", AsyncMock(return_value={}))
    monkeypatch.setattr(app, "schedule", lambda *a, **kw: None)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app.app), base_url="https://test.local"
    ) as c:
        yield c


async def login(client, key=ADMIN):
    r = await client.post("/session", json={"token": key})
    assert r.status_code == 200 and r.json()["authenticated"]
    assert key not in r.text and key not in r.headers["set-cookie"]
    assert all(
        flag in r.headers["set-cookie"].lower()
        for flag in ("httponly", "samesite=strict", "secure")
    )
    return r.json()


async def test_public_and_private_routes(client):
    assert (await client.get("/health")).json() == {"status": "ok"}
    assert (await client.get("/")).status_code == 200
    assert (await client.get("/session")).json()["authenticated"] is False
    for url in ("/affaires", "/conversations", "/status", "/search", "/chat", "/affaires/b1/file"):
        assert (await client.get(url)).status_code == 401
    assert (await client.post("/session", json={"token": "incorrect"})).status_code == 401
    assert (await login(client))["role"] == "admin"
    assert (await client.get("/affaires")).status_code == 200
    cookie = client.cookies.get("ll_session")
    await client.delete("/session")
    assert (
        await client.get("/affaires", headers={"Cookie": "ll_session=" + cookie})
    ).status_code == 401


@pytest.mark.parametrize(("status", "code"), [("ok", 200), ("degraded", 503)])
async def test_head_health_probes(client, monkeypatch, status, code):
    """Les sondes HEAD reprennent les codes de GET sans envoyer de contenu."""
    monkeypatch.setattr(runtime, "readiness", AsyncMock(return_value={"status": status}))
    health = await client.head("/health")
    assert health.status_code == 200 and not health.content
    ready = await client.head("/health/ready")
    assert ready.status_code == code and not ready.content
    details = await client.get("/health/ready")
    assert details.status_code == code and details.json()["status"] == status


async def test_user_has_read_only_document_access(client):
    assert (await login(client, READER))["role"] == "user"
    assert (await client.get("/affaires")).json()["affaires"][0]["path"] is None
    for method, url in [
        ("POST", "/affaires"),
        ("DELETE", "/affaires/b1"),
        ("PUT", "/affaires/b1/context"),
        ("POST", "/affaires/b1/rescan"),
        ("POST", "/affaires/b1/documents"),
    ]:
        assert (await client.request(method, url)).status_code == 403
    assert (await client.get("/affaires/b1/file", params={"rel": "plan.txt"})).text.startswith(
        "Le dossier"
    )
    assert (
        await client.get("/affaires", headers={"Authorization": "Bearer wrong"})
    ).status_code == 401


async def test_shared_reader_can_be_disabled_without_losing_admin_access(client, monkeypatch):
    monkeypatch.setattr(config, "ALLOW_SHARED_READER", False)
    assert (await client.post("/session", json={"token": READER})).status_code == 401
    response = await client.get("/affaires", headers={"Authorization": f"Bearer {READER}"})
    assert response.status_code == 401
    assert (await login(client))["role"] == "admin"


async def test_credentials_cannot_be_mixed_or_reflected_in_validation_errors(client):
    secret = "mot-de-passe-confidentiel"
    data = {"token": ADMIN, "email": "alice@example.test", "password": secret}
    response = await client.post("/session", json=data)
    assert response.status_code == 422
    assert secret not in response.text and ADMIN not in response.text
    await login(client)
    response = await client.post("/admin/users", json={"password": secret})
    assert response.status_code == 422 and secret not in response.text
    response = await client.put("/me/password", json={"password": secret})
    assert response.status_code == 422 and secret not in response.text


async def test_personal_key_is_revoked_without_restart(client):
    key = "personal-key-here"
    path = config.DATA_DIR / "accounts.json"
    accounts.write(
        path, {"agent": {"id": "a1", "role": "user", "digest": accounts.fingerprint(key)}}
    )
    assert (await login(client, key))["role"] == "user"
    assert (await client.get("/affaires")).status_code == 200
    accounts.write(path, {})
    assert (await client.get("/affaires")).status_code == 401


async def test_cross_origin_and_rate_limit(client):
    r = await client.post(
        "/session", headers={"origin": "https://other.invalid"}, json={"token": ADMIN}
    )
    assert r.status_code == 403
    for _ in range(15):
        assert (await client.post("/session", json={"token": "incorrect"})).status_code == 401
    assert (await client.post("/session", json={"token": ADMIN})).status_code == 429


async def test_file_boundaries_and_uploads(client, tmp_path, monkeypatch):
    await login(client)
    root = tmp_path / "corpus" / "urbanisme"
    (tmp_path / "secret.txt").write_text("secret")
    (root / "alias.txt").symlink_to(tmp_path / "secret.txt")
    (root / "local-legal.md").symlink_to(tmp_path / "secret.txt")
    assert (await client.put("/affaires/b1/context", json={"content": "abc"})).status_code == 409
    assert (tmp_path / "secret.txt").read_text() == "secret"
    for rel in ("alias.txt", "../../secret.txt", "local-legal.md", "/etc/passwd"):
        assert (await client.get("/affaires/b1/file", params={"rel": rel})).status_code == 404
    assert list(indexer._scan(str(root))) == ["plan.txt"]
    path = "/affaires/b1/documents"
    for name in ("../secret.txt", "local-legal.md", "secret.js", ".secret.txt", "bad\\name.txt"):
        result = await client.post(path, files={"file": (name, b"oops")})
        assert result.status_code == 400, (name, result.text)
    result = await client.post(path, files={"file": ("plan.txt", b"autre")})
    assert result.status_code == 409
    monkeypatch.setattr(config, "MAX_UPLOAD_MB", 1)
    assert (
        await client.post(path, files={"file": ("large.txt", b"a" * (1024**2 + 1))})
    ).status_code == 413
    assert (await client.post(path, files={"file": ("annexe.txt", b"bonjour")})).status_code == 202
    assert [row["name"] for row in (await client.get(path)).json()["documents"]] == [
        "annexe.txt",
        "plan.txt",
    ]


async def test_create_base(client, monkeypatch, tmp_path):
    await login(client)

    async def create(name, path):
        return {"name": name, "id": "newbase", "path": path}

    monkeypatch.setattr(affaires, "create_affaire", create)
    for path in ("..", str(tmp_path), "/", "absent"):
        assert (
            await client.post("/affaires", json={"name": "Test", "path": path})
        ).status_code == 400
    assert (await client.post("/affaires", json={"name": "Test", "path": "."})).status_code == 409
    response = await client.post("/affaires", json={"name": "Conseil municipal"})
    assert response.status_code == 201
    assert response.json()["path"].startswith(config.INDEX_ROOT)


async def test_status_checks_ollama_and_model_presence(client, monkeypatch):
    monkeypatch.setattr(db, "ping", AsyncMock(return_value=True))
    monkeypatch.setattr(runtime, "models", AsyncMock(return_value=None))
    assert (await client.get("/health/ready")).status_code == 503
    monkeypatch.setattr(config, "apply_profile", lambda profile: None)
    tags = {config.CHAT_MODEL, config.EMBED_MODEL + ":latest"}
    monkeypatch.setattr(runtime, "models", AsyncMock(return_value=tags))
    r = await client.get("/health/ready")
    assert r.status_code == 200 and r.json()["chat_installed"] and "root" not in r.json()
    await login(client)
    assert (await client.get("/status")).json()["root"] == config.INDEX_ROOT


HIT = {
    "source": "plan.txt",
    "page": None,
    "text": "Un dossier complet.",
    "score": 0.8,
    "affaire": "b1",
}
QUERY = {"message": "Quel dossier préparer ?", "affaires": ["b1"]}
WEB_HIT = {
    "title": "Notice publique",
    "url": "https://example.org/notice",
    "snippet": "La notice publique décrit le formulaire.",
}
WEB_QUERY = "formulaire urbanisme"


@pytest.fixture
def web(monkeypatch):
    search = AsyncMock(return_value=[WEB_HIT])
    monkeypatch.setattr(assistant.websearch, "web_search", search)
    monkeypatch.setattr(
        assistant, "_tokens", Mock(side_effect=AssertionError("Génération imprévue"))
    )
    monkeypatch.setattr(config, "WEB_SEARCH_ENABLED", True)
    monkeypatch.setattr(rag, "search", AsyncMock(return_value=[HIT]))
    monkeypatch.setattr(config, "VERIFY_ENABLED", False)
    return search


async def chat_events(client, payload):
    response = await client.post("/chat", json=payload)
    assert response.status_code == 200
    events = [json.loads(line) for line in response.text.splitlines()]
    assert events[-1]["type"] == "done"
    assert not any(e["type"] == "error" for e in events)
    return events


async def test_web_requires_permission_before_any_external_call(client, monkeypatch, web):
    data = {**QUERY, "web_query": WEB_QUERY}
    assert (await client.post("/chat", json=data)).status_code == 401
    await login(client, READER)
    assert (await client.post("/chat", json={**data, "affaires": ["unknown"]})).status_code == 404
    monkeypatch.setattr(conversations, "get_conversation", AsyncMock(return_value=None))
    missing = await client.post("/chat", json={**data, "conversation_id": "private"})
    assert missing.status_code == 404
    monkeypatch.setattr(config, "WEB_SEARCH_ENABLED", False)
    assert (await client.post("/chat", json=data)).status_code == 403
    assert (await client.post("/chat", json={**data, "affaires": []})).status_code == 403
    web.assert_not_called()


@pytest.mark.parametrize("query", ["", "   ", "a\0b", "a\nb", "a\x7fb", "a" * 301])
async def test_reject_invalid_public_queries(client, web, query):
    await login(client, READER)
    assert (await client.post("/chat", json={**QUERY, "web_query": query})).status_code == 422
    web.assert_not_called()


@pytest.mark.parametrize("with_documents", [False, True])
async def test_only_explicit_public_query_leaves_the_service(
    client, monkeypatch, web, with_documents
):
    await login(client, READER)
    prompts = []

    async def generate(messages):
        prompts.append(messages[-1]["content"])
        if WEB_HIT["snippet"] in prompts[-1]:
            yield "Le formulaire est décrit dans la notice [Web 1]."
        else:
            yield "Le dossier doit être complet (plan.txt)."

    monkeypatch.setattr(assistant, "_tokens", generate)
    monkeypatch.setattr(config, "VERIFY_ENABLED", True)
    verify = AsyncMock(return_value={"verdict": "APPROVED", "issues": [], "ok": True})
    monkeypatch.setattr(verifier, "verify", verify)
    events = await chat_events(
        client,
        {
            "message": "Question interne sur le dossier 971",
            "affaires": ["b1"] if with_documents else [],
            "history": [{"role": "user", "content": "Compte rendu confidentiel"}],
            "web_query": f"  {WEB_QUERY}  ",
        },
    )
    web.assert_awaited_once_with(WEB_QUERY)
    sources = next(e["sources"] for e in events if e["type"] == "sources")
    public = [s for s in sources if s.get("kind") == "web"]
    assert len(public) == 1
    hit = public[0]
    assert not hit.get("affaire")
    assert hit["source"] == "Web 1"
    assert hit["title"] == WEB_HIT["title"]
    assert hit["url"] == WEB_HIT["url"]
    assert hit["excerpt"] == WEB_HIT["snippet"]
    assert len(prompts) == 1 and WEB_HIT["snippet"] in prompts[0]
    assert WEB_HIT["snippet"] in verify.await_args.args[1]
    assert (HIT["text"] in prompts[0]) is with_documents
    if not with_documents:
        rag.search.assert_not_called()
    # Une requête publique ne doit jamais activer le Web sur le tour suivant.
    following = await chat_events(client, QUERY)
    web.assert_awaited_once_with(WEB_QUERY)
    assert WEB_HIT["snippet"] not in prompts[-1]
    assert not any(s.get("kind") == "web" for event in following for s in event.get("sources", []))


@pytest.mark.parametrize("failure", [False, True], ids=["aucun-resultat", "indisponible"])
async def test_no_web_evidence_no_model_generation(client, web, failure):
    await login(client, READER)
    if failure:
        web.side_effect = assistant.websearch.WebSearchError("détail technique privé")
    else:
        web.return_value = []
    events = await chat_events(client, {**QUERY, "affaires": [], "web_query": WEB_QUERY})
    assert any(e["type"] == "warning" for e in events)
    assert "détail technique privé" not in str(events)
    assistant._tokens.assert_not_called()
    rag.search.assert_not_called()
    web.assert_awaited_once_with(WEB_QUERY)


async def test_site_only_reads_the_same_public_pages_for_different_private_questions(
    client, monkeypatch, web
):
    await login(client, READER)
    monkeypatch.setattr(config, "WEB_SITES_ENABLED", True)
    host = "www.paris.fr"
    room = "/pages/reserver-une-salle-municipale/"
    html = {
        "/": f'<nav><a href="/bus/">Bus</a><a href="{room}">Salles</a></nav><main>Accueil</main>',
        "/bus/": "<title>Transport</title><main>Horaires des bus le dimanche.</main>",
        room: (
            "<title>Réserver une salle municipale</title>"
            "<main>Les salles se réservent via le formulaire. Prévoir un mois.</main>"
        ),
    }
    visits = []

    def resolve(name, *args):
        assert name == host
        return [(socket.AF_INET, socket.SOCK_STREAM, 0, "", ("93.184.216.34", 443))]

    async def serve(request):
        assert request.method == "GET" and not request.content
        assert request.url.host == "93.184.216.34"
        assert request.headers["Host"] == request.extensions["sni_hostname"] == host
        assert not request.url.query and "cookie" not in request.headers
        assert "authorization" not in request.headers
        visits.append(request.url.path)
        if request.url.path == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\nDisallow: /?\nDisallow: /search")
        return httpx.Response(200, html=html[request.url.path])

    async def generate(messages):
        assert "[Web 1]" in messages[-1]["content"]
        yield "Démarches [Web 1]."

    original = httpx.AsyncClient
    monkeypatch.setattr(socket, "getaddrinfo", resolve)
    monkeypatch.setattr(
        httpx, "AsyncClient", lambda **kw: original(transport=httpx.MockTransport(serve), **kw)
    )
    monkeypatch.setattr(assistant, "_tokens", generate)
    for question, path, excerpt in [
        ("Comment louer une salle pour une assemblée générale de copropriété ?", room, "un mois"),
        ("Quels sont les horaires des bus le dimanche ?", "/bus/", "dimanche"),
    ]:
        visits.clear()
        events = await chat_events(
            client,
            {
                "message": question,
                "web_query": f" site:{host} ",
                "affaires": [],
                "history": [{"role": "user", "content": "Dossier confidentiel 420"}],
            },
        )
        assert visits == ["/robots.txt", "/", "/bus/", room]
        assert not any(e["type"] == "warning" for e in events)
        sources = next(e["sources"] for e in events if e["type"] == "sources")
        assert len(sources) == 1
        hit = sources[0]
        assert hit["provider"] == "direct" and hit["kind"] == "web"
        assert hit["source"] == "Web 1" and hit["url"] == f"https://{host}{path}"
        assert excerpt in hit["excerpt"]
    web.assert_not_awaited()
    rag.search.assert_not_awaited()


ROOM_QUESTION = "comment louer une salle pour une assemblée générale de copropriété ?"
ROOM_URL = "https://exemple.fr/services/demande/"


def room_page():
    page = sitecrawl._Page(preview=True)
    page.feed(
        """<title>Réserver une salle municipale</title><main>
        <nav>Nos services</nav><h1>Réserver une salle municipale</h1>
        <p>Les particuliers et associations peuvent demander une salle.</p>
        <p class="publication">Mis à jour le 14/10/2026</p>
        <p>Prévoyez un délai d’<strong>un mois</strong> pour le traitement de votre demande.</p>
        <p><strong>Le dépôt du formulaire ne vaut pas réservation.</strong>
        Le service des salles vous recontactera pour préciser les modalités.</p>
        <h2>Demande de salle</h2>
        <form id="dossier_17" action="/envoi"><legend>Votre demande de salle</legend>
        <input type="text"><input type="hidden" value="secret"></form>
        <form id="vote" class="usefulness_survey"><input><input><input></form></main>"""
    )
    page.close()
    return page.document(ROOM_URL)


def mock_web_draft(monkeypatch, draft):
    async def generate(messages):
        assert "[Web 1]" in messages[-1]["content"]
        yield draft

    monkeypatch.setattr(assistant, "_tokens", Mock(side_effect=generate))
    monkeypatch.setattr(config, "VERIFY_ENABLED", True)
    audit = AsyncMock(return_value={"ok": True, "verdict": "APPROVED", "issues": []})
    monkeypatch.setattr(verifier, "verify", audit)
    return audit


async def test_direct_booking_audits_draft_and_saves_cited_form_in_history(
    client, monkeypatch, web
):
    await login(client, READER)
    room = room_page()
    others = [
        {
            "title": title,
            "text": f"{title}\nRéserver une salle municipale",
            "url": ROOM_URL + str(i),
        }
        for i, title in enumerate(("Accueil des habitants", "Vie locale", "Déménagement"))
    ]
    read = AsyncMock(return_value=[*others, room])
    monkeypatch.setattr(sitecrawl, "read_pages", read)
    monkeypatch.setattr(config, "WEB_SITES_ENABLED", True)
    draft = "Prévoyez un mois de traitement. La demande ne vaut pas réservation [Web 1]."
    audit = mock_web_draft(monkeypatch, draft)
    monkeypatch.setattr(
        conversations, "get_conversation", AsyncMock(return_value={"messages": [], "grounding": []})
    )
    saved = AsyncMock(return_value=True)
    monkeypatch.setattr(conversations, "append_turn", saved)
    events = await chat_events(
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
    assert not message["warnings"] and not any(e["type"] == "warning" for e in events)
    assert len(message["sources"]) == 1
    source = message["sources"][0]
    assert source["url"] == ROOM_URL and source["form_url"] == ROOM_URL + "#dossier_17"
    assert "secret" not in repr(events) and "/envoi" not in repr(events)
    assistant._tokens.assert_called_once()
    audit.assert_awaited_once_with(ROOM_QUESTION, ANY, draft)
    extracts = audit.await_args.args[1]
    assert extracts in assistant._tokens.call_args.args[0][-1]["content"]
    assert "un mois pour le traitement" in extracts and "ne vaut pas réservation" in extracts
    assert "vous recontactera" in extracts
    assert answer == draft + "\n\nFormulaire de réservation : " + source["form_url"]
    assert message["verdict"] == next(e for e in events if e["type"] == "verdict")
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
    await login(client, READER)
    room = room_page()
    monkeypatch.setattr(sitecrawl, "read_pages", AsyncMock(return_value=[room]))
    monkeypatch.setattr(config, "WEB_SITES_ENABLED", True)
    monkeypatch.setattr(config, "VERIFY_ENABLED", True)
    monkeypatch.setattr(config, "VERIFY_MAX_REVISIONS", 1)

    async def generate(messages):
        assert "Formulaire présent sur la page" in messages[-1]["content"]
        assert room["form_url"] not in messages[-1]["content"]
        yield "Réservation garantie [Web 1]."

    monkeypatch.setattr(assistant, "_tokens", generate)
    audit = AsyncMock(
        side_effect=[
            {"ok": True, "verdict": "REVISE", "issues": [{"problem": "Aucune garantie."}]},
            {"ok": True, "verdict": "APPROVED", "issues": []},
        ]
    )
    monkeypatch.setattr(verifier, "verify", audit)
    revised = "La demande ne garantit pas la réservation [Web 1]."
    monkeypatch.setattr(verifier, "revise", AsyncMock(return_value=revised))
    events = await chat_events(
        client,
        {"message": question, "web_query": "site:exemple.fr", "affaires": bases},
    )
    assert audit.await_count == 2
    assert [e["step"] for e in events if e["type"] == "status"][-4:] == [
        "draft",
        "verify",
        "revise",
        "verify2",
    ]
    assert next(e["text"] for e in events if e["type"] == "revised") == revised
    assert events[-2]["text"].endswith("Formulaire de réservation : " + room["form_url"])
    assert sum(room["form_url"] in e.get("text", "") for e in events) == 1


ENROL_QUESTION = "Comment inscrire ma fille à la creche ?"
ENROL_PATH = "/famille/enfance/inscription-en-creche/"
ENROL_PDF = "/files/formulaire-de-pre-inscription-en-creche.pdf"


@pytest.mark.parametrize("public_query", ["site:exemple.fr", "https://exemple.fr" + ENROL_PATH])
async def test_enrolment_finds_a_late_page_and_its_procedure_without_sending_the_question(
    client, monkeypatch, web, public_query
):
    await login(client, READER)
    monkeypatch.setattr(config, "WEB_SITES_ENABLED", True)
    draft = "Envoyez le formulaire à enfance@exemple.fr avant le 12 avril 2028 [Web 1]."
    audit = mock_web_draft(monkeypatch, draft)
    visits = []
    menu = "".join(f'<a href="/rubrique/{i}/">Service public</a>' for i in range(75))
    home = (
        f'<nav>{menu}<a href="/ecole/">École</a><a href="{ENROL_PATH}">Petite enfance</a></nav>'
        "<main>Découvrez les crèches sur Instagram et inscrivez-vous à la newsletter.</main>"
    )
    guide = (
        "<title>Inscription en crèche – Ville exemple</title><main>"
        + "<p>Répertoire des crèches, conditions et tarifs des structures locales.</p>" * 60
        + """<button aria-controls="procedure">Comment s'inscrire ?</button>
        <div id="procedure" aria-hidden="true">
        <p>Remplir le formulaire de pré-inscription puis l’envoyer</p>
        <ul><li>Par courriel : <a href="mailto:enfance@exemple.fr">enfance@exemple.fr</a></li>
        <li>Par courrier : Service de l’enfance</li></ul>
        <h4>Quand s’inscrire ?</h4>
        <ul><li>À partir du sixième mois.</li><li>À tout moment après la naissance.</li></ul>
        <h4>Les photocopies à fournir</h4><ul><li>Justificatif de domicile récent</li>
        <li>Acte de naissance</li></ul>
        <h4>Déposez le dossier avant le 12 avril 2028</h4>
        <a href="/files/annexe.pdf">Annexe</a>"""
        + f'<a href="{ENROL_PDF}">Télécharger</a></div></main>'
    )

    async def serve(request):
        assert request.method == "GET" and not request.content and not request.url.query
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
            200, html="<title>Inscription scolaire</title><main>Après la crèche, l'école.</main>"
        )

    original = httpx.AsyncClient
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *args: [(socket.AF_INET, socket.SOCK_STREAM, 0, "", ("93.184.216.34", 443))],
    )
    monkeypatch.setattr(
        httpx, "AsyncClient", lambda **kw: original(transport=httpx.MockTransport(serve), **kw)
    )
    events = await chat_events(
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
    assert answer == draft + "\n\nFormulaire de pré-inscription : " + hit["document_url"]
    assistant._tokens.assert_called_once()
    audit.assert_awaited_once_with(ENROL_QUESTION, ANY, draft)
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
    assert next(e["verdict"] for e in events if e["type"] == "verdict") == "APPROVED"
    assert not any(e["type"] == "warning" for e in events)
    web.assert_not_awaited()


async def test_no_generation_from_a_newsletter_or_unrelated_registration(client, monkeypatch, web):
    await login(client, READER)
    monkeypatch.setattr(config, "WEB_SITES_ENABLED", True)
    public = [
        {
            "url": "https://exemple.fr/infos",
            "title": "Actualités",
            "text": "Inscription à la newsletter. Suivez les crèches sur Instagram.",
        },
        {
            "url": "https://exemple.fr/ecole",
            "title": "Inscription scolaire",
            "text": "Procédure pour inscrire votre enfant à l’école.",
        },
    ]
    monkeypatch.setattr(sitecrawl, "read_pages", AsyncMock(return_value=public))
    web.return_value = [{**p, "snippet": p["text"]} for p in public]
    for query in ("site:exemple.fr", "inscriptions municipales site:exemple.fr"):
        events = await chat_events(
            client, {"message": ENROL_QUESTION, "web_query": query, "affaires": []}
        )
        assert next(e["sources"] for e in events if e["type"] == "sources") == []
        assert any(e["type"] == "warning" for e in events)
    assistant._tokens.assert_not_called()


async def test_direct_site_respects_permissions_and_never_falls_back_to_ddg(
    client, monkeypatch, web
):
    read = AsyncMock(side_effect=sitecrawl.SiteError("Le fichier robots.txt interdit cet accès."))
    monkeypatch.setattr(sitecrawl, "read_pages", read)
    monkeypatch.setattr(config, "WEB_SITES_ENABLED", True)
    data = {**QUERY, "web_query": "SITE:Exemple.fr/services/", "affaires": []}
    assert (await client.post("/chat", json=data)).status_code == 401
    await login(client, READER)
    for target in [
        "site:",
        "site:localhost",
        "site:10.0.0.1",
        "site:user@exemple.fr",
        "site:exemple.fr/?q=x",
        "https://localhost/",
        "https://exemple.fr/?prive=1",
        "https://exemple.fr/page/#secret",
        "https://user@exemple.fr/",
    ]:
        response = await client.post("/chat", json={**data, "web_query": target})
        assert response.status_code == 422
    for flag in ["WEB_SITES_ENABLED", "WEB_SEARCH_ENABLED"]:
        with monkeypatch.context() as disabled:
            disabled.setattr(config, flag, False)
            assert (await client.post("/chat", json=data)).status_code == 403
    assert (await client.post("/chat", json={**data, "affaires": ["unknown"]})).status_code == 404
    read.assert_not_awaited()
    events = await chat_events(client, data)
    assert any(e["type"] == "warning" and "robots.txt" in e["text"] for e in events)
    read.assert_awaited_once_with("https://exemple.fr/services/", preview=True)
    read.side_effect = None
    read.return_value = [{"title": "Accueil", "url": "https://exemple.fr/", "text": "Calendrier"}]
    events = await chat_events(client, data)
    assert any(e["type"] == "warning" and "pertinent" in e["text"] for e in events)
    assistant._tokens.assert_not_called()
    web.assert_not_awaited()


async def test_public_keywords_with_site_filter_stay_on_ddg_and_explain_202(client, monkeypatch):
    await login(client, READER)
    monkeypatch.setattr(config, "WEB_SEARCH_ENABLED", True)
    monkeypatch.setattr(config, "WEB_SITES_ENABLED", True)
    read = AsyncMock()
    monkeypatch.setattr(sitecrawl, "read_pages", read)
    requests = []

    async def serve(request):
        requests.append(request)
        return httpx.Response(202, text="Contenu distant à masquer")

    original = httpx.AsyncClient
    monkeypatch.setattr(
        httpx, "AsyncClient", lambda **kw: original(transport=httpx.MockTransport(serve), **kw)
    )
    events = await chat_events(
        client, {**QUERY, "affaires": [], "web_query": "salles site:exemple.fr"}
    )
    assert len(requests) == 1 and requests[0].content == b"q=salles+site%3Aexemple.fr"
    assert "Contenu distant" not in str(events)
    assert any(e["type"] == "warning" and "vérification humaine" in e["text"] for e in events)
    assert any(e["type"] == "token" and "site:exemple.fr" in e["text"] for e in events)
    read.assert_not_awaited()


async def test_web_outage_preserves_document_answer_with_warning(client, monkeypatch, web):
    await login(client, READER)
    web.side_effect = assistant.websearch.WebSearchError("erreur privée")

    async def generate(messages):
        assert HIT["text"] in messages[-1]["content"]
        yield "Le dossier doit être complet (plan.txt)."

    monkeypatch.setattr(assistant, "_tokens", generate)
    events = await chat_events(client, {**QUERY, "web_query": WEB_QUERY})
    assert any(e["type"] == "warning" for e in events)
    assert any(e["type"] == "token" and "plan.txt" in e["text"] for e in events)
    assert "erreur privée" not in str(events)
    sources = next(e["sources"] for e in events if e["type"] == "sources")
    assert [s["source"] for s in sources] == ["plan.txt"]


async def test_scopes_and_lexical_fallback(client, monkeypatch):
    await login(client, READER)
    monkeypatch.setattr(rag, "search", AsyncMock(side_effect=httpx.ConnectError("offline")))
    monkeypatch.setattr(rag, "lexical_search", AsyncMock(return_value=[HIT]))
    for endpoint in ("/chat", "/search"):
        assert (await client.post(endpoint, json={**QUERY, "affaires": []})).status_code == 422
        assert (
            await client.post(endpoint, json={**QUERY, "affaires": ["unknown"]})
        ).status_code == 404
    response = (await client.post("/search", json=QUERY)).json()
    assert response["mode"] == "lexical" and response["sources"][0]["excerpt"] == HIT["text"]


async def test_no_passages_no_generation(client, monkeypatch):
    await login(client)
    monkeypatch.setattr(rag, "search", AsyncMock(return_value=[]))
    events = [
        json.loads(line) for line in (await client.post("/chat", json=QUERY)).text.splitlines()
    ]
    assert [e["type"] for e in events] == ["status", "retrieval", "sources", "token", "done"]
    assert "Aucun extrait" in events[-2]["text"]


async def test_chat_stream_and_persistence(client, monkeypatch):
    await login(client, READER)

    async def tokens(messages):
        assert HIT["text"] in messages[-1]["content"]
        yield "Dossier complet "
        yield "(plan.txt)."

    monkeypatch.setattr(assistant, "_tokens", tokens)
    monkeypatch.setattr(config, "VERIFY_ENABLED", True)
    monkeypatch.setattr(rag, "search", AsyncMock(return_value=[HIT]))
    monkeypatch.setattr(
        verifier,
        "verify",
        AsyncMock(return_value={"verdict": "APPROVED", "issues": [], "ok": True}),
    )
    monkeypatch.setattr(
        conversations, "get_conversation", AsyncMock(return_value={"messages": [], "grounding": []})
    )
    saved = AsyncMock(return_value=True)
    monkeypatch.setattr(conversations, "append_turn", saved)
    response = await client.post("/chat", json={**QUERY, "conversation_id": "c1"})
    events = [json.loads(line) for line in response.text.splitlines()]
    assert events[-1]["type"] == "done"
    assert saved.await_args.args[1].startswith("user:")
    message = saved.await_args.args[2][1]
    assert message["verdict"]["verdict"] == "APPROVED" and not message["warnings"]
    assert message["sources"][0]["excerpt"] == HIT["text"]
    assert message["content"] == "Dossier complet (plan.txt)."


async def test_restricted_reader_cannot_retrieve_other_bases(client):
    key = "another-individual-key"
    path = config.DATA_DIR / "accounts.json"
    data = {
        "agent": {
            "id": "a2",
            "role": "user",
            "digest": accounts.fingerprint(key),
            "bases": ["different"],
        }
    }
    accounts.write(path, data)
    await login(client, key)
    assert (await client.get("/affaires")).json() == {"affaires": []}
    for path_end in ("documents", "context", "file?rel=plan.txt"):
        assert (await client.get("/affaires/b1/" + path_end)).status_code == 404
    for endpoint in ("/chat", "/search"):
        assert (await client.post(endpoint, json=QUERY)).status_code == 404
    data["agent"]["bases"] = ["b1"]
    accounts.write(path, data)
    assert (await client.get("/affaires")).status_code == 401
    await login(client, key)
    assert (await client.get("/affaires/b1/documents")).status_code == 200


async def test_replacing_a_directory_by_a_link_does_not_change_permissions(client, tmp_path):
    await login(client, READER)
    original = tmp_path / "corpus" / "urbanisme"
    other = original.with_name("autre")
    original.rename(other)
    original.symlink_to(other, target_is_directory=True)
    assert (await client.get("/affaires")).json() == {"affaires": []}
    assert (await client.get("/affaires/b1/file?rel=plan.txt")).status_code == 409
    assert (await client.post("/chat", json=QUERY)).status_code == 404


async def test_import_incremental_changes_and_failures(client, tmp_path, monkeypatch):
    folder = tmp_path / "corpus" / "urbanisme"
    (folder / "invalide.pdf").write_bytes(b"corrompu")
    save = AsyncMock()
    remove = AsyncMock()
    monkeypatch.setattr(affaires, "save_index_state", save)
    monkeypatch.setattr(indexer, "index_document", AsyncMock(return_value=1))
    monkeypatch.setattr(indexer, "delete_source", remove)
    report = await indexer.reindex_affaire("b1")
    assert report["failed"] == ["invalide.pdf"]
    assert report["added"] == [{"source": "plan.txt", "chunks": 1}]
    state = save.await_args.args[1]
    assert set(state) == {"plan.txt"}
    monkeypatch.setattr(affaires, "load_index_state", AsyncMock(return_value=state))
    (folder / "invalide.pdf").unlink()
    report = await indexer.reindex_affaire("b1")
    assert not report["added"] and not report["updated"] and not report["failed"]
    (folder / "plan.txt").unlink()
    report = await indexer.reindex_affaire("b1")
    assert report["removed"] == ["plan.txt"]
    remove.assert_awaited_once_with("b1", "plan.txt")


async def test_personal_account_cli_lifecycle(client, monkeypatch, capsys):
    import sys

    monkeypatch.setenv("LOCAL_LEGAL_DATA", str(config.DATA_DIR))

    def manage(action, *options):
        monkeypatch.setattr(sys, "argv", ["accounts.py", action, "agent.test", *options])
        accounts.main()
        return capsys.readouterr().out.strip().splitlines()

    initial = manage("add", "--base", "b1")[-1]
    await login(client, initial)
    owner = next(iter(auth._sessions.values()))[1].owner
    assert initial not in (config.DATA_DIR / "accounts.json").read_text()
    new_key = manage("rotate")[-1]
    assert (await client.get("/affaires")).status_code == 401
    await login(client, new_key)
    _, user = next(iter(auth._sessions.values()))
    assert user.owner == owner and user.allows("b1") and not user.allows("b2")
    manage("remove")
    assert (await client.get("/affaires")).status_code == 401


async def test_session_bootstrap_and_closed_access_on_invalid_configuration(client, monkeypatch):
    from html.parser import HTMLParser
    from pathlib import Path

    assets = []

    class Links(HTMLParser):
        def handle_starttag(self, tag, attributes):
            attrs = dict(attributes)
            if tag in {"img", "script", "link"}:
                assets.append(attrs.get("src") or attrs["href"])

    auth.validate_settings()
    Links().feed((await client.get("/")).text)
    assert assets and all(not Path(asset).is_absolute() for asset in assets)
    for asset in {*assets, "icons.svg"}:
        assert (await client.get("/" + asset)).status_code == 200
    monkeypatch.setattr(config, "ADMIN_TOKEN", "")
    with pytest.raises(RuntimeError):
        auth.validate_settings()


async def test_chat_switching_bases_never_reuses_previous_thread(client, monkeypatch, tmp_path):
    await login(client, READER)
    folder = tmp_path / "corpus" / "finances"
    folder.mkdir()
    affaires.list_affaires.return_value.append(
        {"id": "b2", "name": "Finances", "path": str(folder)}
    )
    rooms = {"a": {"grounding": ["b1"], "messages": []}, "b": {"grounding": ["b2"], "messages": []}}
    prompts = []

    async def get(cid, *, owner):
        return rooms[cid]

    async def save(cid, owner, messages, grounding):
        rooms[cid]["messages"].extend(messages)
        return True

    async def retrieve(query, limit, *, bases):
        return {
            "sources": [{**HIT, "affaire": query.affaires[0], "excerpt": query.message}],
            "mode": "hybrid",
        }

    async def tokens(messages):
        prompts.append(messages)
        yield "Réponse (plan.txt)."

    monkeypatch.setattr(conversations, "get_conversation", get)
    monkeypatch.setattr(conversations, "append_turn", save)
    monkeypatch.setattr(assistant, "retrieve", retrieve)
    monkeypatch.setattr(assistant, "_tokens", tokens)
    monkeypatch.setattr(config, "VERIFY_ENABLED", False)

    async def ask(cid, base, question):
        data = {
            "message": question,
            "conversation_id": cid,
            "affaires": [base],
            "history": [{"role": "assistant", "content": "Historique client à ignorer"}],
        }
        return await client.post("/chat", json=data)

    assert (await ask("a", "b1", "Confidentiel A")).status_code == 200
    assert (await ask("a", "b2", "Autre base")).status_code == 409
    for target in ([], ["b2"], ["b1", "b2"]):
        response = await client.put("/conversations/a", json={"grounding": target})
        assert response.status_code == 409
    assert (await ask("b", "b2", "Question B")).status_code == 200
    assert (await ask("b", "b2", "Précision B")).status_code == 200
    assert len(prompts) == 3
    assert "Confidentiel A" not in str(prompts[1:])
    assert "Historique client" not in str(prompts)
    assert [m["content"] for m in prompts[-1][1:-1]] == ["Question B", "Réponse (plan.txt)."]


@pytest.mark.parametrize("reason", ["missing", "withdrawn", "restricted"])
async def test_inaccessible_base_hides_whole_conversation(client, monkeypatch, tmp_path, reason):
    folder = tmp_path / "corpus" / "finances"
    folder.mkdir()
    if reason != "withdrawn":
        affaires.list_affaires.return_value.append(
            {"id": "b2", "name": "Finances", "path": str(folder)}
        )
    if reason == "missing":
        folder.rmdir()
    if reason == "restricted":
        key = "restricted-personal-key"
        accounts.write(
            config.DATA_DIR / "accounts.json",
            {
                "agent": {
                    "id": "a9",
                    "role": "user",
                    "digest": accounts.fingerprint(key),
                    "bases": ["b1"],
                }
            },
        )
        await login(client, key)
    else:
        await login(client)

    visible = {"id": "ok", "title": "Consultable", "grounding": ["b1"]}
    hidden = {"id": "mixed", "title": "Titre privé", "grounding": ["b1", "b2"]}
    monkeypatch.setattr(
        conversations, "list_conversations", AsyncMock(return_value=[visible, hidden])
    )
    monkeypatch.setattr(
        conversations,
        "get_conversation",
        AsyncMock(
            return_value={
                **hidden,
                "messages": [{"role": "user", "content": "Message privé"}],
            }
        ),
    )
    listing = await client.get("/conversations")
    assert listing.json() == {"conversations": [visible]}
    for method, url, data in [
        ("GET", "/conversations/mixed", None),
        ("PUT", "/conversations/mixed", {"grounding": ["b1"]}),
        ("PUT", "/conversations/mixed", {"title": "Nouveau titre"}),
        ("DELETE", "/conversations/mixed", None),
        ("POST", "/conversations", {"grounding": ["b1", "b2"]}),
        ("POST", "/chat", {**QUERY, "conversation_id": "mixed"}),
    ]:
        result = await client.request(method, url, json=data)
        assert result.status_code == 404 and "privé" not in result.text
    if reason == "missing":
        folder.mkdir()
        assert (await client.get("/conversations/mixed")).status_code == 200


SITE_URL = "https://bureau.example.org/demarches/"
SITE_BASE = {"name": "Démarches publiques", "site_url": SITE_URL}


@pytest.fixture
def site_api(client, monkeypatch):
    monkeypatch.setattr(config, "WEB_SITES_ENABLED", True)
    monkeypatch.setattr(indexer, "_STATUS", {})
    monkeypatch.setattr(app, "schedule", Mock())
    monkeypatch.setattr(
        app.sitecrawl, "iter_site_pages", Mock(side_effect=AssertionError("Accès distant"))
    )
    monkeypatch.setattr(affaires, "create_affaire", AsyncMock())
    affaires.get_affaire.return_value["site_url"] = SITE_URL
    return app.schedule


async def test_site_requires_administrator_and_enabled_import(client, monkeypatch, site_api):
    await login(client, READER)
    assert (await client.post("/affaires", json=SITE_BASE)).status_code == 403
    assert (await client.post("/affaires/b1/rescan")).status_code == 403
    await login(client)
    monkeypatch.setattr(config, "WEB_SITES_ENABLED", False)
    monkeypatch.setattr(runtime, "readiness", AsyncMock(return_value={"status": "ok"}))
    assert (await client.get("/status")).json()["web_sites_enabled"] is False
    assert (await client.post("/affaires", json=SITE_BASE)).status_code == 403
    assert (await client.post("/affaires/b1/rescan")).status_code == 403
    affaires.create_affaire.assert_not_awaited()
    site_api.assert_not_called()
    app.sitecrawl.iter_site_pages.assert_not_called()


async def test_site_rejects_mixed_sources_and_invalid_urls(client, site_api):
    await login(client)
    for fields in (
        {"path": "urbanisme"},
        {"site_url": "http://bureau.example.org/"},
        {"site_url": "https://localhost/"},
        {"site_url": "https://agent@bureau.example.org/"},
        {"site_url": SITE_URL + "?recherche=texte"},
    ):
        response = await client.post("/affaires", json={**SITE_BASE, **fields})
        assert response.status_code == 400
    affaires.create_affaire.assert_not_awaited()
    site_api.assert_not_called()


async def test_site_creation_and_explicit_rescan(client, monkeypatch, site_api):
    await login(client)
    monkeypatch.setattr(app, "watcher", Mock())
    affaires.create_affaire.side_effect = lambda name, path, site_url: {
        "id": "site",
        "name": name,
        "path": path,
        "site_url": site_url,
    }
    data = {**SITE_BASE, "site_url": " https://BUREAU.example.org:443/demarches/ "}
    response = await client.post("/affaires", json=data)
    assert response.status_code == 201
    base = response.json()
    assert base["site_url"] == SITE_URL and app.corpus.available(base["path"])
    app.watcher.watch.assert_not_called()
    site_api.assert_called_once_with("site", refresh_site=True)
    assert indexer.get_status("site")["state"] == "crawling"
    affaires.get_affaire.return_value = base
    site_api.reset_mock()
    path = "/affaires/site/rescan"
    assert (await client.post(path)).status_code == 409
    indexer.set_status("site", state="done")
    pending = await client.post(path)
    assert pending.status_code == 202 and pending.json() == {"status": "pending"}
    assert (await client.post(path)).status_code == 409
    site_api.assert_called_once_with("site", refresh_site=True)
    app.sitecrawl.iter_site_pages.assert_not_called()


async def test_site_inventory_replaces_local_files_and_rejects_upload(
    client, monkeypatch, site_api
):
    page = {"name": "Accueil", "url": SITE_URL, "size": 73, "indexed": True}
    monkeypatch.setattr(app.siteindex, "documents", AsyncMock(return_value=[page]))
    await login(client, READER)
    path = "/affaires/b1/documents"
    assert (await client.get(path)).json() == {"documents": [page]}
    app.siteindex.documents.assert_awaited_once_with("b1")
    affaires.load_index_state.assert_not_awaited()
    assert (await client.get("/affaires/b1/file", params={"rel": "plan.txt"})).status_code == 404
    await login(client)
    upload = await client.post(path, files={"file": ("dossier.txt", b"texte")})
    assert upload.status_code == 409
    site_api.assert_not_called()


async def test_site_search_and_citation_use_local_copy_without_internet(
    client, monkeypatch, site_api, web
):
    await login(client, READER)
    monkeypatch.setattr(config, "WEB_SITES_ENABLED", False)
    monkeypatch.setattr(config, "WEB_SEARCH_ENABLED", False)
    monkeypatch.setattr(assistant.siteindex, "candidates", AsyncMock(return_value=[]))
    rag.search.return_value = [{**HIT, "source": SITE_URL, "title": "Démarches locales"}]
    response = await client.post("/search", json=QUERY)
    assert response.status_code == 200
    hit = response.json()["sources"][0]
    assert hit["kind"] == "site" and hit["source"] == "Site 1"
    assert hit["title"] == "Démarches locales"
    assert hit["url"] == SITE_URL and hit["affaire"] == "b1" and hit["excerpt"] == HIT["text"]

    async def generate(messages):
        assert "[Site 1]" in messages[-1]["content"] and HIT["text"] in messages[-1]["content"]
        yield "Un dossier complet [Site 1]."

    monkeypatch.setattr(assistant, "_tokens", generate)
    events = await chat_events(client, QUERY)
    assert next(event["sources"] for event in events if event["type"] == "sources") == [hit]
    assert any(e["type"] == "token" and "[Site 1]" in e["text"] for e in events)
    site_api.assert_not_called()
    web.assert_not_awaited()
    app.sitecrawl.iter_site_pages.assert_not_called()
