"""Unit tests for v1.4 evolution: Keenable native site/published_after & fetch (keyless/keyed), Ateve search & fetch, Packagist & RubyGems registries."""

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
from engine.providers_read import _read_ateve_key, _read_keenable_fetch
from engine.providers_social import search_packagist, search_rubygems
from engine.providers_web import search_ateve_key, search_keenable, search_keenable_key


class TestV14Upgrades(unittest.TestCase):
    def test_keenable_extracts_native_site_and_published_after_and_keyed_upgrade(self):
        captured: list[tuple[str, dict, dict]] = []

        def fake_req(url, method="GET", body=None, headers=None, timeout=14.0, secrets=()):
            captured.append((url, json.loads(body.decode("utf-8")), dict(headers or {})))
            resp = {
                "results": [
                    {
                        "url": "https://x.com/quietpartsx/status/2136886266369372338",
                        "title": "AI Post",
                        "snippet": "Fresh update",
                        "published_at": "2026-12-26T08:00:00Z",
                    }
                ]
            }
            return 200, {}, json.dumps(resp).encode()

        items = search_keenable("site:x.com AI 免费 after:2026-12-20", limit=5, req_fn=fake_req)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].source, "keenable")
        self.assertEqual(items[0].kind, "x")
        self.assertEqual(items[0].published, "2026-12-26T08:00:00Z")
        url0, body0, _ = captured[0]
        self.assertTrue(url0.endswith("/v1/search/public"))
        self.assertEqual(body0["query"], "AI 免费")
        self.assertEqual(body0["site"], "x.com")
        self.assertEqual(body0["published_after"], "2026-12-20")

        old = os.environ.get("KEENABLE_API_KEY")
        os.environ["KEENABLE_API_KEY"] = "knb_test_secret_123456"
        try:
            k_items = search_keenable_key("site:twitter.com OpenAI", limit=5, req_fn=fake_req)
            self.assertEqual(k_items[0].source, "keenable_key")
            url1, body1, hdr1 = captured[1]
            self.assertTrue(url1.endswith("/v1/search"))
            self.assertEqual(body1["site"], "x.com")
            self.assertEqual(hdr1.get("X-API-Key"), "knb_test_secret_123456")
        finally:
            if old is None:
                os.environ.pop("KEENABLE_API_KEY", None)
            else:
                os.environ["KEENABLE_API_KEY"] = old

    def test_keenable_fetch_keyless_and_keyed_and_error_handling(self):
        seen: list[tuple[str, dict]] = []

        def fake_req(url, method="GET", body=None, headers=None, timeout=15.0, secrets=()):
            seen.append((url, dict(headers or {})))
            resp = {
                "results": [
                    {
                        "url": "https://docs.python.org/3/",
                        "title": "Python Docs",
                        "content": "# Python 3\n\n" + "Clean extracted documentation body. " * 6,
                        "published_at": "2026-12-20",
                    }
                ]
            }
            return 200, {}, json.dumps(resp).encode()

        doc = _read_keenable_fetch("https://docs.python.org/3/", req_fn=fake_req)
        self.assertEqual(doc.source, "keenable_fetch")
        self.assertTrue(seen[0][0].endswith("/v1/fetch/public"))
        self.assertIn("Clean extracted documentation", doc.content)

        doc_k = _read_keenable_fetch("https://docs.python.org/3/", api_key="knb_key_999999", req_fn=fake_req)
        self.assertEqual(doc_k.source, "keenable_key")
        self.assertTrue(seen[1][0].endswith("/v1/fetch"))
        self.assertEqual(seen[1][1].get("X-API-Key"), "knb_key_999999")

        # Per-page error in results raises 502 cleanly
        with self.assertRaises(SearchError) as ctx:
            _read_keenable_fetch(
                "https://blocked.test/",
                req_fn=lambda *a, **k: (200, {}, json.dumps({"results": [{"error": "Blocked by origin"}]}).encode()),
            )
        self.assertEqual(ctx.exception.code, 502)

    def test_ateve_search_and_fetch_integration(self):
        captured: list[tuple[str, dict, dict]] = []

        def fake_req(url, method="GET", body=None, headers=None, timeout=15.0, secrets=()):
            captured.append((url, json.loads(body.decode("utf-8")), dict(headers or {})))
            if url.endswith("/v1/search"):
                return 200, {}, json.dumps({
                    "results": [
                        {
                            "title": "Ateve Hit",
                            "url": "https://x.com/OpenAI/status/2136886266369372338",
                            "snippet": "Latest post",
                            "published_at": "2026-12-26T00:00:00Z",
                        }
                    ]
                }).encode()
            return 200, {}, json.dumps({
                "title": "Ateve Page",
                "content": "# Ateve Page\n\n" + "Clean Markdown page content. " * 6,
            }).encode()

        old = os.environ.get("ATEVE_API_KEY")
        os.environ["ATEVE_API_KEY"] = "atv_test_secret_123456"
        try:
            rows = search_ateve_key("site:x.com OpenAI after:2026-12-20", limit=5, req_fn=fake_req)
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0].source, "ateve")
            self.assertEqual(rows[0].kind, "x")
            _, body_s, hdr_s = captured[0]
            self.assertEqual(body_s["query"], "OpenAI")
            self.assertEqual(body_s["include_domains"], ["x.com", "twitter.com"])
            self.assertEqual(body_s["date_range"], "2026-12-20..")
            self.assertEqual(hdr_s.get("Authorization"), "Bearer atv_test_secret_123456")

            doc = _read_ateve_key("https://example.org/doc", req_fn=fake_req)
            self.assertEqual(doc.source, "ateve")
            self.assertEqual(doc.title, "Ateve Page")
        finally:
            if old is None:
                os.environ.pop("ATEVE_API_KEY", None)
            else:
                os.environ["ATEVE_API_KEY"] = old

    def test_packagist_and_rubygems_parsers_and_boolean_sanitization(self):
        seen_urls: list[str] = []

        def fake_pkg(url, **k):
            seen_urls.append(url)
            if "packagist.org" in url:
                return 200, {}, json.dumps({
                    "results": [{"name": "openai-php/client", "url": "https://packagist.org/packages/openai-php/client", "downloads": 50000, "favers": 4200, "description": "PHP OpenAI client"}]
                }).encode()
            return 200, {}, json.dumps([
                {"name": "ruby-openai", "version": "7.3.0", "downloads": 90000, "project_uri": "https://rubygems.org/gems/ruby-openai", "info": "Ruby OpenAI client"}
            ]).encode()

        pk = search_packagist("openai OR anthropic", limit=3, req_fn=fake_pkg)
        rg = search_rubygems("openai OR anthropic", limit=3, req_fn=fake_pkg)
        self.assertEqual(pk[0].source, "packagist")
        self.assertIn("openai-php/client", pk[0].title)
        self.assertEqual(rg[0].source, "rubygems")
        self.assertIn("ruby-openai v7.3.0", rg[0].title)
        self.assertNotIn("OR", seen_urls[0])
        self.assertNotIn("OR", seen_urls[1])

    def test_v14_catalog_counts_and_orchestrator_key_replacement(self):
        t0 = [p for p in PROVIDER_CATALOG if p.tier == 0 and p.status != "discontinued"]
        t1 = [p for p in PROVIDER_CATALOG if p.tier == 1 and p.status != "discontinued"]
        self.assertGreaterEqual(len(t0), 51)
        self.assertGreaterEqual(len(t1), 13)
        for pid in ("keenable_fetch", "packagist", "rubygems", "keenable_key", "ateve"):
            self.assertIn(pid, CATALOG_BY_ID)
        self.assertGreater(CATALOG_BY_ID["keenable"].weight, CATALOG_BY_ID["tavily_keyless"].weight)

        old_k = os.environ.get("KEENABLE_API_KEY")
        os.environ["KEENABLE_API_KEY"] = "knb_live_test_123456"
        try:
            with tempfile.TemporaryDirectory() as td:
                orch = SearchOrchestrator(health=HealthStore(Path(td) / "h.json"), req_fn=lambda *a, **k: (200, {}, b"{}"))
                tasks = orch._build_web_tasks("AI", limit=5, free_only=False, x_mode=True)
                self.assertIn("keenable_key", tasks)
                self.assertNotIn("keenable", tasks)
        finally:
            if old_k is None:
                os.environ.pop("KEENABLE_API_KEY", None)
            else:
                os.environ["KEENABLE_API_KEY"] = old_k

    def test_transient_net_keywords_cover_windows_10054_reset(self):
        from engine.http_client import _TRANSIENT_NET_KEYWORDS

        self.assertIn("10054", _TRANSIENT_NET_KEYWORDS)
        self.assertIn("forcibly closed", _TRANSIENT_NET_KEYWORDS)


if __name__ == "__main__":
    unittest.main()
