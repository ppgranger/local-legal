"""Vérifier l’import HTTPS sans requête réseau ni résolution DNS réelle."""

import asyncio
import contextlib
import gzip
import socket
from unittest import mock

import httpx
import pytest

import sitecrawl

ROOT = "https://bureau.example.org"


@pytest.fixture
def site(monkeypatch):
    requests, lookups = [], []
    addresses = ["93.184.216.34"]
    pages = {"/robots.txt": httpx.Response(404)}

    def resolve(host, port, family, kind):
        lookups.append((host, port))
        return [
            (socket.AF_INET, socket.SOCK_STREAM, 0, "", (ip, port))
            for ip in addresses
        ]

    async def serve(request):
        requests.append(request)
        value = pages[request.url.path]
        if isinstance(value, Exception):
            raise value
        if value is None:
            await asyncio.sleep(10)
        if isinstance(value, httpx.Response):
            return value
        mime = (
            "text/plain" if request.url.path == "/robots.txt" else "text/html"
        )
        return httpx.Response(200, text=value, headers={"content-type": mime})

    client = httpx.AsyncClient

    def factory(**kwargs):
        assert kwargs["verify"] is True
        assert kwargs["trust_env"] is kwargs["follow_redirects"] is False
        return client(transport=httpx.MockTransport(serve), **kwargs)

    monkeypatch.setattr(socket, "getaddrinfo", resolve)
    monkeypatch.setattr(httpx, "AsyncClient", factory)
    return pages, requests, lookups, addresses


def test_normalization_before_any_network_calls(site):
    assert (
        sitecrawl.normalize_url("HTTPS://BUREAU.example.org:443") == ROOT + "/"
    )
    assert sitecrawl.normalize_url(ROOT + "/école/") == ROOT + "/%C3%A9cole/"
    for bad in (
        "http://example.org/",
        "https://10.1.1.1",
        "https://[::1]",
        "https://localhost",
        "https://host.docker.internal",
        "https://example.org:8080/",
        "https://me@example.org",
        ROOT + "/?q=x",
        ROOT + "#page",
        ROOT + "/../dir",
        ROOT + "/%2E%2e/",
        ROOT + "/%252e%252e",
        ROOT + "/%2f",
        ROOT + "/%5c",
        ROOT + "/%00",
        ROOT + "/foo\nbar",
        ROOT + "//other",
        ROOT + "/%ZZ",
        ROOT + "/" + "a" * 2048,
    ):
        with pytest.raises(ValueError):
            sitecrawl.normalize_url(bad)
    assert not site[2]


def test_breadth_first_path_scope_and_tls_identity(site):
    pages, requests, lookups, _ = site
    pages.update(
        {
            "/docs/": (
                "\n"
                "            <title>Le &amp; la</title><style>style"
                "</style><script>alert()</script>\n"
                '            <form><a href="/docs/private">privé</a>'
                "</form>\n"
                "            <p>Un <b>guide</b></p>\n"
                '            <a href="a#haut">A</a><a href="b">B</a>'
                '<a href="a">bis</a>\n'
                '            <a href="../sortie"></a><a href="/docs2/">'
                '</a><a href="%2e%2e/private"></a>\n'
                '            <a href="//other.example.org/docs/c"></a>'
                '<a href="?q=secret"></a>\n'
                '            <a rel="nofollow" href="ignore"></a>'
                '<a href="javascript:alert()"></a>'
            ),
            "/docs/a": '<a href="c">C</a>',
            "/docs/b": '<a href="/docs/a">A</a>',
            "/docs/c": "Page C",
        }
    )
    result = sitecrawl.crawl(ROOT + "/docs/")
    assert lookups == [("bureau.example.org", 443)]
    assert [r.url.path for r in requests] == [
        "/robots.txt",
        "/docs/",
        "/docs/a",
        "/docs/b",
        "/docs/c",
    ]
    for request in requests:
        assert request.url.host == "93.184.216.34"
        assert (
            request.headers["Host"]
            == request.extensions["sni_hostname"]
            == "bureau.example.org"
        )
    assert result[0] == {
        "url": ROOT + "/docs/",
        "title": "Le & la",
        "text": "Un guide A B bis",
    }
    assert len(result) == 4


