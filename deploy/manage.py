"""Installer et gérer les services Compose locaux avec la bibliothèque standard de Python 3.9+."""

import argparse
import hashlib
import http.client
import ipaddress
import json
import os
import platform
import re
import secrets
import shutil
import socket
import ssl
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from backend import hardware  # noqa: E402
from deploy import storage  # noqa: E402

SYSTEM = platform.system()
ENV = ROOT / ".env"
CA = ROOT / "local-legal-ca.crt"
PRIVATE = tuple(map(ipaddress.ip_network, ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")))
KEY = re.compile(r"^\s*([A-Za-z_][A-Za-z_0-9]*)\s*=\s*(.*)$")


def cli(argv=None):
    parser = argparse.ArgumentParser(description="Installer et exploiter le serveur documentaire.")
    parser.add_argument(
        "action",
        nargs="?",
        default="install",
        choices=["install", "plan", "status", "doctor", "start", "stop", "update", "uninstall"],
    )
    parser.add_argument(
        "--with-prerequisites",
        action="store_true",
        help="installer aussi les prérequis via le lanceur",
    )
    parser.add_argument(
        "--sudo-docker", action="store_true", help="exécuter Docker avec sudo sous Linux"
    )
    parser.add_argument("--organization", help="nom du service affiché dans l’application")
    parser.add_argument("--corpus", help="dossier documentaire inscriptible du serveur")
    parser.add_argument("--port", type=int, help="port HTTP local (8000)")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--lan", metavar="IP", help="publier en HTTPS sur cette IPv4 privée")
    group.add_argument("--local", action="store_true", help="retirer la publication réseau")
    parser.add_argument("--lan-port", type=int, help="port HTTPS partagé (8443)")
    parser.add_argument("--model", help="auto ou identifiant du modèle Mistral")
    parser.add_argument("--gpu", choices=["auto", "cpu", "nvidia", "amd"])
    parser.add_argument(
        "--project-name",
        help="nom du projet Docker Compose pour une première installation isolée",
    )
    args = parser.parse_args(argv)
    if args.project_name is not None and (
        args.action not in {"plan", "install"}
        or not re.fullmatch(r"[a-z0-9][a-z0-9_-]*", args.project_name)
    ):
        parser.error("--project-name exige plan ou install et un nom Compose en minuscules.")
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
            parser.error("Pour modifier la configuration, utilisez install ou update.")
    return args


def run(cmd, *, capture=False, check=True, env=None, timeout=None):
    result = subprocess.run(
        cmd,
        cwd=ROOT,
        capture_output=capture,
        text=True,
        env=env,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )
    if check and result.returncode:
        # Ne jamais journaliser la configuration résolue par Compose ni l’environnement.
        raise RuntimeError(f"Échec de {' '.join(map(str, cmd))} (code {result.returncode}).")
    return result


def contents(path):
    if path.is_symlink():
        raise ValueError(f"Le fichier {path.name} ne doit pas être un lien symbolique.")
    return path.read_bytes() if path.exists() else None


def read_config(path=None):
    raw_file = contents(path or ENV)
    settings = {}
    if raw_file:
        for number, line in enumerate(raw_file.decode("utf-8-sig").splitlines(), 1):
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


def config_bytes(values, source):
    # Conserver les commentaires et les options réglées manuellement.
    previous = (source or b"").decode("utf-8-sig").splitlines()
    lines = [line for line in previous if not ((match := KEY.match(line)) and match[1] in values)]
    for key, value in values.items():
        quoted = json.dumps(str(value).replace("$", "$$"), ensure_ascii=False)
        lines.append(f"{key}={quoted}")
    return ("\n".join(lines) + "\n").encode()


def write_config(values):
    original = contents(ENV)
    atomic_write(ENV, config_bytes(values, original), original)


def atomic_write(target, data, expected):
    fd, filename = tempfile.mkstemp(dir=ROOT, prefix=".env.", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as file:
            if SYSTEM == "Windows":
                identity = run(["whoami", "/user", "/fo", "csv", "/nh"], capture=True).stdout
                sid = re.search(r"S-1-(?:[0-9]+-)+[0-9]+", identity)
                if not sid:
                    raise RuntimeError("Impossible de restreindre le fichier .env à votre compte.")
                run(
                    ["icacls", filename, "/inheritance:r", "/grant:r", f"*{sid[0]}:F"], capture=True
                )
            file.write(data)
            file.flush()
            os.fsync(file.fileno())
        if contents(target) != expected:
            raise RuntimeError(f"{target.name} a changé. Aucun remplacement effectué.")
        os.replace(filename, target)
    finally:
        Path(filename).unlink(missing_ok=True)


@contextmanager
def installation_lock():
    # Le noyau libère le verrou même après un arrêt brutal. Conserver le fichier
    # tant que d’autres lanceurs peuvent encore l’ouvrir ou détenir le verrou.
    path = ROOT / ".env.lock.tmp"
    if path.is_symlink():
        raise ValueError(f"{path.name} ne doit pas être un lien symbolique.")
    with path.open("a+b") as lock:
        try:
            if os.name == "nt":
                import msvcrt

                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise RuntimeError("Une autre opération sur le serveur est déjà en cours.") from exc
        yield


class ConfigChange:
    """Conserver la configuration jusqu’à validation de Compose, du service et du HTTPS éventuel."""

    def __init__(self):
        self.original = contents(ENV)
        self.path = ROOT / ".env.pending.tmp"
        self.pending = contents(self.path)
        self.interrupted = self.pending is not None
        if self.interrupted:
            _, _, body = self.pending.partition(b"\n")
            if not body or (self.pending != self.encode(body) and self.original != body):
                raise RuntimeError(
                    "Conflit entre .env et .env.pending.tmp. Conservez les deux fichiers privés, "
                    "vérifiez les modifications et le mot de passe de la base avant toute reprise."
                )

    def encode(self, body):
        # Compose ignore ce commentaire. L’empreinte détecte les modifications de l’un
        # ou l’autre fichier après une interruption, même à la première installation.
        base = self.original if self.original is not None else b"\x00"
        digest = hashlib.sha256(base + b"\x00" + body).hexdigest()
        return f"# local-legal-v1 {digest}\n".encode() + body

    def stage(self, cfg):
        self.check()
        self.body = config_bytes(cfg, self.original)
        new = self.encode(self.body)
        atomic_write(self.path, new, self.pending)
        self.pending = new

    def check(self):
        if contents(ENV) != self.original or contents(self.path) != self.pending:
            raise RuntimeError("Configuration modifiée pendant l’opération. Aucun écrasement.")

    def discard(self):
        if contents(self.path) == self.pending:
            self.path.unlink(missing_ok=True)

    def commit(self):
        self.check()
        atomic_write(ENV, self.body, self.original)
        try:
            self.discard()
        except OSError:
            print(
                "Configuration enregistrée. Fichier temporaire à conserver privé.", file=sys.stderr
            )


def validate_network(cfg, check_address=False):
    for key in ("APP_PORT", "LAN_PORT"):
        if not cfg[key].isdecimal() or not 1 <= int(cfg[key]) <= 65535:
            raise ValueError(f"{key} doit être entre 1 et 65535.")
    if cfg["LAN_IP"]:
        address = ipaddress.IPv4Address(cfg["LAN_IP"])
        if not any(address in net for net in PRIVATE):
            raise ValueError(
                "--lan exige une IPv4 privée du serveur (10.x, 172.16 à 31.x, 192.168.x)."
            )
        if check_address:
            with socket.socket() as sock:
                try:
                    sock.bind((str(address), 0))
                except OSError as exc:
                    raise ValueError(
                        f"L’adresse {address} n’est pas disponible sur ce serveur."
                    ) from exc


def configuration(args, old, engine=None):
    cfg = {
        "APP_PORT": str(args.port if args.port is not None else old.get("APP_PORT", 8000)),
        "LAN_PORT": str(args.lan_port if args.lan_port is not None else old.get("LAN_PORT", 8443)),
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
            "Le projet Docker ne peut pas être modifié sur une installation existante."
        )
    project = args.project_name or old.get("COMPOSE_PROJECT_NAME")
    if project:
        cfg["COMPOSE_PROJECT_NAME"] = project
    validate_network(cfg, args.action != "plan")
    if not cfg["ORGANIZATION_NAME"].strip() or not cfg["ORGANIZATION_NAME"].isprintable():
        raise ValueError("Nom d’organisme invalide.")
    corpus = Path(args.corpus or old.get("CORPUS_DIR") or "data/corpus").expanduser()
    corpus = (ROOT / corpus).resolve()
    home = Path.home().resolve()
    if corpus in {home, *home.parents, ROOT, *ROOT.parents, ROOT / "data"} or any(
        path in (corpus, *corpus.parents)
        for path in (ROOT / "backend", ROOT / "deploy", ROOT / ".git")
    ):
        raise ValueError("Choisissez un répertoire réservé aux documents.")
    if args.corpus and not corpus.is_dir():
        raise ValueError(f"Dossier documentaire introuvable : {corpus}")
    cfg["CORPUS_DIR"] = corpus.as_posix()
    gpu = cfg["GPU_REQUEST"]
    limit = None
    if SYSTEM != "Darwin" and engine:
        limit = round(engine["MemTotal"] / hardware.GIB) or None

    def model_plan(cpu):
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
            f"Accélérateur {gpu} non détecté. Vérifiez le pilote ou utilisez --gpu cpu."
        )
    if (
        gpu == "auto"
        and device == "nvidia"
        and SYSTEM == "Linux"
        and engine
        and "nvidia" not in engine["Runtimes"]
    ):
        print("Pilote NVIDIA détecté sans runtime Docker NVIDIA. Dimensionnement CPU.")
        result = model_plan(True)
        device = "cpu"
    for key in ("hardware_accelerator", "hardware_ram_gb", "hardware_vram_gb"):
        cfg[key.upper()] = str(result[key])
    files = ["docker-compose.yml"]
    if device in {"nvidia", "amd"}:
        files.append(f"deploy/{device}.yml")
    cfg["COMPOSE_FILE"] = os.pathsep.join(files)
    native = SYSTEM == "Darwin"
    profiles = [] if native else ["engine"]
    if cfg["LAN_IP"]:
        profiles.append("lan")
    cfg["COMPOSE_PROFILES"] = ",".join(profiles)
    cfg["APP_OLLAMA_HOST"] = (
        "http://host.docker.internal:11434" if native else "http://ollama:11434"
    )
    embed = cfg["EMBED_MODEL"]
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._:-]*", embed) or "cloud" in embed.lower():
        raise ValueError("EMBED_MODEL doit être un identifiant Ollama local.")
    if args.action != "plan" or SYSTEM == "Windows" or os.getuid() != 0:
        cfg["APP_UID"], cfg["APP_GID"] = storage.identity(
            SYSTEM, old, provision=args.action != "plan" and args.with_prerequisites
        )
    return cfg, result


def provision_secrets(cfg, old, existing_db=False):
    password = old.get("POSTGRES_PASSWORD")
    if existing_db and not password:
        raise ValueError(
            "Volume PostgreSQL existant. Renseignez son POSTGRES_PASSWORD actuel dans .env avant la reprise."
        )
    if password and not re.fullmatch(r"[a-zA-Z0-9._~-]+", password):
        raise ValueError(
            "POSTGRES_PASSWORD doit être compatible avec une URL. Consultez docs/installation.md."
        )
    cfg["POSTGRES_PASSWORD"] = password or secrets.token_urlsafe(32)
    for key in ("LOCAL_LEGAL_ADMIN_TOKEN", "LOCAL_LEGAL_USER_TOKEN"):
        cfg[key] = old.get(key) or secrets.token_urlsafe(32)
        if not re.fullmatch(r"[A-Za-z0-9._~-]{32,}", cfg[key]):
            raise ValueError(
                f"{key} doit contenir au moins 32 caractères (lettres, chiffres, point, tiret, ~ ou _)."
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
        raise ValueError("Les deux jetons et le mot de passe PostgreSQL doivent être distincts.")
    if cfg["LAN_IP"] and (
        len(cfg["POSTGRES_PASSWORD"]) < 16 or cfg["POSTGRES_PASSWORD"] == "local_legal"
    ):
        raise ValueError(
            "Changez le mot de passe PostgreSQL avant de partager sur le réseau. Voir docs/installation.md."
        )


def explain(cfg, result=None):
    if cfg.get("COMPOSE_PROJECT_NAME"):
        print("Projet Docker", cfg["COMPOSE_PROJECT_NAME"])
    print(f"Organisme   {cfg['ORGANIZATION_NAME']}\nDocuments   {cfg['CORPUS_DIR']} → /documents")
    if result:
        print(
            f"Matériel    {result['hardware_ram_gb']} Gio RAM • {result['hardware_accelerator']} • "
            f"{result['hardware_vram_gb']} Gio VRAM dédiée"
        )
        print(
            f"Modèles     {result['chat_model']} + {cfg['EMBED_MODEL']} • contexte {result['num_ctx']} jetons"
        )
        if result["verify_model"]:
            print(
                f"Contrôle    {result['verify_model']} • contexte {result['verify_num_ctx']} jetons"
            )
        else:
            print("Contrôle    vérification des réponses désactivée")
        free = shutil.disk_usage(ROOT).free // hardware.GIB
        total = result["download_gib"] + result["verify_download_gib"]
        print(
            f"Stockage    {free} Gio libres ici • modèles de réponse et contrôle ≈ {total} Gio hors indexation"
        )
        if free < total + 12:
            print(
                "Attention, contrôlez l’espace disponible sur le volume Docker ou Ollama avant le téléchargement."
            )
        for warning in result["warnings"]:
            print("Attention,", warning)
    elif cfg.get("HARDWARE_ACCELERATOR"):
        print(
            f"Matériel    {cfg['HARDWARE_RAM_GB']} Gio RAM • {cfg['HARDWARE_ACCELERATOR']} • "
            f"{cfg['HARDWARE_VRAM_GB']} Gio VRAM dédiée"
        )
    print(f"Serveur     http://127.0.0.1:{cfg['APP_PORT']} (sur cette machine uniquement)")
    if cfg["LAN_IP"]:
        print(
            f"Réseau      https://{cfg['LAN_IP']}:{cfg['LAN_PORT']} (HTTPS, filtrer le port TCP au pare-feu)"
        )
        print(
            "            Faire approuver local-legal-ca.crt par la DSI avant connexion depuis les postes."
        )
    else:
        print(
            "Réseau      publication désactivée. Pour partager, relancer install --lan IP_PRIVÉE_DU_SERVEUR."
        )
    print("PostgreSQL  port 5432 interne à Docker.")
    if SYSTEM == "Darwin":
        print(
            "Ollama      service natif du Mac attendu sur 127.0.0.1:11434. Contrôlez ses réglages d’écoute."
        )
    else:
        print("Ollama      port 11434 interne à Docker.")


def wait_for(check, attempts=60):
    for attempt in range(attempts):
        if check():
            return True
        if attempt + 1 < attempts:
            time.sleep(2)
    return False


def probe(host, port, path="/health/ready", ca=None):
    """Se connecter directement sans transmettre d’adresse locale au proxy HTTP du système."""
    try:
        if ca:
            connection = http.client.HTTPSConnection(
                host, int(port), timeout=4, context=ssl.create_default_context(cafile=str(ca))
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


def native_ollama(model, verifier=None):
    version = probe("127.0.0.1", 11434, "/api/version").get("version")
    if not shutil.which("ollama"):
        raise RuntimeError("Installez Ollama ou relancez ./install.command --with-prerequisites.")
    if not version:
        if Path("/Applications/Ollama.app").exists():
            run(["open", "-a", "Ollama"])
        else:
            run(["brew", "services", "start", "ollama"])
        wait_for(lambda: probe("127.0.0.1", 11434, "/api/version").get("version"), 30)
        version = probe("127.0.0.1", 11434, "/api/version").get("version")
    if not version:
        raise RuntimeError("Ollama ne répond pas sur 127.0.0.1:11434.")
    if any(tag and tag.startswith("mistral-5-") for tag in (model, verifier)) and tuple(
        map(int, re.findall(r"\d+", version)[:3])
    ) < (
        0,
        40,
        25,
    ):
        raise RuntimeError("Mistral 5 requiert Ollama 0.40.25+. Mettez à jour le moteur natif.")
    print("Ollama natif", version)


class Docker:
    def __init__(self, sudo):
        self.command = ["sudo", "docker"] if sudo else ["docker"]
        self.env = os.environ.copy()
        self.env_file = ENV

    def compose(self, *args, **kwargs):
        return run(
            [*self.command, "compose", "--env-file", str(self.env_file), *args],
            env=self.env,
            **kwargs,
        )

    def check(self, start):
        if not shutil.which("docker"):
            raise RuntimeError("Docker introuvable. Relancez avec --with-prerequisites.")
        context = run(
            [*self.command, "context", "inspect", "--format", "{{.Endpoints.docker.Host}}"],
            capture=True,
        ).stdout.strip()
        endpoint = os.getenv("DOCKER_HOST") or context
        if not all(host.startswith(("unix://", "npipe://")) for host in (context, endpoint)):
            raise RuntimeError("Choisissez un contexte Docker local, sans connexion distante.")

        def ready():
            info = run(
                [
                    *self.command,
                    "info",
                    "--format",
                    "{{.OSType}} {{.ServerVersion}} {{.MemTotal}} {{json .Runtimes}}",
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
                        "Darwin": "Exécutez le lanceur dans Terminal avec le compte qui utilise Docker Desktop.",
                        "Windows": "Utilisez PowerShell avec le compte qui utilise Docker Desktop.",
                    }.get(SYSTEM, "Vérifiez les droits Docker ou utilisez --sudo-docker.")
                    raise RuntimeError(f"Accès refusé au socket Docker. {advice}")
                return False
            os_type, version, memory, runtimes = info.stdout.strip().split(maxsplit=3)
            if start and int(version.split(".")[0]) < 28:
                raise RuntimeError(
                    "Mettez Docker Engine à jour (28+ pour isoler le port local du réseau)."
                )
            if os_type != "linux":
                raise RuntimeError("Utilisez des conteneurs Linux dans Docker Desktop.")
            self.info = {"MemTotal": int(memory), "Runtimes": json.loads(runtimes) or {}}
            return True

        if ready():
            run([*self.command, "compose", "version"])
            return
        if start and SYSTEM in {"Darwin", "Windows"}:
            print("Démarrage de Docker Desktop. Validez sa première ouverture si nécessaire.")
            if SYSTEM == "Darwin":
                run(["open", "-a", "Docker"])
            else:
                exe = Path(os.environ["ProgramFiles"]) / "Docker/Docker/Docker Desktop.exe"
                subprocess.Popen([str(exe)])
            if wait_for(ready, 90):
                run([*self.command, "compose", "version"])
                return
        raise RuntimeError(
            "Docker inaccessible. Vérifiez le service, WSL 2 sous Windows ou les permissions du socket sous Linux (--sudo-docker)."
        )

    def existing_db(self, old):
        name = old.get("COMPOSE_PROJECT_NAME") or re.sub(
            "[^a-z0-9_-]", "", ROOT.name.lower()
        ).lstrip("_-")
        volumes = run(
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

    def check_mounts(self):
        # Tester les droits avec l’UID réel du conteneur pour tenir compte de Docker
        # Desktop, de Docker sans privilèges, de SELinux et des montages réseau.
        probe_code = (
            "from tempfile import NamedTemporaryFile\n"
            "for path in ('/app/data', '/documents'):\n"
            "    with NamedTemporaryFile(dir=path, prefix='.permission-') as temp:\n"
            "        temp.write(b'check')\n"
        )
        test = self.compose(
            "run", "--rm", "--no-deps", "-T", "backend", "python", "-c", probe_code, check=False
        )
        if test.returncode:
            raise RuntimeError(
                "Le serveur ne peut pas écrire dans ses dossiers. Vérifiez le propriétaire et les permissions de ./data "
                "et du corpus, le partage Docker Desktop ou les droits SELinux. Lancez sous le compte propriétaire, "
                "avec --sudo-docker si nécessaire."
            )

    def models(self, tags, update):
        if SYSTEM == "Darwin":
            cmd = ["ollama"]
            env = dict(os.environ, OLLAMA_HOST="http://127.0.0.1:11434")
        else:
            self.compose("up", "-d", "--wait", "--wait-timeout", "120", "ollama")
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
                and run([*cmd, "show", tag], capture=True, check=False, env=env).returncode == 0
            ):
                print(f"{tag} déjà installé.")
            else:
                print(f"Téléchargement de {tag}…", flush=True)
                run([*cmd, "pull", tag], env=env)

    def export_ca(self):
        def available():
            cert = self.compose(
                "exec",
                "-T",
                "gateway",
                "cat",
                "/data/caddy/pki/authorities/local/root.crt",
                capture=True,
                check=False,
            )
            if cert.returncode or not cert.stdout.startswith("-----BEGIN CERTIFICATE-----"):
                return False
            if CA.is_symlink():
                raise RuntimeError("Refus d’écrire le certificat dans un lien symbolique.")
            CA.write_text(cert.stdout, encoding="ascii")
            return True

        if not wait_for(available, 15):
            raise RuntimeError(
                "Certificat HTTPS indisponible. Consultez docker compose logs gateway."
            )

    def status(self, cfg, wait=False):
        self.compose("--profile", "*", "ps", "-a")
        published = self.compose(
            "port", "backend", "8000", capture=True, check=False
        ).stdout.strip()
        if published != f"127.0.0.1:{cfg['APP_PORT']}":
            print("Application arrêtée ou publication différente de la configuration.")
            return False

        # La commande « port » exige un conteneur déployé. En mode local, vérifier
        # qu’aucune passerelle d’un ancien partage réseau ne fonctionne encore.
        check = (
            ("port", "gateway", "443")
            if cfg["LAN_IP"]
            else ("ps", "--status", "running", "--services")
        )
        actual = self.compose("--profile", "lan", *check, capture=True, check=False)
        valid = (
            actual.stdout.strip() == f"{cfg['LAN_IP']}:{cfg['LAN_PORT']}"
            if cfg["LAN_IP"]
            else "gateway" not in actual.stdout.splitlines()
        )
        if actual.returncode or not valid:
            print(
                "Publication HTTPS différente de la configuration. Contrôlez les ports ci-dessus."
            )
            return False

        def ready():
            self.health = probe("127.0.0.1", cfg["APP_PORT"])
            return self.health.get("status") == "ok"

        ok = wait_for(ready, 60 if wait else 1)
        for key, label in (
            ("database", "PostgreSQL"),
            ("ollama", "Ollama"),
            ("chat_installed", "Réponse"),
            ("embed_installed", "Indexation"),
            ("verify_installed", "Vérificateur"),
        ):
            name = (
                self.health.get(key.replace("_installed", "_model"), "")
                if key.endswith("_installed")
                else ""
            )
            if key == "verify_installed" and cfg.get("VERIFY_ENABLED", "true").lower() in {
                "false",
                "0",
                "no",
            }:
                print("Vérificateur   désactivé")
            else:
                print(f"{label:<15}{'prêt' if self.health.get(key) else 'indisponible'}  {name}")
        if cfg["LAN_IP"]:
            if wait:
                self.export_ca()
            lan_ok = wait_for(
                lambda: probe(cfg["LAN_IP"], cfg["LAN_PORT"], ca=CA).get("status") == "ok",
                10 if wait else 1,
            )
            print(
                "HTTPS       "
                + ("vérifié depuis le serveur" if lan_ok else "indisponible ou certificat invalide")
            )
            ok = ok and lan_ok
        return ok


def restore(docker, change, running, affected, old, cfg):
    """Tenter de rétablir les services actifs avant l’échec, sans restaurer volumes ou images."""
    if contents(change.path) != change.pending:
        raise RuntimeError("Configuration temporaire modifiée. Contrôlez les ports sans délai.")
    if contents(ENV) != change.original:
        # Ne pas transmettre à Compose des identifiants ou adresses modifiés en dehors du lanceur.
        docker.compose("--profile", "*", "stop", *sorted(affected))
        raise RuntimeError("Services concernés arrêtés. Vérifiez la modification de .env.")
    previous = set(running) & affected if old.get("LOCAL_LEGAL_ADMIN_TOKEN") else set()
    if (cfg["LAN_IP"], cfg["LAN_PORT"]) != (old.get("LAN_IP"), old.get("LAN_PORT")):
        # Ne pas rouvrir un accès réseau que l’administrateur souhaite fermer.
        previous.discard("gateway")
    stop = affected - previous
    if stop:
        docker.compose("--profile", "*", "stop", *sorted(stop))
    if previous:
        docker.env_file = ENV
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
            "Paramètres précédents réappliqués avec les images locales. Vérifiez status.",
            file=sys.stderr,
        )


def launch(docker, cfg, setup, old):
    if not cfg["LAN_IP"]:
        docker.compose("--profile", "lan", "stop", "gateway")
    print("[4/5] Démarrage du serveur" if setup else "Démarrage du serveur", flush=True)
    docker.compose("up", "-d", "--no-build", "--wait", "--wait-timeout", "180")
    print(
        ("[5/5] " if setup else "") + "Contrôle de la base, des modèles et des adresses",
        flush=True,
    )
    if not docker.status({**old, **cfg}, wait=True):
        raise RuntimeError(
            "Service indisponible ou dégradé. Vérifiez docker compose logs --tail 100 backend."
        )


def install(docker, cfg, result, old, change, update):
    change.stage(cfg)
    docker.env_file = change.path
    affected = set()
    running = set()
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
                "--profile", "*", "ps", "--status", "running", "--services", capture=True
            )
            running = set((getattr(processes, "stdout", None) or "").splitlines())
        if SYSTEM != "Darwin":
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
                f"Restauration incomplète. Vérifiez les services et leurs ports. {exc}",
                file=sys.stderr,
            )
        if change.path.exists():
            print(
                "Conservez .env.pending.tmp privé. Relancez la même commande avec ses options.",
                file=sys.stderr,
            )
        raise


def main(args):
    if args.action in {"install", "update", "start", "stop", "uninstall"}:
        with installation_lock():
            return operate(args)
    return operate(args)


def operate(args):
    setup = args.action in {"install", "update"}
    change = ConfigChange() if setup else None
    old = read_config()
    if args.action == "plan":
        print(
            "Simulation locale • aucune modification. Les limites Docker seront vérifiées à l’installation."
        )
        explain(*configuration(args, old))
        return 0
    start = setup or args.action == "start"
    pending = ROOT / ".env.pending.tmp"
    env_file = ENV
    if pending.exists():
        print(
            "Installation interrompue. Pour reprendre, relancez la même commande avec ses options."
        )
        if args.action == "start":
            raise RuntimeError("Terminez d’abord l’installation avec install ou update.")
        if not setup and not old.get("LOCAL_LEGAL_ADMIN_TOKEN"):
            ConfigChange()  # Vérifier le fichier en attente avant de l’utiliser.
            old = read_config(pending)
            env_file = pending
    if args.action != "install" and not old.get("LOCAL_LEGAL_ADMIN_TOKEN"):
        raise RuntimeError("Installation non configurée. Lancez install.")
    docker = Docker(args.sudo_docker)
    docker.env_file = env_file
    print(
        "[1/5] Vérification de Docker et du matériel" if setup else "Contrôle de Docker", flush=True
    )
    docker.check(start)
    if setup:
        saved = read_config(change.path) if change.interrupted else {}
        # Le mot de passe de reprise appartient au même projet que le volume.
        # Ne pas reprendre les autres réglages en attente (notamment le partage LAN).
        previous = dict(old)
        if saved:
            if old and old.get("COMPOSE_PROJECT_NAME") != saved.get("COMPOSE_PROJECT_NAME"):
                raise ValueError("Le projet Docker en attente diffère de la configuration active.")
            if saved.get("COMPOSE_PROJECT_NAME"):
                previous["COMPOSE_PROJECT_NAME"] = saved["COMPOSE_PROJECT_NAME"]
            elif args.project_name:
                raise ValueError(
                    "Relancez sans --project-name pour terminer l’installation en attente."
                )
        cfg, result = configuration(args, previous, docker.info)
        explain(cfg, result)
        provision_secrets(cfg, saved or old, docker.existing_db(cfg))
        if SYSTEM == "Darwin":
            native_ollama(result["chat_model"], result["verify_model"])
        print("[2/5] Préparation des dossiers et des accès", flush=True)
        storage.prepare(ROOT, cfg, SYSTEM)
    else:
        cfg = old
        validate_network(cfg)
    # Le lanceur gère ces réglages. Une ancienne variable d’environnement du terminal
    # ne doit pas modifier à l’insu de l’utilisateur le service, le modèle ou l’adresse réseau.
    for key in {*old, *cfg, "COMPOSE_PROJECT_NAME", "COMPOSE_PATH_SEPARATOR"}:
        docker.env.pop(key, None)
    if args.action == "doctor":
        return docker.compose(
            "exec", "-T", "backend", "python", "doctor.py", check=False
        ).returncode
    if args.action == "stop":
        docker.compose("--profile", "*", "stop")
        return 0
    if args.action == "uninstall":
        docker.compose("--profile", "*", "down")
        print(
            "Conteneurs retirés. Documents, configuration, volumes, certificats et modèles conservés."
        )
        return 0
    if args.action == "status":
        explain(cfg)
        if not docker.status(cfg):
            print(
                "Service indisponible ou dégradé. Vérifiez docker compose logs --tail 100 backend."
            )
            return 1
        if pending.exists():
            print("Services disponibles. L’installation reste à finaliser.")
            return 1
    elif setup:
        install(docker, cfg, result, old, change, args.action == "update")
    else:
        docker.compose("config", "--quiet")
        explain(cfg)
        if SYSTEM == "Darwin":
            native_ollama(cfg["CHAT_MODEL"], hardware.verification_choice(cfg))
        launch(docker, cfg, False, old)
    print(
        "Serveur prêt. Pour le premier accès, utilisez LOCAL_LEGAL_ADMIN_TOKEN de .env "
        "dans « Clé d’accès », puis créez les comptes dans « Administration »."
    )
    if start:
        explain(cfg)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(cli()))
    except (OSError, ValueError, KeyError, RuntimeError, subprocess.SubprocessError) as exc:
        sys.exit(f"Erreur — {exc}")
    except KeyboardInterrupt:
        sys.exit("Opération interrompue. Relancez la commande pour reprendre.")
