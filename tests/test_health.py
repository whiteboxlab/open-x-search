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


if __name__ == "__main__":
    unittest.main()
