"""Tests for the local-legal-ref connector.

local-legal-ref is stubbed — these tests run without the service. What matters:
the citation label (especially the temporal axis for articles, which is the
whole legal point), the <b> highlight cleanup, and graceful degradation when the
service is down (an unreachable référentiel must never surface an error).
"""

import datetime as dt

import config
import httpx
import legalref


def test_article_citation_includes_the_temporal_axis():
    hit = {
        "kind": "article",
        "titre": "Code civil — article 1240",
        "fond": "LEGI",
        "extrait": "Tout fait quelconque de l'homme…",
        "ref": {
            "num": "1240",
            "code": "Code civil",
            "etat": "VIGUEUR",
            "date_debut": "2016-10-01",
            "date_fin": None,
        },
    }
    # C'est précisément ce qui distingue l'art. 1382 (ancien) de 1240 (actuel).
    assert legalref._cite(hit) == "Code civil, art. 1240 · vigueur depuis 2016-10-01"


def test_article_without_state_falls_back_to_en_vigueur_au():
    hit = {"kind": "article", "ref": {"num": "9", "code": "Code civil", "date_debut": "1970-07-17"}}
    assert legalref._cite(hit) == "Code civil, art. 9 · en vigueur au 1970-07-17"


def test_decision_citation():
    hit = {
        "kind": "decision",
        "titre": "Cass. crim.",
        "ref": {
            "juridiction": "Cour de cassation",
            "num_affaire": "10-82.902",
            "ecli": "ECLI:FR:CCASS:2011:...",
            "date": "2011-04-06",
        },
    }
    assert legalref._cite(hit) == "Cour de cassation · 10-82.902 (2011-04-06)"


def test_vector_mode_poor_ref_falls_back_to_titre():
    """En mode vector, local-legal-ref ne renvoie que source_type dans ref."""
    hit = {
        "kind": "article",
        "titre": "Code pénal — article 111-1",
        "ref": {"source_type": "article_version"},
    }
    assert legalref._cite(hit) == "Code pénal — article 111-1"


def test_citation_last_resort_uses_fond():
    hit = {"kind": "decision", "titre": None, "fond": "CETAT", "ref": {}}
    assert legalref._cite(hit) == "Légifrance (CETAT)"


async def test_search_cleans_highlight_markup_and_builds_passages(monkeypatch):
    payload = {
        "hits": [
            {
                "kind": "article",
                "extrait": "le droit de <b>garder</b> le silence",
                "score": 0.8,
                "ref": {
                    "num": "63-1",
                    "code": "Code de procédure pénale",
                    "etat": "VIGUEUR",
                    "date_debut": "2011-04-14",
                },
            },
        ]
    }

    class _Resp:
        def raise_for_status(self):
            pass

        def json(self):
            return payload

    class _Client:
        def __init__(self, **kw):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *e):
            return False

        async def get(self, url, params):
            return _Resp()

    monkeypatch.setattr(httpx, "AsyncClient", _Client)
    out = await legalref.search("droit au silence")
    assert len(out) == 1
    assert out[0]["text"] == "le droit de garder le silence"  # <b> retiré
    assert out[0]["source"] == "Code de procédure pénale, art. 63-1 · vigueur depuis 2011-04-14"


async def test_search_returns_empty_when_service_is_down(monkeypatch):
    """Service arrêté → [] et pas d'exception (dégradation gracieuse)."""

    class _Client:
        def __init__(self, **kw):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *e):
            return False

        async def get(self, url, params):
            raise httpx.ConnectError("connection refused")

    monkeypatch.setattr(httpx, "AsyncClient", _Client)
    assert await legalref.search("n'importe quoi") == []


async def test_search_sends_mode_and_configured_limit(monkeypatch):
    captured = {}
    monkeypatch.setattr(httpx, "AsyncClient", _capture_client(captured))
    monkeypatch.setattr(config, "LEGALREF_LIMIT", 7)
    await legalref.search("test")
    assert captured["url"].endswith("/search")
    assert captured["params"] == {
        "q": "test",
        "mode": "hybrid",
        "limit": 7,
        "date": dt.date.today().isoformat(),
    }


def _capture_client(captured):
    class _Resp:
        def raise_for_status(self):
            pass

        def json(self):
            return {"hits": []}

    class _Client:
        def __init__(self, **kw):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *e):
            return False

        async def get(self, url, params):
            captured["url"] = url
            captured["params"] = params
            return _Resp()

    return _Client


