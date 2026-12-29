"""Parcours HTTP des comptes et droits avec l'annuaire PostgreSQL réel."""

import uuid

import httpx
import pytest

import app
import config
import db
import directory_store

PASSWORD = "Une phrase de passe fictive"
NEW_PASSWORD = "Une autre phrase de passe fictive"


def browser():
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app.app),
        base_url="https://test.local",
    )


@pytest.fixture
async def admin(db_ready, tmp_path, monkeypatch):
    monkeypatch.setattr(config, "ADMIN_TOKEN", uuid.uuid4().hex)
    monkeypatch.setattr(config, "INDEX_ROOT", str(tmp_path.resolve()))
    monkeypatch.setattr(config, "DATA_DIR", tmp_path / "data")
    monkeypatch.setattr(app, "app", app.create_app())
    monkeypatch.setattr(
        app.app.state.jobs, "schedule", lambda *args, **kwargs: None
    )
    label = uuid.uuid4().hex[:12]
    async with browser() as api:
        token = await api.post("/session", json={"token": config.ADMIN_TOKEN})
        assert token.json()["role"] == "admin"
        try:
            yield api, label
        finally:
            # Nettoyer exclusivement les ressources identifiées par le
            # préfixe du test.
            async with db.pool.connection() as conn:
                await conn.execute(
                    "DELETE FROM conversations WHERE owner IN ("
                    "SELECT 'user:' || id FROM directory_users "
                    "WHERE starts_with(email, %s))",
                    (label,),
                )
                await conn.execute(
                    "DELETE FROM directory_users WHERE starts_with(email, %s)",
                    (label,),
                )
                await conn.execute(
                    "DELETE FROM directory_groups WHERE starts_with(name, %s)",
                    (label,),
                )
                await conn.execute(
                    "DELETE FROM affaires WHERE starts_with(name, %s)", (label,)
                )
                await conn.execute(
                    "DELETE FROM directory_events "
                    "WHERE starts_with(target, %s)",
                    (label,),
                )


async def create(api, path, data):
    response = await api.post(path, json=data)
    assert response.status_code == 201
    return response.json()


async def member(api, label, **options):
    data = {
        "name": "Camille Durand",
        "email": label + "@example.test",
        **options,
    }
    row = await create(
        api,
        "/admin/users",
        {**data, "password": PASSWORD, "must_change_password": False},
    )
    return row["id"], data


async def login(client, email, password=PASSWORD):
    response = await client.post(
        "/session", json={"email": email, "password": password}
    )
    assert response.status_code == 200
    assert password not in response.text
    return response.json()


async def visible(client):
    response = await client.get("/affaires")
    assert response.status_code == 200
    return {base["id"] for base in response.json()["affaires"]}


async def test_user_lifecycle_preserves_ownership_but_not_deleted_data(admin):
    api, label = admin
    uid, profile = await member(api, label)
    url = "/admin/users/" + uid
    async with db.pool.connection() as conn:
        await directory_store.init(conn)
        cur = await conn.execute(
            "SELECT password_hash FROM directory_users WHERE id=%s", (uid,)
        )
        digest = (await cur.fetchone())[0]
        assert digest.startswith("$argon2id$") and PASSWORD not in digest

    async with browser() as agent, browser() as other:
        session = await login(agent, " " + profile["email"].upper() + " ")
        assert session["user_id"] == uid
        assert session["email"] == profile["email"]
        assert not session["must_change_password"]
        assert not await visible(agent)
        result = await api.get("/admin/users")
        assert digest not in result.text and PASSWORD not in result.text
        row = next(item for item in result.json()["users"] if item["id"] == uid)
        assert row["last_login_at"] and row["created_at"] and not row["groups"]
        assert row["role"] == "user" and row["active"] and not row["bases"]
        private = (
            await agent.post(
                "/conversations", json={"title": "Projet confidentiel"}
            )
        ).json()
        thread = "/conversations/" + private["id"]
        assert (await api.get(thread)).status_code == 404
        assert (await api.delete(thread)).status_code == 404
        profile.update(
            name="Camille Martin", email=label + "-nouveau@example.test"
        )
        assert (await api.put(url, json=profile)).json()[
            "name"
        ] == "Camille Martin"
        assert (await agent.get(thread)).status_code == 401
        assert (await login(other, profile["email"]))["user_id"] == uid
        assert (await other.get(thread)).json()[
            "title"
        ] == "Projet confidentiel"
        assert (await api.delete(url)).status_code == 200
        assert (await other.get(thread)).status_code == 401
        assert (await api.delete(url)).status_code == 404
        async with db.pool.connection() as conn:
            cur = await conn.execute(
                "SELECT 1 FROM conversations WHERE id = %s", (private["id"],)
            )
            assert not await cur.fetchone()
        fresh, _ = await member(api, label + "-nouveau")
        assert fresh != uid
        await login(agent, profile["email"])
        assert (await agent.get(thread)).status_code == 404


