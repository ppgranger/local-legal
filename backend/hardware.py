"""Dimensionnement local d’Ollama pour le lanceur et l’API Python 3.9+."""

from __future__ import annotations

import argparse
import ctypes
import dataclasses
import json
import math
import os
import pathlib
import platform
import subprocess
import typing
from collections.abc import Collection, Mapping

GIB = 1024**3


class Profile(typing.TypedDict):
    """Résultat sérialisable partagé par Compose et les appels à Ollama."""

    chat_model: str
    num_ctx: int
    verify_model: str | None
    verify_num_ctx: int | None
    verify_download_gib: int
    hardware_ram_gb: int
    hardware_vram_gb: int
    hardware_accelerator: str
    recommended_model: str
    compatible_models: list[str]
    automatic: bool
    download_gib: int
    warnings: list[str]


class Model(typing.NamedTuple):
    """Taille et seuils mémoire recommandés par accélérateur."""

    tag: str
    size_gb: float  # Taille en Go décimaux affichée par le registre Ollama.
    cpu: int  # Mémoire minimale recommandée par type de matériel, en Gio.
    metal: int
    gpu: int
    aliases: tuple[str, ...] = ()
    automatic: bool = True


# À ressources égales, le dernier modèle compatible est prioritaire.
# Une installation équipée de Small 3.2 peut l’utiliser hors ligne en secours
# lorsque le modèle préféré, Ministral 3 Q8, est absent.
MODELS = (
    Model(
        "ministral-3:3b", 3, 8, 8, 6, ("ministral-3:3b-instruct-2512-q4_K_M",)
    ),
    Model(
        "ministral-3:8b",
        6,
        16,
        16,
        10,
        ("ministral-3:latest", "ministral-3:8b-instruct-2512-q4_K_M"),
    ),
    Model(
        "ministral-3:14b",
        9.1,
        32,
        24,
        14,
        ("ministral-3:14b-instruct-2512-q4_K_M",),
    ),
    Model(
        "mistral-small3.2:24b",
        15,
        48,
        32,
        22,
        (
            "mistral-small3.2:latest",
            "mistral-small3.2:24b-instruct-2506-q4_K_M",
        ),
    ),
    Model("ministral-3:14b-instruct-2512-q8_0", 15, 48, 32, 22),
    Model(
        "mistral-5-nano:95b-a7b",
        54,
        96,
        80,
        64,
        ("mistral-5-nano:latest",),
        False,
    ),
    Model(
        "mistral-medium-3.5:128b",
        80,
        128,
        128,
        96,
        ("mistral-medium-3.5:latest",),
        False,
    ),
    Model(
        "mistral-5-flash:422b-a24b",
        234,
        320,
        320,
        256,
        ("mistral-5-flash:latest",),
        False,
    ),
)


def _read_number(path: pathlib.Path) -> int:
    try:
        return int(path.read_text(encoding="ascii").strip())
    except (OSError, ValueError):
        return 0


def _system_ram() -> int:
    """Mesure la mémoire en Gio, limitée par les cgroups sous Linux."""
    try:
        if os.name == "nt":
            # La structure MEMORYSTATUSEX contient deux DWORD suivis de sept
            # ULONGLONG.
            status = (ctypes.c_ulonglong * 8)()
            status[0] = ctypes.sizeof(status)
            windll = getattr(ctypes, "windll", None)
            if not windll or not windll.kernel32.GlobalMemoryStatusEx(
                ctypes.byref(status)
            ):
                return 0
            total = status[1]
        else:
            total = os.sysconf("SC_PHYS_PAGES") * os.sysconf("SC_PAGE_SIZE")
            if platform.system() == "Linux":
                for path in ("memory.max", "memory/memory.limit_in_bytes"):
                    limit = _read_number(pathlib.Path("/sys/fs/cgroup") / path)
                    if limit > 0:
                        total = min(total, limit)
        return max(0, round(total / GIB))
    except (AttributeError, OSError, ValueError):
        return 0


