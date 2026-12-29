"""Contrôle les sessions et les droits des routes HTTP."""

import pathlib
import sys
from html import parser
from unittest import mock

import api_helpers
import pytest

import accounts
import affaires
import app
import auth
import config
import db
import indexer
import runtime


async def test_public_and_private_routes(client):
    assert (await client.get("/health")).json() == {"status": "ok"}
    assert (await client.get("/")).status_code == 200
    assert (await client.get("/session")).json()["authenticated"] is False
    for url in (
        "/affaires",
        "/conversations",
        "/status",
        "/search",
        "/chat",
        "/affaires/b1/file",
    ):
        assert (await client.get(url)).status_code == 401
    assert (
        await client.post("/session", json={"token": "incorrect"})
    ).status_code == 401
    assert (await api_helpers.login(client))["role"] == "admin"
    assert (await client.get("/affaires")).status_code == 200
    cookie = client.cookies.get("ll_session")
    await client.delete("/session")
    assert (
        await client.get(
            "/affaires", headers={"Cookie": "ll_session=" + cookie}
        )
    ).status_code == 401


@pytest.mark.parametrize(("status", "code"), [("ok", 200), ("degraded", 503)])
async def test_head_health_probes(client, monkeypatch, status, code):
    """Les sondes HEAD reprennent les codes de GET sans envoyer de contenu."""
    monkeypatch.setattr(
        runtime, "readiness", mock.AsyncMock(return_value={"status": status})
    )
    health = await client.head("/health")
    assert health.status_code == 200 and not health.content
    ready = await client.head("/health/ready")
    assert ready.status_code == code and not ready.content
    details = await client.get("/health/ready")
    assert details.status_code == code and details.json()["status"] == status


async def test_user_has_read_only_document_access(client):
    assert (await api_helpers.login(client, api_helpers.READER))[
        "role"
    ] == "user"
    assert (await client.get("/affaires")).json()["affaires"][0]["path"] is None
    for method, url in [
        ("POST", "/affaires"),
        ("DELETE", "/affaires/b1"),
        ("PUT", "/affaires/b1/context"),
        ("POST", "/affaires/b1/rescan"),
        ("POST", "/affaires/b1/documents"),
    ]:
        assert (await client.request(method, url)).status_code == 403
    assert (
        await client.get("/affaires/b1/file", params={"rel": "plan.txt"})
    ).text.startswith("Le dossier")
    assert (
        await client.get("/affaires", headers={"Authorization": "Bearer wrong"})
    ).status_code == 401


async def test_shared_reader_can_be_disabled_without_losing_admin_access(
    client, monkeypatch
):
    monkeypatch.setattr(config, "ALLOW_SHARED_READER", False)
    assert (
        await client.post("/session", json={"token": api_helpers.READER})
    ).status_code == 401
    response = await client.get(
        "/affaires", headers={"Authorization": f"Bearer {api_helpers.READER}"}
    )
    assert response.status_code == 401
    assert (await api_helpers.login(client))["role"] == "admin"


async def test_credentials_cannot_be_mixed_or_reflected_in_validation_errors(
    client,
):
    secret = "mot-de-passe-confidentiel"
    data = {
        "token": api_helpers.ADMIN,
        "email": "alice@example.test",
        "password": secret,
    }
    response = await client.post("/session", json=data)
    assert response.status_code == 422
    assert (
        secret not in response.text and api_helpers.ADMIN not in response.text
    )
    await api_helpers.login(client)
    response = await client.post("/admin/users", json={"password": secret})
    assert response.status_code == 422 and secret not in response.text
    response = await client.put("/me/password", json={"password": secret})
    assert response.status_code == 422 and secret not in response.text


async def test_personal_key_is_revoked_without_restart(client):
    key = "personal-key-here"
    path = config.DATA_DIR / "accounts.json"
    accounts.write(
        path,
        {
            "agent": {
                "id": "a1",
                "role": "user",
                "digest": accounts.fingerprint(key),
            }
        },
    )
    assert (await api_helpers.login(client, key))["role"] == "user"
    assert (await client.get("/affaires")).status_code == 200
    accounts.write(path, {})
    assert (await client.get("/affaires")).status_code == 401