@pytest.mark.parametrize(
    "private",
    [
        "127.0.0.1",
        "169.254.169.254",
        "10.0.0.1",
        "::1",
        "fd00::7",
        "::ffff:127.0.0.1",
    ],
)
def test_mixed_dns_rejected_before_connection(site, private):
    site[3].append(private)
    with pytest.raises(sitecrawl.SiteError, match="publiques"):
        sitecrawl.crawl(ROOT)
    assert not site[1]


def test_robots_and_meta_rules(site):
    pages, requests, _, _ = site
    pages["/robots.txt"] = "User-agent: *\nDisallow: /prive/"
    with pytest.raises(sitecrawl.SiteError, match="robots.txt"):
        sitecrawl.crawl(ROOT + "/prive/")
    assert len(requests) == 1
    pages["/"] = '<a href="prive/x">Privé</a><a href="/archive">Archive</a>'
    pages["/archive"] = (
        '<meta name="robots" content="none"><a href="inscrit">Lien</a>'
    )
    assert len(sitecrawl.crawl(ROOT)) == 1
    assert requests[-1].url.path == "/archive"


async def test_preview_uses_main_content_but_follows_public_menu_links(site):
    pages, requests, _, _ = site
    pages["/robots.txt"] = (
        "User-agent: *\r\nDisallow: /?\r\nDisallow: /search\r\n"
    )
    menu = (
        '<nav><a href="/salles/">Réserver</a><a href="/search">Recherche</a>'
        '<a href="/?s=test">Recherche</a>'
        '<a href="//other.example.org">Autre</a></nav>'
    )
    pages["/"] = menu + "<main>Accueil</main>"
    pages["/salles/"] = (
        "<title>Les salles</title>"
        + menu
        + "<main>Procédure <form>Nom</form></main>"
    )
    result = await sitecrawl.read_pages(ROOT, preview=True)
    assert [r.url.path for r in requests] == ["/robots.txt", "/", "/salles/"]
    assert [p["text"] for p in result] == ["Accueil", "Procédure"]
    assert result[1]["title"] == "Les salles"
    pages["/robots.txt"] = "User-agent: *\nDisallow: /"
    with pytest.raises(sitecrawl.SiteError, match="robots.txt"):
        await sitecrawl.read_pages(ROOT, preview=True)


async def test_preview_prioritizes_procedures_and_new_children(
    site,
):
    pages, requests, _, _ = site
    pages["/robots.txt"] = (
        "User-agent: *\nDisallow: /services/demander-un-acte/"
    )
    paths = [f"/services/page-{i}/" for i in range(510)]
    pages.update(
        {path: f"<main>Contenu {i}</main>" for i, path in enumerate(paths)}
    )
    room = "/services/reserver-une-salle/"
    family = "/services/petite-enfance/"
    register = family + "inscription-en-creche/"
    pages["/services/"] = (
        "<main>Accueil</main><nav>"
        + "".join(f'<a href="{path}">Page</a>' for path in paths)
        + '<a href="/services/actualites/demander-un-billet/">Actualité</a>'
        + '<a href="/services/demander-un-acte/">Interdit</a>'
        + '<a href="/services/inscription-en-ligne/" '
        'rel="nofollow">Inscription</a>'
        + '<a href="/services/formulaire-de-demande.PDF">PDF</a>'
        + '<a href="/services/reserver-un-livre/?id=123">Livre</a>'
        + '<a href="/obtenir-un-acte/">Hors périmètre</a>'
        + '<a href="https://other.example.org/services/inscriptions/">'
        "Extérieur</a>"
        + f'<a href="{family}">Familles</a><a href="{room}">Salles</a></nav>'
    )
    pages[room] = "<main>Réserver</main>"
    pages[family] = f'<main>Familles<a href="{register}">Inscription</a></main>'
    pages[register] = "<main>Crèche</main>"
    start = ROOT + "/services/"
    assert len(await sitecrawl.read_pages(start, preview=True)) == 30
    visits = [r.url.path for r in requests]
    assert visits == [
        "/robots.txt",
        "/services/",
        room,
        family,
        register,
        *paths[:26],
    ]
    requests.clear()
    assert len(await sitecrawl.read_pages(start)) == 30
    assert [r.url.path for r in requests] == [
        "/robots.txt",
        "/services/",
        *paths[:29],
    ]