def _accelerator() -> tuple[str, int]:
    """Mesure un seul accélérateur. Metal partage la RAM du système."""
    if platform.system() == "Darwin":
        if platform.machine().lower() in {"arm64", "aarch64"}:
            return "metal", 0
        return "cpu", 0
    try:
        output = subprocess.check_output(
            [
                "nvidia-smi",
                "--query-gpu=memory.total",
                "--format=csv,noheader,nounits",
            ],
            text=True,
            stderr=subprocess.DEVNULL,
            timeout=3,
        )
        mib = max((int(n) for n in output.split() if n.isdecimal()), default=0)
        if mib >= 1024:
            return "nvidia", round(mib / 1024)
    except (OSError, subprocess.SubprocessError, UnicodeError):
        pass
    if platform.system() == "Linux" and os.access(
        "/dev/kfd", os.R_OK | os.W_OK
    ):
        cards = pathlib.Path("/sys/class/drm").glob(
            "card[0-9]*/device/mem_info_vram_total"
        )
        vram = max((_read_number(path) for path in cards), default=0)
        if vram >= GIB:
            return "amd", round(vram / GIB)
    return "cpu", 0


def _number(
    key: str,
    default: int,
    minimum: int,
    maximum: int,
    override: int | str | None = None,
) -> int:
    raw = (os.getenv(key, "") if override is None else str(override)).strip()
    if not raw:
        return default
    if not raw.isdecimal() or not minimum <= int(raw) <= maximum:
        raise ValueError(
            f"{key} doit être compris entre {minimum} et {maximum}."
        )
    return int(raw)


def _tag(name: str) -> str:
    return name if ":" in name else f"{name}:latest"


def _model(name: str) -> Model:
    for model in MODELS:
        if _tag(name) in (model.tag, *model.aliases):
            return model
    allowed = ", ".join(model.tag for model in MODELS)
    raise ValueError(
        "Modèle local inconnu. Choisir auto "
        f"ou un modèle du catalogue : {allowed}."
    )


def verification_choice(env: Mapping[str, str]) -> str | None:
    """Renvoie le modèle de contrôle, le choix hérité ou None si inactif."""
    if env.get("VERIFY_ENABLED", "true").strip().lower() in {
        "0",
        "false",
        "no",
    }:
        return None
    tag = env.get("VERIFY_MODEL", "").strip()
    return "" if tag == "auto" else tag


class _Capacity(typing.NamedTuple):
    ram: int
    accelerator: str
    vram: int

    @property
    def budget(self) -> tuple[int, str]:
        """Choisit une seule réserve mémoire sans additionner RAM et VRAM."""
        if self.accelerator in {"nvidia", "amd"} and self.vram >= MODELS[0].gpu:
            return self.vram, "gpu"
        return self.ram, "metal" if self.accelerator == "metal" else "cpu"


def _compute_device(cpu_only: bool, warnings: list[str]) -> tuple[str, int]:
    """Applique les réglages de l’hôte à l’accélérateur et à sa mémoire."""
    accelerator = os.getenv("HARDWARE_ACCELERATOR", "").strip().lower()
    vram = 0
    if cpu_only:
        accelerator = "cpu"
    elif not accelerator:
        accelerator, vram = _accelerator()
    elif accelerator not in {"cpu", "nvidia", "amd", "metal"}:
        raise ValueError(
            "HARDWARE_ACCELERATOR doit valoir cpu, metal, nvidia ou amd."
        )
    dedicated = accelerator in {"nvidia", "amd"}
    if dedicated:
        vram = _number("HARDWARE_VRAM_GB", vram, 0, 1_048_576)
        if vram < MODELS[0].gpu:
            warnings.append(
                "Mémoire vidéo insuffisante ou "
                "inconnue. Dimensionnement sur le CPU."
            )
    return accelerator, vram


