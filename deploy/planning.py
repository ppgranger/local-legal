"""Règles de dimensionnement et de publication d’une installation."""

from __future__ import annotations

import argparse
import ipaddress
import os
import pathlib
import re
import secrets
import shutil
import socket
import typing
from collections.abc import Mapping

from backend import hardware
from deploy import storage


class Engine(typing.TypedDict):
    """Capacité mémoire et moteurs annoncés par Docker."""

    MemTotal: int
    Runtimes: Mapping[str, object]


PRIVATE = tuple(
    map(ipaddress.ip_network, ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))
)


def validate_network(
    cfg: Mapping[str, str], check_address: bool = False
) -> None:
    """Contrôle les ports et, si demandé, la présence de l’adresse privée."""
    for key in ("APP_PORT", "LAN_PORT"):
        if not cfg[key].isdecimal() or not 1 <= int(cfg[key]) <= 65535:
            raise ValueError(f"{key} doit être entre 1 et 65535.")
    if cfg["LAN_IP"]:
        address = ipaddress.IPv4Address(cfg["LAN_IP"])
        if not any(address in net for net in PRIVATE):
            raise ValueError(
                "--lan exige une IPv4 privée du serveur "
                "(10.x, 172.16 à 31.x, 192.168.x)."
            )
        if check_address:
            with socket.socket() as sock:
                try:
                    sock.bind((str(address), 0))
                except OSError as exc:
                    raise ValueError(
                        f"L’adresse {address} n’est "
                        "pas disponible sur ce serveur."
                    ) from exc


def _settings(
    args: argparse.Namespace, old: Mapping[str, str]
) -> dict[str, str]:
    cfg = {
        "APP_PORT": str(
            args.port if args.port is not None else old.get("APP_PORT", 8000)
        ),
        "LAN_PORT": str(
            args.lan_port
            if args.lan_port is not None
            else old.get("LAN_PORT", 8443)
        ),
        "LAN_IP": "" if args.local else args.lan or old.get("LAN_IP", ""),
        "ORGANIZATION_NAME": args.organization
        or old.get("ORGANIZATION_NAME", "Service documentaire"),
        "CHAT_MODEL": args.model or old.get("CHAT_MODEL") or "auto",
        "EMBED_MODEL": old.get("EMBED_MODEL") or "bge-m3",
        "GPU_REQUEST": args.gpu or old.get("GPU_REQUEST", "auto"),
    }
    if (
        args.project_name is not None
        and old
        and args.project_name != old.get("COMPOSE_PROJECT_NAME")
    ):
        raise ValueError(
            "Le projet Docker ne peut pas être "
            "modifié sur une installation existante."
        )
    project = args.project_name or old.get("COMPOSE_PROJECT_NAME")
    if project:
        cfg["COMPOSE_PROJECT_NAME"] = project
    validate_network(cfg, args.action != "plan")
    if (
        not cfg["ORGANIZATION_NAME"].strip()
        or not cfg["ORGANIZATION_NAME"].isprintable()
    ):
        raise ValueError("Nom d’organisme invalide.")
    return cfg


def _corpus(
    args: argparse.Namespace, old: Mapping[str, str], root: pathlib.Path
) -> str:
    corpus = pathlib.Path(
        args.corpus or old.get("CORPUS_DIR") or "data/corpus"
    ).expanduser()
    corpus = (root / corpus).resolve()
    home = pathlib.Path.home().resolve()
    if corpus in {
        home,
        *home.parents,
        root,
        *root.parents,
        root / "data",
    } or any(
        path in (corpus, *corpus.parents)
        for path in (root / "backend", root / "deploy", root / ".git")
    ):
        raise ValueError("Choisissez un répertoire réservé aux documents.")
    if args.corpus and not corpus.is_dir():
        raise ValueError(f"Dossier documentaire introuvable : {corpus}")
    return corpus.as_posix()