@pytest.mark.parametrize(
    ("controls", "visibility"),
    [
        ("", ""),
        (
            'aria-controls="panel-1"',
            'id="panel-1" aria-hidden="true" style="display:none"',
        ),
    ],
)
async def test_preview_reads_sections_and_links_without_downloading_files(
    site, controls, visibility
):
    pages, requests, _, _ = site
    pdf = (
        "/app/uploads/2026/12/"
        "Formulaire-de-demande-de-pre-inscription-en-creche.pdf"
    )
    pages["/enfance/"] = (
        "\n"
        "        <main><h1>Inscription en crèche</h1>\n"
        '        <div class="click-and-roll js-click-and-roll">\n'
        '          <h2><button class="click-and-roll__toggle" '
        f"{controls}>Les modalités d’inscription</button></h2>\n"
        '          <div class="click-and-roll__block '
        f'js-click-and-roll-block" {visibility}>\n'
        '            <div class="rte">\n'
        "              <p>Pour transmettre la demande</p>\n"
        "              <ul><li>Par courriel : "
        '<a href="mailto:creche@example.org">creche@example.org'
        "</a></li>\n"
        "                  <li>Par téléphone : "
        '<a href="tel:0102030405">01 02 03 04 05</a></li>\n'
        "                  <li hidden>Confidentiel</li></ul>\n"
        "            </div>\n"
        '            <ul class="telecharger__list"><li>'
        '<div class="telecharger-item">\n'
        '              <div class="telecharger-item__descr">\n'
        '                <a href="/app/guide.pdf">'
        "Pré-inscription en crèche</a>\n"
        '                <a href="/app/123.pdf">Fiche de '
        "préinscription</a>\n"
        '                <a class="btn is-small '
        f'telecharger-item__link" href="{ROOT}{pdf}">Télécharger'
        "</a>\n"
        "              </div></div></li></ul>\n"
        "          </div>\n"
        "        </div>\n"
        '        <div aria-hidden="true" id="panel-2">'
        "Confidentiel</div>\n"
        "        </main>"
    )
    [page] = await sitecrawl.read_pages(ROOT + "/enfance/", preview=True)
    assert page["document_url"] == ROOT + pdf
    assert (
        "Par courriel : creche@example.org\nPar téléphone : 01 02 03 04 05"
        in page["text"]
    )
    assert "Confidentiel" not in page["text"]
    assert "Télécharger" not in page["text"]
    assert [r.url.path for r in requests] == ["/robots.txt", "/enfance/"]
    [imported] = await sitecrawl.read_pages(ROOT + "/enfance/")
    assert "document_url" not in imported


async def test_preview_detects_a_visible_registration_label_on_a_generic_pdf(
    site,
):
    site[0]["/"] = (
        "\n"
        "        <article>Crèche\n"
        '        <a href="/doc/42.PDF">'
        "<span>Fiche de pré-inscription</span></a>\n"
        "        </article>"
    )
    [page] = await sitecrawl.read_pages(ROOT, preview=True)
    assert page["document_url"] == ROOT + "/doc/42.PDF"


@pytest.mark.parametrize(
    "html",
    [
        '<form><a href="/pre-inscription.pdf">Document</a></form>',
        '<div hidden><a href="/pre-inscription.pdf">Document</a></div>',
        '<button aria-controls="p" hidden>Ouvrir</button>'
        '<div id="p" aria-hidden="true">'
        '<a href="/pre-inscription.pdf">PDF</a></div>',
        '<nav><a href="/pre-inscription.pdf">Document</a></nav>',
        '<a href="/pre-inscription.pdf" rel="nofollow">Document</a>',
        '<a href="/pre-inscription.pdf?x=1">Document</a>',
        '<a href="/pre-inscription.pdf#page=1">Document</a>',
        '<a href="https://outside.example.org/pre-inscription.pdf">'
        "Document</a>",
        '<a href="http://bureau.example.org/pre-inscription.pdf">Document</a>',
        '<a href="/pieces-pour-preinscription.pdf">Pièces</a>',
        '<a href="/annexe-pre-inscription.pdf">Document</a>',
        '<a href="/fiche.pdf">Fiche</a>',
    ],
)
async def test_preview_rejects_unrelated_or_untrusted_document_links(
    site, html
):
    pages, requests, _, _ = site
    pages["/"] = f"<main>Crèche{html}</main>"
    [page] = await sitecrawl.read_pages(ROOT, preview=True)
    assert "document_url" not in page
    assert [r.url.path for r in requests] == ["/robots.txt", "/"]


