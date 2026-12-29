"""Assemble la démonstration autonome à partir des ressources publiques."""

import pathlib
import shutil

ROOT = pathlib.Path(__file__).resolve().parent
FRONTEND = ROOT.parent / "backend" / "frontend"
SHARED_ASSETS = (
    "app.js",
    "login.js",
    "catalog.js",
    "history.js",
    "stream.js",
    "admin.js",
    "personal.js",
    "render.js",
    "styles.css",
    "admin.css",
    "personal.css",
    "mairie.svg",
    "icons.svg",
    "logo.svg",
)
DEMO_ASSETS = (
    "directory.js",
    "library.js",
    "chat.js",
    "transport.js",
    "tour.js",
    "demo.css",
)


def render_index() -> str:
    """Remplace le transport HTTP et ajoute le bandeau de visite."""
    page = (FRONTEND / "index.html").read_text(encoding="utf-8")
    toolbar = (ROOT / "toolbar.html").read_text(encoding="utf-8")
    head = """<meta http-equiv="Content-Security-Policy"
    content="default-src 'self'; connect-src 'none'; script-src 'self';
    style-src 'self' 'unsafe-inline'; object-src 'none'; base-uri 'none';
    form-action 'none'; frame-src 'none'; img-src 'self' data:">
  <title>Public AI · Démonstration interactive</title>"""
    scripts = """
  <script defer src="directory.js"></script>
  <script defer src="library.js"></script>
  <script defer src="chat.js"></script>
  <script defer src="transport.js"></script>"""
    changes = {
        "<title>Public AI · Assistant documentaire</title>": head,
        '<script defer src="api.js"></script>': scripts.strip(),
        "</head>": """  <script defer src="tour.js"></script>
  <link rel="stylesheet" href="demo.css">
</head>""",
        "<body>": "<body>\n" + toolbar,
    }
    for old, new in changes.items():
        if page.count(old) != 1:
            raise ValueError(f"Vérifiez le modèle HTML. Repère attendu {old!r}")
        page = page.replace(old, new)
    return page


def build(destination: pathlib.Path) -> None:
    """Écrit uniquement les fichiers autorisés dans le dossier de publication.

    Args:
        destination: Dossier vide ou contenant la précédente démonstration.

    Raises:
        ValueError: Un fichier inattendu risquerait d’être publié.
    """
    destination.mkdir(parents=True, exist_ok=True)
    expected = {"index.html", *SHARED_ASSETS, *DEMO_ASSETS}
    for path in destination.iterdir():
        if path.name not in expected or path.is_symlink() or not path.is_file():
            raise ValueError(f"Fichier inattendu dans la sortie de démo {path}")
    for source, files in ((FRONTEND, SHARED_ASSETS), (ROOT, DEMO_ASSETS)):
        for name in files:
            shutil.copyfile(source / name, destination / name)
    (destination / "index.html").write_text(render_index(), encoding="utf-8")


if __name__ == "__main__":
    build(ROOT / "dist")