async def test_scoping_by_code_targets_articles(monkeypatch):
    """Cibler un code → on restreint aux articles de ce code."""
    captured = {}
    monkeypatch.setattr(httpx, "AsyncClient", _capture_client(captured))
    await legalref.search("faute", code="Code civil")
    assert captured["params"]["code"] == "Code civil"
    assert captured["params"]["type"] == "article"
    assert "fond" not in captured["params"]


async def test_scoping_by_fond_targets_decisions(monkeypatch):
    """Cibler une juridiction → on restreint aux décisions de ce fonds."""
    captured = {}
    monkeypatch.setattr(httpx, "AsyncClient", _capture_client(captured))
    await legalref.search("responsabilité", fond="CASS")
    assert captured["params"]["fond"] == "CASS"
    assert captured["params"]["type"] == "decision"
    assert "code" not in captured["params"]


async def test_code_takes_precedence_over_fond(monkeypatch):
    """Si les deux sont fournis, le code (plus précis) gagne."""
    captured = {}
    monkeypatch.setattr(httpx, "AsyncClient", _capture_client(captured))
    await legalref.search("q", fond="CASS", code="Code pénal")
    assert captured["params"]["code"] == "Code pénal"
    assert "fond" not in captured["params"]


async def test_search_is_always_hybrid(monkeypatch):
    """L'hybride n'est plus conditionnel. Le garde-fou a été déplacé de la
    RECHERCHE vers la SÉLECTION : `list_bases()` ne propose que des bases
    entièrement vectorisées, donc l'index partiel n'est jamais interrogé.

    Le mode qui se devinait à l'exécution lisait la couverture GLOBALE du
    référentiel — un seuil hors d'atteinte : cinq codes complets ne portent la
    moyenne, tous fonds confondus, qu'à 1,8 %. L'hybride ne se serait jamais
    déclenché, même sur un code entièrement prêt.
    """
    for scope in ({}, {"code": "Code civil"}, {"fond": "CASS"}):
        captured = {}
        monkeypatch.setattr(httpx, "AsyncClient", _capture_client(captured))
        await legalref.search("droit au silence", **scope)
        assert captured["params"]["mode"] == "hybrid"


async def test_search_is_pinned_to_the_law_in_force_today(monkeypatch):
    """Sans filtre de date, le corpus DILA rend aussi le droit PAS ENCORE en vigueur.

    Mesuré sur « droit au silence » au Code de procédure pénale : les trois premiers
    extraits venaient de la recodification de novembre 2025, applicable au
    1er janvier 2029. Pertinents sur le fond, faux en droit — et rien dans le texte
    de l'extrait ne le signale au modèle.
    """
    captured = {}
    monkeypatch.setattr(httpx, "AsyncClient", _capture_client(captured))
    await legalref.search("droit au silence", code="Code de procédure pénale")
    assert captured["params"]["date"] == dt.date.today().isoformat()


async def test_an_explicit_date_wins_over_today(monkeypatch):
    """L'état du droit à la date des FAITS est un besoin métier courant : le défaut
    ne doit pas empêcher de remonter le temps."""
    captured = {}
    monkeypatch.setattr(httpx, "AsyncClient", _capture_client(captured))
    await legalref.search("garde à vue", code="Code de procédure pénale", at_date="2010-06-01")
    assert captured["params"]["date"] == "2010-06-01"


async def test_only_fully_indexed_bases_are_offered(monkeypatch):
    """Le catalogue est demandé avec `complet=true`. C'est ce paramètre qui rend
    l'hybride inconditionnel sûr : un avocat ne peut pas cocher un code à moitié
    indexé, donc aucune recherche ne s'appuie sur un index partiel."""
    captured = {}
    monkeypatch.setattr(httpx, "AsyncClient", _capture_client(captured))
    await legalref.list_bases()
    assert captured["url"].endswith("/bases")
    assert captured["params"] == {"complet": "true"}


async def test_list_bases_returns_empty_when_service_is_down(monkeypatch):
    class _Client:
        def __init__(self, **kw):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *e):
            return False

        async def get(self, url):
            raise httpx.ConnectError("refused")

    monkeypatch.setattr(httpx, "AsyncClient", _Client)
    assert await legalref.list_bases() == {"jurisprudence": [], "codes": []}