async def test_procedure_link_neither_submits_nor_indexes_form_data(
    site,
):
    pages, requests, _, _ = site
    pages["/"] = (
        "\n"
        "        <title>Services</title><main>\n"
        '        <nav><a href="/salles/">Réserver une salle</a>'
        "</nav>\n"
        '        <div class="breadcrumb">Accueil</div>\n'
        '        <div class="same-level">'
        '<a href="/salles/">Réserver une salle</a></div>\n'
        '        <div><a href="/salles/">Réserver une salle</a>'
        "</div>\n"
        '        <span class="social-share">Partager cette page'
        "</span>\n"
        "        <h1>Informations pratiques</h1></main>"
    )
    pages["/salles/"] = (
        "\n"
        "        <title>Réserver une salle</title>\n"
        "        <main>\n"
        '        <div class="navbar__breadcrumbs">'
        '<nav class="breadcrumbs">\n'
        '          <ul><li><a href="/">Accueil</a>'
        "<li>Les services</ul>\n"
        "        </nav></div>\n"
        '        <span class="tools__item">Partager cette page'
        "</span>\n"
        '        <h1 class="heading__title">Réserver une salle'
        "</h1>\n"
        '        <p class="teaser">La mairie propose\n'
        "        deux salles.</p>\n"
        '        <p class="publication heading__publication">Mis '
        "à jour le 17/12/2026</p>\n"
        '        <div class="rte">\n'
        "          <p>Le délai de traitement est d’"
        "<strong>un mois</strong>.</p>\n"
        "          <p>La demande via le "
        '<a href="#gform_49">formulaire'
        "</a> ne vaut pas réservation.</p>\n"
        "          <p>Le service vous rappellera.</p>\n"
        "        </div>\n"
        "        <h2>Réservation de salle</h2>\n"
        '        <div id="gform_wrapper_49">\n'
        '        <form id="gform_49" class="form '
        'js-validator-form" method="post" action="https://'
        'other.example.org/envoyer">\n'
        "            <fieldset><legend>Votre demande de salle"
        "</legend>\n"
        "            <label>Salle souhaitée (1er choix)</label>\n"
        '            <input type="hidden" value="nonce">'
        '<input type="text" value="nom personnel">\n'
        '            <input type="date"><select>'
        "<option>Premier choix<option>Deuxième choix</select>\n"
        "            <textarea>Message privé</textarea>"
        '<a href="/salles/prive">Mon dossier</a>\n'
        '            <button type="submit">Envoyer</button>'
        "</fieldset>\n"
        "        </form></div>\n"
        '        <div class="vote__wrapper">Ce contenu est-il '
        "utile ?\n"
        '          <form id="gform_4" class="form '
        'usefulness_survey js-validator-form">\n'
        "            <input><input><input>\n"
        "          </form>\n"
        "        </div>\n"
        "        </main>"
    )
    home, room = await sitecrawl.read_pages(ROOT, preview=True)
    assert home["text"] == "Informations pratiques"
    assert room == {
        "url": ROOT + "/salles/",
        "title": "Réserver une salle",
        "text": (
            "Réserver une salle\nLa mairie propose deux salles.\n"
            "Mis à jour le 17/12/2026\n"
            "Le délai de traitement est d’un mois.\n"
            "La demande via le formulaire ne vaut pas réservation.\n"
            "Le service vous rappellera.\nRéservation de salle"
        ),
        "form_url": ROOT + "/salles/#gform_49",
    }
    assert [(r.method, r.url.path) for r in requests] == [
        ("GET", "/robots.txt"),
        ("GET", "/"),
        ("GET", "/salles/"),
    ]
    imported = await sitecrawl.read_pages(ROOT)
    assert "Réserver une salle" in imported[0]["text"]
    assert "form_url" not in imported[1]
    assert "Message privé" not in imported[1]["text"]


