"""Unit tests for v1.5 evolution: AgentSearch keyless web/X & news MCP, GitHub REST README fallback, X login-chrome snippet cleaning & CI matrix sanity."""

from __future__ import annotations

import json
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
from engine.providers_read import _read_github_readme
from engine.providers_web import _clean_x_snippet, search_agentsearch_free, search_agentsearch_news


class TestV15Upgrades(unittest.TestCase):
    def test_agentsearch_web_x_and_news_parsers_and_quota_error(self):
        web_payload = json.dumps({
            "query": "site:x.com OpenAI",
            "result_count": 2,
            "results": [
                {
                    "title": "OpenAI Post",
                    "url": "https://x.com/OpenAI/status/2135793003688288338",
                    "content": "Fresh launch update",
                    "published_date": "2026-12-27",
                },
                {
                    "title": "Login noise",
                    "url": "https://x.com/i/flow/login",
                    "content": "Skip",
                },
            ],
        })
        sse_web = f'data: {json.dumps({"result": {"content": [{"type": "text", "text": web_payload}]}})}\n'
        items = search_agentsearch_free("site:x.com OpenAI", limit=5, req_fn=lambda *a, **k: (200, {}, sse_web.encode()))
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].source, "agentsearch_free")
        self.assertEqual(items[0].kind, "x")
        self.assertEqual(items[0].tweet_id, "2135793003688288338")

        news_payload = json.dumps({
            "query": "AI",
            "result_count": 1,
            "results": [
                {"title": "AI Chip News", "url": "https://news.example.org/ai-chip", "content": "Industry report", "published_date": "2026-12-28"}
            ],
        })
        sse_news = f'data: {json.dumps({"result": {"content": [{"type": "text", "text": news_payload}]}})}\n'
        news_items = search_agentsearch_news("AI", limit=5, req_fn=lambda *a, **k: (200, {}, sse_news.encode()))
        self.assertEqual(len(news_items), 1)
        self.assertEqual(news_items[0].source, "agentsearch_news")
        self.assertEqual(news_items[0].kind, "news")

        err_sse = f'data: {json.dumps({"result": {"isError": True, "content": [{"type": "text", "text": "Daily free quota limit reached"}]}})}\n'
        with self.assertRaises(SearchError) as ctx:
            search_agentsearch_free("AI", req_fn=lambda *a, **k: (200, {}, err_sse.encode()))
        self.assertEqual(ctx.exception.code, 429)

    def test_github_readme_falls_back_to_rest_api_when_raw_fails(self):
        seen_urls: list[str] = []

        def fake_req(url, **k):
            seen_urls.append(url)
            if "raw.githubusercontent.com" in url:
                raise SearchError("transient EOF", code=503)
            if "api.github.com/repos/org/repo/readme" in url:
                return 200, {}, ("# Repo Title\n\n" + "Full clean README content from REST API. " * 4).encode()
            raise AssertionError(f"Unexpected URL {url}")

        doc = _read_github_readme("https://github.com/org/repo", req_fn=fake_req)
        self.assertIsNotNone(doc)
        self.assertEqual(doc.source, "github_api")
        self.assertIn("Full clean README content", doc.content)
        self.assertTrue(any("api.github.com/repos/org/repo/readme" in u for u in seen_urls))

    def test_x_login_chrome_noise_stripped_from_snippets(self):
        dirty = (
            "[Log in](https://x.com/i/jf/onboarding/web?mode=login) "
            "[Sign up](https://x.com/i/jf/onboarding/web?mode=signup) "
            "Actual tweet content here."
        )
        self.assertEqual(_clean_x_snippet(dirty), "Actual tweet content here.")

    def test_v15_catalog_counts_and_orchestrator_wiring(self):
        t0 = [p for p in PROVIDER_CATALOG if p.tier == 0 and p.status != "discontinued"]
        t1 = [p for p in PROVIDER_CATALOG if p.tier == 1 and p.status != "discontinued"]
        self.assertGreaterEqual(len(t0), 53)
        self.assertGreaterEqual(len(t1), 13)
        self.assertIn("agentsearch_free", CATALOG_BY_ID)
        self.assertIn("agentsearch_news", CATALOG_BY_ID)

        with tempfile.TemporaryDirectory() as td:
            orch = SearchOrchestrator(health=HealthStore(Path(td) / "h.json"), req_fn=lambda *a, **k: (200, {}, b"{}"))
            tasks = orch._build_web_tasks("AI", limit=5, free_only=True, x_mode=True)
            self.assertIn("agentsearch_free", tasks)
            res = orch.search_web("AI", scope="news", free_only=True, limit=5)
            self.assertEqual(res["mode"], "web:news")


if __name__ == "__main__":
    unittest.main()
