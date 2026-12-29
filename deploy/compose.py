"""Adaptateur Docker Compose et contrôles réseau du serveur local."""

from __future__ import annotations

import http.client
import json
import os
import pathlib
import re
import shutil
import ssl
import subprocess
import time
from collections.abc import Callable, Iterable, Mapping

from deploy import commands
from deploy import planning


def wait_for(check: Callable[[], object], attempts: int = 60) -> bool:
    """Réessaie le contrôle jusqu’au succès ou à la dernière tentative."""
    for attempt in range(attempts):
        if check():
            return True
        if attempt + 1 < attempts:
            time.sleep(2)
    return False


def probe(
    host: str,
    port: str | int,
    path: str = "/health/ready",
    ca: pathlib.Path | None = None,
) -> dict[str, object]:
    """Interroge un service local directement, sans proxy système."""
    try:
        connection: http.client.HTTPConnection
        if ca:
            connection = http.client.HTTPSConnection(
                host,
                int(port),
                timeout=4,
                context=ssl.create_default_context(cafile=str(ca)),
            )
        else:
            connection = http.client.HTTPConnection(host, int(port), timeout=4)
        try:
            connection.request("GET", path)
            response = connection.getresponse()
            data = json.loads(response.read(65536))
            if isinstance(data, dict) and response.status in (200, 503):
                return data
        finally:
            connection.close()
    except (OSError, ValueError, http.client.HTTPException):
        pass
    return {}


def native_ollama(
    run: commands.Runner, model: str, verifier: str | None = None
) -> None:
    """Démarre si nécessaire le moteur macOS et contrôle sa version."""
    version = probe("127.0.0.1", 11434, "/api/version").get("version")
    if not shutil.which("ollama"):
        raise RuntimeError(
            "Installez Ollama ou relancez "
            "./install.command --with-prerequisites."
        )
    if not version:
        if pathlib.Path("/Applications/Ollama.app").exists():
            run(["open", "-a", "Ollama"])
        else:
            run(["brew", "services", "start", "ollama"])
        wait_for(
            lambda: probe("127.0.0.1", 11434, "/api/version").get("version"), 30
        )
        version = probe("127.0.0.1", 11434, "/api/version").get("version")
    if not version:
        raise RuntimeError("Ollama ne répond pas sur 127.0.0.1:11434.")
    if any(
        tag and tag.startswith("mistral-5-") for tag in (model, verifier)
    ) and tuple(map(int, re.findall(r"\d+", str(version))[:3])) < (
        0,
        40,
        25,
    ):
        raise RuntimeError(
            "Mistral 5 requiert Ollama 0.40.25+. Mettez à jour le moteur natif."
        )
    print("Ollama natif", version)


