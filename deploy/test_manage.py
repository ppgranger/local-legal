"""Tests hors ligne du déploiement sans accès aux données personnelles."""

import contextlib
import io
import os
import pathlib
import tempfile
import types
import unittest
from unittest import mock

from deploy import compose
from deploy import manage
from deploy import planning


class Deployment(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = pathlib.Path(temp.name).resolve()
        for name, value in (
            ("ROOT", self.root),
            ("ENV", self.root / ".env"),
            ("SYSTEM", "Linux"),
        ):
            mocker = mock.patch.object(manage, name, value)
            mocker.start()
            self.addCleanup(mocker.stop)
        for key in ("getuid", "getgid"):
            identity = mock.patch.object(
                os, key, return_value=1000, create=True
            )
            identity.start()
            self.addCleanup(identity.stop)
        hardware = mock.patch.dict(
            os.environ, {"HARDWARE_RAM_GB": "32", "HARDWARE_ACCELERATOR": "cpu"}
        )
        hardware.start()
        self.addCleanup(hardware.stop)

    def test_plan_never_calls_docker_or_saves(self):
        with (
            mock.patch.object(manage, "run", side_effect=AssertionError),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            self.assertEqual(manage.main(manage.cli(["plan"])), 0)
        self.assertFalse(manage.ENV.exists())

    def test_local_and_lan_profiles(self):
        cfg, _ = manage.configuration(manage.cli(["plan"]), {})
        self.assertEqual(cfg["COMPOSE_PROFILES"], "engine")
        self.assertEqual(cfg["LAN_IP"], "")
        args = manage.cli(
            ["plan", "--lan", "192.168.15.6", "--lan-port", "9443"]
        )
        lan, _ = manage.configuration(args, cfg)
        self.assertEqual(lan["COMPOSE_PROFILES"], "engine,lan")
        self.assertEqual(lan["LAN_PORT"], "9443")
        cfg, _ = manage.configuration(manage.cli(["plan", "--local"]), lan)
        self.assertFalse(cfg["LAN_IP"])

    def test_refuse_non_lan_bindings(self):
        for ip in (
            "0.0.0.0",
            "127.0.0.1",
            "8.8.8.8",
            "::",
            "172.32.0.1",
            "169.254.1.2",
            "hostname",
        ):
            with self.subTest(ip=ip), self.assertRaises(ValueError):
                manage.configuration(manage.cli(["plan", "--lan", ip]), {})
        for port in ("-1", "0", "65536"):
            with self.subTest(port=port), self.assertRaises(ValueError):
                manage.configuration(manage.cli(["plan", "--port", port]), {})

    def test_only_allow_dedicated_corpus(self):
        for path in (self.root, self.root.parent, self.root / "missing"):
            with self.subTest(path=path), self.assertRaises(ValueError):
                manage.configuration(
                    manage.cli(["plan", "--corpus", str(path)]), {}
                )

    def test_native_macos_and_container_ram(self):
        with (
            mock.patch.object(manage, "SYSTEM", "Darwin"),
            mock.patch.dict(os.environ, HARDWARE_ACCELERATOR="metal"),
        ):
            cfg, _ = manage.configuration(
                manage.cli(["plan"]), {}, {"MemTotal": 8 * 1024**3}
            )
            self.assertEqual(cfg["HARDWARE_RAM_GB"], "32")
            self.assertEqual(cfg["COMPOSE_PROFILES"], "")
            self.assertIn("host.docker.internal", cfg["APP_OLLAMA_HOST"])
        with mock.patch.object(manage, "SYSTEM", "Windows"):
            cfg, _ = manage.configuration(
                manage.cli(["plan"]), {}, {"MemTotal": 8 * 1024**3}
            )
            self.assertEqual(cfg["HARDWARE_RAM_GB"], "8")
            self.assertEqual(cfg["COMPOSE_PROFILES"], "engine")

    def test_nvidia_fallback(self):
        engine = {"MemTotal": 16 * 1024**3, "Runtimes": {}}
        with mock.patch.dict(
            os.environ, HARDWARE_ACCELERATOR="nvidia", HARDWARE_VRAM_GB="16"
        ):
            with contextlib.redirect_stdout(io.StringIO()):
                cfg, _ = manage.configuration(manage.cli(["plan"]), {}, engine)
            self.assertEqual(cfg["HARDWARE_ACCELERATOR"], "cpu")
            engine["Runtimes"] = {"nvidia": {}}
            cfg, _ = manage.configuration(manage.cli(["plan"]), {}, engine)
            self.assertIn("nvidia.yml", cfg["COMPOSE_FILE"])

    def test_no_secret_rotation_or_disclosure(self):
        manage.ENV.write_text(
            "# notes\nVERIFY_ENABLED=false\n", encoding="utf-8"
        )
        cfg, _ = manage.configuration(
            manage.cli(["plan", "--organization", 'Service d’accueil #1 "$A"']),
            {},
        )
        planning.provision_secrets(cfg, {})
        manage.files().write(cfg)
        old = manage.read_config()
        self.assertEqual(old["VERIFY_ENABLED"], "false")
        self.assertIn("# notes", manage.ENV.read_text(encoding="utf-8"))
        self.assertEqual(old["ORGANIZATION_NAME"], cfg["ORGANIZATION_NAME"])
        if os.name != "nt":
            self.assertEqual(manage.ENV.stat().st_mode & 0o077, 0)
        stream = io.StringIO()
        with contextlib.redirect_stdout(stream):
            manage.explain(cfg)
        planning.provision_secrets(cfg, old, existing_db=True)
        for key in (
            "POSTGRES_PASSWORD",
            "LOCAL_LEGAL_ADMIN_TOKEN",
            "LOCAL_LEGAL_USER_TOKEN",
        ):
            self.assertNotIn(cfg[key], stream.getvalue())
            self.assertEqual(cfg[key], old[key])

    def test_old_volume_requires_its_password(self):
        with self.assertRaises(ValueError):
            planning.provision_secrets({"LAN_IP": ""}, {}, existing_db=True)
        with self.assertRaises(ValueError):
            planning.provision_secrets(
                {"LAN_IP": "10.0.0.1"}, {"POSTGRES_PASSWORD": "local_legal"}
            )

    def test_status_checks_healthy_backend_and_unexpected_lan_publication(self):
        docker = manage.Docker(False)
        cfg, _ = manage.configuration(manage.cli(["plan"]), {})
        for published, expected in (
            ("backend\npostgres", True),
            ("backend\ngateway", False),
        ):
            results = [
                None,
                types.SimpleNamespace(stdout="127.0.0.1:8000"),
                types.SimpleNamespace(stdout=published, returncode=0),
            ]
            with (
                mock.patch.object(docker, "compose", side_effect=results),
                mock.patch.object(
                    compose, "probe", return_value={"status": "ok"}
                ),
                contextlib.redirect_stdout(io.StringIO()),
            ):
                self.assertEqual(docker.status(cfg), expected)

    def test_uninstall_preserves_volumes(self):
        cfg, _ = manage.configuration(manage.cli(["plan"]), {})
        planning.provision_secrets(cfg, {})
        manage.files().write(cfg)
        with (
            mock.patch.object(manage.Docker, "check"),
            mock.patch.object(manage.Docker, "compose") as command,
            contextlib.redirect_stdout(io.StringIO()),
        ):
            self.assertEqual(manage.main(manage.cli(["uninstall"])), 0)
        command.assert_called_once_with("--profile", "*", "down")
        self.assertTrue(manage.ENV.exists())

    def test_windows_acl(self):
        with (
            mock.patch.object(manage, "SYSTEM", "Windows"),
            mock.patch.object(manage, "run") as process,
        ):
            process.return_value.stdout = (
                '"ORGANISME\\Marcel","S-1-5-21-1-2-3-1000"'
            )
            manage.files().write({"APP_PORT": "9000"})
        self.assertEqual(
            process.call_args.args[0][-1], "*S-1-5-21-1-2-3-1000:F"
        )
        self.assertEqual(manage.read_config()["APP_PORT"], "9000")

    def test_install_then_update(self):
        service = manage.Docker(False)
        service.info = {"MemTotal": 16 * 1024**3, "Runtimes": {}}
        with (
            mock.patch.object(manage, "Docker", return_value=service),
            mock.patch.object(service, "check"),
            mock.patch.object(
                service, "existing_db", side_effect=[False, True]
            ),
            mock.patch.object(
                service,
                "compose",
                return_value=types.SimpleNamespace(returncode=0),
            ) as command,
            mock.patch.object(service, "models") as models,
            mock.patch.object(service, "status", return_value=True),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            self.assertEqual(
                manage.main(
                    manage.cli(["install", "--model", "ministral-3:3b"])
                ),
                0,
            )
            first = manage.read_config()
            self.assertEqual(manage.main(manage.cli(["update"])), 0)
            self.assertEqual(first, manage.read_config())
        self.assertTrue((self.root / "data/corpus").is_dir())
        models.assert_called_with(["bge-m3", "ministral-3:3b", None], True)
        command.assert_any_call("pull", "--ignore-buildable")
        command.assert_any_call("build", "--pull", "backend")

    def test_mount_preflight_detects_permission_errors(self):
        docker = manage.Docker(False)
        with mock.patch.object(
            docker, "compose", return_value=types.SimpleNamespace(returncode=1)
        ) as command:
            with self.assertRaises(RuntimeError):
                docker.check_mounts()
        code = command.call_args.args[-1]
        compile(code, "<probe>", "exec")
        self.assertIn("/app/data", code)
        self.assertIn("/documents", code)

    def test_doctor_only_executes_on_the_running_server(self):
        cfg, _ = manage.configuration(manage.cli(["plan"]), {})
        planning.provision_secrets(cfg, {})
        manage.files().write(cfg)
        with (
            mock.patch.object(manage.Docker, "check") as check,
            mock.patch.object(
                manage.Docker,
                "compose",
                return_value=types.SimpleNamespace(returncode=1),
            ) as command,
            contextlib.redirect_stdout(io.StringIO()),
        ):
            self.assertEqual(manage.main(manage.cli(["doctor"])), 1)
        check.assert_called_once_with(False)
        command.assert_called_once_with(
            "exec", "-T", "backend", "python", "doctor.py", check=False
        )

    def test_verifier_and_num_ctx_follow_deployment(self):
        old = {"NUM_CTX": "8192", "VERIFY_MODEL": "mistral-5-nano:95b-a7b"}
        cfg, profile = manage.configuration(manage.cli(["plan"]), old)
        self.assertEqual(profile["verify_model"], old["VERIFY_MODEL"])
        self.assertEqual(profile["verify_num_ctx"], 4096)
        self.assertGreater(profile["verify_download_gib"], 0)
        stream = io.StringIO()
        with contextlib.redirect_stdout(stream):
            manage.explain(cfg, profile)
        self.assertIn(old["VERIFY_MODEL"], stream.getvalue())
        old.update(VERIFY_ENABLED="false", VERIFY_MODEL="ignorer")
        _, profile = manage.configuration(manage.cli(["plan"]), old)
        self.assertIsNone(profile["verify_model"])
        self.assertEqual(profile["verify_download_gib"], 0)

    def test_lan_checks_the_ip_using_the_exported_ca(self):
        cfg, _ = manage.configuration(
            manage.cli(["plan", "--lan", "192.168.10.24"]), {}
        )
        docker = manage.Docker(False)
        calls = [
            None,
            types.SimpleNamespace(stdout="127.0.0.1:8000"),
            types.SimpleNamespace(stdout="192.168.10.24:8443", returncode=0),
        ]
        with (
            mock.patch.object(docker, "compose", side_effect=calls),
            mock.patch.object(
                compose, "probe", side_effect=[{"status": "ok"}, {}]
            ) as probe,
            contextlib.redirect_stdout(io.StringIO()),
        ):
            self.assertFalse(docker.status(cfg))
        probe.assert_called_with("192.168.10.24", "8443", ca=manage.CA)

    def test_denied_mac_socket_does_not_trigger_a_second_desktop_launch(self):
        results = [
            types.SimpleNamespace(
                stdout="unix:///Users/test/.docker/run/docker.sock"
            ),
            types.SimpleNamespace(
                returncode=1,
                stderr="permission denied while trying "
                "to connect to the docker API",
            ),
        ]
        with (
            mock.patch.object(manage, "SYSTEM", "Darwin"),
            mock.patch.object(
                compose.shutil,
                "which",
                return_value="/usr/local/bin/docker",
            ),
            mock.patch.object(manage, "run", side_effect=results) as run,
            self.assertRaisesRegex(RuntimeError, "socket Docker.*Terminal"),
        ):
            manage.Docker(False).check(True)
        self.assertEqual(run.call_count, 2)

    def test_native_model_install_deduplicates_local_references(self):
        run = mock.Mock(return_value=types.SimpleNamespace(returncode=0))
        service = compose.Docker(
            False,
            root=self.root,
            env_file=self.root / ".env",
            ca=self.root / "ca.crt",
            system="Darwin",
            run=run,
        )
        tags = ["bge-m3", "auto", None, "bge-m3"]
        with contextlib.redirect_stdout(io.StringIO()):
            service.models(tags, update=False)
            service.models(tags, update=True)
        self.assertEqual(
            [call.args[0] for call in run.call_args_list],
            [["ollama", "show", "bge-m3"], ["ollama", "pull", "bge-m3"]],
        )
        self.assertEqual(
            run.call_args.kwargs["env"]["OLLAMA_HOST"],
            "http://127.0.0.1:11434",
        )
