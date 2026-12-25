"""Unit tests for v1.2 evolution: X /article/ URLs, You.com extract, Parallel full_content, Firecrawl includeDomains, CrossRef UA fix, HF Spaces, Europe PMC, NuGet & TinyFish direct API."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
import urllib.parse
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from engine.catalog import CATALOG_BY_ID, PROVIDER_CATALOG
from engine.dedup import canonicalize_url, tweet_id_to_timestamp
from engine.health import HealthStore
from engine.http_client import parse_tweet_ref, try_extract_tweet_id
from engine.models import SearchError
from engine.orchestrator import SearchOrchestrator
from engine.providers_read import (
    _read_parallel_fetch,
    _read_tinyfish_key,
    _read_you_extract,
    read_any_url,
)
from engine.providers_social import (
    search_crossref,
    search_europepmc,
    search_hf_spaces,
    search_nuget,
)
from engine.providers_web import search_firecrawl_keyless, search_tinyfish_key


class TestV12Upgrades(unittest.TestCase):
    def test_x_article_url_parsing_and_canonicalization(self):
        art_url = "https://x.com/indie_maker_fox/article/2106562118183158269?s=20"
        handle, tid = parse_tweet_ref(art_url)
        self.assertEqual(handle, "indie_maker_fox")
        self.assertEqual(tid, "2106562118183158269")
        self.assertEqual(try_extract_tweet_id(art_url), ("indie_maker_fox", "2106562118183158269"))

        norm, key = canonicalize_url(art_url)
        self.assertEqual(norm, "https://x.com/indie_maker_fox/status/2106562118183158269")
        self.assertEqual(key, "tweet:2106562118183158269")
        self.assertIsNotNone(tweet_id_to_timestamp(tid))

    def test_firecrawl_keyless_uses_native_include_domains_for_x(self):
        captured: list[dict] = []

        def fake_req(url, method="GET", body=None, headers=None, timeout=15.0, secrets=()):
            captured.append(json.loads(body.decode("utf-8")))
            payload = json.dumps({
                "success": True,
                "data": {
                    "web": [
                        {"url": "https://x.com/OpenAI/status/2135014448427565210", "title": "OpenAI", "description": "Update"},
                        {"url": "https://x.com/writer/article/2106562118183158269", "title": "Article", "description": "Long post"},
                    ]
                },
            })
            sse = f'data: {json.dumps({"result": {"content": [{"type": "text", "text": payload}]}})}\n'
            return 200, {}, sse.encode()

        items = search_firecrawl_keyless("site:x.com OpenAI", limit=5, req_fn=fake_req)
        self.assertEqual(len(items), 2)
        self.assertTrue(all(it.kind == "x" for it in items))
        args = captured[0]["params"]["arguments"]
        self.assertEqual(args["query"], "OpenAI")
        self.assertEqual(args["includeDomains"], ["x.com", "twitter.com"])

    def test_parallel_fetch_requests_and_prefers_full_content(self):
        captured: list[dict] = []

        def fake_req(url, method="GET", body=None, headers=None, timeout=15.0, secrets=()):
            captured.append(json.loads(body.decode("utf-8")))
            payload = json.dumps({
                "results": [
                    {
                        "url": "https://docs.python.org/3/",
                        "title": "Python Docs",
                        "excerpts": ["Short excerpt only"],
                        "full_content": "# Python 3 Docs\n\n" + "Full complete documentation body. " * 10,
                    }
                ]
            })
            sse = f'data: {json.dumps({"result": {"content": [{"type": "text", "text": payload}]}})}\n'
            return 200, {}, sse.encode()

        doc = _read_parallel_fetch("https://docs.python.org/3/", req_fn=fake_req)
        self.assertTrue(captured[0]["params"]["arguments"]["full_content"])
        self.assertIn("Full complete documentation body", doc.content)
        self.assertNotIn("Short excerpt only", doc.content)

    def test_you_extract_reader_and_rate_limit_handling(self):
        payload = json.dumps({
            "output": {
                "contents": {
                    "full_page": {
                        "markdown": "# Python Guide\n\n" + "Detailed clean markdown documentation content. " * 6
                    }
                }
            }
        })
        sse = f'data: {json.dumps({"result": {"content": [{"type": "text", "text": payload}]}})}\n'
        doc = _read_you_extract("https://docs.python.org/3/", req_fn=lambda *a, **k: (200, {}, sse.encode()))
        self.assertEqual(doc.source, "you_extract")
        self.assertEqual(doc.title, "Python Guide")
        self.assertIn("Detailed clean markdown", doc.content)

        err_sse = f'data: {json.dumps({"result": {"isError": True, "content": [{"type": "text", "text": "Rate limit exceeded"}]}})}\n'
        with self.assertRaises(SearchError) as ctx:
            _read_you_extract("https://docs.python.org/3/", req_fn=lambda *a, **k: (200, {}, err_sse.encode()))
        self.assertEqual(ctx.exception.code, 429)

    def test_crossref_user_agent_avoids_example_org_mailto(self):
        seen_headers: list[dict] = []

        def fake_req(url, method="GET", body=None, headers=None, timeout=15.0, secrets=()):
            seen_headers.append(dict(headers or {}))
            resp = {"message": {"items": [{"title": ["Agent Survey"], "DOI": "10.1234/agent", "published": {"date-parts": [[2026]]}}]}}
            return 200, {}, json.dumps(resp).encode()

        rows = search_crossref("llm agent", limit=2, req_fn=fake_req)
        self.assertEqual(len(rows), 1)
        ua = seen_headers[0].get("User-Agent", "")
        self.assertNotIn("example.org", ua)
        self.assertIn("open-x-search", ua)

    def test_new_vertical_providers_hf_spaces_europepmc_nuget(self):
        sp = search_hf_spaces(
            "agent",
            req_fn=lambda *a, **k: (
                200,
                {},
                json.dumps([{"id": "org/cool-agent-demo", "likes": 320, "sdk": "gradio", "tags": ["agent", "mcp"]}]).encode(),
            ),
        )
        self.assertEqual(len(sp), 1)
        self.assertEqual(sp[0].source, "hf_spaces")
        self.assertEqual(sp[0].url, "https://huggingface.co/spaces/org/cool-agent-demo")
        self.assertIn("gradio", sp[0].title)

        epmc = search_europepmc(
            "llm agent",
            req_fn=lambda *a, **k: (
                200,
                {},
                json.dumps({
                    "resultList": {
                        "result": [
                            {
                                "id": "400001",
                                "source": "PPR",
                                "pmcid": "PMC123456",
                                "doi": "10.1000/epmc",
                                "title": "Multi-Agent Systems in Science",
                                "pubYear": "2026",
                                "citedByCount": 14,
                                "journalTitle": "Nature Methods",
                                "authorString": "Alice A, Bob B",
                            }
                        ]
                    }
                }).encode(),
            ),
        )
        self.assertEqual(len(epmc), 1)
        self.assertEqual(epmc[0].source, "europepmc")
        self.assertEqual(epmc[0].url, "https://europepmc.org/article/PMC/PMC123456")
        self.assertIn("cited_by=14", epmc[0].snippet)

        ng = search_nuget(
            "openai",
            req_fn=lambda *a, **k: (
                200,
                {},
                json.dumps({
                    "data": [
                        {"id": "OpenAI", "version": "2.15.0", "totalDownloads": 999999, "description": "Official .NET OpenAI SDK"}
                    ]
                }).encode(),
            ),
        )
        self.assertEqual(len(ng), 1)
        self.assertEqual(ng[0].source, "nuget")
        self.assertIn("NuGet: OpenAI v2.15.0", ng[0].title)
        self.assertEqual(ng[0].url, "https://www.nuget.org/packages/OpenAI")

    def test_tinyfish_direct_search_and_fetch_integration(self):
        captured_urls: list[str] = []

        def fake_search_req(url, method="GET", body=None, headers=None, timeout=16.0, secrets=()):
            captured_urls.append(url)
            self.assertEqual((headers or {}).get("X-API-Key"), "tf_test_secret_12345")
            resp = {
                "results": [
                    {
                        "url": "https://x.com/OpenAI/status/2135014448427565210",
                        "title": "OpenAI Post",
                        "snippet": "Released today",
                        "date": "2026-12-22",
                    }
                ]
            }
            return 200, {}, json.dumps(resp).encode()

        old = os.environ.get("TINYFISH_API_KEY")
        os.environ["TINYFISH_API_KEY"] = "tf_test_secret_12345"
        try:
            items = search_tinyfish_key("site:x.com OpenAI after:2026-12-20", limit=5, req_fn=fake_search_req)
            self.assertEqual(len(items), 1)
            self.assertEqual(items[0].kind, "x")
            qs = urllib.parse.parse_qs(urllib.parse.urlsplit(captured_urls[0]).query)
            self.assertEqual(qs["query"], ["OpenAI"])
            self.assertEqual(qs["include_domains"], ["x.com,twitter.com"])
            self.assertEqual(qs["after_date"], ["2026-12-20"])

            doc = _read_tinyfish_key(
                "https://example.org/post",
                req_fn=lambda *a, **k: (
                    200,
                    {},
                    json.dumps({"results": [{"title": "TF Page", "text": "# TF Page\n\n" + "Rendered body text. " * 6}]}).encode(),
                ),
            )
            self.assertEqual(doc.source, "tinyfish")
            self.assertEqual(doc.title, "TF Page")
        finally:
            if old is None:
                os.environ.pop("TINYFISH_API_KEY", None)
            else:
                os.environ["TINYFISH_API_KEY"] = old

    def test_catalog_rolling_weights_and_never_delete_policy(self):
        t0 = [p for p in PROVIDER_CATALOG if p.tier == 0 and p.status != "discontinued"]
        t1 = [p for p in PROVIDER_CATALOG if p.tier == 1 and p.status != "discontinued"]
        self.assertGreaterEqual(len(t0), 42)
        self.assertGreaterEqual(len(t1), 10)
        # Reliable workhorses outrank flaky shared-IP channels
        self.assertGreater(CATALOG_BY_ID["bing_rss"].weight, CATALOG_BY_ID["tavily_keyless"].weight)
        self.assertGreater(CATALOG_BY_ID["you_free"].weight, CATALOG_BY_ID["tavily_keyless"].weight)
        self.assertGreater(CATALOG_BY_ID["tavily_keyless"].weight, CATALOG_BY_ID["ddg_lite"].weight)
        # Never deleted, only marked degraded
        self.assertEqual(CATALOG_BY_ID["ddg_lite"].status, "degraded")
        self.assertIn("you_extract", CATALOG_BY_ID)
        self.assertIn("hf_spaces", CATALOG_BY_ID)
        self.assertIn("europepmc", CATALOG_BY_ID)
        self.assertIn("nuget", CATALOG_BY_ID)
        self.assertIn("tinyfish", CATALOG_BY_ID)

    def test_orchestrator_wires_new_scopes(self):
        with tempfile.TemporaryDirectory() as td:
            hs = HealthStore(Path(td) / "h.json")
            orch = SearchOrchestrator(health=hs, req_fn=lambda *a, **k: (200, {}, b"{}"))
            # Verify ai / papers / dev scopes dispatch without errors even on empty payloads
            for sc in ("ai", "papers", "dev"):
                res = orch.search_web("agent", scope=sc, free_only=True, limit=5)
                self.assertEqual(res["mode"], f"web:{sc}")


if __name__ == "__main__":
    unittest.main()
