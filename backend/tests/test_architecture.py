"""Vérifie les dépendances de démarrage et l’indépendance du flux métier."""

import ast
import graphlib
import pathlib

import pytest

_ROOT = pathlib.Path(__file__).resolve().parents[2]


def _imports(path: pathlib.Path) -> set[str]:
    """Recense les imports directs exécutés au chargement du module."""
    names = set()
    for node in ast.parse(path.read_text(encoding="utf-8")).body:
        if isinstance(node, ast.Import):
            names.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            if node.module == path.parent.name:
                names.update(alias.name for alias in node.names)
            else:
                names.add(node.module.split(".")[0])
    return names


@pytest.mark.parametrize("folder", ["backend", "deploy"])
def test_top_level_imports_are_acyclic(folder: str) -> None:
    files = {
        file.stem: file
        for file in (_ROOT / folder).glob("*.py")
        if not file.name.startswith("test_")
    }
    dependencies = {
        name: _imports(file) & files.keys() for name, file in files.items()
    }
    # Le tri échoue en indiquant le chemin du cycle éventuel.
    order = graphlib.TopologicalSorter(dependencies).static_order()
    assert set(order) == set(files)


def test_chat_flow_accepts_its_services_by_injection() -> None:
    dependencies = _imports(_ROOT / "backend" / "chat_flow.py")
    assert dependencies.isdisjoint(
        {"fastapi", "httpx", "psycopg", "db", "runtime", "conversations"}
    )
