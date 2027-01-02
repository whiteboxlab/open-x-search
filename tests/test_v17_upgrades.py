"""Unit tests for v1.7 evolution: Gainflow keyless/keyed REST search & scrape, Epochal keyed upgrade, Tavily keyless degradation & catalog counts."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from engine.catalog import CATALOG_BY_ID, PROVIDER_CATALOG
from engine.health import HealthStore
from engine.orchestrator import SearchOrchestrator
from engine.providers_read import _read_epochal_fetch, _read_gainflow_scrape
from engine.providers_web import (
    search_epochal_key,
    search_gainflow_free,
    search_gainflow_key,
)


class TestV17Upgrades(unittest.TestCase):
    def test_gainflow_keyless_and_keyed_search_and_scrape(self):
        seen: list[tuple[str, dict]] = []

        def fake_req(url, method="GET", body=None, headers=None, timeout=14.0, secrets=()):
            seen.append((url, dict(headers or {})))
            if url.endswith("/v1/search"):
                return 200, {}, json.dumps({
                    "data": {
                        "results": [
                            {"title": "2027 AI Guide", "url": "https://example.org/ai-2027", "snippet": "Fresh guide", "published_at": "2027-01-01"}
                        ]
                    }
                }).encode()
            return 200, {}, json.dumps({
                "data": {
                    "title": "Python Docs",
                    "markdown": "# Python 3\n\n" + "Clean extracted markdown from Gainflow. " * 6,
                }
            }).encode()

        rows = search_gainflow_free("AI agent", limit=5, req_fn=fake_req)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].source, "gainflow_free")
        self.assertNotIn("Authorization", seen[0][1])

        doc = _read_gainflow_scrape("https://docs.python.org/3/", req_fn=fake_req)
        self.assertEqual(doc.source, "gainflow_scrape")
        self.assertEqual(doc.title, "Python Docs")

        old = os.environ.get("GAINFLOW_API_KEY")
        os.environ["GAINFLOW_API_KEY"] = "gf_test_secret_123456"
        try:
            k_rows = search_gainflow_key("AI agent", limit=5, req_fn=fake_req)
            self.assertEqual(k_rows[0].source, "gainflow_key")
            self.assertEqual(seen[-1][1].get("Authorization"), "Bearer gf_test_secret_123456")

            k_doc = _read_gainflow_scrape("https://docs.python.org/3/", api_key="gf_test_secret_123456", req_fn=fake_req)
            self.assertEqual(k_doc.source, "gainflow_key")
        finally:
            if old is None:
                os.environ.pop("GAINFLOW_API_KEY", None)
            else:
                os.environ["GAINFLOW_API_KEY"] = old

    def test_epochal_key_replaces_keyless_header(self):
        seen_hdrs: list[dict] = []

        def fake_req(url, method="GET", body=None, headers=None, timeout=14.0, secrets=()):
            seen_hdrs.append(dict(headers or {}))
            if url.endswith("/v1/search"):
                return 200, {}, json.dumps({"results": [{"title": "E", "url": "https://e.dev/1", "snippet": "S"}]}).encode()
            return 200, {}, json.dumps({"status": "success", "title": "E Doc", "content": "# E Doc\n\n" + "Body text. " * 10}).encode()

        old = os.environ.get("EPOCHAL_API_KEY")
        os.environ["EPOCHAL_API_KEY"] = "ep_test_secret_987654"
        try:
            rows = search_epochal_key("AI", limit=3, req_fn=fake_req)
            self.assertEqual(rows[0].source, "epochal_key")
            self.assertEqual(seen_hdrs[0].get("x-api-key"), "ep_test_secret_987654")

            doc = _read_epochal_fetch("https://e.dev/1", api_key="ep_test_secret_987654", req_fn=fake_req)
            self.assertEqual(doc.source, "epochal_key")
            self.assertEqual(seen_hdrs[1].get("x-api-key"), "ep_test_secret_987654")
        finally:
            if old is None:
                os.environ.pop("EPOCHAL_API_KEY", None)
            else:
                os.environ["EPOCHAL_API_KEY"] = old

    def test_v17_catalog_counts_tavily_degraded_and_routing(self):
        t0 = [p for p in PROVIDER_CATALOG if p.tier == 0 and p.status != "discontinued"]
        t1 = [p for p in PROVIDER_CATALOG if p.tier == 1 and p.status != "discontinued"]
        self.assertEqual(len(t0), 57)
        self.assertEqual(len(t1), 16)
        self.assertEqual(CATALOG_BY_ID["tavily_keyless"].status, "degraded")
        for pid in ("gainflow_free", "gainflow_scrape", "epochal_key", "gainflow_key"):
            self.assertIn(pid, CATALOG_BY_ID)

        with tempfile.TemporaryDirectory() as td:
            orch = SearchOrchestrator(health=HealthStore(Path(td) / "h.json"), req_fn=lambda *a, **k: (200, {}, b"{}"))
            web_tasks = orch._build_web_tasks("AI", limit=5, free_only=True, x_mode=False)
            x_tasks = orch._build_web_tasks("AI", limit=5, free_only=True, x_mode=True)
            self.assertIn("gainflow_free", web_tasks)
            self.assertNotIn("gainflow_free", x_tasks)


if __name__ == "__main__":
    unittest.main()