async def test_cross_origin_and_rate_limit(client):
    r = await client.post(
        "/session",
        headers={"origin": "https://other.invalid"},
        json={"token": api_helpers.ADMIN},
    )
    assert r.status_code == 403
    for _ in range(15):
        assert (
            await client.post("/session", json={"token": "incorrect"})
        ).status_code == 401
    assert (
        await client.post("/session", json={"token": api_helpers.ADMIN})
    ).status_code == 429


async def test_file_boundaries_and_uploads(client, tmp_path, monkeypatch):
    await api_helpers.login(client)
    root = tmp_path / "corpus" / "urbanisme"
    (tmp_path / "secret.txt").write_text("secret")
    (root / "alias.txt").symlink_to(tmp_path / "secret.txt")
    (root / "local-legal.md").symlink_to(tmp_path / "secret.txt")
    assert (
        await client.put("/affaires/b1/context", json={"content": "abc"})
    ).status_code == 409
    assert (tmp_path / "secret.txt").read_text() == "secret"
    for rel in (
        "alias.txt",
        "../../secret.txt",
        "local-legal.md",
        "/etc/passwd",
    ):
        assert (
            await client.get("/affaires/b1/file", params={"rel": rel})
        ).status_code == 404
    assert list(indexer.scan(str(root))) == ["plan.txt"]
    path = "/affaires/b1/documents"
    for name in (
        "../secret.txt",
        "local-legal.md",
        "secret.js",
        ".secret.txt",
        "bad\\name.txt",
    ):
        result = await client.post(path, files={"file": (name, b"oops")})
        assert result.status_code == 400, (name, result.text)
    result = await client.post(path, files={"file": ("plan.txt", b"autre")})
    assert result.status_code == 409
    monkeypatch.setattr(config, "MAX_UPLOAD_MB", 1)
    assert (
        await client.post(
            path, files={"file": ("large.txt", b"a" * (1024**2 + 1))}
        )
    ).status_code == 413
    assert (
        await client.post(path, files={"file": ("annexe.txt", b"bonjour")})
    ).status_code == 202
    assert [
        row["name"] for row in (await client.get(path)).json()["documents"]
    ] == [
        "annexe.txt",
        "plan.txt",
    ]


async def test_create_base(client, monkeypatch, tmp_path):
    await api_helpers.login(client)

    async def create(name, path):
        return {"name": name, "id": "newbase", "path": path}

    monkeypatch.setattr(affaires, "create_affaire", create)
    for path in ("..", str(tmp_path), "/", "absent"):
        assert (
            await client.post("/affaires", json={"name": "Test", "path": path})
        ).status_code == 400
    assert (
        await client.post("/affaires", json={"name": "Test", "path": "."})
    ).status_code == 409
    response = await client.post(
        "/affaires", json={"name": "Conseil municipal"}
    )
    assert response.status_code == 201
    assert response.json()["path"].startswith(config.INDEX_ROOT)


async def test_status_checks_ollama_and_model_presence(client, monkeypatch):
    monkeypatch.setattr(db, "ping", mock.AsyncMock(return_value=True))
    monkeypatch.setattr(runtime, "models", mock.AsyncMock(return_value=None))
    assert (await client.get("/health/ready")).status_code == 503
    monkeypatch.setattr(config, "apply_profile", lambda profile: None)
    tags = {config.CHAT_MODEL, config.EMBED_MODEL + ":latest"}
    monkeypatch.setattr(runtime, "models", mock.AsyncMock(return_value=tags))
    r = await client.get("/health/ready")
    assert (
        r.status_code == 200
        and r.json()["chat_installed"]
        and "root" not in r.json()
    )
    await api_helpers.login(client)
    assert (await client.get("/status")).json()["root"] == config.INDEX_ROOT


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
    await api_helpers.login(client, key)
    assert (await client.get("/affaires")).json() == {"affaires": []}
    for path_end in ("documents", "context", "file?rel=plan.txt"):
        assert (await client.get("/affaires/b1/" + path_end)).status_code == 404
    for endpoint in ("/chat", "/search"):
        assert (
            await client.post(endpoint, json=api_helpers.QUERY)
        ).status_code == 404
    data["agent"]["bases"] = ["b1"]
    accounts.write(path, data)
    assert (await client.get("/affaires")).status_code == 401
    await api_helpers.login(client, key)
    assert (await client.get("/affaires/b1/documents")).status_code == 200


