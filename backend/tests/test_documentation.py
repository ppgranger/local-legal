"""Vérifier hors ligne les liens des guides et les exemples du contrat HTTP."""

import re
from pathlib import Path
from urllib.parse import unquote, urlsplit

import app

ROOT = Path(__file__).resolve().parents[2]
API = ROOT / "docs" / "api.md"
GUIDES = [
    *ROOT.glob("README*.md"),
    *(ROOT / "docs").glob("*.md"),
    ROOT / "demo" / "README.md",
]


def _role_guides():
    """Rechercher les fiches du projet sans parcourir le corpus ou les sauvegardes."""
    for folder in (".github", "backend", "demo", "deploy", "docs", "e2e", "examples"):
        yield from (ROOT / folder).rglob("AGENTS.md")


def test_role_index():
    """Garder un chemin aller-retour entre le thésaurus et chaque fiche métier."""
    index = ROOT / "AGENTS.md"
    text = index.read_text(encoding="utf-8")
    for guide in _role_guides():
        assert f"]({guide.relative_to(ROOT).as_posix()})" in text
        links = re.findall(r"\]\(([^)\s]+)\)", guide.read_text(encoding="utf-8"))
        assert any((guide.parent / link).resolve() == index for link in links)


def test_api_routes_documented():
    """Comparer les tableaux du guide au schéma calculé sans publier OpenAPI."""
    routes = {
        (method.upper(), re.sub(r"\{\w+\}", "{id}", path))
        for path, methods in app.app.openapi()["paths"].items()
        for method in methods
    }
    documented = re.findall(
        r"^\| `([A-Z]+) (/[^?`]+)(?:\?[^`]*)?` \|", API.read_text(encoding="utf-8"), re.M
    )
    assert set(documented) == routes


def test_api_examples_compile():
    source = API.read_text(encoding="utf-8")
    for example in re.findall(r"^```python\n(.*?)^```", source, re.M | re.S):
        compile(example, str(API), "exec")


def test_local_links():
    """Contrôler les liens Markdown relatifs et les ancres des titres français."""
    broken = []
    for guide in [*GUIDES, ROOT / "AGENTS.md", *_role_guides()]:
        text = re.sub(r"^```.*?^```", "", guide.read_text(encoding="utf-8"), flags=re.M | re.S)
        for link in re.findall(r"\]\(([^)\s]+)\)", text):
            url = urlsplit(link)
            if url.scheme or url.netloc:
                continue
            target = (guide.parent / unquote(url.path)).resolve() if url.path else guide
            if not target.is_relative_to(ROOT) or not target.exists():
                broken.append((guide.name, link))
            elif url.fragment and target.suffix == ".md":
                titles = re.findall(r"^#{1,6} (.+)$", target.read_text(encoding="utf-8"), re.M)
                anchors = {re.sub(r"[^\w -]", "", t.lower()).replace(" ", "-") for t in titles}
                if unquote(url.fragment) not in anchors:
                    broken.append((guide.name, link))
    assert not broken