@pytest.mark.parametrize(
    ("html", "fragment"),
    [
        ('<form id="demande"><input type="date"></form>', "#demande"),
        (
            '<section id="reservation"><form>'
            "<label>Votre demande</label><input></form></section>",
            "#reservation",
        ),
        ('<form aria-label="Demande de salle"><input></form>', ""),
        ('<form id="a?b" aria-label="Réservation"><input></form>', ""),
    ],
)
async def test_public_form_only_uses_an_existing_safe_fragment(
    site, html, fragment
):
    site[0]["/"] = f"<article><p>Guide</p>{html}</article>"
    [page] = await sitecrawl.read_pages(ROOT, preview=True)
    assert page["form_url"] == ROOT + "/" + fragment


@pytest.mark.parametrize(
    "html",
    [
        '<form id="demande"><input></form>',
        '<main><form role="search"><input><input><input></form></main>',
        '<main><form id="contact">'
        '<input><input type="email"><textarea></textarea></form></main>',
        '<main><form class="newsletter">'
        '<input><input><input type="email"></form></main>',
        '<main><div class="newsletter">'
        "<form><input><input><input></form></div></main>",
        '<main><form class="form usefulness_survey js-validator-form">'
        "<input><input><input></form></main>",
        "<main><form><input><input><input>"
        '<input type="password"></form></main>',
        "<main><form><legend>Votre avis</legend>"
        "<input><input><input></form></main>",
        '<main><form id="demande" hidden><input></form></main>',
        '<main><form id="demande" class="is-hidden"><input></form></main>',
        '<main><div aria-hidden="true">'
        '<form id="demande"><input></form></div></main>',
        '<main><form id="demande">'
        '<input type="hidden"><input style="display: none"></form></main>',
        '<main><template><form id="demande"><input></form></template></main>',
    ],
)
async def test_preview_ignores_auxiliary_or_hidden_forms(site, html):
    site[0]["/"] = f"<article>Guide</article>{html}"
    [page] = await sitecrawl.read_pages(ROOT, preview=True)
    assert page == {"url": ROOT + "/", "title": ROOT + "/", "text": "Guide"}


async def test_booking_form_takes_priority_over_another_service_form(site):
    site[0]["/"] = (
        "<main><h1>Location de salles</h1>\n"
        '    <form id="inscription"><input></form>\n'
        '    <form id="form_13"><label><span>Salle souhaitée'
        "</span></label><input></form>\n"
        '    <form id="demande_de_contact"><input type="email">'
        "</form></main>"
    )
    [page] = await sitecrawl.read_pages(ROOT, preview=True)
    assert page["form_url"] == ROOT + "/#form_13"


async def test_only_preview_keeps_completed_pages_on_interruption(
    site, monkeypatch
):
    pages = site[0]
    pages["/"] = 'Accueil<a href="/suite">Suite</a>'
    pages["/suite"] = None
    monkeypatch.setattr(sitecrawl, "_PREVIEW_TIMEOUT", 0.05)
    assert len(await sitecrawl.read_pages(ROOT, preview=True)) == 1
    pages["/suite"] = httpx.Response(503)
    assert len(await sitecrawl.read_pages(ROOT, preview=True)) == 1
    with pytest.raises(sitecrawl.SiteError, match="indisponible"):
        await sitecrawl.read_pages(ROOT)


def test_single_html_page_and_limit(site):
    pages, requests, _, _ = site
    pages["/notice.html"] = '<a href="notice.html/subpage">Info</a>'
    assert len(sitecrawl.crawl(ROOT + "/notice.html")) == 1
    requests.clear()
    pages["/"] = "".join(f'<a href="/{i}">Lien</a>' for i in range(50))
    pages.update({f"/{i}": f"Page {i}" for i in range(50)})
    assert len(sitecrawl.crawl(ROOT)) == 30
    assert len(requests) == 31


