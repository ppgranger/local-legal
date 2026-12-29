"""Commandes d’installation et de gestion des services locaux (Python 3.9+)."""

from __future__ import annotations

import argparse
import contextlib
import functools
import pathlib
import platform
import re
import subprocess
import sys
from collections.abc import Mapping, Sequence

# Les lanceurs exécutent ce fichier directement, même hors du projet.
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from backend import hardware
from deploy import commands
from deploy import compose
from deploy import environment
from deploy import installation
from deploy import planning
from deploy import storage

ROOT = pathlib.Path(__file__).resolve().parents[1]
SYSTEM = platform.system()
ENV = ROOT / ".env"
CA = ROOT / "local-legal-ca.crt"
run = functools.partial(commands.run, ROOT)


def cli(argv: Sequence[str] | None = None) -> argparse.Namespace:
    """Analyse les paramètres et refuse les combinaisons incompatibles."""
    parser = argparse.ArgumentParser(
        description="Installer et exploiter le serveur documentaire."
    )
    parser.add_argument(
        "action",
        nargs="?",
        default="install",
        choices=[
            "install",
            "plan",
            "status",
            "doctor",
            "start",
            "stop",
            "update",
            "uninstall",
        ],
    )
    parser.add_argument(
        "--with-prerequisites",
        action="store_true",
        help="installer aussi les prérequis via le lanceur",
    )
    parser.add_argument(
        "--sudo-docker",
        action="store_true",
        help="exécuter Docker avec sudo sous Linux",
    )
    parser.add_argument(
        "--organization", help="nom du service affiché dans l’application"
    )
    parser.add_argument(
        "--corpus", help="dossier documentaire inscriptible du serveur"
    )
    parser.add_argument("--port", type=int, help="port HTTP local (8000)")
    group = parser.add_mutually_exclusive_group()
    group.add_argument(
        "--lan", metavar="IP", help="publier en HTTPS sur cette IPv4 privée"
    )
    group.add_argument(
        "--local", action="store_true", help="retirer la publication réseau"
    )
    parser.add_argument(
        "--lan-port", type=int, help="port HTTPS partagé (8443)"
    )
    parser.add_argument("--model", help="auto ou identifiant du modèle Mistral")
    parser.add_argument("--gpu", choices=["auto", "cpu", "nvidia", "amd"])
    parser.add_argument(
        "--project-name",
        help="nom du projet Docker Compose pour "
        "une première installation isolée",
    )
    args = parser.parse_args(argv)
    if args.project_name is not None and (
        args.action not in {"plan", "install"}
        or not re.fullmatch(r"[a-z0-9][a-z0-9_-]*", args.project_name)
    ):
        parser.error(
            "--project-name exige plan ou install "
            "et un nom Compose en minuscules."
        )
    if args.action not in {"plan", "install", "update"}:
        options = (
            args.organization,
            args.corpus,
            args.port,
            args.lan,
            args.lan_port,
            args.model,
            args.gpu,
        )
        if args.local or any(v is not None for v in options):
            parser.error(
                "Pour modifier la configuration, utilisez install ou update."
            )
    return args


def files() -> environment.ConfigFiles:
    """Relie l’accès à la configuration aux services de cet hôte."""
    return environment.ConfigFiles(ENV, SYSTEM, run)


def read_config(path: pathlib.Path | None = None) -> dict[str, str]:
    """Lit la configuration active ou un autre fichier de l’installation."""
    return environment.read_config(path or ENV)


def configuration(
    args: argparse.Namespace,
    old: Mapping[str, str],
    engine: planning.Engine | None = None,
) -> tuple[dict[str, str], hardware.Profile]:
    """Calcule le plan pour le système et le chemin de cette installation."""
    return planning.configuration(args, old, engine, root=ROOT, system=SYSTEM)


def explain(
    cfg: Mapping[str, str], result: hardware.Profile | None = None
) -> None:
    """Affiche les paramètres publics et la capacité du disque."""
    planning.explain(cfg, result, root=ROOT, system=SYSTEM)


class Docker(compose.Docker):
    """Client Compose configuré pour le projet du lanceur."""

    def __init__(self, sudo: bool) -> None:
        """Choisit les chemins et l’exécuteur de cette installation."""
        super().__init__(
            sudo, root=ROOT, env_file=ENV, ca=CA, system=SYSTEM, run=run
        )


def main(args: argparse.Namespace) -> int:
    """Sérialise les commandes qui modifient l’installation."""
    modifies = args.action in {
        "install",
        "update",
        "start",
        "stop",
        "uninstall",
    }
    with files().lock() if modifies else contextlib.nullcontext():
        return operate(args)


def _active_config(
    action: str,
    old: dict[str, str],
    setup: bool,
) -> tuple[dict[str, str], pathlib.Path]:
    pending = files().pending
    env_file = ENV
    if pending.exists():
        print(
            "Installation interrompue. Pour reprendre, "
            "relancez la même commande avec ses options."
        )
        if action == "start":
            raise RuntimeError(
                "Terminez d’abord l’installation avec install ou update."
            )
        if not setup and not old.get("LOCAL_LEGAL_ADMIN_TOKEN"):
            # Valider le fichier en attente avant de l’utiliser.
            environment.ConfigChange(files())
            old = read_config(pending)
            env_file = pending
    if action != "install" and not old.get("LOCAL_LEGAL_ADMIN_TOKEN"):
        raise RuntimeError("Installation non configurée. Lancez install.")
    return old, env_file