def _profile(
    cfg: Mapping[str, str],
    old: Mapping[str, str],
    engine: Engine | None,
    system: str,
) -> hardware.Profile:
    gpu = cfg["GPU_REQUEST"]
    limit = None
    if system != "Darwin" and engine:
        limit = round(engine["MemTotal"] / hardware.GIB) or None

    def model_plan(cpu: bool) -> hardware.Profile:
        return hardware.profile(
            cfg["CHAT_MODEL"],
            cpu_only=cpu,
            ram_limit_gib=limit,
            verify_model=hardware.verification_choice(old),
            num_ctx=old.get("NUM_CTX", ""),
        )

    result = model_plan(gpu == "cpu")
    device = result["hardware_accelerator"]
    if gpu not in {"auto", "cpu", device}:
        raise ValueError(
            f"Accélérateur {gpu} non détecté. "
            "Vérifiez le pilote ou utilisez --gpu cpu."
        )
    if (
        gpu == "auto"
        and device == "nvidia"
        and system == "Linux"
        and engine
        and "nvidia" not in engine["Runtimes"]
    ):
        print(
            "Pilote NVIDIA détecté sans runtime "
            "Docker NVIDIA. Dimensionnement CPU."
        )
        result = model_plan(True)
    return result


def _compose(
    cfg: dict[str, str], result: hardware.Profile, system: str
) -> None:
    device = result["hardware_accelerator"]
    for key in ("hardware_accelerator", "hardware_ram_gb", "hardware_vram_gb"):
        cfg[key.upper()] = str(result[key])
    files = ["docker-compose.yml"]
    if device in {"nvidia", "amd"}:
        files.append(f"deploy/{device}.yml")
    cfg["COMPOSE_FILE"] = os.pathsep.join(files)
    native = system == "Darwin"
    profiles = [] if native else ["engine"]
    if cfg["LAN_IP"]:
        profiles.append("lan")
    cfg["COMPOSE_PROFILES"] = ",".join(profiles)
    cfg["APP_OLLAMA_HOST"] = (
        "http://host.docker.internal:11434" if native else "http://ollama:11434"
    )
    embed = cfg["EMBED_MODEL"]
    if (
        not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._:-]*", embed)
        or "cloud" in embed.lower()
    ):
        raise ValueError("EMBED_MODEL doit être un identifiant Ollama local.")


def configuration(
    args: argparse.Namespace,
    old: Mapping[str, str],
    engine: Engine | None,
    *,
    root: pathlib.Path,
    system: str,
) -> tuple[dict[str, str], hardware.Profile]:
    """Construit les réglages Compose et le profil des modèles.

    Args:
        args: Options de la commande de gestion.
        old: Valeurs de l’installation existante.
        engine: Limites Docker connues, absentes en simulation.
        root: Répertoire du projet.
        system: Plateforme du serveur.

    Returns:
        Réglages sans secrets et profil matériel calculé.

    Raises:
        ValueError: Paramètre invalide ou incompatible avec l’installation.
    """
    cfg = _settings(args, old)
    cfg["CORPUS_DIR"] = _corpus(args, old, root)
    result = _profile(cfg, old, engine, system)
    _compose(cfg, result, system)
    if args.action != "plan" or system == "Windows" or os.getuid() != 0:
        cfg["APP_UID"], cfg["APP_GID"] = storage.identity(
            system,
            old,
            provision=args.action != "plan" and args.with_prerequisites,
        )
    return cfg, result


