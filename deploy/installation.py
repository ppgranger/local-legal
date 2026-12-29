"""Installation transactionnelle et retour au dernier service disponible."""

from __future__ import annotations

import pathlib
import subprocess
import sys
import typing
from collections.abc import Iterable, Mapping

from backend import hardware
from deploy import environment


class Services(typing.Protocol):
    """Opérations nécessaires au lancement et à la reprise des services."""

    env_file: pathlib.Path

    def compose(
        self, *args: str, capture: bool = False, check: bool = True
    ) -> subprocess.CompletedProcess[str]:
        """Exécute une commande avec la configuration courante."""
        ...

    def status(self, cfg: Mapping[str, str], wait: bool = False) -> bool:
        """Indique si les services et adresses attendus sont disponibles."""
        ...


class Installer(Services, typing.Protocol):
    """Capacités requises uniquement pendant une installation ou mise à jour."""

    def check_mounts(self) -> None:
        """Vérifie les accès aux volumes avant de lancer les services."""
        ...

    def models(self, tags: Iterable[str | None], update: bool) -> None:
        """Prépare les modèles demandés pour cette installation."""
        ...


def restore(
    docker: Services,
    change: environment.ConfigChange,
    running: set[str],
    affected: set[str],
    old: Mapping[str, str],
    cfg: Mapping[str, str],
) -> None:
    """Rétablit les anciens paramètres sans restaurer volumes ou images."""
    if environment.contents(change.path) != change.pending:
        raise RuntimeError(
            "Configuration temporaire modifiée. Contrôlez les ports sans délai."
        )
    if environment.contents(change.files.path) != change.original:
        # Ne pas transmettre à Compose des identifiants ou adresses modifiés en
        # dehors du lanceur.
        docker.compose("--profile", "*", "stop", *sorted(affected))
        raise RuntimeError(
            "Services concernés arrêtés. Vérifiez la modification de .env."
        )
    previous = (
        set(running) & affected if old.get("LOCAL_LEGAL_ADMIN_TOKEN") else set()
    )
    if (cfg["LAN_IP"], cfg["LAN_PORT"]) != (
        old.get("LAN_IP"),
        old.get("LAN_PORT"),
    ):
        # Ne pas rouvrir un accès réseau que l’administrateur souhaite fermer.
        previous.discard("gateway")
    stop = affected - previous
    if stop:
        docker.compose("--profile", "*", "stop", *sorted(stop))
    if previous:
        docker.env_file = change.files.path
        docker.compose(
            "--profile",
            "*",
            "up",
            "-d",
            "--no-build",
            "--no-deps",
            "--pull",
            "never",
            "--wait",
            "--wait-timeout",
            "180",
            *sorted(previous),
        )
        print(
            "Paramètres précédents réappliqués avec "
            "les images locales. Vérifiez status.",
            file=sys.stderr,
        )


def launch(
    docker: Services,
    cfg: Mapping[str, str],
    setup: bool,
    old: Mapping[str, str],
) -> None:
    """Applique les paramètres de publication puis valide la disponibilité."""
    if not cfg["LAN_IP"]:
        docker.compose("--profile", "lan", "stop", "gateway")
    print(
        "[4/5] Démarrage du serveur" if setup else "Démarrage du serveur",
        flush=True,
    )
    docker.compose("up", "-d", "--no-build", "--wait", "--wait-timeout", "180")
    print(
        ("[5/5] " if setup else "")
        + "Contrôle de la base, des modèles et des adresses",
        flush=True,
    )
    if not docker.status({**old, **cfg}, wait=True):
        raise RuntimeError(
            "Service indisponible ou dégradé. Vérifiez "
            "docker compose logs --tail 100 backend."
        )


def _recover(
    docker: Services,
    change: environment.ConfigChange,
    running: set[str],
    affected: set[str],
    old: Mapping[str, str],
    cfg: Mapping[str, str],
) -> None:
    try:
        if affected:
            restore(docker, change, running, affected, old, cfg)
        # Si PostgreSQL a pu être initialisé, conserver son premier mot de passe
        # jusqu’à la prochaine installation réussie.
        if old.get("POSTGRES_PASSWORD") or (
            not change.interrupted and "postgres" not in affected
        ):
            change.discard()
    except (Exception, KeyboardInterrupt) as exc:
        print(
            "Restauration incomplète. Vérifiez "
            f"les services et leurs ports. {exc}",
            file=sys.stderr,
        )
    if change.path.exists():
        print(
            "Conservez .env.pending.tmp privé. "
            "Relancez la même commande avec ses options.",
            file=sys.stderr,
        )


def install(
    docker: Installer,
    cfg: Mapping[str, str],
    result: hardware.Profile,
    old: Mapping[str, str],
    change: environment.ConfigChange,
    update: bool,
) -> None:
    """N’enregistre les nouveaux paramètres qu’après validation des services.

    Args:
        docker: Services de l’hôte ou doublure de test.
        cfg: Paramètres issus du plan d’installation.
        result: Modèles à préparer pour cette machine.
        old: Configuration en vigueur avant la commande.
        change: Transaction sur le fichier privé.
        update: Actualise aussi les images et les modèles déjà présents.

    Raises:
        RuntimeError: Échec de la construction ou des contrôles de démarrage.
        KeyboardInterrupt: Interruption après tentative de reprise.
    """
    change.stage(cfg)
    docker.env_file = change.path
    affected: set[str] = set()
    running: set[str] = set()
    try:
        docker.compose("config", "--quiet")
        print("[3/5] Préparation des images et des modèles", flush=True)
        if update:
            docker.compose("pull", "--ignore-buildable")
        docker.compose("build", *(["--pull"] if update else []), "backend")
        docker.check_mounts()
        change.check()
        if old.get("LOCAL_LEGAL_ADMIN_TOKEN"):
            processes = docker.compose(
                "--profile",
                "*",
                "ps",
                "--status",
                "running",
                "--services",
                capture=True,
            )
            running = set(
                (getattr(processes, "stdout", None) or "").splitlines()
            )
        if change.files.system != "Darwin":
            affected.add("ollama")
        verifier = result["verify_model"]
        docker.models(
            [
                cfg["EMBED_MODEL"],
                result["chat_model"],
                verifier if verifier != result["chat_model"] else None,
            ],
            update,
        )
        change.check()
        affected.update({"gateway", "backend", "postgres"})
        launch(docker, cfg, True, old)
        change.commit()
    except (Exception, KeyboardInterrupt):
        _recover(docker, change, running, affected, old, cfg)
        raise
