"""Comprehensive adversarial tests for v1.1 universal search, Snowflake filtering, bot-wall fallback & new providers."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from engine.dedup import (
    canonicalize_url,
    filter_items,
    fuse_and_deduplicate,
    parse_published_timestamp,
    tweet_id_to_iso,
    tweet_id_to_timestamp,
)
from engine.health import HealthStore
from engine.models import SearchError, SearchItem
from engine.orchestrator import SearchOrchestrator, _run_provider_pool
from engine.providers_read import (
    _is_bot_wall_content,
    _normalize_readable_url,
    _read_firecrawl_scrape,
    _read_github_blob,
    _read_hn_item,
    _read_monid_tinyfish_fetch,
    _read_parallel_fetch,
    _read_wikipedia_api,
    read_any_url,
)
from engine.providers_social import (
    fetch_hf_daily_papers,
    fetch_lobsters_hot,
    search_crates,
    search_crossref,
    search_dockerhub,
    search_github_issues,
    search_hf_datasets,
    search_hf_models,
    search_hf_papers,
    search_npm,
    search_openalex,
    search_pubmed,
    search_stackexchange,
)
from engine.providers_web import (
    search_firecrawl_key,
    search_firecrawl_keyless,
    search_langsearch_key,
    search_monid_tinyfish_free,
    search_parallel_free,
)
from engine.providers_x import fetch_tweet_raw, read_x_post


class TestV11Upgrades(unittest.TestCase):
    def test_firecrawl_v2_nested_data_web_and_key_compat(self):
        nested_payload = json.dumps({
            "success": True,
            "data": {
                "web": [
                    {"url": "https://x.com/OpenAI/status/2131466959531442389", "title": "OpenAI", "description": "Hello"},
                    {"url": "https://x.com/i/jf/onboarding/web?mode=login", "title": "Login", "description": "Noise"},
                ]
            },
        })
        sse = f'event: message\ndata: {json.dumps({"result": {"content": [{"type": "text", "text": nested_payload}]}})}\n'
        items = search_firecrawl_keyless("site:x.com OpenAI", limit=5, req_fn=lambda *a, **k: (200, {}, sse.encode()))
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].kind, "x")
        self.assertEqual(items[0].tweet_id, "2131466959531442389")

        old = os.environ.get("FIRECRAWL_API_KEY")
        os.environ["FIRECRAWL_API_KEY"] = "fc-test-key-123456"
        try:
            k_items = search_firecrawl_key("AI", limit=5, req_fn=lambda *a, **k: (200, {}, nested_payload.encode()))
            self.assertEqual(len(k_items), 1)
        finally:
            if old is None:
                os.environ.pop("FIRECRAWL_API_KEY", None)
            else:
                os.environ["FIRECRAWL_API_KEY"] = old

    def test_monid_tinyfish_sends_query_params_schema(self):
        captured: list[dict] = []

        def fake_req(url, method="GET", body=None, headers=None, timeout=15.0, secrets=()):
            captured.append(json.loads(body.decode("utf-8")))
            resp = {
                "status": "COMPLETED",
                "output": {
                    "results": [
                        {"url": "https://x.com/OpenAI/status/2131466959531442389", "title": "T", "snippet": "S", "date": "2 days ago"}
                    ]
                },
            }
            return 200, {}, json.dumps(resp).encode()

        old = os.environ.get("MONID_API_KEY")
        os.environ["MONID_API_KEY"] = "test_monid_key_123456"
        try:
            items = search_monid_tinyfish_free("site:x.com OpenAI", limit=5, req_fn=fake_req)
            self.assertEqual(len(items), 1)
            self.assertEqual(captured[0]["input"], {"queryParams": {"query": "site:x.com OpenAI"}})
        finally:
            if old is None:
                os.environ.pop("MONID_API_KEY", None)
            else:
                os.environ["MONID_API_KEY"] = old

    def test_parallel_search_and_fetch_and_firecrawl_scrape(self):
        search_json = json.dumps({
            "results": [
                {"url": "https://example.org/agent", "title": "Agent Guide", "publish_date": "2026-12-19", "excerpts": ["Deep guide"]},
            ]
        })
        sse = f'data: {json.dumps({"result": {"content": [{"type": "text", "text": search_json}]}})}\n'
        rows = search_parallel_free("AI agent after:2026-12-18", limit=5, req_fn=lambda *a, **k: (200, {}, sse.encode()))
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].published, "2026-12-19")

        fetch_json = json.dumps({
            "results": [
                {"url": "https://example.org/doc", "title": "Doc", "excerpts": ["# Heading\n\n" + "Useful content " * 10]}
            ]
        })
        sse_f = f'data: {json.dumps({"result": {"content": [{"type": "text", "text": fetch_json}]}})}\n'
        doc = _read_parallel_fetch("https://example.org/doc", req_fn=lambda *a, **k: (200, {}, sse_f.encode()))
        self.assertEqual(doc.source, "parallel_fetch")
        self.assertIn("Useful content", doc.content)

        fc_json = json.dumps({"markdown": "# Scraped\n\n" + "Clean article text " * 8, "metadata": {"title": "Scraped"}})
        sse_fc = f'data: {json.dumps({"result": {"content": [{"type": "text", "text": fc_json}]}})}\n'
        doc_fc = _read_firecrawl_scrape("https://example.org/doc", req_fn=lambda *a, **k: (200, {}, sse_fc.encode()))
        self.assertEqual(doc_fc.source, "firecrawl_scrape")
        self.assertEqual(doc_fc.title, "Scraped")

    def test_vxtwitter_top_level_json_normalization_fallback(self):
        vx_payload = {
            "tweetID": "2131466959531442389",
            "tweetURL": "https://x.com/OpenAI/status/2131466959531442389",
            "text": "Hello from VxTwitter top-level payload",
            "date": "Thu Nov 05 17:09:13 +0000 2026",
            "likes": 21375,
            "retweets": 1200,
            "replies": 400,
            "user_screen_name": "OpenAI",
            "user_name": "OpenAI",
            "mediaURLs": ["https://pbs.twimg.com/media/abc.jpg"],
            "qrt": {"tweetID": "1234567890123456789", "user_screen_name": "someone", "text": "Quoted text"},
        }

        def fake_req(url, **kwargs):
            if "api.fxtwitter.com" in url:
                raise SearchError("HTTP 503: down", code=503)
            if "api.vxtwitter.com" in url:
                return 200, {}, json.dumps(vx_payload).encode()
            raise AssertionError(f"Unexpected URL {url}")

        with tempfile.TemporaryDirectory() as td:
            hs = HealthStore(Path(td) / "h.json")
            doc = read_x_post("https://x.com/OpenAI/status/2131466959531442389", health=hs, req_fn=fake_req)
            self.assertEqual(doc.source, "vxtwitter")
            self.assertEqual(doc.author, "OpenAI")
            self.assertEqual(doc.metrics["likes"], 21375)
            self.assertEqual(doc.quote["author"], "someone")

    def test_snowflake_decoding_and_relative_dates_and_arxiv_dedup(self):
        ts = tweet_id_to_timestamp("2131466959531442389")
        self.assertIsNotNone(ts)
        self.assertGreater(ts, 1_750_000_000.0)
        self.assertTrue(tweet_id_to_iso("2131466959531442389").endswith("Z"))
        # Pre-snowflake ID returns None
        self.assertIsNone(tweet_id_to_timestamp("20"))

        now = 1_800_000_000.0
        self.assertAlmostEqual(parse_published_timestamp("2 days ago", now_ts=now), now - 2 * 86400, places=1)
        self.assertAlmostEqual(parse_published_timestamp("5 hours ago", now_ts=now), now - 5 * 3600, places=1)
        self.assertAlmostEqual(parse_published_timestamp("yesterday", now_ts=now), now - 86400, places=1)

        # arXiv & Hugging Face paper URLs collapse to same arxiv:<id> key
        _, k1 = canonicalize_url("https://arxiv.org/abs/2603.04428v2")
        _, k2 = canonicalize_url("https://huggingface.co/papers/2603.04428")
        _, k3 = canonicalize_url("https://arxiv.org/pdf/2603.04428.pdf")
        self.assertEqual(k1, "arxiv:2603.04428")
        self.assertEqual(k1, k2)
        self.assertEqual(k1, k3)

        # x.com ?lang=bn collapses to clean x.com/OpenAI
        u_norm, k_x1 = canonicalize_url("https://x.com/OpenAI?lang=bn")
        _, k_x2 = canonicalize_url("https://x.com/OpenAI?lang=es")
        self.assertEqual(u_norm, "https://x.com/OpenAI")
        self.assertEqual(k_x1, k_x2)

        # Undated non-snowflake x item must NOT bypass max_age_hours when x_only=True
        stale_undated = SearchItem(title="Undated", url="https://x.com/a/status/20", kind="x", tweet_id="20", published="")
        kept = filter_items([stale_undated], x_only=True, max_age_hours=24, now_ts=now)
        self.assertEqual(kept, [])

    def test_query_relevance_and_cn_boost(self):
        it_exact = SearchItem(title="MCP Server in Python Tutorial", url="https://a.dev/mcp", snippet="Build mcp server python", source="s1")
        it_drift = SearchItem(title="Unrelated 90k Star Framework", url="https://b.dev/other", snippet="Generic javascript app", source="s2")
        fused = fuse_and_deduplicate({"s1": [it_exact], "s2": [it_drift]}, query="mcp server python")
        self.assertEqual(fused[0].url, "https://a.dev/mcp")

        it_cn = SearchItem(title="OpenAI 发布最新模型进展", url="https://cn.news/1", snippet="中文报道", source="a")
        it_en = SearchItem(title="OpenAI releases model update", url="https://en.news/1", snippet="English report", source="b")
        fused_cn = fuse_and_deduplicate({"a": [it_cn], "b": [it_en]}, prefer_cn=True, query="OpenAI")
        self.assertEqual(fused_cn[0].url, "https://cn.news/1")

    def test_reader_fast_paths_and_cloudflare_bot_wall_cascade(self):
        self.assertEqual(_normalize_readable_url("https://arxiv.org/pdf/2310.03710.pdf"), "https://arxiv.org/abs/2310.03710")
        self.assertTrue(_is_bot_wall_content("Just a moment...", "Checking your browser before accessing. Enable JavaScript and cookies to continue."))
        self.assertFalse(_is_bot_wall_content("Real Article", "Normal long content " * 200))

        # GitHub blob fast-path
        blob_doc = _read_github_blob(
            "https://github.com/org/repo/blob/main/app.py",
            req_fn=lambda u, **k: (200, {}, b"print('hello world')\n"),
        )
        self.assertIsNotNone(blob_doc)
        self.assertEqual(blob_doc.source, "github_raw")

        # Wikipedia API fast-path
        wiki_resp = {"query": {"pages": {"1": {"title": "MCP", "extract": "Model Context Protocol is an open standard " * 5}}}}
        wiki_doc = _read_wikipedia_api(
            "https://en.wikipedia.org/wiki/Model_Context_Protocol",
            req_fn=lambda u, **k: (200, {}, json.dumps(wiki_resp).encode()),
        )
        self.assertIsNotNone(wiki_doc)
        self.assertEqual(wiki_doc.source, "wikipedia_api")

        # HN item fast-path
        hn_resp = {"title": "Show HN: Tool", "author": "alice", "points": 99, "children": [{"author": "bob", "text": "<p>Great tool!</p>"}]}
        hn_doc = _read_hn_item(
            "https://news.ycombinator.com/item?id=42000000",
            req_fn=lambda u, **k: (200, {}, json.dumps(hn_resp).encode()),
        )
        self.assertIsNotNone(hn_doc)
        self.assertEqual(hn_doc.source, "hn_api")
        self.assertIn("Great tool!", hn_doc.content)

        # Cascade skips Cloudflare challenge from first reader and falls back to clean second reader
        def cascade_req(url, **kwargs):
            if "mcp.parallel.ai" in url:
                payload = json.dumps({"results": [{"url": "https://site.test/post", "title": "Just a moment...", "excerpts": ["Verify you are human. Cloudflare Ray ID 12345"]}]})
                sse = f'data: {json.dumps({"result": {"content": [{"type": "text", "text": payload}]}})}\n'
                return 200, {}, sse.encode()
            if "markdown.new" in url:
                return 200, {}, ("Title: Real Post\n\nMarkdown Content:\n" + "Actual readable article body " * 8).encode()
            raise SearchError("fail", code=503)

        with tempfile.TemporaryDirectory() as td:
            hs = HealthStore(Path(td) / "h.json")
            doc = read_any_url("https://site.test/post", health=hs, req_fn=cascade_req)
            self.assertEqual(doc.source, "markdown_new")
            self.assertIn("Actual readable article body", doc.content)

    def test_new_universal_social_dev_paper_and_langsearch_parsers(self):
        hf_m = search_hf_models("qwen", req_fn=lambda *a, **k: (200, {}, json.dumps([{"id": "Qwen/Qwen3", "downloads": 999, "likes": 50, "pipeline_tag": "text-generation"}]).encode()))
        self.assertEqual(hf_m[0].source, "hf_models")

        hf_d = search_hf_datasets("math", req_fn=lambda *a, **k: (200, {}, json.dumps([{"id": "org/math-ds", "downloads": 120, "likes": 10}]).encode()))
        self.assertEqual(hf_d[0].source, "hf_datasets")

        hf_p = search_hf_papers("agent", req_fn=lambda *a, **k: (200, {}, json.dumps([{"paper": {"id": "2601.00001", "upvotes": 42}, "title": "Agent Paper", "summary": "Good"}]).encode()))
        self.assertEqual(hf_p[0].url, "https://huggingface.co/papers/2601.00001")

        hf_dp = fetch_hf_daily_papers(req_fn=lambda *a, **k: (200, {}, json.dumps([{"paper": {"id": "2612.00002", "upvotes": 88}, "title": "Daily", "summary": "S"}]).encode()))
        self.assertEqual(len(hf_dp), 1)

        oa = search_openalex("llm", req_fn=lambda *a, **k: (200, {}, json.dumps({"results": [{"display_name": "Paper A", "doi": "https://doi.org/10.1/a", "publication_year": 2026, "cited_by_count": 12}]}).encode()))
        self.assertEqual(oa[0].source, "openalex")

        cr = search_crossref("llm", req_fn=lambda *a, **k: (200, {}, json.dumps({"message": {"items": [{"title": ["CR Paper"], "DOI": "10.1/b", "published": {"date-parts": []}}]}}).encode()))
        self.assertEqual(cr[0].source, "crossref")

        def pm_req(url, **k):
            if "esearch" in url:
                return 200, {}, json.dumps({"esearchresult": {"idlist": ["12345"]}}).encode()
            return 200, {}, json.dumps({"result": {"12345": {"title": "Clinical LLM", "source": "Nature", "pubdate": "2026"}}}).encode()

        pm = search_pubmed("llm", req_fn=pm_req)
        self.assertEqual(pm[0].url, "https://pubmed.ncbi.nlm.nih.gov/12345/")

        se = search_stackexchange("python", req_fn=lambda *a, **k: (200, {}, json.dumps({"items": [{"title": "Asyncio Q", "link": "https://stackoverflow.com/q/1", "score": 15, "answer_count": 2, "is_answered": True, "tags": ["python"]}]}).encode()))
        self.assertEqual(se[0].source, "stackexchange")

        gi = search_github_issues("mcp", req_fn=lambda *a, **k: (200, {}, json.dumps({"items": [{"title": "Bug", "html_url": "https://github.com/a/b/issues/1", "state": "open", "comments": 3, "body": "Details"}]}).encode()))
        self.assertEqual(gi[0].source, "github_issues")

        np_r = search_npm("mcp", req_fn=lambda *a, **k: (200, {}, json.dumps({"objects": [{"package": {"name": "mcp-kit", "version": "1.0.0", "description": "D", "links": {"npm": "https://www.npmjs.com/package/mcp-kit"}}}]}).encode()))
        self.assertEqual(np_r[0].source, "npm")

        ct_r = search_crates("tokio", req_fn=lambda *a, **k: (200, {}, json.dumps({"crates": [{"name": "tokio", "max_stable_version": "1.40", "downloads": 999, "description": "Async"}]}).encode()))
        self.assertEqual(ct_r[0].source, "crates")

        dk_r = search_dockerhub("mcp", req_fn=lambda *a, **k: (200, {}, json.dumps({"results": [{"repo_name": "org/mcp", "star_count": 10, "pull_count": 500, "short_description": "Img"}]}).encode()))
        self.assertEqual(dk_r[0].source, "dockerhub")

        lb_r = fetch_lobsters_hot(req_fn=lambda *a, **k: (200, {}, json.dumps([{"title": "Rust Kernel", "url": "https://example.org/rust", "score": 50, "comment_count": 12, "tags": ["rust"]}]).encode()))
        self.assertEqual(lb_r[0].source, "lobsters")

        old = os.environ.get("LANGSEARCH_API_KEY")
        os.environ["LANGSEARCH_API_KEY"] = "ls_test_123456"
        try:
            ls_r = search_langsearch_key("AI", req_fn=lambda *a, **k: (200, {}, json.dumps({"data": {"webPages": {"value": [{"name": "LS Hit", "url": "https://ls.dev/1", "summary": "Sum"}]}}}).encode()))
            self.assertEqual(ls_r[0].source, "langsearch")
        finally:
            if old is None:
                os.environ.pop("LANGSEARCH_API_KEY", None)
            else:
                os.environ["LANGSEARCH_API_KEY"] = old

    def test_soft_hedged_deadline_returns_without_waiting_for_slow_straggler(self):
        with tempfile.TemporaryDirectory() as td:
            hs = HealthStore(Path(td) / "h.json")

            def fast(tag: str):
                return [SearchItem(title=tag, url=f"https://fast.dev/{tag}", source=tag)]

            def slow():
                time.sleep(2.5)
                return [SearchItem(title="slow", url="https://slow.dev/1", source="slow")]

            tasks = {
                "f1": lambda: fast("f1"),
                "f2": lambda: fast("f2"),
                "f3": lambda: fast("f3"),
                "slow": slow,
            }
            t0 = time.time()
            res, _errs, _skip = _run_provider_pool(tasks, health=hs, soft_deadline_sec=0.35, min_fast_providers=3)
            elapsed = time.time() - t0
            self.assertLess(elapsed, 1.3)
            self.assertGreaterEqual(len(res), 3)


if __name__ == "__main__":
    unittest.main()
