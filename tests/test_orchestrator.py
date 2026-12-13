"""Adversarial tests for concurrent orchestrator, silent X enrichment, emergency rescue, and MCP JSON-RPC."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from engine.health import HealthStore
from engine.mcp_server import handle_mcp_request
from engine.models import SearchError
from engine.orchestrator import SearchOrchestrator


class TestOrchestratorAndMCP(unittest.TestCase):
    def _clean_env(self):
        saved = {}
        for k in ("TWITTERAPI_IO_KEY", "MONID_API_KEY", "EXA_API_KEY", "TAVILY_API_KEY", "SERPER_API_KEY", "FIRECRAWL_API_KEY", "JINA_API_KEY", "LINKUP_API_KEY", "SEARXNG_URL"):
            saved[k] = os.environ.pop(k, None)
        return saved

    def _restore_env(self, saved):
        for k, v in saved.items():
            if v is not None:
                os.environ[k] = v

    def test_concurrent_fanout_silent_enrichment_and_min_likes_filter(self):
        saved = self._clean_env()
        try:
            def fake_req(url, **kw):
                if "keenable.ai" in url:
                    body = {
                        "results": [
                            {"title": "Post High", "url": "https://x.com/alice/status/2130348006130020494", "snippet": "bare"},
                            {"title": "Post Low", "url": "https://x.com/bob/status/2130348006130020495", "snippet": "bare low"},
                        ]
                    }
                    return 200, {}, json.dumps(body).encode()
                if "api.fxtwitter.com" in url:
                    if "2130348006130020494" in url:
                        tw = {"tweet": {"id": "2130348006130020494", "text": "Full viral post", "likes": 12000, "views": 500000, "author": {"screen_name": "alice", "name": "Alice"}}}
                        return 200, {}, json.dumps(tw).encode()
                    tw = {"tweet": {"id": "2130348006130020495", "text": "Small post", "likes": 3, "views": 90, "author": {"screen_name": "bob", "name": "Bob"}}}
                    return 200, {}, json.dumps(tw).encode()
                if "you.com" in url or "tavily.com" in url:
                    raise SearchError("HTTP 429: rate limit", code=429)
                raise SearchError("HTTP 503: down", code=503)

            with tempfile.TemporaryDirectory() as td:
                os.environ["OPEN_X_SEARCH_HOME"] = td
                hs = HealthStore(Path(td) / "health.json")
                orch = SearchOrchestrator(health=hs, req_fn=fake_req)
                res = orch.search_x("Nano Banana 3", min_likes=100, limit=5, free_only=True)

                # Zero-key free search + silent FxEmbed enrichment enables min_likes filtering!
                self.assertEqual(res["count"], 1)
                top = res["items"][0]
                self.assertEqual(top["tweet_id"], "2130348006130020494")
                self.assertEqual(top["likes"], 12000)
                self.assertEqual(top["snippet"], "Full viral post")
                # Failed channels silently moved to cooldown without crashing
                self.assertTrue(hs.should_skip("you_free"))
                self.assertTrue(hs.should_skip("tavily_keyless"))
        finally:
            os.environ.pop("OPEN_X_SEARCH_HOME", None)
            self._restore_env(saved)

    def test_emergency_rescue_when_all_channels_cooling_down(self):
        saved = self._clean_env()
        try:
            with tempfile.TemporaryDirectory() as td:
                os.environ["OPEN_X_SEARCH_HOME"] = td
                hs = HealthStore(Path(td) / "health.json")
                for pid in ("keenable", "exa_free", "bing_rss", "ddg_lite", "you_free", "tavily_keyless", "firecrawl_keyless"):
                    hs.record_failure(pid, code=429, error="limit", retry_after=300.0)

                # Now keenable recovers on emergency rescue probe
                def fake_req(url, **kw):
                    if "keenable.ai" in url:
                        return 200, {}, json.dumps({"results": [{"title": "Back!", "url": "https://example.com/back", "snippet": "ok"}]}).encode()
                    raise SearchError("HTTP 429", code=429)

                orch = SearchOrchestrator(health=hs, req_fn=fake_req)
                res = orch.search_web("AI", scope="web", limit=5, free_only=True)
                self.assertGreaterEqual(res["count"], 1)
                self.assertEqual(hs.status("keenable")["state"], "healthy")
        finally:
            os.environ.pop("OPEN_X_SEARCH_HOME", None)
            self._restore_env(saved)

    def test_monitor_user_three_tier_failover(self):
        saved = self._clean_env()
        try:
            def fake_req(url, **kw):
                if "api.fxtwitter.com/alice" in url and "/status/" not in url:
                    return 200, {}, json.dumps({"user": {"screen_name": "alice", "name": "Alice", "followers": 888}}).encode()
                if "keenable.ai" in url:
                    return 200, {}, json.dumps({"results": [{"title": "t", "url": "https://x.com/alice/status/2130348006130020494"}]}).encode()
                if "api.fxtwitter.com/alice/status/2130348006130020494" in url:
                    return 200, {}, json.dumps({"tweet": {"id": "2130348006130020494", "text": "Fallback post", "likes": 42, "author": {"screen_name": "alice"}}}).encode()
                raise SearchError("HTTP 503", code=503)

            with tempfile.TemporaryDirectory() as td:
                os.environ["OPEN_X_SEARCH_HOME"] = td
                hs = HealthStore(Path(td) / "h.json")
                orch = SearchOrchestrator(health=hs, req_fn=fake_req)
                res = orch.monitor_user("@alice", limit=3, free_only=True)
                self.assertEqual(res["source"], "web_index_enriched")
                self.assertEqual(res["profile"]["followers"], 888)
                self.assertEqual(res["items"][0]["likes"], 42)
        finally:
            os.environ.pop("OPEN_X_SEARCH_HOME", None)
            self._restore_env(saved)

    def test_mcp_jsonrpc_protocol_contract(self):
        with tempfile.TemporaryDirectory() as td:
            orch = SearchOrchestrator(health=HealthStore(Path(td) / "h.json"))
            # initialize
            r1 = handle_mcp_request({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}, orch)
            self.assertEqual(r1["result"]["serverInfo"]["name"], "open-x-search")
            # notification (no id -> None)
            self.assertIsNone(handle_mcp_request({"jsonrpc": "2.0", "method": "notifications/initialized"}, orch))
            # ping
            self.assertEqual(handle_mcp_request({"jsonrpc": "2.0", "id": 2, "method": "ping"}, orch)["result"], {})
            # tools/list
            r3 = handle_mcp_request({"jsonrpc": "2.0", "id": 3, "method": "tools/list"}, orch)
            names = [t["name"] for t in r3["result"]["tools"]]
            self.assertEqual(len(names), 7)
            self.assertIn("x_search", names)
            self.assertIn("read_url", names)
            self.assertIn("search_doctor", names)
            # tools/call search_doctor (offline, fast)
            r4 = handle_mcp_request(
                {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "search_doctor", "arguments": {"live": False}}},
                orch,
            )
            self.assertFalse(r4["result"]["isError"])
            doc_json = json.loads(r4["result"]["content"][0]["text"])
            self.assertGreaterEqual(doc_json["summary"]["tier0_total"], 20)
            # unknown tool -> -32601
            r5 = handle_mcp_request(
                {"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "nope", "arguments": {}}},
                orch,
            )
            self.assertEqual(r5["error"]["code"], -32601)
            # bad args inside tool -> isError: True
            r6 = handle_mcp_request(
                {"jsonrpc": "2.0", "id": 6, "method": "tools/call", "params": {"name": "read_url", "arguments": {"url": "http://127.0.0.1/"}}},
                orch,
            )
            self.assertTrue(r6["result"]["isError"])

    def test_mcp_stdio_end_to_end_subprocess(self):
        import subprocess
        cli = str(Path(__file__).resolve().parents[1] / "scripts" / "xsearch.py")
        with tempfile.TemporaryDirectory() as td:
            env = os.environ.copy()
            env["OPEN_X_SEARCH_HOME"] = td
            env["PYTHONUTF8"] = "1"
            stdin_lines = "\n".join([
                json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}),
                json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}),
                json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}),
                "not-valid-json",
                json.dumps({"jsonrpc": "2.0", "id": 3, "method": "ping"}),
            ]) + "\n"
            proc = subprocess.run(
                [sys.executable, cli, "mcp"],
                input=stdin_lines,
                capture_output=True,
                text=True,
                env=env,
                timeout=15,
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            out_objs = [json.loads(ln) for ln in proc.stdout.strip().splitlines() if ln.strip()]
            self.assertEqual(len(out_objs), 4)
            self.assertEqual(out_objs[0]["id"], 1)
            self.assertEqual(len(out_objs[1]["result"]["tools"]), 7)
            self.assertEqual(out_objs[2]["error"]["code"], -32700)
            self.assertEqual(out_objs[3]["id"], 3)

    def test_zero_result_rescue_even_when_one_channel_returned_empty(self):
        saved = self._clean_env()
        try:
            with tempfile.TemporaryDirectory() as td:
                os.environ["OPEN_X_SEARCH_HOME"] = td
                hs = HealthStore(Path(td) / "h.json")
                for pid in ("keenable", "exa_free", "bing_rss", "ddg_lite", "you_free", "tavily_keyless", "firecrawl_keyless"):
                    hs.record_failure(pid, code=429, error="limit", retry_after=300.0)

                def fake_req(url, **kw):
                    # Wikipedia is healthy but returns 0 results for a fresh slang term
                    if "wikipedia.org" in url:
                        return 200, {}, json.dumps({"query": {"search": []}}).encode()
                    # Keenable recovers during zero-result rescue!
                    if "keenable.ai" in url:
                        return 200, {}, json.dumps({"results": [{"title": "Rescued!", "url": "https://example.com/ok"}]}).encode()
                    raise SearchError("HTTP 429", code=429)

                orch = SearchOrchestrator(health=hs, req_fn=fake_req)
                res = orch.search_web("FreshSlang2026", scope="web", limit=5, free_only=True)
                self.assertEqual(res["count"], 1)
                self.assertEqual(res["items"][0]["title"], "Rescued!")
                self.assertEqual(hs.status("keenable")["state"], "healthy")
        finally:
            os.environ.pop("OPEN_X_SEARCH_HOME", None)
            self._restore_env(saved)


if __name__ == "__main__":
    unittest.main()