def test_refuse_redirects_and_mask_errors(site):
    pages, requests, _, _ = site
    for reply in (
        httpx.Response(302, headers={"location": "https://127.0.0.1/private"}),
        httpx.ConnectError("contenu distant"),
        "a" * (sitecrawl._PAGE_BYTES + 1),
    ):
        requests.clear()
        pages["/"] = reply
        with pytest.raises(sitecrawl.SiteError) as error:
            sitecrawl.crawl(ROOT)
        assert "contenu distant" not in str(error.value)
        assert len(requests) == 2
    pages["/robots.txt"] = httpx.Response(403)
    with pytest.raises(sitecrawl.SiteError, match="robots.txt"):
        sitecrawl.crawl(ROOT)


def test_timeout_and_total_byte_limit(site, monkeypatch):
    pages = site[0]
    pages["/"] = '<a href="/long">P</a>'
    pages["/long"] = "a" * 40
    monkeypatch.setattr(sitecrawl, "_TOTAL_BYTES", 50)
    with pytest.raises(sitecrawl.SiteError, match="Volume"):
        sitecrawl.crawl(ROOT)
    pages["/"] = None
    monkeypatch.setattr(sitecrawl, "_TIMEOUT", 0.02)
    with pytest.raises(sitecrawl.SiteError, match="Durée"):
        sitecrawl.crawl(ROOT)


@pytest.fixture
def archive(site, monkeypatch):
    monkeypatch.setattr(sitecrawl, "_SITE_INTERVAL", 0)
    pages, requests, *_ = site
    for path in ("/sitemap.xml", "/sitemap_index.xml", "/wp-sitemap.xml"):
        pages[path] = httpx.Response(404)
    return pages, requests


async def _snapshot(path="/"):
    return [page async for page in sitecrawl.iter_site_pages(ROOT + path)]


def _xml(body):
    return httpx.Response(
        200, text=body, headers={"content-type": "application/xml"}
    )


async def test_archive_uses_nested_maps_public_navigation_and_form_metadata(
    archive,
):
    pages, requests = archive
    pages["/robots.txt"] = f"""User-agent: *
Disallow: /prive/
Sitemap: {ROOT}/plan.xml
Sitemap: https://other.example.org/plan.xml
"""
    paths = [f"/ordinaire/{i}/" for i in range(40)]
    pages.update(
        {path: f"<main>Texte {i}</main>" for i, path in enumerate(paths)}
    )
    pages["/"] = (
        "<main>Accueil</main><nav>"
        + "".join(f'<a href="{path}">Page</a>' for path in paths)
        + '<a href="/reserver-un-bureau/">Demande</a>'
        '<a href="/prive/"></a></nav>'
    )
    pages["/reserver-un-bureau/"] = (
        "\n"
        '        <main>Règlement<form id="reservation">'
        '<input value="privé"></form></main>'
    )
    pages["/plan.xml"] = _xml(
        '<sitemapindex xmlns="http://www.sitemaps.org/schemas/'
        'sitemap/0.9">\n'
        f"        <sitemap><loc>{ROOT}/plan.xml</loc></sitemap>\n"
        f"        <sitemap><loc>{ROOT}/pages.xml.gz</loc>"
        "</sitemap>\n"
        f"        <sitemap><loc>{ROOT}/prive/annexes.xml</loc>"
        "</sitemap>\n"
        "        <sitemap><loc>https://127.0.0.1/secret.xml"
        "</loc></sitemap></sitemapindex>"
    )
    nested = (
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/'
        '0.9" xmlns:i="image">\n'
        f"        <url><loc>{ROOT}/dossier/</loc><i:image>"
        f"<i:loc>{ROOT}/image</i:loc></i:image></url>\n"
        f"        <url><loc>{ROOT}/prive/secret</loc></url><url>"
        f"<loc>{ROOT}/ordinaire/3/</loc></url>\n"
        "        <url><loc>https://outside.example.org/</loc>"
        "</url>\n"
        f"        <url><loc>{ROOT}/info.pdf</loc></url><url>"
        f"<loc>{ROOT}/?secret=1</loc></url>\n"
        "    </urlset>"
    )
    pages["/pages.xml.gz"] = httpx.Response(
        200,
        content=gzip.compress(nested.encode()),
        headers={"content-type": "application/gzip"},
    )
    pages["/dossier/"] = (
        "\n"
        "        <title>Le dossier</title><article>Documents\n"
        '        <a href="/formulaire-pre-inscription.pdf">PDF'
        '</a><a href="date">Date</a></article>'
    )
    pages["/dossier/date"] = "<main>Date limite</main>"
    result = await _snapshot()
    by_url = {doc["url"]: doc for doc in result}
    assert len(result) == len(by_url) == 44
    assert result[0]["text"] == "Accueil"
    assert result[1]["form_url"] == ROOT + "/reserver-un-bureau/#reservation"
    assert result[1]["text"] == "Règlement"
    assert (
        by_url[ROOT + "/dossier/"]["document_url"]
        == ROOT + "/formulaire-pre-inscription.pdf"
    )
    assert by_url[ROOT + "/dossier/date"]["text"] == "Date limite"
    assert len(requests) == len(result) + 3
    for request in requests:
        assert request.url.host == "93.184.216.34"
        assert request.method == "GET" and not request.url.query
        assert (
            request.headers["Host"]
            == request.extensions["sni_hostname"]
            == "bureau.example.org"
        )


