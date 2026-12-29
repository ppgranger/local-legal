"""Simulations hors ligne des interruptions de Docker Compose."""

import contextlib
import io
import os
import pathlib
import tempfile
import types
import unittest
from unittest import mock

from deploy import environment
from deploy import manage


class Recovery(unittest.TestCase):
    def setUp(self):
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        self.root = pathlib.Path(
            stack.enter_context(tempfile.TemporaryDirectory())
        ).resolve()
        self.pending = self.root / ".env.pending.tmp"
        self.output = io.StringIO()
        stack.enter_context(contextlib.redirect_stdout(self.output))
        stack.enter_context(contextlib.redirect_stderr(self.output))
        stack.enter_context(
            mock.patch.multiple(
                manage, ROOT=self.root, ENV=self.root / ".env", SYSTEM="Linux"
            )
        )
        for name in ("getuid", "getgid"):
            stack.enter_context(
                mock.patch.object(os, name, return_value=1000, create=True)
            )
        stack.enter_context(
            mock.patch.dict(
                os.environ, HARDWARE_RAM_GB="16", HARDWARE_ACCELERATOR="cpu"
            )
        )
        self.docker = manage.Docker(False)
        self.docker.info = {"MemTotal": 16 * 1024**3, "Runtimes": {}}
        stack.enter_context(
            mock.patch.object(manage, "Docker", return_value=self.docker)
        )
        stack.enter_context(mock.patch.object(self.docker, "check"))
        self.volumes = stack.enter_context(
            mock.patch.object(self.docker, "existing_db", return_value=False)
        )
        self.commands = []

        def compose(*args, **kwargs):
            self.commands.append((self.docker.env_file, args))
            return types.SimpleNamespace(
                returncode=0, stdout="postgres\nbackend\nollama\n"
            )

        self.compose = stack.enter_context(
            mock.patch.object(self.docker, "compose", side_effect=compose)
        )
        self.models = stack.enter_context(
            mock.patch.object(self.docker, "models")
        )
        self.status = stack.enter_context(
            mock.patch.object(self.docker, "status", return_value=True)
        )

    def invoke(self, *args):
        return manage.main(manage.cli(list(args)))

    def configured(self):
        self.invoke("install")
        self.volumes.return_value = True
        self.commands.clear()
        return manage.ENV.read_bytes()

    def test_only_commit_when_healthy(self):
        before = self.configured()

        def verify(cfg, wait):
            self.assertTrue(wait)
            self.assertEqual(self.docker.env_file, self.pending)
            self.assertEqual(manage.ENV.read_bytes(), before)
            self.assertEqual(
                manage.read_config(self.pending)["APP_PORT"], "8123"
            )
            self.assertEqual(cfg["APP_PORT"], "8123")
            return True

        self.status.side_effect = verify
        self.assertEqual(self.invoke("update", "--port", "8123"), 0)
        self.assertEqual(manage.read_config()["APP_PORT"], "8123")
        self.assertFalse(self.pending.exists())
        self.assertTrue(all(path == self.pending for path, _ in self.commands))

    def test_build_failure_does_not_touch_running_stack(self):
        before = self.configured()
        self.compose.side_effect = [
            None,
            None,
            RuntimeError("échec de construction"),
        ]
        with self.assertRaisesRegex(RuntimeError, "construction"):
            self.invoke("update", "--port", "8181")
        self.assertEqual(manage.ENV.read_bytes(), before)
        self.assertFalse(self.pending.exists())
        self.assertEqual(
            self.compose.call_args.args, ("build", "--pull", "backend")
        )

    def test_degraded_service_reapplies_previous_settings(self):
        before = self.configured()
        self.status.return_value = False
        with self.assertRaisesRegex(RuntimeError, "dégradé"):
            self.invoke("update", "--port", "8123")
        self.assertEqual(manage.ENV.read_bytes(), before)
        self.assertFalse(self.pending.exists())
        path, rollback = self.commands[-1]
        self.assertEqual(path, manage.ENV)
        self.assertEqual(rollback[:3], ("--profile", "*", "up"))
        self.assertEqual(rollback[-3:], ("backend", "ollama", "postgres"))
        self.assertNotIn("gateway", rollback)
        self.assertFalse(
            any("down" in cmd or "rm" in cmd for _, cmd in self.commands)
        )

    def test_interrupted_install_keeps_secrets_and_allows_retry(
        self,
    ):
        self.status.side_effect = KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt):
            self.invoke("install", "--port", "8123")
        self.assertFalse(manage.ENV.exists())
        saved = manage.read_config(self.pending)
        if os.name != "nt":
            self.assertFalse(self.pending.stat().st_mode & 0o077)
        with self.assertRaisesRegex(RuntimeError, "Terminez"):
            self.invoke("start")
        self.assertEqual(self.invoke("stop"), 0)
        self.assertEqual(
            self.commands[-1], (self.pending, ("--profile", "*", "stop"))
        )
        self.volumes.return_value = True
        self.status.side_effect = None
        self.assertEqual(self.invoke("install", "--port", "8123"), 0)
        self.assertEqual(manage.read_config(), saved)
        self.assertFalse(self.pending.exists())
        for key in (
            "POSTGRES_PASSWORD",
            "LOCAL_LEGAL_ADMIN_TOKEN",
            "LOCAL_LEGAL_USER_TOKEN",
        ):
            self.assertNotIn(saved[key], self.output.getvalue())

    def test_hard_interruption_does_not_enable_a_new_lan_on_retry(self):
        before = self.configured()
        cfg, _ = manage.configuration(
            manage.cli(["plan", "--lan", "192.168.0.4"]), manage.read_config()
        )
        environment.ConfigChange(manage.files()).stage(cfg)
        self.assertEqual(manage.ENV.read_bytes(), before)
        self.assertEqual(self.invoke("update"), 0)
        self.assertEqual(manage.read_config()["LAN_IP"], "")
        self.assertFalse(self.pending.exists())

    def test_isolated_install_uses_its_own_volume_and_keeps_project_on_retry(
        self,
    ):
        project = "local-legal-recette"
        self.status.side_effect = KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt):
            self.invoke("install", "--local", "--project-name", project)
        self.assertEqual(
            self.volumes.call_args.args[0]["COMPOSE_PROJECT_NAME"], project
        )
        pending = manage.read_config(self.pending)
        self.assertEqual(pending["COMPOSE_PROJECT_NAME"], project)
        self.volumes.return_value = True
        self.status.side_effect = None
        with self.assertRaisesRegex(ValueError, "projet Docker"):
            self.invoke("install", "--project-name", "autre")
        self.assertEqual(self.invoke("install", "--local"), 0)
        self.assertEqual(
            self.volumes.call_args.args[0]["COMPOSE_PROJECT_NAME"], project
        )
        self.assertEqual(manage.read_config(), pending)
        self.assertEqual(self.invoke("update"), 0)
        self.assertEqual(manage.read_config()["COMPOSE_PROJECT_NAME"], project)
        with self.assertRaisesRegex(ValueError, "projet Docker"):
            self.invoke("install", "--project-name", "autre")

    def test_no_project_switch_or_password_guess_on_an_existing_volume(self):
        self.volumes.return_value = True
        with self.assertRaisesRegex(ValueError, "Volume PostgreSQL existant"):
            self.invoke("install", "--project-name", "local-legal-recette")
        self.assertFalse(manage.ENV.exists())
        self.assertFalse(self.pending.exists())
        self.assertFalse(self.commands)
        self.volumes.return_value = False
        self.configured()
        with self.assertRaisesRegex(ValueError, "projet Docker"):
            self.invoke("install", "--project-name", "autre")
        self.assertFalse(self.commands)

    def test_user_change_during_launch_is_preserved(self):
        before = self.configured()
        edited = before + b"# user changes\n"

        def edit(*args, **kwargs):
            manage.ENV.write_bytes(edited)
            return True

        self.status.side_effect = edit
        with self.assertRaisesRegex(RuntimeError, "modifiée"):
            self.invoke("update")
        self.assertEqual(manage.ENV.read_bytes(), edited)
        self.assertIn("stop", self.commands[-1][1])
        self.assertTrue(self.pending.exists())
        with self.assertRaisesRegex(RuntimeError, "Conflit"):
            self.invoke("update")
        self.assertEqual(manage.ENV.read_bytes(), edited)

    def test_conflicting_pending_file_is_never_overwritten(self):
        before = self.configured()
        self.pending.write_bytes(b"edited")
        with self.assertRaisesRegex(RuntimeError, "Conflit"):
            self.invoke("update")
        self.assertEqual(manage.ENV.read_bytes(), before)
        self.assertEqual(self.pending.read_bytes(), b"edited")
        self.assertEqual(self.commands, [])

    def test_no_concurrent_installation(self):
        with (
            manage.files().lock(),
            self.assertRaisesRegex(RuntimeError, "déjà en cours"),
        ):
            self.invoke("install")
        self.assertFalse(manage.ENV.exists())
        self.assertEqual(self.invoke("install"), 0)

    def test_commit_requires_a_staged_configuration(self):
        before = self.configured()
        change = environment.ConfigChange(manage.files())
        with self.assertRaisesRegex(RuntimeError, "non préparée"):
            change.commit()
        self.assertEqual(manage.ENV.read_bytes(), before)
        self.assertFalse(change.path.exists())
