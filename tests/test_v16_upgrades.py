"""Unit tests for v1.6 evolution: AI-Vibe session-cached MCP search & fetch, Treg :free gateway enforcement, non-resetting IP cap cooldown & AgentSearch demotion."""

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
from engine.models import SearchError
from engine.orchestrator import SearchOrchestrator
from engine.providers_read import _read_aivibe_fetch, _read_treg_extract_free
from engine.providers_web import (
    search_aivibe_free,
    search_treg_google_free,
    search_treg_x_free,
    treg_call_free,
)


class TestV16Upgrades(unittest.TestCase):
    def test_aivibe_mcp_handshake_session_retry_and_search_fetch(self):
        calls: list[tuple[str, str]] = []
        state = {"expired_once": False}

        def fake_req(url, method="GET", body=None, headers=None, timeout=14.0, secrets=()):
            payload = json.loads(body.decode("utf-8"))
            m = payload.get("method")
            sid = (headers or {}).get("Mcp-Session-Id", "")
            calls.append((m, sid))
            if m == "initialize":
                return 200, {"mcp-session-id": "sess-xyz-123"}, b'data: {"jsonrpc":"2.0","id":1,"result":{}}\n'
            if m == "tools/call":
                tname = payload["params"]["name"]
                if tname == "search" and not state["expired_once"]:
                    state["expired_once"] = True
                    raise SearchError("HTTP 400: Missing session ID", code=400)
                if tname == "search":
                    res = json.dumps({"results": [{"title": "AI Agent Memory", "url": "https://example.org/mem", "snippet": "Guide"}]})
                    return 200, {}, f'data: {json.dumps({"result": {"content": [{"type": "text", "text": res}]}})}\n'.encode()
                if tname == "fetch":
                    res = json.dumps({"title": "Python Docs", "content": "# Python\n\n" + "Clean extracted markdown body. " * 6})
                    return 200, {}, f'data: {json.dumps({"result": {"content": [{"type": "text", "text": res}]}})}\n'.encode()
            raise AssertionError(f"Unexpected call {payload}")

        items = search_aivibe_free("AI agent memory", limit=5, req_fn=fake_req)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].source, "aivibe_free")
        # Verified auto-reinitialize on session expiry
        self.assertEqual(sum(1 for m, _ in calls if m == "initialize"), 2)

        doc = _read_aivibe_fetch("https://docs.python.org/3/", req_fn=fake_req)
        self.assertEqual(doc.source, "aivibe_fetch")
        self.assertEqual(doc.title, "Python Docs")

    def test_treg_enforces_free_suffix_and_parses_x_google_extract(self):
        seen: list[tuple[str, dict, dict]] = []

        def fake_req(url, method="GET", body=None, headers=None, timeout=16.0, secrets=()):
            seen.append((url, json.loads(body.decode("utf-8")), dict(headers or {})))
            if "treg.x.search.posts:free" in url:
                return 200, {}, json.dumps({
                    "posts": [
                        {
                            "id": "2138088075637207388",
                            "author": {"handle": "Fanlz98"},
                            "text": "Treg free test post",
                            "likes": 42,
                            "views": 1200,
                            "created_at": "2026-12-30T01:41:35Z",
                        }
                    ]
                }).encode()
            if "treg.google.serp.organic:free" in url:
                return 200, {}, json.dumps({
                    "organic_results": [
                        {"title": "Google Hit", "link": "https://docs.example.org/guide", "snippet": "Organic summary"}
                    ]
                }).encode()
            if "treg.web.extract:free" in url:
                return 200, {}, json.dumps({
                    "title": "Extracted Page",
                    "markdown": "# Extracted\n\n" + "Readable page content from Treg free. " * 6,
                }).encode()
            raise AssertionError(f"Unexpected URL {url}")

        old = os.environ.get("TREG_API_KEY")
        os.environ["TREG_API_KEY"] = "treg_test_token_987654"
        try:
            # Calling without :free must STILL force :free suffix so balance is never charged
            treg_call_free("treg.google.serp.organic", {"q": "hello"}, req_fn=fake_req)
            self.assertTrue(seen[0][0].endswith("/treg.google.serp.organic:free"))
            self.assertEqual(seen[0][2].get("X-Treg-Token"), "treg_test_token_987654")

            x_rows = search_treg_x_free("site:x.com AI", limit=5, req_fn=fake_req)
            self.assertEqual(len(x_rows), 1)
            self.assertEqual(x_rows[0].kind, "x")
            self.assertEqual(x_rows[0].likes, 42)
            self.assertEqual(x_rows[0].author, "Fanlz98")

            g_rows = search_treg_google_free("AI agent", limit=5, req_fn=fake_req)
            self.assertEqual(len(g_rows), 1)
            self.assertEqual(g_rows[0].source, "treg_free")

            doc = _read_treg_extract_free("https://docs.example.org/guide", req_fn=fake_req)
            self.assertEqual(doc.source, "treg_free")
            self.assertEqual(doc.title, "Extracted Page")
        finally:
            if old is None:
                os.environ.pop("TREG_API_KEY", None)
            else:
                os.environ["TREG_API_KEY"] = old

    def test_non_resetting_lifetime_ip_cap_gets_long_cooldown_and_agentsearch_demoted(self):
        self.assertEqual(CATALOG_BY_ID["agentsearch_free"].status, "degraded")
        self.assertEqual(CATALOG_BY_ID["agentsearch_news"].status, "degraded")
        self.assertLess(CATALOG_BY_ID["agentsearch_free"].weight, CATALOG_BY_ID["scaff_free"].weight)

        with tempfile.TemporaryDirectory() as td:
            hs = HealthStore(Path(td) / "h.json")
            cd = hs.record_failure(
                "agentsearch_free",
                code=429,
                error="Free limit reached: 5 free searches per IP in total, and this IP has used them (they do not reset).",
                now=1000.0,
            )
            self.assertEqual(cd, 86400.0)
            self.assertTrue(hs.should_skip("agentsearch_free", now=1060.0))

    def test_v16_catalog_counts_and_orchestrator_wiring(self):
        t0 = [p for p in PROVIDER_CATALOG if p.tier == 0 and p.status != "discontinued"]
        t1 = [p for p in PROVIDER_CATALOG if p.tier == 1 and p.status != "discontinued"]
        self.assertGreaterEqual(len(t0), 55)
        self.assertGreaterEqual(len(t1), 14)
        for pid in ("aivibe_free", "aivibe_fetch", "treg_free"):
            self.assertIn(pid, CATALOG_BY_ID)

        with tempfile.TemporaryDirectory() as td:
            orch = SearchOrchestrator(health=HealthStore(Path(td) / "h.json"), req_fn=lambda *a, **k: (200, {}, b"{}"))
            web_tasks = orch._build_web_tasks("AI", limit=5, free_only=True, x_mode=False)
            x_tasks = orch._build_web_tasks("AI", limit=5, free_only=True, x_mode=True)
            self.assertIn("aivibe_free", web_tasks)
            self.assertNotIn("aivibe_free", x_tasks)


if __name__ == "__main__":
    unittest.main()
