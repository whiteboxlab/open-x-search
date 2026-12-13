"""Adversarial tests for all X, Web, Reader, and Social providers (zero live network calls)."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from engine.health import HealthStore
from engine.models import SearchError
from engine.providers_read import read_any_url
from engine.providers_social import search_arxiv, search_google_news, search_hn
from engine.providers_web import (
    monid_run,
    search_bing_rss,
    search_ddg_lite,
    search_exa_free,
    search_firecrawl_keyless,
    search_keenable,
    search_monid_x_free,
    search_you_free,
)
from engine.providers_x import (
    build_x_advanced_query,
    fetch_twitterapi_balance,
    fetch_user_tweets_nitter_rss,
    fetch_x_trends_free,
    read_x_post,
    twapi_request,
)


class TestXProviders(unittest.TestCase):
    def test_x_reader_fallback_and_article_markdown(self):
        calls: list[str] = []

        def fake_req(url, **kwargs):
            calls.append(url)
            if "fxtwitter" in url:
                raise SearchError("HTTP 500", code=500)
            if "vxtwitter" in url:
                payload = {
                    "tweet": {
                        "id": "2130354457565421885",
                        "url": "https://x.com/u/status/2130354457565421885",
                        "text": "Summary &gt; details",
                        "likes": 999,
                        "views": 123456,
                        "author": {"name": "Alice", "screen_name": "u"},
                        "article": {
                            "title": "Deep Guide",
                            "content": {
                                "blocks": [
                                    {"type": "header-two", "text": "Part 1"},
                                    {"type": "unstyled", "text": "Real content"},
                                    {"type": "blockquote", "text": "Quoted wisdom"},
                                ]
                            },
                        },
                    }
                }
                return 200, {}, json.dumps(payload).encode("utf-8")
            raise AssertionError("should not hit syndication")

        doc = read_x_post("https://x.com/u/status/2130354457565421885", req_fn=fake_req)
        self.assertEqual(len(calls), 2)
        self.assertEqual(doc.kind, "x_article")
        self.assertEqual(doc.source, "vxtwitter")
        self.assertEqual(doc.title, "Deep Guide")
        self.assertIn("Summary > details", doc.content)
        self.assertIn("## Part 1", doc.content)
        self.assertIn("> Quoted wisdom", doc.content)
        self.assertEqual(doc.metrics["likes"], 999)

    def test_advanced_query_builder_and_limits(self):
        q = build_x_advanced_query("AI", lang="zh", hours=24, min_likes=50, from_user="@whiteboxlabs", now_ts=1_800_086_400)
        self.assertIn("from:whiteboxlabs", q)
        self.assertIn("lang:zh", q)
        self.assertIn("min_faves:50", q)
        self.assertIn("since_time:1800000000", q)
        self.assertIn("-filter:retweets", q)

        with self.assertRaises(SearchError):
            build_x_advanced_query("a" * 513)

    def test_twapi_429_retries_once_and_balance_sums_bonus(self):
        attempts = [0]
        sleeps: list[float] = []

        def fake_req(url, **kwargs):
            attempts[0] += 1
            if attempts[0] == 1:
                raise SearchError("HTTP 429: limit", code=429, retry_after=2.0)
            return 200, {}, json.dumps({"recharge_credits": 100, "total_bonus_credits": 9400}).encode()

        res = twapi_request("/oapi/my/info", api_key="new1_" + "testkey12345678901234567890", min_interval=0.0, req_fn=fake_req, sleep_fn=sleeps.append)
        self.assertEqual(attempts[0], 2)
        self.assertEqual(sleeps, [2.0])
        self.assertEqual(res["total_bonus_credits"], 9400)

        bal = fetch_twitterapi_balance(
            api_key="new1_" + "testkey12345678901234567890",
            req_fn=lambda url, **kw: (200, {}, json.dumps({"recharge_credits": 0, "total_bonus_credits": 9400}).encode()),
        )
        self.assertEqual(bal["total_credits"], 9400)
        self.assertEqual(bal["approx_tweets_remaining"], 626)

    def test_nitter_rss_rewrites_mirror_to_x_and_trends_parser(self):
        rss = """<?xml version="1.0"?><rss><channel><item>
        <title>New launch</title>
        <link>https://xcancel.com/Google/status/2130348006130020494#m</link>
        <description>&lt;p&gt;Hello world&lt;/p&gt;</description>
        <pubDate>Sun, 13 Dec 2026 10:00:00 GMT</pubDate>
        </item></channel></rss>"""
        with tempfile.TemporaryDirectory() as td:
            hs = HealthStore(Path(td) / "h.json")
            items = fetch_user_tweets_nitter_rss("Google", health=hs, req_fn=lambda u, **kw: (200, {}, rss.encode()))
            self.assertEqual(len(items), 1)
            self.assertEqual(items[0].url, "https://x.com/Google/status/2130348006130020494")

        html_t24 = '<a class="trend-link" href="/x">#NanoBanana3</a><a class="trend-link" href="/y">Gemini 4</a><a class="trend-link" href="/x">#NanoBanana3</a>'
        trends = fetch_x_trends_free("global", count=5, req_fn=lambda u, **kw: (200, {}, html_t24.encode()))
        self.assertEqual([t["name"] for t in trends], ["#NanoBanana3", "Gemini 4"])


class TestWebAndSocialProviders(unittest.TestCase):
    def test_keenable_bing_ddg_and_mcp_error_detection(self):
        # Keenable X detection
        k_body = json.dumps({"results": [{"title": "G", "url": "https://x.com/Google/status/2130348006130020494", "snippet": "hi"}]})
        k_items = search_keenable("Nano Banana", req_fn=lambda u, **kw: (200, {}, k_body.encode()))
        self.assertEqual(k_items[0].kind, "x")
        self.assertEqual(k_items[0].tweet_id, "2130348006130020494")

        # Bing RSS
        b_xml = "<rss><channel><item><title>T1</title><link>https://example.com/1</link><description>D1</description></item></channel></rss>"
        b_items = search_bing_rss("AI", req_fn=lambda u, **kw: (200, {}, b_xml.encode()))
        self.assertEqual(len(b_items), 1)

        # DDG Lite unwraps uddg redirect and rejects captcha
        ddg_html = '<a class="result-link" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fexample.com%2Fa">Title A</a><td class="result-snippet">Snip A</td>'
        d_items = search_ddg_lite("AI", req_fn=lambda u, **kw: (200, {}, ddg_html.encode()))
        self.assertEqual(d_items[0].url, "https://example.com/a")
        with self.assertRaises(SearchError) as ctx:
            search_ddg_lite("AI", req_fn=lambda u, **kw: (200, {}, b"anomaly detected captcha"))
        self.assertEqual(ctx.exception.code, 429)

        # You.com & Firecrawl keyless surface isError as 429 SearchError
        you_err = 'data: {"result":{"content":[{"type":"text","text":"Error: Rate limited by You.com"}],"isError":true}}\n'
        with self.assertRaises(SearchError) as ctx2:
            search_you_free("AI", req_fn=lambda u, **kw: (200, {}, you_err.encode()))
        self.assertEqual(ctx2.exception.code, 429)

        fc_err = 'data: {"result":{"content":[{"type":"text","text":"Anonymous keyless access is unavailable"}]}}\n'
        with self.assertRaises(SearchError) as ctx3:
            search_firecrawl_keyless("AI", req_fn=lambda u, **kw: (200, {}, fc_err.encode()))
        self.assertEqual(ctx3.exception.code, 429)

        # Exa MCP parsing
        exa_sse = "data: " + json.dumps({
            "result": {"content": [{"type": "text", "text": "Title: Exa Hit\nURL: https://x.com/a/status/2130348006130020494\nText: body"}]}
        })
        e_items = search_exa_free("AI", req_fn=lambda u, **kw: (200, {}, exa_sse.encode()))
        self.assertEqual(e_items[0].kind, "x")

    def test_monid_polling_and_x_query_sanitizer(self):
        step = [0]

        def fake_req(url, **kw):
            step[0] += 1
            if step[0] == 1:
                return 200, {}, json.dumps({"id": "run_1", "status": "RUNNING"}).encode()
            return 200, {}, json.dumps({
                "status": "COMPLETED",
                "output": {
                    "posts": [{
                        "id": "2130348006130020494",
                        "url": "https://x.com/Google/status/2130348006130020494",
                        "author": {"handle": "Google", "displayName": "Google"},
                        "text": "Launched",
                        "likes": 500,
                        "views": 10000,
                    }]
                },
            }).encode()

        out = monid_run("sft", "/free/x/search", {"query": "test"}, api_key="monid_live_" + "1234567890abcdef", req_fn=fake_req, sleep_fn=lambda _: None)
        self.assertEqual(len(out["posts"]), 1)

        # Ensure search_monid_x_free strips X-only operators that break sft/free/x/search
        captured = {}

        def cap_req(url, body=None, **kw):
            captured["body"] = json.loads(body.decode())
            return 200, {}, json.dumps({"status": "COMPLETED", "output": {"posts": []}}).encode()

        import os
        old = os.environ.get("MONID_API_KEY")
        os.environ["MONID_API_KEY"] = "monid_live_" + "1234567890abcdef"
        try:
            search_monid_x_free("Nano Banana lang:zh min_faves:50 -filter:retweets", req_fn=cap_req)
        finally:
            if old is None:
                os.environ.pop("MONID_API_KEY", None)
            else:
                os.environ["MONID_API_KEY"] = old
        self.assertEqual(captured["body"]["input"]["query"], "Nano Banana")

    def test_universal_reader_cascade_falls_back_to_direct_html_and_truncates(self):
        html_page = (
            "<html><head><title>Real Page</title><script>var secret=1;</script></head>"
            "<body><nav>Menu</nav><article><p>" + ("Useful paragraph text. " * 20) + "</p></article><footer>Foot</footer></body></html>"
        )

        def fake_req(url, **kw):
            if "example.com" in url and not any(h in url for h in ("markdown.new", "defuddle.md", "exa.ai", "jina.ai")):
                return 200, {}, html_page.encode("utf-8")
            raise SearchError("HTTP 429", code=429)

        with tempfile.TemporaryDirectory() as td:
            hs = HealthStore(Path(td) / "h.json")
            doc = read_any_url("https://example.com/post", max_chars=100, health=hs, req_fn=fake_req)
            self.assertEqual(doc.source, "direct_html")
            self.assertEqual(doc.title, "Real Page")
            self.assertNotIn("var secret", doc.content)
            self.assertNotIn("Menu", doc.content)
            self.assertTrue(doc.truncated)
            # Failed external mirrors should now be in cooldown
            self.assertTrue(hs.should_skip("markdown_new"))

        # SSRF blocked
        with self.assertRaises(SearchError):
            read_any_url("http://127.0.0.1:19816/secret")

    def test_social_parsers_gnews_hn_arxiv(self):
        gn = '<rss><channel><item><title>AI News</title><link>https://news.example/1</link><source>Tech</source></item></channel></rss>'
        self.assertEqual(len(search_google_news("AI", req_fn=lambda u, **kw: (200, {}, gn.encode()))), 1)
        hn = json.dumps({"hits": [{"objectID": "42", "title": "Show HN", "points": 99, "num_comments": 12}]})
        self.assertEqual(len(search_hn("AI", req_fn=lambda u, **kw: (200, {}, hn.encode()))), 1)
        from engine.providers_social import fetch_hn_frontpage
        self.assertEqual(len(fetch_hn_frontpage(req_fn=lambda u, **kw: (200, {}, hn.encode()))), 1)
        ax = '<feed xmlns="http://www.w3.org/2005/Atom"><entry><id>http://arxiv.org/abs/2612.00001</id><title>Paper</title><summary>Abs</summary></entry></feed>'
        self.assertEqual(len(search_arxiv("agent", req_fn=lambda u, **kw: (200, {}, ax.encode()))), 1)

    def test_markdown_new_strips_boilerplate_headers(self):
        md_raw = (
            "Title: Converted Content\n\nURL Source: https://example.com\n\nMarkdown Content:\n"
            "---\ntitle: Demo\ndescription: Meta\n---\n<!DOCTYPE html>\nReal body paragraph here, long enough to pass threshold."
        )
        with tempfile.TemporaryDirectory() as td:
            hs = HealthStore(Path(td) / "h.json")
            doc = read_any_url("https://example.com", health=hs, req_fn=lambda u, **kw: (200, {}, md_raw.encode("utf-8")))
            self.assertEqual(doc.source, "markdown_new")
            self.assertNotIn("URL Source:", doc.content)
            self.assertNotIn("Markdown Content:", doc.content)
            self.assertNotIn("description: Meta", doc.content)
            self.assertNotIn("<!DOCTYPE", doc.content)
            self.assertEqual(doc.title, "https://example.com")

    def test_single_site_500_does_not_poison_reader_for_other_sites(self):
        def fake_req(url, **kw):
            if "zhihu.com" in url:
                raise SearchError("HTTP 500: target blocked", code=500)
            if "markdown.new" in url:
                return 200, {}, b"Title: Good Blog\n\nMarkdown Content:\nClean full markdown body for normal blog site."
            raise SearchError("HTTP 500", code=500)

        with tempfile.TemporaryDirectory() as td:
            hs = HealthStore(Path(td) / "h.json")
            with self.assertRaises(SearchError):
                read_any_url("https://www.zhihu.com/question/123", health=hs, req_fn=fake_req)
            # markdown_new must NOT be cooled down by Zhihu's 500
            self.assertFalse(hs.should_skip("markdown_new"))
            doc = read_any_url("https://simonwillison.net/post", health=hs, req_fn=fake_req)
            self.assertEqual(doc.source, "markdown_new")

    def test_github_repo_fast_path_reads_raw_readme(self):
        def fake_req(url, **kw):
            if "raw.githubusercontent.com/xai-org/x-algorithm/HEAD/README.md" in url:
                return 200, {}, b"# X Algorithm\n\nClean README markdown content without GitHub HTML nav chrome."
            raise AssertionError(f"Unexpected url: {url}")

        doc = read_any_url("https://github.com/xai-org/x-algorithm", req_fn=fake_req)
        self.assertEqual(doc.source, "github_raw")
        self.assertIn("# X Algorithm", doc.content)

    def test_x_article_omits_redundant_bare_article_url_line(self):
        def fake_req(url, **kw):
            payload = {
                "tweet": {
                    "id": "2124680457623425334",
                    "url": "https://x.com/u/status/2124680457623425334",
                    "text": "https://x.com/i/article/2124679419419860992",
                    "author": {"name": "Author", "screen_name": "u"},
                    "article": {"title": "Clean Title", "content": {"blocks": [{"type": "unstyled", "text": "Body text"}]}},
                }
            }
            return 200, {}, json.dumps(payload).encode("utf-8")

        doc = read_x_post("https://x.com/u/status/2124680457623425334", req_fn=fake_req)
        self.assertTrue(doc.content.startswith("# Clean Title"))
        self.assertNotIn("x.com/i/article/", doc.content)

    def test_exa_fetch_sends_urls_array(self):
        captured = {}

        def fake_req(url, body=None, **kw):
            if "exa.ai" in url:
                captured["payload"] = json.loads(body.decode("utf-8"))
                sse = "data: " + json.dumps({
                    "result": {"content": [{"type": "text", "text": "Title: Cached Zhihu\nText: Full cached answer body long enough to pass."}]}
                })
                return 200, {}, sse.encode("utf-8")
            raise SearchError("HTTP 500", code=500)

        with tempfile.TemporaryDirectory() as td:
            hs = HealthStore(Path(td) / "h.json")
            doc = read_any_url("https://www.zhihu.com/question/627281270", health=hs, req_fn=fake_req)
            self.assertEqual(doc.source, "exa_fetch")
            self.assertEqual(captured["payload"]["params"]["arguments"]["urls"], ["https://www.zhihu.com/question/627281270"])


if __name__ == "__main__":
    unittest.main()