def _prior_project(
    args: argparse.Namespace,
    old: Mapping[str, str],
    saved: Mapping[str, str],
) -> dict[str, str]:
    # Le mot de passe de reprise appartient au même projet que le volume.
    # Le partage réseau en attente reste désactivé lors de la reprise.
    previous = dict(old)
    if saved:
        if old and old.get("COMPOSE_PROJECT_NAME") != saved.get(
            "COMPOSE_PROJECT_NAME"
        ):
            raise ValueError(
                "Le projet Docker en attente "
                "diffère de la configuration active."
            )
        if saved.get("COMPOSE_PROJECT_NAME"):
            previous["COMPOSE_PROJECT_NAME"] = saved["COMPOSE_PROJECT_NAME"]
        elif args.project_name:
            raise ValueError(
                "Relancez sans --project-name pour "
                "terminer l’installation en attente."
            )
    return previous


def _setup(
    docker: Docker,
    args: argparse.Namespace,
    old: Mapping[str, str],
    change: environment.ConfigChange,
) -> dict[str, str]:
    saved = read_config(change.path) if change.interrupted else {}
    previous = _prior_project(args, old, saved)
    cfg, result = configuration(args, previous, docker.info)
    explain(cfg, result)
    planning.provision_secrets(cfg, saved or old, docker.existing_db(cfg))
    if SYSTEM == "Darwin":
        compose.native_ollama(run, result["chat_model"], result["verify_model"])
    print("[2/5] Préparation des dossiers et des accès", flush=True)
    storage.prepare(ROOT, cfg, SYSTEM)
    _clean_environment(docker, old, cfg)
    installation.install(
        docker, cfg, result, old, change, args.action == "update"
    )
    return cfg


def _clean_environment(
    docker: Docker,
    old: Mapping[str, str],
    cfg: Mapping[str, str],
) -> None:
    # Une variable héritée du terminal pourrait modifier le service,
    # le modèle ou l’adresse réseau choisis dans le fichier de configuration.
    for key in {*old, *cfg, "COMPOSE_PROJECT_NAME", "COMPOSE_PATH_SEPARATOR"}:
        docker.env.pop(key, None)


def _maintenance(action: str, docker: Docker, cfg: Mapping[str, str]) -> int:
    if action == "doctor":
        return docker.compose(
            "exec", "-T", "backend", "python", "doctor.py", check=False
        ).returncode
    if action == "stop":
        docker.compose("--profile", "*", "stop")
        return 0
    if action == "uninstall":
        docker.compose("--profile", "*", "down")
        print(
            "Conteneurs retirés. Documents, configuration, "
            "volumes, certificats et modèles conservés."
        )
        return 0
    if action == "status":
        explain(cfg)
        if not docker.status(cfg):
            print(
                "Service indisponible ou dégradé. Vérifiez "
                "docker compose logs --tail 100 backend."
            )
            return 1
        if files().pending.exists():
            print("Services disponibles. L’installation reste à finaliser.")
            return 1
    else:
        docker.compose("config", "--quiet")
        explain(cfg)
        if SYSTEM == "Darwin":
            compose.native_ollama(
                run, cfg["CHAT_MODEL"], hardware.verification_choice(cfg)
            )
        installation.launch(docker, cfg, False, cfg)
    _ready(cfg, action == "start")
    return 0


def _ready(cfg: Mapping[str, str], start: bool) -> None:
    print(
        "Serveur prêt. Pour le premier accès, "
        "utilisez LOCAL_LEGAL_ADMIN_TOKEN de .env "
        "dans « Clé d’accès », puis créez les comptes dans « Administration »."
    )
    if start:
        explain(cfg)


def operate(args: argparse.Namespace) -> int:
    """Sélectionne la simulation, l’installation ou la maintenance."""
    setup = args.action in {"install", "update"}
    change = environment.ConfigChange(files()) if setup else None
    old = read_config()
    if args.action == "plan":
        print(
            "Simulation locale • aucune modification. "
            "Les limites Docker seront vérifiées à l’installation."
        )
        explain(*configuration(args, old))
        return 0
    old, env_file = _active_config(args.action, old, setup)
    docker = Docker(args.sudo_docker)
    docker.env_file = env_file
    print(
        "[1/5] Vérification de Docker et du matériel"
        if setup
        else "Contrôle de Docker",
        flush=True,
    )
    docker.check(setup or args.action == "start")
    if change is not None:
        cfg = _setup(docker, args, old, change)
        _ready(cfg, True)
        return 0
    planning.validate_network(old)
    _clean_environment(docker, old, old)
    return _maintenance(args.action, docker, old)


if __name__ == "__main__":
    try:
        sys.exit(main(cli()))
    except (
        OSError,
        ValueError,
        KeyError,
        RuntimeError,
        subprocess.SubprocessError,
    ) as exc:
        sys.exit(f"Erreur — {exc}")
    except KeyboardInterrupt:
        sys.exit("Opération interrompue. Relancez la commande pour reprendre.")
