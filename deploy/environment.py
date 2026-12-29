"""Lecture et mise à jour récupérable des paramètres privés de Compose."""

from __future__ import annotations

import contextlib
import dataclasses
import hashlib
import json
import os
import pathlib
import re
import sys
import tempfile
from collections.abc import Iterator, Mapping

from deploy import commands

KEY = re.compile(r"^\s*([A-Za-z_][A-Za-z_0-9]*)\s*=\s*(.*)$")


def contents(path: pathlib.Path) -> bytes | None:
    """Lit les octets pour détecter les modifications concurrentes."""
    if path.is_symlink():
        raise ValueError(
            f"Le fichier {path.name} ne doit pas être un lien symbolique."
        )
    return path.read_bytes() if path.exists() else None


def read_config(path: pathlib.Path) -> dict[str, str]:
    """Décode les valeurs produites par Compose et les éditions manuelles."""
    raw_file = contents(path)
    settings = {}
    if raw_file:
        for number, line in enumerate(
            raw_file.decode("utf-8-sig").splitlines(), 1
        ):
            if not line.strip() or line.lstrip().startswith("#"):
                continue
            match = KEY.fullmatch(line)
            if not match or match[1] in settings:
                raise ValueError(f".env ligne {number} invalide ou dupliquée.")
            key, raw = match.groups()
            raw = raw.strip()
            if raw.startswith('"'):
                value, _ = json.JSONDecoder().raw_decode(raw)
                value = value.replace("$$", "$")
            elif raw.startswith("'"):
                value = raw[1 : raw.rindex("'")].replace("\\'", "'")
            else:
                value = re.split(r"\s+#", raw, maxsplit=1)[0].strip()
            settings[key] = value
    return settings


def config_bytes(values: Mapping[str, str], source: bytes | None) -> bytes:
    """Réécrit les clés gérées en conservant les réglages manuels."""
    # Conserver les commentaires et les options réglées manuellement.
    previous = (source or b"").decode("utf-8-sig").splitlines()
    lines = [
        line
        for line in previous
        if not ((match := KEY.match(line)) and match[1] in values)
    ]
    for key, value in values.items():
        quoted = json.dumps(str(value).replace("$", "$$"), ensure_ascii=False)
        lines.append(f"{key}={quoted}")
    return ("\n".join(lines) + "\n").encode()


@dataclasses.dataclass(frozen=True)
class ConfigFiles:
    """Accès au fichier privé d’une installation, sur un seul volume."""

    path: pathlib.Path
    system: str
    run: commands.Runner

    @property
    def pending(self) -> pathlib.Path:
        """Donne le chemin temporaire également accepté par Compose."""
        return self.path.with_name(".env.pending.tmp")

    def write(self, values: Mapping[str, str]) -> None:
        """Applique les valeurs demandées si le fichier reste inchangé."""
        original = contents(self.path)
        self.atomic_write(self.path, config_bytes(values, original), original)

    def atomic_write(
        self, target: pathlib.Path, data: bytes, expected: bytes | None
    ) -> None:
        """Valide les droits et le contenu avant le remplacement atomique."""
        fd, filename = tempfile.mkstemp(
            dir=self.path.parent, prefix=".env.", suffix=".tmp"
        )
        try:
            with os.fdopen(fd, "wb") as file:
                if self.system == "Windows":
                    identity = self.run(
                        ["whoami", "/user", "/fo", "csv", "/nh"], capture=True
                    ).stdout
                    sid = re.search(r"S-1-(?:[0-9]+-)+[0-9]+", identity)
                    if not sid:
                        raise RuntimeError(
                            "Impossible de restreindre le "
                            "fichier .env à votre compte."
                        )
                    self.run(
                        [
                            "icacls",
                            filename,
                            "/inheritance:r",
                            "/grant:r",
                            f"*{sid[0]}:F",
                        ],
                        capture=True,
                    )
                file.write(data)
                file.flush()
                os.fsync(file.fileno())
            if contents(target) != expected:
                raise RuntimeError(
                    f"{target.name} a changé. Aucun remplacement effectué."
                )
            os.replace(filename, target)
        finally:
            pathlib.Path(filename).unlink(missing_ok=True)

    @contextlib.contextmanager
    def lock(self) -> Iterator[None]:
        """Verrouille une installation jusqu’à la fin de la commande."""
        # Le noyau libère le verrou après un arrêt brutal. Le fichier reste
        # commun à tous les lanceurs, même entre deux opérations.
        path = self.path.parent / ".env.lock.tmp"
        if path.is_symlink():
            raise ValueError(
                f"{path.name} ne doit pas être un lien symbolique."
            )
        with path.open("a+b") as lock:
            try:
                if sys.platform == "win32":
                    import msvcrt

                    lock.seek(0)
                    msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError as exc:
                raise RuntimeError(
                    "Une autre opération sur le serveur est déjà en cours."
                ) from exc
            yield


class ConfigChange:
    """Préserve la configuration active jusqu’à validation de la nouvelle."""

    def __init__(self, files: ConfigFiles) -> None:
        """Vérifie l’état initial et toute reprise en attente."""
        self.files = files
        self.original = contents(files.path)
        self.path = files.pending
        self.pending = contents(self.path)
        self.interrupted = self.pending is not None
        self.body: bytes | None = None
        if self.pending is not None:
            _, _, body = self.pending.partition(b"\n")
            if not body or (
                self.pending != self.encode(body) and self.original != body
            ):
                raise RuntimeError(
                    "Conflit entre .env et .env.pending.tmp. "
                    "Conservez les deux fichiers privés, "
                    "vérifiez les modifications et le mot "
                    "de passe de la base avant toute reprise."
                )

    def encode(self, body: bytes) -> bytes:
        """Lie la version initiale et le contenu en attente de validation."""
        # Compose ignore le commentaire. Son empreinte détecte toute
        # modification des deux fichiers, même à la première installation.
        base = self.original if self.original is not None else b"\x00"
        digest = hashlib.sha256(base + b"\x00" + body).hexdigest()
        return f"# local-legal-v1 {digest}\n".encode() + body

    def stage(self, cfg: Mapping[str, str]) -> None:
        """Prépare une configuration vérifiable après interruption."""
        self.check()
        self.body = config_bytes(cfg, self.original)
        new = self.encode(self.body)
        self.files.atomic_write(self.path, new, self.pending)
        self.pending = new

    def check(self) -> None:
        """Refuse toute modification parallèle, même dans le fichier actif."""
        if (
            contents(self.files.path) != self.original
            or contents(self.path) != self.pending
        ):
            raise RuntimeError(
                "Configuration modifiée pendant l’opération. Aucun écrasement."
            )

    def discard(self) -> None:
        """Retire uniquement le fichier créé par cette transaction."""
        if contents(self.path) == self.pending:
            self.path.unlink(missing_ok=True)

    def commit(self) -> None:
        """Valide la configuration une fois le service contrôlé."""
        if self.body is None:
            raise RuntimeError("Configuration non préparée.")
        self.check()
        self.files.atomic_write(self.files.path, self.body, self.original)
        try:
            self.discard()
        except OSError:
            print(
                "Configuration enregistrée. Fichier "
                "temporaire à conserver privé.",
                file=sys.stderr,
            )