async def test_permissions_direct_groups_all_bases_and_immediate_withdrawal(
    admin,
):
    api, label = admin
    a = (await create(api, "/affaires", {"name": label + "-urbanisme"}))["id"]
    b = (await create(api, "/affaires", {"name": label + "-salles"}))["id"]
    group = {
        "name": label + "-accueil",
        "description": "Équipe d’accueil",
        "bases": [b],
    }
    gid = (await create(api, "/admin/groups", group))["id"]
    uid, profile = await member(api, label, bases=[a], groups=[gid])
    url = "/admin/groups/" + gid
    listed = (await api.get("/admin/groups")).json()["groups"]
    assert next(item for item in listed if item["id"] == gid)["members"] == [
        uid
    ]
    async with browser() as agent:
        await login(agent, profile["email"])
        assert await visible(agent) == {a, b}
        conversation = await agent.post(
            "/conversations", json={"grounding": [a, b]}
        )
        assert conversation.status_code == 200
        thread = "/conversations/" + conversation.json()["id"]
        assert (await agent.get(thread)).status_code == 200

        assert (
            await api.put(url, json={**group, "members": []})
        ).status_code == 200
        assert await visible(agent) == {a}
        assert (await agent.get(thread)).status_code == 404
        assert (await agent.get("/conversations")).json()["conversations"] == []
        assert (await agent.get(f"/affaires/{b}/documents")).status_code == 404
        assert (
            await agent.get(f"/affaires/{b}/file?rel=note.txt")
        ).status_code == 404
        for path in ("/search", "/chat"):
            response = await agent.post(
                path, json={"message": "Demande de salle", "affaires": [a, b]}
            )
            assert response.status_code == 404
        assert (
            await agent.post("/conversations", json={"grounding": [b]})
        ).status_code == 404

        all_group = {
            "name": label + "-direction",
            "members": [uid],
            "all_bases": True,
        }
        second = (await create(api, "/admin/groups", all_group))["id"]
        c = (await create(api, "/affaires", {"name": label + "-futur"}))["id"]
        assert {a, b, c} <= await visible(agent)
        assert (await agent.get(thread)).status_code == 200
        assert (
            await api.put(
                url, json={**group, "members": [uid], "bases": [c, c]}
            )
        ).json()["bases"] == [c]
        assert (await api.delete("/admin/groups/" + second)).status_code == 200
        assert await visible(agent) == {a, c}
        assert (await api.delete(f"/affaires/{c}")).status_code == 200
        assert await visible(agent) == {a}
        assert (await api.delete(url)).status_code == 200
        assert (await api.delete(url)).status_code == 404
        assert (
            await api.put(
                "/admin/users/" + uid,
                json={**profile, "groups": [], "all_bases": True},
            )
        ).status_code == 200
        assert {a, b} <= await visible(agent)


async def test_admin_only_and_self_protection(admin):
    api, label = admin
    uid, profile = await member(api, label)
    url = "/admin/users/" + uid
    async with browser() as agent:
        assert (await agent.get("/admin/users")).status_code == 401
        await login(agent, profile["email"])
        for path in ("/admin/users", "/admin/groups", "/admin/audit"):
            assert (await agent.get(path)).status_code == 403
        assert (
            await agent.post("/admin/groups", json={"name": label})
        ).status_code == 403
        assert (await agent.post(url + "/revoke")).status_code == 403
        assert (await agent.delete(url)).status_code == 403
        profile["role"] = "admin"
        assert (await agent.put(url, json=profile)).status_code == 403
        assert (await api.put(url, json=profile)).status_code == 200
        assert (await agent.get("/affaires")).status_code == 401
        assert (await login(agent, profile["email"]))["role"] == "admin"
        assert (await agent.get("/admin/users")).status_code == 200
        assert (
            await agent.put(url, json={**profile, "active": False})
        ).status_code == 409
        assert (
            await agent.put(url, json={**profile, "role": "user"})
        ).status_code == 409
        assert (
            await agent.post(url + "/password", json={"password": NEW_PASSWORD})
        ).status_code == 409
        assert (await agent.delete(url)).status_code == 409
        assert (
            await agent.put(url, json={**profile, "name": "A. Martin"})
        ).status_code == 200
        assert (
            await api.put(url, json={**profile, "role": "user"})
        ).status_code == 200
        assert (await agent.get("/admin/users")).status_code == 401