def _measure(
    cpu_only: bool, ram_limit_gib: int | None, warnings: list[str]
) -> _Capacity:
    ram = _number("HARDWARE_RAM_GB", 0, 0, 1_048_576)
    if not os.getenv("HARDWARE_RAM_GB", "").strip():
        ram = _system_ram()
    if ram_limit_gib is not None:
        if ram_limit_gib <= 0:
            raise ValueError("La limite de mémoire doit être positive.")
        if ram > ram_limit_gib:
            ram = ram_limit_gib
            warnings.append(f"Mémoire limitée à {ram} Gio pour Ollama.")
    accelerator, vram = _compute_device(cpu_only, warnings)
    if not ram:
        warnings.append(
            "Mémoire inconnue. Vérifier la "
            "capacité du serveur avant utilisation."
        )
    elif ram < MODELS[0].cpu:
        warnings.append(
            "Moins de 8 Gio de RAM. Le service peut manquer de mémoire."
        )

    return _Capacity(ram, accelerator, vram)


# Couples mémoire minimale en Gio et taille de contexte en jetons,
# du plus grand contexte au plus petit. Le minimum de repli est de 4096.
_CONTEXT_LIMITS = {
    "gpu": ((48, 32768), (22, 16384), (10, 8192)),
    "metal": ((64, 32768), (32, 16384), (16, 8192)),
    "cpu": ((16, 8192),),
}


@dataclasses.dataclass(frozen=True)
class _Catalogue:
    """Modèles adaptés à un budget matériel et aux fichiers disponibles."""

    compatible: tuple[Model, ...]
    eligible: tuple[Model, ...]
    recommended: Model
    budget: int
    column: str
    installed: Mapping[str, str] | None

    @classmethod
    def for_capacity(
        cls, capacity: _Capacity, installed: Collection[str] | None
    ) -> _Catalogue:
        """Classe les modèles et choisit la recommandation de l’hôte."""
        budget, column = capacity.budget
        compatible = tuple(
            m
            for m in MODELS
            if capacity.ram >= MODELS[0].cpu and budget >= getattr(m, column)
        )
        eligible = tuple(m for m in compatible if m.automatic)
        recommended = eligible[-1] if eligible else MODELS[0]
        local = None
        if installed is not None:
            local = {_tag(t): t for t in installed if isinstance(t, str)}
        return cls(compatible, eligible, recommended, budget, column, local)

    def _select(self, name: str, warnings: list[str]) -> tuple[Model, str]:
        automatic = name == "auto"
        selected = self.recommended if automatic else _model(name)
        tag = selected.tag if automatic else name
        if self.installed is None:
            return selected, tag
        if _tag(tag) in self.installed:
            return selected, self.installed[_tag(tag)]
        if automatic:
            for candidate in reversed(self.eligible):
                for alias in (candidate.tag, *candidate.aliases):
                    if alias not in self.installed:
                        continue
                    if candidate != selected:
                        warnings.append(
                            f"{tag} absent. Modèle local de repli : {alias}."
                        )
                    return candidate, self.installed[alias]
        warnings.append(
            f"Modèle absent d’Ollama. Installer {tag} sur le serveur."
        )
        return selected, tag

    def size(self, choice: str, notices: list[str]) -> tuple[Model, str, int]:
        """Choisit la référence locale et son contexte."""
        selected, tag = self._select(choice, notices)
        if not selected.automatic:
            notices.append(
                "Vérifier la licence de ce modèle avant son déploiement."
            )
        if tag.startswith("mistral-5-"):
            notices.append(
                "Mistral 5 est en préversion. Utiliser "
                "Ollama 0.40.25 ou plus récent."
            )
        if selected not in self.compatible:
            notices.append(f"Ressources recommandées non atteintes pour {tag}.")
            return selected, tag, 4096
        for minimum, context in _CONTEXT_LIMITS[self.column]:
            if self.budget >= minimum:
                return selected, tag, context
        return selected, tag, 4096

    def verification(
        self,
        choice: str | None,
        selected: Model,
        tag: str,
        limit: int,
        warnings: list[str],
    ) -> tuple[str | None, int | None, int]:
        """Plafonne le contexte et déduit les téléchargements communs."""
        if choice is None:
            return None, None, 0
        if not choice or choice == "auto" or _tag(choice) == _tag(tag):
            return tag, limit, 0
        notices: list[str] = []
        verifier, verify_tag, context = self.size(choice, notices)
        verify_ctx = min(limit, context)
        download = 0 if verifier == selected else _download_size(verifier)
        if verify_ctx < limit:
            notices.append(f"Contexte limité à {verify_ctx} jetons.")
        warnings.extend(f"Vérification ({verify_tag}) — {n}" for n in notices)
        return verify_tag, verify_ctx, download


