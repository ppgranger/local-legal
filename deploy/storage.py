"""Préparer les montages sans réattribuer les documents de l'organisme."""

from __future__ import annotations

import os
import pathlib
import subprocess
from collections.abc import Mapping


def identity(
    system: str, previous: Mapping[str, str], *, provision: bool = False
) -> tuple[str, str]:
    """Le serveur ne tourne jamais sous root, même lorsque Docker l'exige."""
    if system == "Windows":
        return "1000", "1000"
    if os.getuid():
        return str(os.getuid()), str(os.getgid())
    if system != "Linux":
        raise RuntimeError(
            "Lancez l’installation depuis un compte "
            "non administrateur de la machine."
        )

    # Préserver l'identité des volumes déjà utilisés. Avec sudo, le compte
    # appelant possède normalement les fichiers de travail.
    for source, prefix in ((previous, "APP"), (os.environ, "SUDO")):
        uid, gid = (
            source.get(f"{prefix}_{name}", "") for name in ("UID", "GID")
        )
        if uid or gid:
            if not all(
                x.isdecimal() and 0 < int(x) < 2**32 - 1 for x in (uid, gid)
            ):
                raise ValueError(
                    f"{prefix}_UID et {prefix}_GID doivent être non nuls."
                )
            return str(int(uid)), str(int(gid))

    return _service_account(provision)


def _service_account(provision: bool) -> tuple[str, str]:
    # Ne pas confier les dossiers à un UID 1000 arbitraire sur un serveur.
    import pwd

    try:
        account = pwd.getpwnam("local-legal")
    except KeyError:
        if not provision:
            raise RuntimeError(
                "Sous root, utilisez --with-prerequisites "
                "pour créer le compte système local-legal, "
                "ou lancez l’installation sous le "
                "compte propriétaire avec --sudo-docker."
            ) from None
        print("Création du compte système local-legal sans accès interactif.")
        subprocess.run(
            [
                "useradd",
                "--system",
                "--user-group",
                "--no-create-home",
                "--home-dir",
                "/nonexistent",
                "--shell",
                "/usr/sbin/nologin",
                "local-legal",
            ],
            check=True,
        )
        account = pwd.getpwnam("local-legal")
    if not account.pw_uid or not account.pw_gid:
        raise RuntimeError(
            "Le compte local-legal doit avoir un UID et un GID non nuls."
        )
    return str(account.pw_uid), str(account.pw_gid)


def _empty_corpus(path: pathlib.Path) -> bool:
    if path.is_symlink() or not path.is_dir():
        return False
    return all(
        item.name == ".gitkeep"
        and not item.is_symlink()
        and item.is_file()
        and not item.stat().st_size
        for item in path.iterdir()
    )


def _initial_layout(data: pathlib.Path) -> bool:
    return all(
        item.name == "corpus" and _empty_corpus(item) for item in data.iterdir()
    )


def _prepare_owner(
    directory: pathlib.Path, uid: int, gid: int, *, initial: bool
) -> None:
    # Le descripteur fixe le dossier concerné. Ni -R ni changement des fichiers.
    fd = os.open(directory, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        info = os.fstat(fd)
        if initial and info.st_uid == 0:
            os.fchmod(fd, 0o700)
            os.fchown(fd, uid, gid)
            return
        shift = 6 if info.st_uid == uid else 3 if info.st_gid == gid else 0
        if (info.st_mode >> shift) & 7 != 7:
            raise RuntimeError(
                f"Le compte du conteneur {uid}:{gid} "
                "doit pouvoir lire, écrire et traverser "
                f"{directory}. Aucun droit modifié sur ce dossier existant. "
                "Vérifiez les droits ou utilisez le "
                "compte propriétaire avec --sudo-docker."
            )
    finally:
        os.close(fd)


def prepare(root: pathlib.Path, cfg: Mapping[str, str], system: str) -> None:
    """Prépare les répertoires sans réattribuer les documents existants."""
    data = root / "data"
    corpus = pathlib.Path(cfg["CORPUS_DIR"])
    default = data / "corpus"
    if data.is_symlink() or default.is_symlink():
        raise ValueError(
            "Les dossiers data et data/corpus ne "
            "doivent pas être des liens symboliques."
        )
    data.mkdir(mode=0o700, exist_ok=True)
    if corpus == default:
        corpus.mkdir(mode=0o700, exist_ok=True)
    if not corpus.is_dir() or not all(
        os.access(d, os.R_OK | os.W_OK | os.X_OK) for d in (data, corpus)
    ):
        raise RuntimeError(
            "Dossier de données ou dossier documentaire absent ou inaccessible."
        )
    if system == "Linux" and os.getuid() == 0:
        uid, gid = int(cfg["APP_UID"]), int(cfg["APP_GID"])
        fresh = _initial_layout(data)
        # Préparer le fils avant de rendre son parent accessible au compte
        # applicatif.
        _prepare_owner(
            corpus,
            uid,
            gid,
            initial=corpus == default and _empty_corpus(corpus),
        )
        _prepare_owner(data, uid, gid, initial=fresh)