async def test_disable_reset_mandatory_password_change_and_revoke(admin):
    api, label = admin
    uid, profile = await member(api, label)
    url = "/admin/users/" + uid
    email = profile["email"]
    async with browser() as agent, browser() as other:
        await login(agent, email)
        await login(other, email)
        assert (await api.post(url + "/revoke")).status_code == 200
        for client in (agent, other):
            assert not (await client.get("/session")).json()["authenticated"]
        await login(agent, email)
        assert (
            await api.put(url, json={**profile, "active": False})
        ).status_code == 200
        assert (await agent.get("/conversations")).status_code == 401

        disabled = await agent.post(
            "/session", json={"email": email, "password": PASSWORD}
        )
        unknown = await agent.post(
            "/session",
            json={"email": "inconnu@example.test", "password": PASSWORD},
        )
        assert disabled.status_code == unknown.status_code == 401
        assert disabled.json() == unknown.json()
        assert (await api.put(url, json=profile)).status_code == 200
        await login(agent, email)
        assert (
            await api.post(url + "/password", json={"password": NEW_PASSWORD})
        ).status_code == 200
        assert (await agent.get("/conversations")).status_code == 401
        old = await agent.post(
            "/session", json={"email": email, "password": PASSWORD}
        )
        assert old.status_code == 401 and old.json() == unknown.json()
        assert (await login(agent, email, NEW_PASSWORD))["must_change_password"]
        assert (await agent.get("/affaires")).status_code == 403
        assert (await agent.post("/conversations", json={})).status_code == 403

        change = {
            "current_password": NEW_PASSWORD,
            "password": "Une troisième phrase de passe",
        }
        assert (await api.put("/me/password", json=change)).status_code == 403
        wrong = await agent.put(
            "/me/password", json={**change, "current_password": PASSWORD}
        )
        assert wrong.status_code == 400
        same = await agent.put(
            "/me/password", json={**change, "password": NEW_PASSWORD}
        )
        assert same.status_code == 400
        assert (await agent.put("/me/password", json=change)).status_code == 200
        assert (await agent.get("/affaires")).status_code == 401
        assert not (await login(agent, email, change["password"]))[
            "must_change_password"
        ]
        assert (await agent.get("/affaires")).status_code == 200
        audit = await api.get("/admin/audit")
        assert not any(
            secret in audit.text
            for secret in (
                PASSWORD,
                NEW_PASSWORD,
                change["password"],
                "$argon2",
            )
        )
        events = [
            event
            for event in audit.json()["events"]
            if event["target"] == email
        ]
        assert events[0]["actor"] == email and events[0]["created_at"]
        assert any(event["action"] == "Sessions révoquées" for event in events)


async def test_invalid_profiles_duplicate_names_and_atomicity(admin):
    api, label = admin
    uid, profile = await member(api, label)
    group = {"name": label + "-projet", "members": [uid]}
    gid = (await create(api, "/admin/groups", group))["id"]
    bad_group = {
        **group,
        "name": label + "-modification",
        "members": ["absent"],
    }
    result = await api.put("/admin/groups/" + gid, json=bad_group)
    assert result.status_code == 400
    assert (
        await api.post("/admin/groups", json={"name": group["name"].upper()})
    ).status_code == 409
    listed = (await api.get("/admin/groups")).json()["groups"]
    row = next(item for item in listed if item["id"] == gid)
    assert row["name"] == group["name"] and row["members"] == [uid]

    data = {**profile, "password": PASSWORD}
    duplicate = await api.post(
        "/admin/users", json={**data, "email": profile["email"].upper()}
    )
    assert duplicate.status_code == 409
    for invalid in (
        {"email": "incorrect"},
        {"password": "trop court"},
        {"password": " " * 15},
        {"role": "autre"},
    ):
        result = await api.post("/admin/users", json={**data, **invalid})
        assert result.status_code in {400, 422}
        assert PASSWORD not in result.text and "trop court" not in result.text
    url = "/admin/users/" + uid
    bad = await api.put(
        url, json={**profile, "name": "Erreur", "bases": ["absente"]}
    )
    assert bad.status_code == 400
    result = await api.put(url, json=data)
    assert result.status_code == 422 and PASSWORD not in result.text
    rows = (await api.get("/admin/users")).json()["users"]
    row = next(item for item in rows if item["id"] == uid)
    assert row["name"] == profile["name"] and row["groups"] == [gid]
    assert bad_group["name"] not in (await api.get("/admin/audit")).text
