"""Adversarial tests for rolling channel probe, precheck gate, and privacy auditor."""

from __future__ import annotations

import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import maintain


class TestMaintainScript(unittest.TestCase):
    def test_rolling_stats_separates_429_from_hard_failures(self):
        runs = [
            {"live_probe": {"a": {"ok": False, "error_kind": "rate_limit", "latency_ms": 500}, "b": {"ok": False, "error_kind": "hard_fail", "latency_ms": 500}}},
            {"live_probe": {"a": {"ok": False, "error_kind": "rate_limit", "latency_ms": 500}, "b": {"ok": False, "error_kind": "empty", "latency_ms": 600}}},
            {"live_probe": {"a": {"ok": False, "error_kind": "rate_limit", "latency_ms": 500}, "b": {"ok": False, "error_kind": "hard_fail", "latency_ms": 700}}},
        ]
        stats = maintain.compute_rolling_stats(runs)
        # 429 rate limits must NOT build a hard_streak
        self.assertEqual(stats["a"]["hard_streak"], 0)
        self.assertEqual(stats["a"]["rate_limit"], 3)
        # Hard fails + empty responses DO build a hard_streak
        self.assertEqual(stats["b"]["hard_streak"], 3)

    def test_evaluate_precheck_modes_skip_alert_and_evolve(self):
        now = 1_800_000_000.0
        base_live = {
            pid: {"ok": True, "items": 3, "latency_ms": 900, "error_kind": "ok"}
            for pid in ("parallel_free", "keenable", "exa_free", "firecrawl_keyless", "fxembed", "vxtwitter")
        }
        base_x = {pid: {"ok": True, "total": 3, "x_posts": 2} for pid in ("parallel_free", "keenable", "exa_free", "firecrawl_keyless")}

        # 1. Recently evolved & healthy -> skip (0 LLM tokens!)
        probe_ok = {
            "checked_at": "2026-12-21T00:00:00Z",
            "live_probe": base_live,
            "x_recall": base_x,
            "rolling_14d": {k: {"hard_streak": 0, "success_rate": 1.0, "latest_kind": "ok"} for k in base_live},
            "last_evolve_at": now - 10 * 3600,
            "upstream": {},
            "saved_upstream_heads": {},
        }
        d_skip = maintain.evaluate_precheck(probe_ok, evolve_days=2.0, now_ts=now)
        self.assertFalse(d_skip["wake"])
        self.assertEqual(d_skip["mode"], "skip")

        # 2. Due for 2-day evolution -> wake in evolve mode
        probe_due = dict(probe_ok, last_evolve_at=now - 48 * 3600)
        d_evolve = maintain.evaluate_precheck(probe_due, evolve_days=2.0, now_ts=now)
        self.assertTrue(d_evolve["wake"])
        self.assertEqual(d_evolve["mode"], "evolve")

        # 3. Recently evolved, but an active channel hit hard_streak >= 3 -> wake in alert mode
        probe_alert = dict(
            probe_ok,
            rolling_14d={
                "keenable": {"hard_streak": 3, "success_rate": 0.0, "latest_kind": "hard_fail"},
                # Degraded channels (like nitter_rss) must NOT spam alerts
                "nitter_rss": {"hard_streak": 5, "success_rate": 0.0, "latest_kind": "empty"},
            },
        )
        d_alert = maintain.evaluate_precheck(probe_alert, evolve_days=2.0, now_ts=now)
        self.assertTrue(d_alert["wake"])
        self.assertEqual(d_alert["mode"], "alert")
        self.assertEqual([a["id"] for a in d_alert["degraded_alerts"]], ["keenable"])

    def test_privacy_scan_catches_leaks_and_passes_clean_repo(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            win_path = "C:" + "\\Users\\" + "alice\\secret"
            proxy_str = "127.0.0.1" + ":" + "7897"
            (root / "bad.py").write_text(
                f'p = "{win_path}"\nproxy = "{proxy_str}"\ncustom = "forbidden_token_xyz"\n',
                encoding="utf-8",
            )
            findings = maintain.scan_repo_privacy(root, extra_patterns=("forbidden_token_xyz",))
            rules = {f["rule"] for f in findings}
            self.assertIn("windows_user_path", rules)
            self.assertIn("hardcoded_local_proxy_7897", rules)
            self.assertIn("custom_ban_1", rules)

        # Actual public open-x-search repo must have ZERO privacy leaks
        real_findings = maintain.scan_repo_privacy(ROOT)
        self.assertEqual(real_findings, [], f"Unexpected leaks in repo: {real_findings}")


if __name__ == "__main__":
    unittest.main()
