"""Vérifie les sessions avec une horloge contrôlée et deux instances ASGI."""

from unittest import mock

import httpx
import pytest

import app
import config
import sessions


def test_replacement_and_expiration() -> None:
    clock = mock.Mock(return_value=100.0)
    store = sessions.Store(clock)
    agent = sessions.Identity("user", "agent-1", "")
    first = store.replace("", agent)
    second = store.replace(first, agent)
    assert first != second
    assert store.get(first) is None
    clock.return_value += sessions.TTL - 1
    assert store.get(second) is agent
    clock.return_value += 1
    assert store.get(second) is None


def test_attempt_limit_uses_a_sliding_window_per_host() -> None:
    clock = mock.Mock(return_value=0.0)
    attempts = sessions.LoginAttempts(clock)
    started = attempts.reserve("a")
    assert started is not None
    for _ in range(14):
        assert attempts.reserve("a") is not None
    assert attempts.reserve("a") is None
    assert attempts.reserve("b") is not None
    attempts.success("a", started)
    clock.return_value = 59.0
    assert attempts.reserve("a") == 59.0
    assert attempts.reserve("a") is None
    clock.return_value = 60.0
    for _ in range(14):
        assert attempts.reserve("a") == 60.0
    assert attempts.reserve("a") is None


async def test_two_instances_share_neither_sessions_nor_jobs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    key = "a" * 43
    monkeypatch.setattr(config, "ADMIN_TOKEN", key)
    first, second = app.create_app(), app.create_app()
    assert first.state.jobs is not second.state.jobs
    async with (
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=first), base_url="https://test"
        ) as origin,
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=second), base_url="https://test"
        ) as other,
    ):
        result = await origin.post("/session", json={"token": key})
        assert result.json()["authenticated"]
        other.cookies.update(origin.cookies)
        assert not (await other.get("/session")).json()["authenticated"]
        assert (await origin.get("/session")).json()["authenticated"]
