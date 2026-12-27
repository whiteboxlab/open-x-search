"""Unit tests for v1.3 evolution: Context.dev keyless/keyed search & scrape, Epochal keyless search & fetch, Scaff Search, FreeSerp, and package registry Boolean query sanitization."""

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
from engine.providers_read import _read_context_scrape, _read_epochal_fetch, read_any_url
from engine.providers_social import _clean_registry_query, search_dockerhub, search_npm
from engine.providers_web import (
    search_context_free,
    search_context_key,
    search_epochal_free,
    search_freeserp,
    search_scaff_free,
)


class TestV13Upgrades(unittest.TestCase):
    def test_context_dev_keyless_and_keyed_search_and_limit_error(self):
        payload = {
            "results": [
                {
                    "url": "https://x.com/OpenAI/status/2135953110451331153",
                    "title": "OpenAI Announcement",
                    "description": "Fresh post",
                    "published_at": "2026-12-24T10:00:00Z",
                },
                {
                    "url": "https://x.com/i/flow/login",
                    "title": "Noise",
                    "description": "Skip me",
                },
            ]
        }
        items = search_context_free("site:x.com OpenAI", limit=5, req_fn=lambda *a, **k: (200, {}, json.dumps(payload).encode()))
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].source, "context_free")
        self.assertEqual(items[0].kind, "x")
        self.assertEqual(items[0].tweet_id, "2135953110451331153")

        # Keyless daily limit error maps to 429
        err_body = json.dumps({"error": {"code": "KEYLESS_LIMIT_REACHED", "message": "Daily quota limit reached"}}).encode()
        with self.assertRaises(SearchError) as ctx:
            search_context_free("AI", req_fn=lambda *a, **k: (200, {}, err_body))
        self.assertEqual(ctx.exception.code, 429)

        # Authenticated CONTEXT_DEV_API_KEY sends Bearer token and tags source=context_dev
        seen_headers: list[dict] = []

        def fake_auth_req(url, method="GET", body=None, headers=None, timeout=14.0, secrets=()):
            seen_headers.append(dict(headers or {}))
            return 200, {}, json.dumps(payload).encode()

        old = os.environ.get("CONTEXT_DEV_API_KEY")
        os.environ["CONTEXT_DEV_API_KEY"] = "ctx_test_secret_987654"
        try:
            k_items = search_context_key("site:x.com OpenAI", limit=5, req_fn=fake_auth_req)
            self.assertEqual(k_items[0].source, "context_dev")
            self.assertEqual(seen_headers[0].get("Authorization"), "Bearer ctx_test_secret_987654")
        finally:
            if old is None:
                os.environ.pop("CONTEXT_DEV_API_KEY", None)
            else:
                os.environ["CONTEXT_DEV_API_KEY"] = old

    def test_epochal_scaff_and_freeserp_parsers(self):
        ep_headers: list[dict] = []

        def fake_epochal(url, method="GET", body=None, headers=None, timeout=14.0, secrets=()):
            ep_headers.append(dict(headers or {}))
            return 200, {}, json.dumps({
                "results": [
                    {"title": "Memory Guide", "url": "https://ai-sdk.dev/docs/agents/memory", "snippet": "Agent memory", "published_at": "2026-12-20"}
                ]
            }).encode()

        ep = search_epochal_free("AI agent memory", limit=5, req_fn=fake_epochal)
        self.assertEqual(len(ep), 1)
        self.assertEqual(ep[0].source, "epochal_free")
        self.assertEqual(ep_headers[0].get("x-api-key"), "keyless")

        sc = search_scaff_free(
            "site:x.com OpenAI",
            limit=5,
            req_fn=lambda *a, **k: (
                200,
                {},
                json.dumps({
                    "results": [
                        {"title": "Post", "url": "https://x.com/AFpost/status/1961864243768385900", "snippet": "Tweet body", "published": "2026-12-20"}
                    ]
                }).encode(),
            ),
        )
        self.assertEqual(len(sc), 1)
        self.assertEqual(sc[0].source, "scaff_free")
        self.assertEqual(sc[0].kind, "x")

        fs = search_freeserp(
            "AI agent memory",
            limit=5,
            req_fn=lambda *a, **k: (
                200,
                {},
                json.dumps({
                    "results": [
                        {"title": "Stateful Agents", "url": "https://redis.io/blog/ai-agent-memory/", "snippet": "Memory arch", "published_at": "2026-11-12"}
                    ]
                }).encode(),
            ),
        )
        self.assertEqual(len(fs), 1)
        self.assertEqual(fs[0].source, "freeserp")
        self.assertEqual(fs[0].published, "2026-11-12")

    def test_context_scrape_and_epochal_fetch_readers(self):
        ctx_resp = {
            "url": "https://docs.python.org/3/",
            "metadata": {"title": "Python Docs"},
            "markdown": {"data": "# Python 3\n\n" + "Official documentation text. " * 6},
        }
        doc = _read_context_scrape("https://docs.python.org/3/", req_fn=lambda *a, **k: (200, {}, json.dumps(ctx_resp).encode()))
        self.assertEqual(doc.source, "context_scrape")
        self.assertEqual(doc.title, "Python Docs")
        self.assertIn("Official documentation text", doc.content)

        ep_resp = {
            "status": "success",
            "title": "Epochal Doc",
            "author": "Alice",
            "published_at": "2026-12-20",
            "content": "# Epochal Doc\n\n" + "Structured page extraction body. " * 6,
        }
        doc2 = _read_epochal_fetch("https://example.org/doc", req_fn=lambda *a, **k: (200, {}, json.dumps(ep_resp).encode()))
        self.assertEqual(doc2.source, "epochal_fetch")
        self.assertEqual(doc2.title, "Epochal Doc")
        self.assertEqual(doc2.author, "Alice")

        # Epochal status=error raises 502 (does not poison global cooldown)
        with self.assertRaises(SearchError) as ctx:
            _read_epochal_fetch("https://example.org/missing", req_fn=lambda *a, **k: (200, {}, json.dumps({"status": "error", "message": "No stored copy"}).encode()))
        self.assertEqual(ctx.exception.code, 502)

    def test_registry_boolean_query_sanitization(self):
        self.assertEqual(_clean_registry_query("keyless search MCP OR free web search API OR markdown"), "keyless search MCP")
        self.assertEqual(_clean_registry_query('site:github.com "mcp server" AND python'), "mcp server python")

        seen_urls: list[str] = []

        def capture_req(url, **k):
            seen_urls.append(url)
            return 200, {}, json.dumps({"results": [], "objects": []}).encode()

        search_dockerhub("keyless search MCP OR free web search API", req_fn=capture_req)
        search_npm("keyless search MCP OR free web search API", req_fn=capture_req)
        self.assertNotIn("OR", seen_urls[0])
        self.assertNotIn("OR", seen_urls[1])

    def test_v13_catalog_counts_and_x_mode_routing(self):
        t0 = [p for p in PROVIDER_CATALOG if p.tier == 0 and p.status != "discontinued"]
        t1 = [p for p in PROVIDER_CATALOG if p.tier == 1 and p.status != "discontinued"]
        self.assertGreaterEqual(len(t0), 48)
        self.assertGreaterEqual(len(t1), 11)
        for pid in ("context_free", "epochal_free", "scaff_free", "freeserp", "context_scrape", "epochal_fetch", "context_dev"):
            self.assertIn(pid, CATALOG_BY_ID)

        with tempfile.TemporaryDirectory() as td:
            hs = HealthStore(Path(td) / "h.json")
            orch = SearchOrchestrator(health=hs, req_fn=lambda *a, **k: (200, {}, b"{}"))
            web_tasks = orch._build_web_tasks("AI", limit=5, free_only=True, x_mode=False)
            x_tasks = orch._build_web_tasks("AI", limit=5, free_only=True, x_mode=True)
            # X mode includes context_free & scaff_free, skips web-only epochal_free & freeserp
            self.assertIn("context_free", x_tasks)
            self.assertIn("scaff_free", x_tasks)
            self.assertNotIn("epochal_free", x_tasks)
            self.assertNotIn("freeserp", x_tasks)
            self.assertIn("epochal_free", web_tasks)
            self.assertIn("freeserp", web_tasks)


if __name__ == "__main__":
    unittest.main()
