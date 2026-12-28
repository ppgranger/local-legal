"""Dimensionnement local d’Ollama pour le lanceur et l’API. Bibliothèque standard de Python 3.9+."""

import argparse
import ctypes
import json
import math
import os
import platform
import subprocess
from pathlib import Path
from typing import NamedTuple

GIB = 1024**3


class Model(NamedTuple):
    tag: str
    size_gb: float  # Taille en Go décimaux affichée par le registre Ollama.
    cpu: int  # Mémoire minimale recommandée par type de matériel, en Gio.
    metal: int
    gpu: int
    aliases: tuple[str, ...] = ()
    automatic: bool = True


# La sélection automatique retient le dernier modèle compatible. À capacité égale,
# Ministral 3 Q8 est prioritaire. Small 3.2 reste disponible en secours hors ligne
# sur les serveurs qui en disposent déjà.
MODELS = (
    Model("ministral-3:3b", 3, 8, 8, 6, ("ministral-3:3b-instruct-2512-q4_K_M",)),
    Model(
        "ministral-3:8b",
        6,
        16,
        16,
        10,
        ("ministral-3:latest", "ministral-3:8b-instruct-2512-q4_K_M"),
    ),
    Model("ministral-3:14b", 9.1, 32, 24, 14, ("ministral-3:14b-instruct-2512-q4_K_M",)),
    Model(
        "mistral-small3.2:24b",
        15,
        48,
        32,
        22,
        ("mistral-small3.2:latest", "mistral-small3.2:24b-instruct-2506-q4_K_M"),
    ),
    Model("ministral-3:14b-instruct-2512-q8_0", 15, 48, 32, 22),
    Model("mistral-5-nano:95b-a7b", 54, 96, 80, 64, ("mistral-5-nano:latest",), False),
    Model("mistral-medium-3.5:128b", 80, 128, 128, 96, ("mistral-medium-3.5:latest",), False),
    Model("mistral-5-flash:422b-a24b", 234, 320, 320, 256, ("mistral-5-flash:latest",), False),
)


def _read_number(path: Path) -> int:
    try:
        return int(path.read_text(encoding="ascii").strip())
    except (OSError, ValueError):
        return 0


def _system_ram() -> int:
    """Mémoire physique en Gio, plafonnée sous Linux par les limites des cgroups v1 et v2."""
    try:
        if os.name == "nt":
            # La structure MEMORYSTATUSEX contient deux DWORD suivis de sept ULONGLONG.
            status = (ctypes.c_ulonglong * 8)()
            status[0] = ctypes.sizeof(status)
            if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
                return 0
            total = status[1]
        else:
            total = os.sysconf("SC_PHYS_PAGES") * os.sysconf("SC_PAGE_SIZE")
            if platform.system() == "Linux":
                for path in ("memory.max", "memory/memory.limit_in_bytes"):
                    limit = _read_number(Path("/sys/fs/cgroup") / path)
                    if limit > 0:
                        total = min(total, limit)
        return max(0, round(total / GIB))
    except (AttributeError, OSError, ValueError):
        return 0


def _accelerator() -> tuple[str, int]:
    """Compter la mémoire d’un seul accélérateur. Metal partage la mémoire du système."""
    if platform.system() == "Darwin":
        if platform.machine().lower() in {"arm64", "aarch64"}:
            return "metal", 0
        return "cpu", 0
    try:
        output = subprocess.check_output(
            ["nvidia-smi", "--query-gpu=memory.total", "--format=csv,noheader,nounits"],
            text=True,
            stderr=subprocess.DEVNULL,
            timeout=3,
        )
        mib = max((int(n) for n in output.split() if n.isdecimal()), default=0)
        if mib >= 1024:
            return "nvidia", round(mib / 1024)
    except (OSError, subprocess.SubprocessError, UnicodeError):
        pass
    if platform.system() == "Linux" and os.access("/dev/kfd", os.R_OK | os.W_OK):
        cards = Path("/sys/class/drm").glob("card[0-9]*/device/mem_info_vram_total")
        vram = max((_read_number(path) for path in cards), default=0)
        if vram >= GIB:
            return "amd", round(vram / GIB)
    return "cpu", 0


