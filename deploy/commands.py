"""Contrat des commandes système exécutées à la racine du projet."""

from __future__ import annotations

import pathlib
import subprocess
import typing
from collections.abc import Mapping, Sequence


class Runner(typing.Protocol):
    """Exécute une commande et fournit sa sortie pour les contrôles locaux."""

    def __call__(
        self,
        cmd: Sequence[str],
        *,
        capture: bool = False,
        check: bool = True,
        env: Mapping[str, str] | None = None,
        timeout: int | None = None,
    ) -> subprocess.CompletedProcess[str]:
        """Renvoie le statut et les sorties demandées."""
        ...


def run(
    root: pathlib.Path,
    cmd: Sequence[str],
    *,
    capture: bool = False,
    check: bool = True,
    env: Mapping[str, str] | None = None,
    timeout: int | None = None,
) -> subprocess.CompletedProcess[str]:
    """Exécute un processus sans publier les sorties en cas d’erreur."""
    result = subprocess.run(
        cmd,
        cwd=root,
        capture_output=capture,
        text=True,
        env=env,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )
    if check and result.returncode:
        # Ne jamais journaliser la configuration résolue par Compose ni
        # l’environnement.
        raise RuntimeError(
            f"Échec de {' '.join(map(str, cmd))} (code {result.returncode})."
        )
    return result