def _download_size(model: Model) -> int:
    return math.ceil(model.size_gb * 1_000_000_000 / GIB)


def profile(
    model: str = "auto",
    cpu_only: bool = False,
    installed: Collection[str] | None = None,
    ram_limit_gib: int | None = None,
    *,
    verify_model: str | None = "",
    num_ctx: str | int | None = None,
) -> Profile:
    """Dimensionne la rédaction et la vérification sur un même hôte.

    Args:
        model: Modèle demandé ou sélection automatique.
        cpu_only: Ignore les accélérateurs pour la sélection.
        installed: Modèles locaux, ou None avant le premier téléchargement.
        ram_limit_gib: Limite du moteur Docker en Gio.
        verify_model: Identifiant du vérificateur, vide pour hériter du modèle
            de rédaction, ou None pour désactiver le contrôle.
        num_ctx: Taille de contexte imposée par la configuration du serveur.

    Returns:
        Modèles, contextes, volumes à télécharger et avertissements éventuels.

    Raises:
        ValueError: Modèle inconnu, taille ou réglage matériel invalide.
    """
    warnings: list[str] = []
    capacity = _measure(cpu_only, ram_limit_gib, warnings)
    catalogue = _Catalogue.for_capacity(capacity, installed)
    selected, tag, context = catalogue.size(model, warnings)
    length = _number("NUM_CTX", context, 4096, 32768, num_ctx)
    if length > context:
        warnings.append(
            "Le contexte forcé augmente le risque de saturation mémoire."
        )
    verify_tag, verify_ctx, verify_download = catalogue.verification(
        verify_model, selected, tag, length, warnings
    )
    return {
        "chat_model": tag,
        "num_ctx": length,
        "verify_model": verify_tag,
        "verify_num_ctx": verify_ctx,
        "verify_download_gib": verify_download,
        "hardware_ram_gb": capacity.ram,
        "hardware_vram_gb": capacity.vram,
        "hardware_accelerator": capacity.accelerator,
        "recommended_model": catalogue.recommended.tag,
        "compatible_models": [m.tag for m in catalogue.compatible],
        "automatic": model == "auto",
        "download_gib": _download_size(selected),
        "warnings": warnings,
    }


class _Generation(typing.TypedDict):
    options: dict[str, int | float]


class ChatOptions(_Generation, total=False):
    """Options numériques requises et réglage facultatif du raisonnement."""

    think: str | bool


def chat_options(model: str, num_ctx: int) -> ChatOptions:
    """Prépare le contexte et le réglage de raisonnement du modèle."""
    params: ChatOptions = {"options": {"num_ctx": num_ctx}}
    if model.startswith("mistral-5-"):
        params["think"] = "low"
    elif model.startswith("mistral-medium-3.5"):
        params["think"] = False
    return params


def main() -> None:
    """Affiche le profil détecté en JSON ou au format d’environnement."""
    parser = argparse.ArgumentParser(
        description="Choisir le modèle Mistral local du serveur."
    )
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
