"""Adversarial tests for config persistence, masking, doctor output, and CLI commands."""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from engine.config import get_secret, list_configured_keys, mask_value, set_secret
from engine.doctor import build_doctor_report, format_doctor_text
from engine.health import HealthStore


class TestConfigAndDoctorCLI(unittest.TestCase):
    def test_config_set_mask_unset_and_reject_unknown_key(self):
        with tempfile.TemporaryDirectory() as td:
            cfg_file = Path(td) / "config.json"
            set_secret("TAVILY_API_KEY", "tvly-secret-token-12345678", config_path=cfg_file)
            old = os.environ.pop("TAVILY_API_KEY", None)
            try:
                self.assertEqual(get_secret("TAVILY_API_KEY", config_path=cfg_file), "tvly-secret-token-12345678")
                listed = list_configured_keys(config_path=cfg_file)
                self.assertIn("TAVILY_API_KEY", listed)
                self.assertNotIn("secret-token", listed["TAVILY_API_KEY"])
                self.assertEqual(mask_value("short"), "*****")

                # Env var takes precedence over file
                os.environ["TAVILY_API_KEY"] = "tvly-from-env-override"
                self.assertEqual(get_secret("TAVILY_API_KEY", config_path=cfg_file), "tvly-from-env-override")

                # Unset removes from file
                os.environ.pop("TAVILY_API_KEY", None)
                set_secret("TAVILY_API_KEY", "", config_path=cfg_file)
                self.assertEqual(get_secret("TAVILY_API_KEY", config_path=cfg_file), "")
            finally:
                if old is not None:
                    os.environ["TAVILY_API_KEY"] = old

            with self.assertRaises(ValueError):
                set_secret("UNKNOWN_BAD_KEY", "abc", config_path=cfg_file)

    def test_doctor_report_and_cli_setup_isolated(self):
        with tempfile.TemporaryDirectory() as td:
            hs = HealthStore(Path(td) / "health.json")
            rep = build_doctor_report(health=hs, live=False)
            self.assertGreaterEqual(rep["summary"]["tier0_total"], 22)
            self.assertGreaterEqual(rep["summary"]["tier1_total"], 9)
            txt = format_doctor_text(rep)
            self.assertIn("Tier 0: Zero-Key Free Channels", txt)
            self.assertIn("Tier 1: Optional 1-Minute FREE Keys", txt)

            # End-to-end CLI invocation in isolated OPEN_X_SEARCH_HOME
            env = os.environ.copy()
            env["OPEN_X_SEARCH_HOME"] = td
            env["PYTHONUTF8"] = "1"
            cli = str(ROOT / "scripts" / "xsearch.py")

            p_ver = subprocess.run([sys.executable, cli, "--version"], capture_output=True, text=True, env=env, timeout=10)
            self.assertEqual(p_ver.returncode, 0)
            self.assertIn("open-x-search", p_ver.stdout)

            p_set = subprocess.run(
                [sys.executable, cli, "setup", "--set", "SERPER_API_KEY=serper_test_999999999", "--json"],
                capture_output=True,
                text=True,
                env=env,
                timeout=10,
            )
            self.assertEqual(p_set.returncode, 0)
            # Plaintext key must NEVER appear in stdout
            self.assertNotIn("serper_test_999999999", p_set.stdout)

            p_doc = subprocess.run([sys.executable, cli, "doctor", "--json"], capture_output=True, text=True, env=env, timeout=10)
            self.assertEqual(p_doc.returncode, 0)
            doc_data = json.loads(p_doc.stdout)
            serper_row = next(r for r in doc_data["tier1_free_key_channels"] if r["id"] == "serper")
            self.assertTrue(serper_row["configured"])


if __name__ == "__main__":
    unittest.main()