async def test_archive_discovers_conventional_sitemaps_and_untruncated_text(
    archive,
):
    pages, requests = archive
    pages["/"] = "<main>Accueil</main>"
    pages["/wp-sitemap.xml"] = _xml(
        "<urlset><url><loc>/isolée/</loc></url>"
        "<url><loc>/x.pdf</loc></url></urlset>"
    )
    pages["/isolée/"] = "<main>" + "x" * 80000 + "</main>"
    documents = await _snapshot()
    assert [doc["text"] for doc in documents] == ["Accueil", "x" * 80000]
    assert len(requests) == 6


async def test_archive_enforces_path_robots_and_redirects_even_on_sitemap_urls(
    archive,
):
    pages, requests = archive
    pages["/robots.txt"] = (
        "User-agent: *\nDisallow: /a/secret\n"
        f"Sitemap: {ROOT}/a/plan.xml\n"
        f"Sitemap: {ROOT}/autre.xml"
    )
    pages["/a/"] = (
        '<main>Accueil<a href="ancienne">Ancienne</a>\n'
        '        <a href="sortie">Autre rubrique</a>'
        '<a href="locale">Boucle</a>\n'
        '        <a href="hors-site">Autre site</a>'
        '<a href="supprimee">Page disparue</a>\n'
        '        <a href="secret">Interdit</a>'
        '<a href="auth">Authentification</a></main>'
    )
    pages["/a/plan.xml"] = _xml(
        "<urlset><url><loc>/a/secret</loc></url>"
        "<url><loc>/ab/sortie</loc></url>"
        "<url><loc>/a/%252e%252e/privé</loc></url>"
        "<url><loc>/a/masque</loc></url></urlset>"
    )
    pages["/a/ancienne"] = httpx.Response(
        301, headers={"location": "nouvelle#suite"}
    )
    pages["/a/sortie"] = httpx.Response(302, headers={"location": "/ailleurs"})
    pages["/a/locale"] = httpx.Response(
        302, headers={"location": "https://127.0.0.1/home"}
    )
    pages["/a/hors-site"] = httpx.Response(
        302, headers={"location": "https://other.example.org"}
    )
    pages["/a/supprimee"] = httpx.Response(404)
    pages["/a/auth"] = httpx.Response(403)
    pages["/a/masque"] = httpx.Response(
        200,
        text='Masqué<a href="suite"></a>',
        headers={
            "content-type": "text/html",
            "X-Robots-Tag": "noindex,nofollow",
        },
    )
    pages["/a/nouvelle"] = (
        '<main>Nouvelle<a href="#ancre">Ancre</a>\n'
        '        <a rel="nofollow" href="ignore">Ignorer</a>'
        '<a href="ancienne">Ancienne</a></main>'
    )
    assert [page["text"] for page in await _snapshot("/a/")] == [
        "Accueil",
        "Nouvelle",
    ]
    assert (
        len(requests) == len({request.url.path for request in requests}) == 11
    )