async def test_replacing_a_directory_by_a_link_does_not_change_permissions(
    client, tmp_path
):
    await api_helpers.login(client, api_helpers.READER)
    original = tmp_path / "corpus" / "urbanisme"
    other = original.with_name("autre")
    original.rename(other)
    original.symlink_to(other, target_is_directory=True)
    assert (await client.get("/affaires")).json() == {"affaires": []}
    assert (
        await client.get("/affaires/b1/file?rel=plan.txt")
    ).status_code == 409
    assert (
        await client.post("/chat", json=api_helpers.QUERY)
    ).status_code == 404


async def test_import_incremental_changes_and_failures(
    client, tmp_path, monkeypatch
):
    folder = tmp_path / "corpus" / "urbanisme"
    (folder / "invalide.pdf").write_bytes(b"corrompu")
    save = mock.AsyncMock()
    remove = mock.AsyncMock()
    monkeypatch.setattr(affaires, "save_index_state", save)
    monkeypatch.setattr(
        indexer, "index_document", mock.AsyncMock(return_value=1)
    )
    monkeypatch.setattr(indexer, "delete_source", remove)
    report = await indexer.reindex_affaire("b1")
    assert report["failed"] == ["invalide.pdf"]
    assert report["added"] == [{"source": "plan.txt", "chunks": 1}]
    state = save.await_args.args[1]
    assert set(state) == {"plan.txt"}
    monkeypatch.setattr(
        affaires, "load_index_state", mock.AsyncMock(return_value=state)
    )
    (folder / "invalide.pdf").unlink()
    report = await indexer.reindex_affaire("b1")
    assert (
        not report["added"] and not report["updated"] and not report["failed"]
    )
    (folder / "plan.txt").unlink()
    report = await indexer.reindex_affaire("b1")
    assert report["removed"] == ["plan.txt"]
    remove.assert_awaited_once_with("b1", "plan.txt")


async def test_personal_account_cli_lifecycle(client, monkeypatch, capsys):
    monkeypatch.setenv("LOCAL_LEGAL_DATA", str(config.DATA_DIR))

    def manage(action, *options):
        monkeypatch.setattr(
            sys, "argv", ["accounts.py", action, "agent.test", *options]
        )
        accounts.main()
        return capsys.readouterr().out.strip().splitlines()

    initial = manage("add", "--base", "b1")[-1]
    await api_helpers.login(client, initial)
    store = app.app.state.sessions
    owner = store.get(client.cookies["ll_session"]).owner
    assert initial not in (config.DATA_DIR / "accounts.json").read_text()
    new_key = manage("rotate")[-1]
    assert (await client.get("/affaires")).status_code == 401
    await api_helpers.login(client, new_key)
    user = store.get(client.cookies["ll_session"])
    assert user.owner == owner and user.allows("b1") and not user.allows("b2")
    manage("remove")
    assert (await client.get("/affaires")).status_code == 401


async def test_session_bootstrap_and_closed_access_on_invalid_configuration(
    client, monkeypatch
):
    assets = []

    class Links(parser.HTMLParser):
        def handle_starttag(self, tag, attributes):
            attrs = dict(attributes)
            if tag in {"img", "script", "link"}:
                assets.append(attrs.get("src") or attrs["href"])

    auth.validate_settings()
    Links().feed((await client.get("/")).text)
    assert assets and all(
        not pathlib.Path(asset).is_absolute() for asset in assets
    )
    for asset in {*assets, "icons.svg"}:
        assert (await client.get("/" + asset)).status_code == 200
    monkeypatch.setattr(config, "ADMIN_TOKEN", "")
    with pytest.raises(RuntimeError):
        auth.validate_settings()