class Docker:
    """Adapte les opérations sur les conteneurs à un hôte et un exécuteur."""

    def __init__(
        self,
        sudo: bool,
        *,
        root: pathlib.Path,
        env_file: pathlib.Path,
        ca: pathlib.Path,
        system: str,
        run: commands.Runner,
    ) -> None:
        """Associe une configuration locale à un exécuteur de commandes."""
        self.root = root
        self.system = system
        self.ca = ca
        self.run = run
        self.info: planning.Engine
        self.command = ["sudo", "docker"] if sudo else ["docker"]
        self.env = os.environ.copy()
        self.env_file = env_file

    def compose(
        self, *args: str, capture: bool = False, check: bool = True
    ) -> subprocess.CompletedProcess[str]:
        """Lance Compose avec le fichier actif ou la configuration à valider."""
        return self.run(
            [*self.command, "compose", "--env-file", str(self.env_file), *args],
            env=self.env,
            capture=capture,
            check=check,
        )

    def _check_context(self) -> None:
        if not shutil.which("docker"):
            raise RuntimeError(
                "Docker introuvable. Relancez avec --with-prerequisites."
            )
        context = self.run(
            [
                *self.command,
                "context",
                "inspect",
                "--format",
                "{{.Endpoints.docker.Host}}",
            ],
            capture=True,
        ).stdout.strip()
        endpoint = os.getenv("DOCKER_HOST") or context
        if not all(
            host.startswith(("unix://", "npipe://"))
            for host in (context, endpoint)
        ):
            raise RuntimeError(
                "Choisissez un contexte Docker local, sans connexion distante."
            )

    def _ready(self, start: bool) -> bool:
        info = self.run(
            [
                *self.command,
                "info",
                "--format",
                "{{.OSType}} {{.ServerVersion}} "
                "{{.MemTotal}} {{json .Runtimes}}",
            ],
            capture=True,
            check=False,
            timeout=15,
        )
        if info.returncode:
            # Un refus d’accès ne signifie pas que Docker Desktop est arrêté.
            error = (info.stderr or "").casefold()
            if any(
                reason in error
                for reason in (
                    "permission denied",
                    "operation not permitted",
                    "access is denied",
                    "accès refusé",
                )
            ):
                advice = {
                    "Darwin": "Exécutez le lanceur dans Terminal avec "
                    "le compte qui utilise Docker Desktop.",
                    "Windows": "Utilisez PowerShell avec le "
                    "compte qui utilise Docker Desktop.",
                }.get(
                    self.system,
                    "Vérifiez les droits Docker ou utilisez --sudo-docker.",
                )
                raise RuntimeError(f"Accès refusé au socket Docker. {advice}")
            return False
        os_type, version, memory, runtimes = info.stdout.strip().split(
            maxsplit=3
        )
        if start and int(version.split(".")[0]) < 28:
            raise RuntimeError(
                "Mettez Docker Engine à jour (28+ "
                "pour isoler le port local du réseau)."
            )
        if os_type != "linux":
            raise RuntimeError(
                "Utilisez des conteneurs Linux dans Docker Desktop."
            )
        self.info = {
            "MemTotal": int(memory),
            "Runtimes": json.loads(runtimes) or {},
        }
        return True

    def check(self, start: bool) -> None:
        """Contrôle le moteur avant de démarrer ou consulter les services."""
        self._check_context()
        if self._ready(start):
            self.run([*self.command, "compose", "version"])
            return
        if start and self.system in {"Darwin", "Windows"}:
            print(
                "Démarrage de Docker Desktop. Validez "
                "sa première ouverture si nécessaire."
            )
            if self.system == "Darwin":
                self.run(["open", "-a", "Docker"])
            else:
                exe = (
                    pathlib.Path(os.environ["ProgramFiles"])
                    / "Docker/Docker/Docker Desktop.exe"
                )
                subprocess.Popen([str(exe)])
            if wait_for(lambda: self._ready(start), 90):
                self.run([*self.command, "compose", "version"])
                return
        raise RuntimeError(
            "Docker inaccessible. Vérifiez le service, WSL 2 sous Windows "
            "ou les permissions du socket sous Linux (--sudo-docker)."
        )

    def existing_db(self, old: Mapping[str, str]) -> bool:
        """Détecte un volume PostgreSQL du même projet Compose."""
        name = old.get("COMPOSE_PROJECT_NAME") or re.sub(
            "[^a-z0-9_-]", "", self.root.name.lower()
        ).lstrip("_-")
        volumes = self.run(
            [
                *self.command,
                "volume",
                "ls",
                "-q",
                "--filter",
                f"label=com.docker.compose.project={name}",
                "--filter",
                "label=com.docker.compose.volume=pg_data",
            ],
            capture=True,
        )
        return bool(volumes.stdout.strip())

    def check_mounts(self) -> None:
        """Contrôle les montages avec l’identité effective du conteneur."""
        # Tester avec l’UID du conteneur tient compte des montages réseau,
        # de Docker Desktop, de Docker sans privilèges et de SELinux.
        probe_code = (
            "from tempfile import NamedTemporaryFile\n"
            "for path in ('/app/data', '/documents'):\n"
            "    with NamedTemporaryFile("
            "dir=path, prefix='.permission-') as temp:\n"
            "        temp.write(b'check')\n"
        )
        test = self.compose(
            "run",
            "--rm",
            "--no-deps",
            "-T",
            "backend",
            "python",
            "-c",
            probe_code,
            check=False,
        )
        if test.returncode:
            raise RuntimeError(
                "Le serveur ne peut pas écrire dans ses dossiers. "
                "Vérifiez le propriétaire et les permissions de ./data "
                "et du corpus, le partage Docker Desktop ou les "
                "droits SELinux. Lancez sous le compte propriétaire, "
                "avec --sudo-docker si nécessaire."
            )

    def models(self, tags: Iterable[str | None], update: bool) -> None:
        """Installe les modèles nécessaires une seule fois par référence."""
        if self.system == "Darwin":
            cmd = ["ollama"]
            env = dict(os.environ, OLLAMA_HOST="http://127.0.0.1:11434")
        else:
            self.compose(
                "up", "-d", "--wait", "--wait-timeout", "120", "ollama"
            )
            cmd = [
                *self.command,
                "compose",
                "--env-file",
                str(self.env_file),
                "exec",
                "-T",
                "ollama",
                "ollama",
            ]
            env = self.env
        for tag in dict.fromkeys(tags):
            if not tag or tag == "auto":
                continue
            if (
                not update
                and self.run(
                    [*cmd, "show", tag], capture=True, check=False, env=env
                ).returncode
                == 0
            ):
                print(f"{tag} déjà installé.")
            else:
                print(f"Téléchargement de {tag}…", flush=True)
                self.run([*cmd, "pull", tag], env=env)

    def export_ca(self) -> None:
        """Exporte l’autorité de confiance issue de la passerelle locale."""

        def available() -> bool:
            cert = self.compose(
                "exec",
                "-T",
                "gateway",
                "cat",
                "/data/caddy/pki/authorities/local/root.crt",
                capture=True,
                check=False,
            )
            if cert.returncode or not cert.stdout.startswith(
                "-----BEGIN CERTIFICATE-----"
            ):
                return False
            if self.ca.is_symlink():
                raise RuntimeError(
                    "Refus d’écrire le certificat dans un lien symbolique."
                )
            self.ca.write_text(cert.stdout, encoding="ascii")
            return True

        if not wait_for(available, 15):
            raise RuntimeError(
                "Certificat HTTPS indisponible. "
                "Consultez docker compose logs gateway."
            )

    def _ports_match(self, cfg: Mapping[str, str]) -> bool:
        self.compose("--profile", "*", "ps", "-a")
        published = self.compose(
            "port", "backend", "8000", capture=True, check=False
        ).stdout.strip()
        if published != f"127.0.0.1:{cfg['APP_PORT']}":
            print(
                "Application arrêtée ou publication "
                "différente de la configuration."
            )
            return False

        # En mode local, vérifier qu’aucune ancienne passerelle ne fonctionne
        # encore. La commande « port » exige un conteneur déployé.
        check = (
            ("port", "gateway", "443")
            if cfg["LAN_IP"]
            else ("ps", "--status", "running", "--services")
        )
        actual = self.compose(
            "--profile", "lan", *check, capture=True, check=False
        )
        valid = (
            actual.stdout.strip() == f"{cfg['LAN_IP']}:{cfg['LAN_PORT']}"
            if cfg["LAN_IP"]
            else "gateway" not in actual.stdout.splitlines()
        )
        if actual.returncode or not valid:
            print(
                "Publication HTTPS différente de la "
                "configuration. Contrôlez les ports ci-dessus."
            )
            return False

        return True

    @staticmethod
    def _report(cfg: Mapping[str, str], health: dict[str, object]) -> None:
        for key, label in (
            ("database", "PostgreSQL"),
            ("ollama", "Ollama"),
            ("chat_installed", "Réponse"),
            ("embed_installed", "Indexation"),
            ("verify_installed", "Vérificateur"),
        ):
            name = (
                health.get(key.replace("_installed", "_model"), "")
                if key.endswith("_installed")
                else ""
            )
            if key == "verify_installed" and cfg.get(
                "VERIFY_ENABLED", "true"
            ).lower() in {
                "false",
                "0",
                "no",
            }:
                print("Vérificateur   désactivé")
            else:
                status = "prêt" if health.get(key) else "indisponible"
                print(f"{label:<15}{status}  {name}")

    def status(self, cfg: Mapping[str, str], wait: bool = False) -> bool:
        """Vérifie les ports, les sondes locales et le certificat réseau."""
        if not self._ports_match(cfg):
            return False
        health: dict[str, object] = {}

        def ready() -> bool:
            nonlocal health
            health = probe("127.0.0.1", cfg["APP_PORT"])
            return health.get("status") == "ok"

        ok = wait_for(ready, 60 if wait else 1)
        self._report(cfg, health)
        if cfg["LAN_IP"]:
            if wait:
                self.export_ca()
            lan_ok = wait_for(
                lambda: (
                    probe(cfg["LAN_IP"], cfg["LAN_PORT"], ca=self.ca).get(
                        "status"
                    )
                    == "ok"
                ),
                10 if wait else 1,
            )
            print(
                "HTTPS       "
                + (
                    "vérifié depuis le serveur"
                    if lan_ok
                    else "indisponible ou certificat invalide"
                )
            )
            ok = ok and lan_ok
        return ok
