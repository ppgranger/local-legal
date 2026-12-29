"""Vérifie le site statique sous le chemin du dépôt, sans réseau ni modèle."""

import pathlib

import pytest
from playwright import sync_api

from demo import build

SITE = "https://example.test/local-legal/"


@pytest.mark.parametrize("width", [390, 1280])
def test_visit(tmp_path: pathlib.Path, width: int) -> None:
    """Vérifie les trois profils, les fichiers fictifs et la remise à zéro."""
    build.build(tmp_path)
    assert not (tmp_path / "api.js").exists()
    blocked = []
    errors = []

    def serve(route: sync_api.Route) -> None:
        url = route.request.url
        name = url.removeprefix(SITE).split("#", 1)[0] or "index.html"
        if (
            url.startswith(SITE)
            and "/" not in name
            and route.request.method == "GET"
            and (tmp_path / name).is_file()
        ):
            route.fulfill(path=tmp_path / name)
        else:
            blocked.append(url)
            route.abort()

    with sync_api.sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page(viewport={"width": width, "height": 844})
        page.set_default_timeout(5000)
        page.route("**/*", serve)
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.on("requestfailed", lambda req: blocked.append(req.url))
        expect = sync_api.expect
        page.goto(SITE)
        expect(page.locator("#thread")).to_contain_text("80 places")
        assert page.evaluate(
            "document.documentElement.scrollWidth <= innerWidth"
        )
        page.locator(".sources summary").click()
        with page.expect_download() as download:
            page.locator(".sources a").first.click()
        assert download.value.suggested_filename == "reservation_salles.md"
        page.locator("#input").fill("Quelles pièces joindre ?")
        page.locator("#send").click()
        expect(page.locator("#thread")).to_contain_text("Formulaire signé")
        page.locator("#demo-guide").click()
        page.locator("[data-tour=documents]").click()
        expect(page.locator("#personal-list")).to_contain_text("Suivi")
        page.locator("[data-personal=ask]").first.click()
        page.locator("#summarize-attachment").click()
        page.locator("#send").click()
        expect(page.locator("#thread")).to_contain_text("65 participants")
        page.locator("#attach").click()
        page.locator("#demo-sample .btn").first.click()
        expect(page.locator("#attachment-name")).to_have_text(
            "note-accueil.txt"
        )

        selector = page.locator("#demo-profile")
        selector.select_option("lina")
        expect(page.locator("#list .base")).to_have_count(1)
        selector.select_option("alice")
        page.locator("#admin [data-section=groups]").click()
        page.locator("[data-edit=technique]").click()
        page.locator("input[name=members][value=lina]").check()
        page.locator("#directory-form [type=submit]").click()
        expect(page.locator("#dialog")).to_be_hidden()
        selector.select_option("lina")
        expect(page.locator("#list .base")).to_have_count(2)
        page.locator("#demo-reset").click()
        expect(page.locator("#thread")).to_contain_text("80 places")
        selector.select_option("lina")
        expect(page.locator("#list .base")).to_have_count(1)
        assert not errors
        assert not blocked
        browser.close()
