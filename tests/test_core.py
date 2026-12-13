"""Adversarial tests for parsing, SSRF defense, secret redaction, canonicalization, and RRF fusion."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from engine.dedup import canonicalize_url, filter_items, fuse_and_deduplicate
from engine.http_client import is_safe_http_url, parse_handle, parse_tweet_ref, redact_secrets, sanitize_text
from engine.models import SearchError, SearchItem


class TestCoreHelpers(unittest.TestCase):
    def test_parse_tweet_ref_all_mirrors(self):
        cases = [
            ("https://x.com/sundarpichai/status/2130354457565421885?s=20&t=abc", ("sundarpichai", "2130354457565421885")),
            ("https://mobile.twitter.com/i/statuses/2130354457565421885", (None, "2130354457565421885")),
            ("https://fxtwitter.com/whiteboxlabs/status/2130354457565421885", ("whiteboxlabs", "2130354457565421885")),
            ("https://nitter.poast.org/GoogleDeepMind/status/2130347348953845824#m", ("GoogleDeepMind", "2130347348953845824")),
            ("https://xcancel.com/Google/status/2130348006130020494", ("Google", "2130348006130020494")),
            ("2130354457565421885", (None, "2130354457565421885")),
        ]
        for raw, expected in cases:
            self.assertEqual(parse_tweet_ref(raw), expected)

    def test_parse_tweet_ref_rejects_malformed(self):
        for bad in ("", "   ", "https://x.com/jack/status/20", "https://evil.com/status/2130354457565421885", "abc"):
            with self.assertRaises(SearchError):
                parse_tweet_ref(bad)

    def test_parse_handle_variants_and_injection(self):
        self.assertEqual(parse_handle("@whiteboxlabs"), "whiteboxlabs")
        self.assertEqual(parse_handle("https://x.com/Dotey?ref=1"), "Dotey")
        for bad in ("", "bad handle", "../etc/passwd", "a" * 25):
            with self.assertRaises(SearchError):
                parse_handle(bad)

    def test_ssrf_url_guard(self):
        self.assertTrue(is_safe_http_url("https://example.com/article"))
        self.assertTrue(is_safe_http_url("http://news.ycombinator.com/item?id=1"))
        for unsafe in (
            "http://localhost:8080/admin",
            "http://127.0.0.1:19816/status",
            "http://10.0.0.5/internal",
            "http://172.16.0.1/secret",
            "http://192.168.1.1/",
            "http://169.254.169.254/latest/meta-data/",
            "file:///etc/passwd",
            "javascript:alert(1)",
            "",
        ):
            self.assertFalse(is_safe_http_url(unsafe), msg=f"Should reject {unsafe}")

    def test_sanitize_and_secret_redaction(self):
        self.assertEqual(sanitize_text("a\x00\u200b\u202e &gt; b &amp; c"), "a > b & c")
        fake_tw = "new1_" + "abcdefghijklmnopqrstuvwxyz12345"
        fake_mn = "monid_live_" + "1234567890abcdef"
        raw = f"fail {fake_tw} and {fake_mn} and my_custom_secret_val"
        red = redact_secrets(raw, ("my_custom_secret_val",))
        self.assertNotIn(fake_tw, red)
        self.assertNotIn(fake_mn, red)
        self.assertNotIn("my_custom_secret_val", red)
        self.assertEqual(red.count("[REDACTED]"), 3)

    def test_canonicalize_collapses_x_mirrors_and_strips_tracking(self):
        u1, k1 = canonicalize_url("https://nitter.poast.org/Google/status/2130348006130020494#m")
        u2, k2 = canonicalize_url("https://mobile.twitter.com/Google/status/2130348006130020494?s=20&t=xyz")
        u3, k3 = canonicalize_url("https://fxtwitter.com/Google/status/2130348006130020494")
        self.assertEqual(k1, "tweet:2130348006130020494")
        self.assertEqual(k1, k2)
        self.assertEqual(k2, k3)
        self.assertEqual(u1, "https://x.com/Google/status/2130348006130020494")

        # Keep meaningful query params like YouTube v= while stripping utm_/si
        yt1, yk1 = canonicalize_url("https://www.youtube.com/watch?v=abc123&si=track999&utm_source=x")
        yt2, yk2 = canonicalize_url("https://youtube.com/watch?v=abc123")
        self.assertEqual(yk1, yk2)
        self.assertIn("v=abc123", yt1)
        self.assertNotIn("utm_source", yt1)

    def test_rrf_fusion_merges_metrics_and_corroboration_boost(self):
        ch_res = {
            "keenable": [
                SearchItem(title="Short", url="https://twitter.com/Google/status/2130348006130020494?s=20", snippet="short"),
                SearchItem(title="Only Keenable", url="https://example.com/solo", snippet="solo"),
            ],
            "exa_free": [
                SearchItem(
                    title="Nano Banana 3 launch",
                    url="https://nitter.gq/Google/status/2130348006130020494",
                    snippet="Much longer detailed description of Nano Banana 3 launch",
                    likes=6779,
                    views=1090945,
                ),
            ],
        }
        fused = fuse_and_deduplicate(ch_res, weights={"keenable": 1.3, "exa_free": 1.2}, prefer_x=True)
        self.assertEqual(len(fused), 2)
        top = fused[0]
        self.assertEqual(top.tweet_id, "2130348006130020494")
        self.assertEqual(top.url, "https://x.com/Google/status/2130348006130020494")
        self.assertEqual(set(top.sources), {"keenable", "exa_free"})
        self.assertEqual(top.likes, 6779)
        self.assertIn("Much longer", top.snippet)

        # Filtering by min_likes drops items without enough likes
        filtered = filter_items(fused, x_only=True, min_likes=5000, limit=10)
        self.assertEqual(len(filtered), 1)

    def test_filter_enforces_max_age_hours_and_require_cn(self):
        from engine.dedup import parse_published_timestamp

        now = parse_published_timestamp("2026-12-13T16:00:00Z")
        self.assertIsNotNone(now)
        items = [
            SearchItem(title="Old EN viral", url="https://x.com/a/status/111111111111", snippet="English old", kind="x", likes=99999, published="2026-08-21T16:37:34.000Z"),
            SearchItem(title="Fresh EN", url="https://x.com/b/status/222222222222", snippet="English fresh", kind="x", likes=500, published="Sun Dec 13 10:00:00 +0000 2026"),
            SearchItem(title="Old CN", url="https://x.com/c/status/333333333333", snippet="这是很久以前的中文帖", kind="x", likes=5000, published="2026-10-01T10:00:00Z"),
            SearchItem(title="Fresh CN", url="https://x.com/d/status/444444444444", snippet="今天刚发的高赞中文帖", kind="x", likes=320, published="Sat Dec 12 14:42:51 +0000 2026"),
        ]
        res = filter_items(items, x_only=True, min_likes=50, max_age_hours=48, require_cn=True, limit=10, now_ts=now)
        self.assertEqual(len(res), 1)
        self.assertEqual(res[0].title, "Fresh CN")

    def test_http_request_retries_once_on_transient_ssl_eof(self):
        import urllib.request
        from engine.http_client import http_request

        calls = [0]
        orig_urlopen = urllib.request.urlopen

        class FakeResp:
            status = 200
            headers = {}
            def read(self):
                return b'{"ok":true}'
            def __enter__(self):
                return self
            def __exit__(self, *a):
                return False

        def fake_urlopen(req, **kw):
            calls[0] += 1
            if calls[0] == 1:
                raise OSError("SSL: UNEXPECTED_EOF_WHILE_READING")
            return FakeResp()

        urllib.request.urlopen = fake_urlopen
        try:
            st, _, raw = http_request("https://example.com", retries=1)
            self.assertEqual(st, 200)
            self.assertEqual(calls[0], 2)
            self.assertEqual(raw, b'{"ok":true}')
        finally:
            urllib.request.urlopen = orig_urlopen


if __name__ == "__main__":
    unittest.main()
