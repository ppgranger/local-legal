"""Teste les profils avec la seule bibliothèque standard de Python."""

import contextlib
import ctypes
import io
import json
import os
import subprocess
import sys
import unittest
from unittest import mock

import hardware

Q8 = "ministral-3:14b-instruct-2512-q8_0"


class HardwareTests(unittest.TestCase):
    def setUp(self):
        variables = {k: "" for k in os.environ if k.startswith("HARDWARE_")}
        variables.update(CHAT_MODEL="", NUM_CTX="")
        env = mock.patch.dict(os.environ, variables)
        env.start()
        self.addCleanup(env.stop)

    @staticmethod
    def host(ram, accelerator="cpu", vram=0):
        os.environ.update(
            HARDWARE_RAM_GB=str(ram),
            HARDWARE_ACCELERATOR=accelerator,
            HARDWARE_VRAM_GB=str(vram),
        )

    def test_automatic_tiers(self):
        for ram, gpu, vram, tag, context in (
            (8, "cpu", 0, "ministral-3:3b", 4096),
            (16, "cpu", 0, "ministral-3:8b", 8192),
            (32, "cpu", 0, "ministral-3:14b", 8192),
            (48, "cpu", 0, Q8, 8192),
            (24, "metal", 0, "ministral-3:14b", 8192),
            (32, "metal", 0, Q8, 16384),
            (64, "nvidia", 6, "ministral-3:3b", 4096),
            (32, "nvidia", 12, "ministral-3:8b", 8192),
            (32, "amd", 16, "ministral-3:14b", 8192),
            (16, "nvidia", 24, Q8, 16384),
            (384, "nvidia", 256, Q8, 32768),
        ):
            with self.subTest(ram=ram, gpu=gpu, vram=vram):
                self.host(ram, gpu, vram)
                result = hardware.profile()
                self.assertEqual(result["chat_model"], tag)
                self.assertEqual(result["num_ctx"], context)
                self.assertEqual(result["recommended_model"], tag)
                self.assertEqual(result["warnings"], [])

    def test_unknown_or_insufficient_memory(self):
        for ram in (0, 4):
            self.host(ram)
            result = hardware.profile()
            self.assertEqual(result["chat_model"], "ministral-3:3b")
            self.assertFalse(result["compatible_models"])
            self.assertTrue(result["warnings"])

    def test_container_limits_and_missing_gpu_runtime(self):
        self.host(64, "nvidia", 24)
        result = hardware.profile(cpu_only=True, ram_limit_gib=12)
        self.assertEqual(result["hardware_ram_gb"], 12)
        self.assertEqual(result["hardware_accelerator"], "cpu")
        self.assertEqual(result["hardware_vram_gb"], 0)
        self.assertEqual(result["chat_model"], "ministral-3:3b")
        self.assertTrue(result["warnings"])

    def test_auto_fallback_uses_strongest_compatible_local_tag(self):
        self.host(32)
        tags = [
            "ministral-3:latest",
            "ministral-3:3b",
            "mistral-small3.2:24b",
            "other:cloud",
        ]
        result = hardware.profile(installed=tags)
        self.assertEqual(result["chat_model"], "ministral-3:latest")
        self.assertEqual(result["recommended_model"], "ministral-3:14b")
        self.assertTrue(result["warnings"])

    def test_auto_respects_previous_install(self):
        self.host(32, "metal")
        for alias in (
            "mistral-small3.2",
            "mistral-small3.2:latest",
            "mistral-small3.2:24b",
        ):
            result = hardware.profile(installed=[alias, "bge-m3:latest"])
            self.assertEqual(result["chat_model"], alias)
            self.assertEqual(result["recommended_model"], Q8)
            self.assertIn("repli", result["warnings"][0])
            self.assertEqual(
                hardware.profile(installed=[alias, Q8])["chat_model"], Q8
            )

    def test_auto_does_not_fall_back_to_preview_or_cloud(self):
        self.host(128, "metal")
        result = hardware.profile(
            installed=["mistral-5-nano:95b-a7b", "mistral-large-4:cloud"]
        )
        self.assertEqual(result["chat_model"], result["recommended_model"])
        self.assertTrue(result["warnings"])

    def test_manual_choice_never_replaced(self):
        self.host(8)
        result = hardware.profile(
            "mistral-small3.2:24b", installed=["ministral-3:3b"]
        )
        self.assertEqual(result["chat_model"], "mistral-small3.2:24b")
        self.assertFalse(result["automatic"])
        self.assertTrue(result["warnings"])

    def test_verifier_inherits_effective_chat_model_or_is_disabled(self):
        self.host(32, "metal")
        for choice in ("", "auto"):
            result = hardware.profile(
                verify_model=choice, installed=["ministral-3:3b"]
            )
            self.assertEqual(result["verify_model"], "ministral-3:3b")
            self.assertEqual(result["verify_num_ctx"], result["num_ctx"])
            self.assertEqual(result["verify_download_gib"], 0)
        choice = hardware.verification_choice(
            {"VERIFY_ENABLED": "No", "VERIFY_MODEL": "unused"}
        )
        self.assertIsNone(choice)
        disabled = hardware.profile(verify_model=choice)
        self.assertIsNone(disabled["verify_model"])
        self.assertIsNone(disabled["verify_num_ctx"])
        self.assertEqual(disabled["verify_download_gib"], 0)

    def test_distinct_verifier_uses_same_docker_limit_and_warns(self):
        self.host(128, "nvidia", 96)
        verifier = "mistral-5-nano:95b-a7b"
        result = hardware.profile(
            cpu_only=True,
            ram_limit_gib=16,
            installed=["ministral-3:8b"],
            verify_model=verifier,
        )
        self.assertEqual(result["num_ctx"], 8192)
        self.assertEqual(result["verify_model"], verifier)
        self.assertEqual(result["verify_num_ctx"], 4096)
        self.assertEqual(result["verify_download_gib"], 51)
        for word in ("absent", "Ressources", "licence", "préversion", "4096"):
            self.assertTrue(
                any(verifier in w and word in w for w in result["warnings"])
            )
        with self.assertRaises(ValueError):
            hardware.profile(verify_model="autre:cloud")

    def test_installer_context_takes_precedence_over_shell(self):
        self.host(32, "metal")
        os.environ["NUM_CTX"] = "32768"
        result = hardware.profile(verify_model="ministral-3:3b", num_ctx="6144")
        self.assertEqual(result["num_ctx"], 6144)
        self.assertEqual(result["verify_num_ctx"], 6144)
        self.assertEqual(hardware.profile(num_ctx="")["num_ctx"], 16384)
        with self.assertRaises(ValueError):
            hardware.profile(num_ctx="invalid")

    def test_latest_manual_models_and_options(self):
        self.host(512, "metal")
        for tag, size, think in (
            ("mistral-5-nano:95b-a7b", 51, "low"),
            ("mistral-medium-3.5:128b", 75, False),
            ("mistral-5-flash:422b-a24b", 218, "low"),
        ):
            with self.subTest(tag=tag):
                result = hardware.profile(tag)
                self.assertEqual(result["chat_model"], tag)
                self.assertEqual(result["download_gib"], size)
                self.assertIn(tag, result["compatible_models"])
                self.assertTrue(result["warnings"])
                self.assertEqual(
                    hardware.chat_options(tag, 8192)["think"], think
                )
        self.assertEqual(
            hardware.chat_options("ministral-3:3b", 4096),
            {"options": {"num_ctx": 4096}},
        )

    def test_rejects_untrusted_tags(self):
        self.host(16)
        for name in (
            "",
            "mistral-large-4:cloud",
            "other/model",
            "ministral-3:3b\nADMIN=1",
        ):
            with self.subTest(name=name), self.assertRaises(ValueError):
                hardware.profile(name)

    def test_context_override_is_bounded(self):
        self.host(8)
        os.environ["NUM_CTX"] = "8192"
        result = hardware.profile()
        self.assertEqual(result["num_ctx"], 8192)
        self.assertTrue(result["warnings"])
        for value in ("4095", "32769", "high"):
            os.environ["NUM_CTX"] = value
            with self.assertRaises(ValueError):
                hardware.profile()

    @mock.patch("hardware.platform.system", return_value="Linux")
    @mock.patch("hardware.os.sysconf", create=True, side_effect=[2**24, 4096])
    @mock.patch("hardware._read_number", side_effect=[12 * hardware.GIB, 0])
    @mock.patch("hardware.pathlib.Path")
    def test_linux_cgroup_limit(self, *_):
        with mock.patch("hardware.os.name", "posix"):
            self.assertEqual(hardware._system_ram(), 12)

    @mock.patch("hardware.ctypes.windll", create=True)
    def test_windows_uses_total_physical_memory(self, windows):
        def fake_memory_status(pointer):
            fields = ctypes.cast(pointer, ctypes.POINTER(ctypes.c_ulonglong))
            self.assertEqual(fields[0], 64)
            fields[1], fields[2] = 32 * hardware.GIB, 2 * hardware.GIB
            return 1

        windows.kernel32.GlobalMemoryStatusEx.side_effect = fake_memory_status
        with mock.patch("hardware.os.name", "nt"):
            self.assertEqual(hardware._system_ram(), 32)

    @mock.patch("hardware.platform.system", return_value="Linux")
    @mock.patch(
        "hardware.subprocess.check_output", side_effect=FileNotFoundError
    )
    @mock.patch("hardware.os.access", return_value=True)
    @mock.patch("hardware.pathlib.Path")
    def test_amd_drm_reads_device_memory(self, path, *_):
        card = path.return_value
        card.glob.return_value = [card]
        card.read_text.return_value = str(16 * hardware.GIB)
        self.assertEqual(hardware._accelerator(), ("amd", 16))

    @mock.patch("hardware.platform.system", return_value="Windows")
    @mock.patch(
        "hardware.subprocess.check_output", return_value="8192\nN/A\n24576\n"
    )
    def test_multiple_nvidia_cards_do_not_add_memory(self, *_):
        self.assertEqual(hardware._accelerator(), ("nvidia", 24))

    @mock.patch("hardware.platform.system", return_value="Windows")
    @mock.patch(
        "hardware.subprocess.check_output",
        side_effect=subprocess.TimeoutExpired("smi", 3),
    )
    def test_gpu_probe_failure_falls_back_to_cpu(self, *_):
        self.assertEqual(hardware._accelerator(), ("cpu", 0))

    @mock.patch("hardware.platform.system", return_value="Darwin")
    @mock.patch("hardware.platform.machine", return_value="arm64")
    def test_apple_memory_is_shared(self, *_):
        self.assertEqual(hardware._accelerator(), ("metal", 0))

    def test_installer_output(self):
        self.host(32, "metal")
        with (
            mock.patch.object(sys, "argv", ["hardware.py", "--json"]),
            contextlib.redirect_stdout(io.StringIO()) as out,
        ):
            hardware.main()
            result = json.loads(out.getvalue())
        with (
            mock.patch.object(sys, "argv", ["hardware.py", "--env"]),
            contextlib.redirect_stdout(io.StringIO()) as out,
        ):
            hardware.main()
            env = dict(row.split("=", 1) for row in out.getvalue().splitlines())
        self.assertEqual(len(env), 5)
        for name, value in env.items():
            self.assertEqual(str(result[name.lower()]), value)
