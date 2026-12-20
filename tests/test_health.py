"""Adversarial tests for adaptive circuit breaker, half-open recovery, and cross-process throttling."""

from __future__ import annotations

import sys
import tempfile
import threading
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from engine.health import HealthStore


class TestHealthStore(unittest.TestCase):
    def test_circuit_breaker_cooldown_half_open_and_recovery(self):
        with tempfile.TemporaryDirectory() as td:
            hs = HealthStore(Path(td) / "health.json")
            t = 1000.0

            self.assertEqual(hs.status("you_free", now=t)["state"], "healthy")
            self.assertFalse(hs.should_skip("you_free", now=t))

            # Hit 429 with Retry-After -> enters cooldown
            cd = hs.record_failure("you_free", code=429, error="Rate limited", retry_after=90.0, now=t)
            self.assertEqual(cd, 90.0)
            self.assertTrue(hs.should_skip("you_free", now=t + 30.0))
            self.assertEqual(hs.status("you_free", now=t + 30.0)["state"], "cooldown")

            # After cooldown expires -> enters half_open (NOT skipped, eligible to auto-probe!)
            self.assertFalse(hs.should_skip("you_free", now=t + 91.0))
            self.assertEqual(hs.status("you_free", now=t + 91.0)["state"], "half_open")

            # Ignore cooldown flag overrides skip
            self.assertFalse(hs.should_skip("you_free", now=t + 10.0, ignore_cooldown=True))

            # Probe succeeds -> resets to healthy
            hs.record_success("you_free", latency_ms=220.0, now=t + 92.0)
            st = hs.status("you_free", now=t + 93.0)
            self.assertEqual(st["state"], "healthy")
            self.assertEqual(st["consecutive_failures"], 0)
            self.assertEqual(st["avg_latency_ms"], 220)

    def test_exponential_backoff_is_bounded_never_permanent(self):
        with tempfile.TemporaryDirectory() as td:
            hs = HealthStore(Path(td) / "health.json")
            cds = [hs.record_failure("bing_rss", code=503, error="down", now=1000.0 + i) for i in range(6)]
            self.assertEqual(cds[0], 60.0)
            self.assertEqual(cds[1], 120.0)
            self.assertEqual(cds[2], 240.0)
            self.assertLessEqual(cds[-1], 600.0)

    def test_concurrent_updates_remain_consistent(self):
        with tempfile.TemporaryDirectory() as td:
            hs = HealthStore(Path(td) / "health.json")
            errors: list[Exception] = []

            def worker(idx: int):
                try:
                    for j in range(10):
                        pid = f"p_{idx}"
                        if j % 2 == 0:
                            hs.record_failure(pid, code=503, error="hiccup")
                        else:
                            hs.record_success(pid, latency_ms=100.0)
                except Exception as e:
                    errors.append(e)

            threads = [threading.Thread(target=worker, args=(i,)) for i in range(6)]
            for th in threads:
                th.start()
            for th in threads:
                th.join()
            self.assertEqual(errors, [])
            # Reload from disk to verify valid JSON persistence
            hs2 = HealthStore(Path(td) / "health.json")
            self.assertEqual(hs2.status("p_0")["state"], "healthy")

    def test_throttle_enforces_free_tier_interval(self):
        with tempfile.TemporaryDirectory() as td:
            hs = HealthStore(Path(td) / "health.json")
            clock = [500.0]
            sleeps: list[float] = []

            def now_fn():
                return clock[0]

            def sleep_fn(sec: float):
                sleeps.append(sec)
                clock[0] += sec

            w1 = hs.throttle("twitterapi_io", 5.2, sleep_fn=sleep_fn, now_fn=now_fn)
            self.assertEqual(w1, 0.0)
            clock[0] += 1.2
            w2 = hs.throttle("twitterapi_io", 5.2, sleep_fn=sleep_fn, now_fn=now_fn)
            self.assertAlmostEqual(w2, 4.0, places=3)
            self.assertEqual(len(sleeps), 1)

    def test_dynamic_effective_weight_ranking_empty_and_discontinued(self):
        with tempfile.TemporaryDirectory() as td:
            hs = HealthStore(Path(td) / "health.json")
            t = 5000.0

            # Fast reliable channel gets boosted
            for i in range(4):
                hs.record_success("fast_ok", latency_ms=800.0, now=t + i)
            # Chronically empty channel does NOT increment ok_count and sinks in weight
            for i in range(4):
                hs.record_empty("fake_alive", latency_ms=1000.0, now=t + i)
            # Transient 429 penalizes mildly compared to hard failures
            hs.record_failure("rl_chan", code=429, error="Rate limited", now=t)
            hs.record_success("rl_chan", latency_ms=1500.0, now=t + 1)
            # Hard failing channel sinks sharply
            hs.record_failure("hard_bad", code=500, error="server error", now=t)
            hs.record_failure("hard_bad", code=502, error="bad gateway", now=t + 1)
            # Permanently discontinued HTTP 410 gets 24h cooldown and minimal weight
            cd_410 = hs.record_failure("gone_api", code=410, error="service_discontinued", now=t)
            self.assertEqual(cd_410, 86400.0)
            self.assertEqual(hs.status("gone_api", now=t + 10)["state"], "discontinued")
            self.assertTrue(hs.should_skip("gone_api", now=t + 1000))

            w_ok = hs.effective_weight("fast_ok", 1.0, now=t + 10)
            w_empty = hs.effective_weight("fake_alive", 1.0, now=t + 10)
            w_rl = hs.effective_weight("rl_chan", 1.0, now=t + 10)
            w_hard = hs.effective_weight("hard_bad", 1.0, now=t + 10)
            w_gone = hs.effective_weight("gone_api", 1.0, now=t + 10)

            self.assertGreater(w_ok, 1.0)
            self.assertGreater(w_rl, w_hard)
            self.assertLess(w_empty, w_ok)
            self.assertLessEqual(w_gone, 0.15)
            self.assertEqual(hs.status("fake_alive")["ok_count"], 0)
            self.assertEqual(hs.status("fake_alive")["consecutive_empty"], 4)

            ranked = hs.rank_providers(["gone_api", "hard_bad", "fake_alive", "fast_ok"], now=t + 10)
            self.assertEqual(ranked[0], "fast_ok")
            self.assertEqual(ranked[-1], "gone_api")


if __name__ == "__main__":
    unittest.main()