def _number(key: str, default: int, minimum: int, maximum: int, override=None) -> int:
    raw = (os.getenv(key, "") if override is None else str(override)).strip()
    if not raw:
        return default
    if not raw.isdecimal() or not minimum <= int(raw) <= maximum:
        raise ValueError(f"{key} doit être compris entre {minimum} et {maximum}.")
    return int(raw)


def _tag(name: str) -> str:
    return name if ":" in name else f"{name}:latest"


def _model(name: str) -> Model:
    for model in MODELS:
        if _tag(name) in (model.tag, *model.aliases):
            return model
    allowed = ", ".join(model.tag for model in MODELS)
    raise ValueError(f"Modèle local inconnu. Choisir auto ou un modèle du catalogue : {allowed}.")


def _select(name: str, recommended: Model, eligible: list[Model], installed, warnings):
    """Chercher un modèle local compatible en mode automatique et respecter tout choix manuel."""
    selected = recommended if name == "auto" else _model(name)
    tag = selected.tag if name == "auto" else name
    if installed is not None:
        local = {_tag(t): t for t in installed if isinstance(t, str)}
        if _tag(tag) in local:
            return selected, local[_tag(tag)]
        if name == "auto":
            for candidate in reversed(eligible):
                for alias in (candidate.tag, *candidate.aliases):
                    if alias in local:
                        if candidate != recommended:
                            warnings.append(f"{tag} absent. Modèle local de repli : {alias}.")
                        return candidate, local[alias]
        warnings.append(f"Modèle absent d’Ollama. Installer {tag} sur le serveur.")
    return selected, tag


def verification_choice(env):
    """None désactive le contrôle. Une chaîne vide reprend le modèle utilisé pour la rédaction."""
    if env.get("VERIFY_ENABLED", "true").strip().lower() in {"0", "false", "no"}:
        return None
    tag = env.get("VERIFY_MODEL", "").strip()
    return "" if tag == "auto" else tag


