"""Contrôles des permissions sans créer de compte ni changer de propriétaire."""

import os
import pathlib
import tempfile
import types
import unittest
from unittest import mock

from deploy import storage


class StorageTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = pathlib.Path(temporary.name).resolve()
        self.data = self.root / "data"
        self.corpus = self.data / "corpus"
        self.cfg = {
            "CORPUS_DIR": str(self.corpus),
            "APP_UID": "1200",
            "APP_GID": "1300",
        }

    def test_default_and_external_mounts(self):
        storage.prepare(self.root, self.cfg, "Windows")
        self.assertTrue(self.corpus.is_dir())
        self.cfg["CORPUS_DIR"] = str(self.root / "manquant")
        with self.assertRaises(RuntimeError):
            storage.prepare(self.root, self.cfg, "Windows")

    @mock.patch.object(os, "getuid", return_value=0, create=True)
    @mock.patch.dict(os.environ, {"SUDO_UID": "1301", "SUDO_GID": "1302"})
    def test_root_preserves_identity_or_uses_sudo_caller(self, _):
        self.assertEqual(storage.identity("Linux", self.cfg), ("1200", "1300"))
        self.assertEqual(storage.identity("Linux", {}), ("1301", "1302"))
        with self.assertRaises(ValueError):
            storage.identity("Linux", {"APP_UID": "0", "APP_GID": "0"})

    @unittest.skipIf(os.name == "nt", "Identité Unix")
    @mock.patch.object(os, "getuid", return_value=0)
    @mock.patch.dict(os.environ, {"SUDO_UID": "", "SUDO_GID": ""})
    def test_root_account_only_on_explicit_provision(self, _):
        account = types.SimpleNamespace(pw_uid=999, pw_gid=888)
        with (
            mock.patch(
                "pwd.getpwnam", side_effect=[KeyError(), KeyError(), account]
            ),
            mock.patch.object(storage.subprocess, "run") as command,
        ):
            with self.assertRaises(RuntimeError):
                storage.identity("Linux", {})
            command.assert_not_called()
            self.assertEqual(
                storage.identity("Linux", {}, provision=True), ("999", "888")
            )
            self.assertIn("--system", command.call_args.args[0])

    @unittest.skipIf(os.name == "nt", "Permissions Unix")
    @mock.patch.object(os, "getuid", return_value=0)
    def test_root_only_prepares_empty_skeleton(self, _):
        self.corpus.mkdir(parents=True)
        (self.corpus / ".gitkeep").touch()
        owner = types.SimpleNamespace(st_uid=0, st_gid=0, st_mode=0o755)
        with (
            mock.patch.object(os, "fstat", return_value=owner),
            mock.patch.object(os, "fchown") as assign,
            mock.patch.object(os, "fchmod"),
        ):
            storage.prepare(self.root, self.cfg, "Linux")
            self.assertEqual(assign.call_count, 2)
            self.assertEqual(assign.call_args.args[1:], (1200, 1300))
            assign.reset_mock()
            (self.corpus / "source.txt").write_text("intact", encoding="utf-8")
            with self.assertRaisesRegex(RuntimeError, "1200:1300"):
                storage.prepare(self.root, self.cfg, "Linux")
            assign.assert_not_called()
            external = self.root / "externe"
            external.mkdir()
            self.cfg["CORPUS_DIR"] = str(external)
            with self.assertRaisesRegex(RuntimeError, "externe"):
                storage.prepare(self.root, self.cfg, "Linux")
            assign.assert_not_called()

    @unittest.skipIf(os.name == "nt", "Liens symboliques Unix")
    def test_rejects_replaced_data_directory(self):
        other = self.root / "other"
        other.mkdir()
        self.data.symlink_to(other, target_is_directory=True)
        with self.assertRaises(ValueError):
            storage.prepare(self.root, self.cfg, "Linux")
        self.assertFalse(any(other.iterdir()))