def provision_secrets(
    cfg: dict[str, str], old: Mapping[str, str], existing_db: bool = False
) -> None:
    """Réutilise les clés existantes et crée seulement celles qui manquent."""
    password = old.get("POSTGRES_PASSWORD")
    if existing_db and not password:
        raise ValueError(
            "Volume PostgreSQL existant. Renseignez son "
            "POSTGRES_PASSWORD actuel dans .env avant la reprise."
        )
    if password and not re.fullmatch(r"[a-zA-Z0-9._~-]+", password):
        raise ValueError(
            "POSTGRES_PASSWORD doit être compatible avec "
            "une URL. Consultez docs/installation.md."
        )
    cfg["POSTGRES_PASSWORD"] = password or secrets.token_urlsafe(32)
    for key in ("LOCAL_LEGAL_ADMIN_TOKEN", "LOCAL_LEGAL_USER_TOKEN"):
        cfg[key] = old.get(key) or secrets.token_urlsafe(32)
        if not re.fullmatch(r"[A-Za-z0-9._~-]{32,}", cfg[key]):
            raise ValueError(
                f"{key} doit contenir au moins 32 caractères "
                "(lettres, chiffres, point, tiret, ~ ou _)."
            )
    if (
        len(
            {
                cfg["POSTGRES_PASSWORD"],
                cfg["LOCAL_LEGAL_ADMIN_TOKEN"],
                cfg["LOCAL_LEGAL_USER_TOKEN"],
            }
        )
        != 3
    ):
        raise ValueError(
            "Les deux jetons et le mot de passe "
            "PostgreSQL doivent être distincts."
        )
    if cfg["LAN_IP"] and (
        len(cfg["POSTGRES_PASSWORD"]) < 16
        or cfg["POSTGRES_PASSWORD"] == "local_legal"
    ):
        raise ValueError(
            "Changez le mot de passe PostgreSQL avant de "
            "partager sur le réseau. Voir docs/installation.md."
        )


def explain(
    cfg: Mapping[str, str],
    result: hardware.Profile | None,
    *,
    root: pathlib.Path,
    system: str,
) -> None:
    """Présente le plan de déploiement sans afficher de secret."""
    if cfg.get("COMPOSE_PROJECT_NAME"):
        print("Projet Docker", cfg["COMPOSE_PROJECT_NAME"])
    print(
        f"Organisme   {cfg['ORGANIZATION_NAME']}\n"
        f"Documents   {cfg['CORPUS_DIR']} → /documents"
    )
    if result:
        print(
            f"Matériel    {result['hardware_ram_gb']} "
            f"Gio RAM • {result['hardware_accelerator']} • "
            f"{result['hardware_vram_gb']} Gio VRAM dédiée"
        )
        print(
            f"Modèles     {result['chat_model']} + "
            f"{cfg['EMBED_MODEL']} • contexte {result['num_ctx']} jetons"
        )
        if result["verify_model"]:
            print(
                f"Contrôle    {result['verify_model']} • "
                f"contexte {result['verify_num_ctx']} jetons"
            )
        else:
            print("Contrôle    vérification des réponses désactivée")
        free = shutil.disk_usage(root).free // hardware.GIB
        total = result["download_gib"] + result["verify_download_gib"]
        print(
            f"Stockage    {free} Gio libres ici • modèles de "
            f"réponse et contrôle ≈ {total} Gio hors indexation"
        )
        if free < total + 12:
            print(
                "Attention, contrôlez l’espace disponible sur le "
                "volume Docker ou Ollama avant le téléchargement."
            )
        for warning in result["warnings"]:
            print("Attention,", warning)
    elif cfg.get("HARDWARE_ACCELERATOR"):
        print(
            f"Matériel    {cfg['HARDWARE_RAM_GB']} "
            f"Gio RAM • {cfg['HARDWARE_ACCELERATOR']} • "
            f"{cfg['HARDWARE_VRAM_GB']} Gio VRAM dédiée"
        )
    print(
        f"Serveur     http://127.0.0.1:{cfg['APP_PORT']} "
        "(sur cette machine uniquement)"
    )
    if cfg["LAN_IP"]:
        print(
            f"Réseau      https://{cfg['LAN_IP']}:{cfg['LAN_PORT']} "
            "(HTTPS, filtrer le port TCP au pare-feu)"
        )
        print(
            "            Faire approuver local-legal-ca.crt "
            "par la DSI avant connexion depuis les postes."
        )
    else:
        print(
            "Réseau      publication désactivée. Pour partager, "
            "relancer install --lan IP_PRIVÉE_DU_SERVEUR."
        )
    print("PostgreSQL  port 5432 interne à Docker.")
    if system == "Darwin":
        print(
            "Ollama      service natif du Mac attendu sur "
            "127.0.0.1:11434. Contrôlez ses réglages d’écoute."
        )
    else:
        print("Ollama      port 11434 interne à Docker.")