def profile(
    model="auto",
    cpu_only=False,
    installed=None,
    ram_limit_gib=None,
    *,
    verify_model="",
    num_ctx=None,
) -> dict:
    """Dimensionner Ollama selon les mesures de l’hôte transmises par le lanceur via Compose."""
    warnings = []
    ram = _number("HARDWARE_RAM_GB", 0, 0, 1_048_576)
    if not os.getenv("HARDWARE_RAM_GB", "").strip():
        ram = _system_ram()
    if ram_limit_gib is not None:
        if ram_limit_gib <= 0:
            raise ValueError("La limite de mémoire doit être positive.")
        if ram > ram_limit_gib:
            ram = ram_limit_gib
            warnings.append(f"Mémoire limitée à {ram} Gio pour Ollama.")
    accelerator = os.getenv("HARDWARE_ACCELERATOR", "").strip().lower()
    vram = 0
    if cpu_only:
        accelerator = "cpu"
    elif not accelerator:
        accelerator, vram = _accelerator()
    elif accelerator not in {"cpu", "nvidia", "amd", "metal"}:
        raise ValueError("HARDWARE_ACCELERATOR doit valoir cpu, metal, nvidia ou amd.")
    dedicated = accelerator in {"nvidia", "amd"}
    if dedicated:
        vram = _number("HARDWARE_VRAM_GB", vram, 0, 1_048_576)
        if vram < MODELS[0].gpu:
            warnings.append("Mémoire vidéo insuffisante ou inconnue. Dimensionnement sur le CPU.")
    if not ram:
        warnings.append("Mémoire inconnue. Vérifier la capacité du serveur avant utilisation.")
    elif ram < MODELS[0].cpu:
        warnings.append("Moins de 8 Gio de RAM. Le service peut manquer de mémoire.")

    # Privilégier l’inférence sur un seul GPU sans additionner la RAM et la VRAM dédiée.
    if dedicated and vram >= MODELS[0].gpu:
        budget, column = vram, "gpu"
    else:
        budget, column = ram, "metal" if accelerator == "metal" else "cpu"
    compatible = [m for m in MODELS if ram >= MODELS[0].cpu and budget >= getattr(m, column)]
    eligible = [m for m in compatible if m.automatic]
    recommended = eligible[-1] if eligible else MODELS[0]

    def size(choice, notices):
        selected, tag = _select(choice, recommended, eligible, installed, notices)
        if not selected.automatic:
            notices.append("Vérifier la licence de ce modèle avant son déploiement.")
        if tag.startswith("mistral-5-"):
            notices.append("Mistral 5 est en préversion. Utiliser Ollama 0.40.25 ou plus récent.")
        context = 4096
        if selected not in compatible:
            notices.append(f"Ressources recommandées non atteintes pour {tag}.")
        elif column != "cpu" and budget >= (48 if column == "gpu" else 64):
            context = 32768
        elif column != "cpu" and budget >= (22 if column == "gpu" else 32):
            context = 16384
        elif budget >= (10 if column == "gpu" else 16):
            context = 8192
        return selected, tag, context

    selected, tag, context = size(model, warnings)
    num_ctx = _number("NUM_CTX", context, 4096, 32768, num_ctx)
    if num_ctx > context:
        warnings.append("Le contexte forcé augmente le risque de saturation mémoire.")

    # Un vérificateur distinct partage les ressources de l’hôte et les limites Docker.
    # Son contexte respecte à la fois le plafond choisi et celui adapté à ce modèle.
    verify_tag = verify_ctx = None
    verify_download = 0
    if verify_model is not None:
        verify_tag, verify_ctx = tag, num_ctx
        if verify_model and verify_model != "auto" and _tag(verify_model) != _tag(tag):
            notices = []
            verifier, verify_tag, verify_context = size(verify_model, notices)
            verify_ctx = min(num_ctx, verify_context)
            if verifier != selected:
                verify_download = math.ceil(verifier.size_gb * 1_000_000_000 / GIB)
            if verify_ctx < num_ctx:
                notices.append(f"Contexte limité à {verify_ctx} jetons.")
            warnings.extend(f"Vérification ({verify_tag}) — {notice}" for notice in notices)
    return {
        "chat_model": tag,
        "num_ctx": num_ctx,
        "verify_model": verify_tag,
        "verify_num_ctx": verify_ctx,
        "verify_download_gib": verify_download,
        "hardware_ram_gb": ram,
        "hardware_vram_gb": vram,
        "hardware_accelerator": accelerator,
        "recommended_model": recommended.tag,
        "compatible_models": [m.tag for m in compatible],
        "automatic": model == "auto",
        "download_gib": math.ceil(selected.size_gb * 1_000_000_000 / GIB),
        "warnings": warnings,
    }


def chat_options(model: str, num_ctx: int) -> dict:
    """Options à joindre aux requêtes Ollama /api/chat, y compris pour la vérification."""
    params = {"options": {"num_ctx": num_ctx}}
    if model.startswith("mistral-5-"):
        params["think"] = "low"
    elif model.startswith("mistral-medium-3.5"):
        params["think"] = False
    return params


def main():
    parser = argparse.ArgumentParser(description="Choisir le modèle Mistral local du serveur.")
    parser.add_argument("--model", default=os.getenv("CHAT_MODEL") or "auto")
    parser.add_argument("--cpu-only", action="store_true")
    parser.add_argument("--ram-limit-gib", type=int)
    output = parser.add_mutually_exclusive_group()
    output.add_argument("--json", action="store_true")
    output.add_argument("--env", action="store_true")
    args = parser.parse_args()
    try:
        result = profile(
            args.model,
            args.cpu_only,
            ram_limit_gib=args.ram_limit_gib,
            verify_model=verification_choice(os.environ),
        )
    except ValueError as exc:
        parser.error(str(exc))
    if args.env:
        for key in (
            "chat_model",
            "num_ctx",
            "hardware_ram_gb",
            "hardware_vram_gb",
            "hardware_accelerator",
        ):
            print(f"{key.upper()}={result[key]}")
    else:
        print(json.dumps(result, indent=None if args.json else 2))


if __name__ == "__main__":
    main()
