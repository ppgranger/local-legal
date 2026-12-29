"""Publication des copies sans réseau, sans pilote SQL et sans modèle."""

import contextlib
from collections.abc import AsyncIterator
from unittest import mock

import pytest

import config
import site_html
import site_store
import sitecrawl
import siteindex

_ROOT = "https://example.org/"
_BASE = "salles"
_PAGE = {"url": _ROOT, "title": "Accueil", "text": "Démarches"}
_NEW = {"url": _ROOT + "aide", "title": "Aide", "text": "Horaires"}


class _Catalog:
    """Observe les limites des transactions sans dépendre de PostgreSQL."""

    def __init__(self, *, initial: bool) -> None:
        self.initial = initial
        self.commits: list[list[str]] = []
        self.pending: list[str] | None = None

    async def inventory(self, aid: str) -> dict[str, str | None]:
        assert aid == _BASE
        return (
            {}
            if self.initial
            else {
                _ROOT: site_store.fingerprint(site_store.normalized(_PAGE)),
                _ROOT + "ancien": "ancienne empreinte",
            }
        )

    async def first_copy(self, aid: str) -> bool:
        assert aid == _BASE
        return self.initial

    @contextlib.asynccontextmanager
    async def transaction(self, aid: str) -> AsyncIterator["_Catalog"]:
        assert aid == _BASE
        assert self.pending is None
        self.pending = []
        try:
            yield self
            self.commits.append(self.pending)
        finally:
            self.pending = None

    async def read(self, url: str) -> site_html.Document:
        assert self.pending is not None
        return {**_PAGE, "url": url}

    async def write(self, page: site_html.Document) -> int:
        assert self.pending is not None
        self.pending.append(page["url"])
        return 2

    async def publish(self, removed: list[str]) -> None:
        assert self.pending is not None
        self.pending.extend("-" + url for url in removed)
        self.pending.append("publication")


@pytest.mark.parametrize("initial", [True, False])
async def test_publication_boundaries(
    monkeypatch: pytest.MonkeyPatch, initial: bool
) -> None:
    """Vérifie les écritures progressives et la mise à jour atomique."""
    catalog = _Catalog(initial=initial)

    async def pages(url: str) -> AsyncIterator[site_html.Document]:
        assert url == _ROOT
        yield _PAGE
        assert catalog.pending is None
        assert catalog.commits == ([[_ROOT]] if initial else [])
        yield _NEW
        yield _NEW
        assert catalog.pending is None

    monkeypatch.setattr(config, "WEB_SITES_ENABLED", True)
    monkeypatch.setattr(sitecrawl, "iter_site_pages", pages)
    result = await siteindex.sync(
        _BASE,
        _ROOT,
        refresh=True,
        force=False,
        status=mock.Mock(),
        store=catalog,
    )
    if initial:
        assert catalog.commits == [[_ROOT], [_NEW["url"]], ["publication"]]
        assert result["removed"] == []
    else:
        assert catalog.commits == [
            [_NEW["url"], "-" + _ROOT + "ancien", "publication"]
        ]
        assert result["removed"] == [_ROOT + "ancien"]
    assert result["updated"] == []
    assert result["added"].count({"source": _NEW["url"], "chunks": 2}) == 1


async def test_partial_refresh_keeps_the_last_copy(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Préserve toute la copie précédente quand le parcours est incomplet."""
    catalog = _Catalog(initial=False)

    async def interrupted(url: str) -> AsyncIterator[site_html.Document]:
        yield _NEW
        raise sitecrawl.SiteError("Lecture interrompue.")

    monkeypatch.setattr(config, "WEB_SITES_ENABLED", True)
    monkeypatch.setattr(sitecrawl, "iter_site_pages", interrupted)
    with pytest.raises(sitecrawl.SiteError, match="interrompue"):
        await siteindex.sync(
            _BASE,
            _ROOT,
            refresh=True,
            force=False,
            status=mock.Mock(),
            store=catalog,
        )
    assert catalog.commits == []
    assert catalog.pending is None


async def test_local_rebuild_never_publishes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """La réindexation locale ne valide pas une nouvelle date de collecte."""
    catalog = _Catalog(initial=False)
    read = mock.Mock(side_effect=AssertionError("Collecte réseau interdite"))
    monkeypatch.setattr(sitecrawl, "iter_site_pages", read)
    result = await siteindex.sync(
        _BASE,
        _ROOT,
        refresh=False,
        force=True,
        status=mock.Mock(),
        store=catalog,
    )
    assert catalog.commits == [[_ROOT], [_ROOT + "ancien"]]
    assert len(result["updated"]) == 2
    read.assert_not_called()