async def test_archive_protects_against_malformed_maps_and_excess_urls(
    archive, monkeypatch
):
    pages, _ = archive
    pages["/"] = "<main>Accueil</main>"
    pages["/sitemap.xml"] = _xml(
        '<!DOCTYPE x [<!ENTITY x SYSTEM "file:///test">]><urlset/>'
    )
    with pytest.raises(sitecrawl.SiteError, match="plan XML"):
        await _snapshot()
    pages["/sitemap.xml"] = _xml(
        "<urlset><url><loc>/trop/</loc></url></urlset>"
    )
    monkeypatch.setattr(sitecrawl, "_MAX_PATHS", 1)
    with pytest.raises(sitecrawl.SiteError, match="adresses"):
        await _snapshot()
    pages["/robots.txt"] = "User-agent: *\nDisallow: /"
    with pytest.raises(sitecrawl.SiteError, match="robots.txt"):
        await _snapshot()


@pytest.mark.parametrize("code", [206, 408, 425, 429, 503])
async def test_archive_does_not_silently_complete_after_interruption(
    archive, code, monkeypatch
):
    pages, requests = archive
    monkeypatch.setattr(sitecrawl.asyncio, "sleep", mock.AsyncMock())
    pages["/a/"] = '<main>Accueil<a href="suite">Suite</a></main>'
    pages["/a/suite"] = httpx.Response(code)
    async with contextlib.aclosing(
        sitecrawl.iter_site_pages(ROOT + "/a/")
    ) as stream:
        assert (await anext(stream))["text"] == "Accueil"
        with pytest.raises(sitecrawl.SiteError, match="indisponible"):
            await anext(stream)
    assert sum(r.url.path == "/a/suite" for r in requests) == (
        1 if code == 429 else 3
    )


async def test_archive_closes_pending_request_on_consumer_failure(archive):
    pages, requests = archive
    pages["/a/"] = '<main>Accueil<a href="suite">Suite</a></main>'
    pages["/a/suite"] = None
    before = asyncio.all_tasks()
    async with asyncio.timeout(1):
        async with contextlib.aclosing(
            sitecrawl.iter_site_pages(ROOT + "/a/")
        ) as stream:
            assert (await anext(stream))["text"] == "Accueil"
            while requests[-1].url.path != "/a/suite":
                await asyncio.sleep(0)
    assert not asyncio.all_tasks() - before


async def test_archive_skips_assets_and_calendar_loops_but_keeps_events(
    archive,
):
    pages, requests = archive
    pages["/"] = (
        '<main>Accueil<a href="/feed/">Flux</a>'
        '<a href="/wp-admin/">Admin</a>\n'
        '        <a href="/agenda/mois/2026-04/">Avril</a>'
        '<a href="/film.webm">Film</a>\n'
        '        <a href="/agenda/?mois=05">Autre mois</a></main>'
    )
    pages["/agenda/mois/2026-04/"] = (
        '<main>Avril<a href="/agenda/mois/2026-05/">Mai</a>\n'
        '        <a href="/agenda/2026/04/12/festival/">Festival'
        "</a></main>"
    )
    pages["/agenda/2026/04/12/festival/"] = "<main>Festival</main>"
    pages["/sitemap.xml"] = httpx.Response(
        301, headers={"location": "/sitemap_index.xml"}
    )
    pages["/sitemap_index.xml"] = "<main>Plan indisponible</main>"
    pages["/wp-sitemap.xml"] = _xml(
        "<urlset><url><loc>/agenda/mois/2026-06/</loc></url></urlset>"
    )
    pages["/agenda/mois/2026-06/"] = "<main>Juin</main>"
    assert {doc["text"] for doc in await _snapshot()} == {
        "Accueil",
        "Avril",
        "Juin",
        "Festival",
    }
    assert len(requests) == 8


async def test_archive_start_redirect_only_accepts_canonical_slash(archive):
    pages, requests = archive
    pages["/infos"] = httpx.Response(301, headers={"location": "/infos/"})
    pages["/infos/"] = """<main>Infos<a href="/infos">Propre lien</a></main>"""
    assert (await _snapshot("/infos"))[0]["url"] == ROOT + "/infos/"
    assert len(requests) == 3
    pages["/infos"] = httpx.Response(
        301, headers={"location": "https://other.example.org/infos/"}
    )
    with pytest.raises(sitecrawl.SiteError, match="finale"):
        await _snapshot("/infos")
