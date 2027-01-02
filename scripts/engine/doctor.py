"""Diagnostic doctor & progressive onboarding guide (Tier 0 free vs Tier 1 no-card free keys)."""

from __future__ import annotations

import concurrent.futures
import time
from typing import Any

from .catalog import PROVIDER_CATALOG, WEIGHT_MAP
from .config import get_config_file, get_secret, mask_value
from .health import HealthStore
from .http_client import http_request
from .models import SearchError
from .providers_read import (
    _read_aivibe_fetch,
    _read_context_scrape,
    _read_defuddle,
    _read_direct_html,
    _read_epochal_fetch,
    _read_exa_fetch,
    _read_firecrawl_scrape,
    _read_gainflow_scrape,
    _read_jina,
    _read_keenable_fetch,
    _read_markdown_new,
    _read_monid_tinyfish_fetch,
    _read_parallel_fetch,
    _read_you_extract,
)
from .providers_social import (
    fetch_lobsters_hot,
    fetch_newsnow_hot,
    search_arxiv,
    search_crates,
    search_crossref,
    search_dockerhub,
    search_europepmc,
    search_github,
    search_github_issues,
    search_google_news,
    search_hf_datasets,
    search_hf_models,
    search_hf_papers,
    search_hf_spaces,
    search_hn,
    search_monid_reddit_free,
    search_npm,
    search_nuget,
    search_openalex,
    search_packagist,
    search_pubmed,
    search_rubygems,
    search_stackexchange,
    search_wikipedia,
)
from .providers_web import (
    search_agentsearch_free,
    search_agentsearch_news,
    search_aivibe_free,
    search_ateve_key,
    search_bing_rss,
    search_context_free,
    search_context_key,
    search_ddg_lite,
    search_epochal_free,
    search_epochal_key,
    search_exa_free,
    search_exa_key,
    search_firecrawl_key,
    search_firecrawl_keyless,
    search_freeserp,
    search_gainflow_free,
    search_gainflow_key,
    search_jina_key,
    search_keenable,
    search_keenable_key,
    search_langsearch_key,
    search_linkup_key,
    search_monid_tinyfish_free,
    search_monid_x_free,
    search_parallel_free,
    search_scaff_free,
    search_serper_key,
    search_tavily_key,
    search_tavily_keyless,
    search_tinyfish_key,
    search_treg_google_free,
    search_you_free,
)
from .providers_x import (
    fetch_profile_free,
    fetch_twitterapi_balance,
    fetch_user_tweets_nitter_rss,
    fetch_x_trends_free,
    read_x_post,
)

# Public, stable test targets (avoids example.com / httpbin.org anonymous abuse blocks on Jina)
PROBE_WEB_URL = "https://docs.python.org/3/"
PROBE_TWEET_ID = "20"


def _classify_error(exc: Exception) -> str:
    code = getattr(exc, "code", None)
    msg = str(exc).lower()
    if code == 410 or "discontinued" in msg:
        return "discontinued"
    if code == 429 or "rate limit" in msg or "bot challenge" in msg or "too many" in msg:
        return "rate_limit"
    return "hard_fail"


def _count_probe_output(res: Any) -> int:
    if res is None:
        return 0
    if isinstance(res, list):
        return len(res)
    if isinstance(res, dict):
        return len(res)
    content = getattr(res, "content", None)
    if isinstance(content, str):
        return len(content.strip())
    return 1


def build_doctor_report(*, health: HealthStore | None = None, live: bool = False, req_fn=http_request) -> dict[str, Any]:
    hs = health or HealthStore()

    live_results: dict[str, dict[str, Any]] = {}
    if live:
        probes: dict[str, Any] = {
            "parallel_free": lambda: search_parallel_free("AI agent", limit=3, req_fn=req_fn),
            "context_free": lambda: search_context_free("AI agent", limit=3, req_fn=req_fn),
            "keenable": lambda: search_keenable("AI agent", limit=3, req_fn=req_fn),
            "exa_free": lambda: search_exa_free("AI agent", limit=3, req_fn=req_fn),
            "firecrawl_keyless": lambda: search_firecrawl_keyless("AI agent", limit=3, req_fn=req_fn),
            "gainflow_free": lambda: search_gainflow_free("AI agent", limit=3, req_fn=req_fn),
            "epochal_free": lambda: search_epochal_free("AI agent", limit=3, req_fn=req_fn),
            "aivibe_free": lambda: search_aivibe_free("AI agent", limit=3, req_fn=req_fn),
            "agentsearch_free": lambda: search_agentsearch_free("AI agent", limit=3, req_fn=req_fn),
            "scaff_free": lambda: search_scaff_free("AI agent", limit=3, req_fn=req_fn),
            "freeserp": lambda: search_freeserp("AI agent", limit=3, req_fn=req_fn),
            "tavily_keyless": lambda: search_tavily_keyless("AI agent", limit=3, req_fn=req_fn),
            "bing_rss": lambda: search_bing_rss("AI agent", limit=3, req_fn=req_fn),
            "you_free": lambda: search_you_free("AI agent", limit=3, req_fn=req_fn),
            "ddg_lite": lambda: search_ddg_lite("AI agent", limit=3, req_fn=req_fn),
            "fxembed": lambda: fetch_profile_free("elonmusk", req_fn=req_fn),
            "vxtwitter": lambda: read_x_post(f"https://api.vxtwitter.com/jack/status/{PROBE_TWEET_ID}", req_fn=req_fn),
            "nitter_rss": lambda: fetch_user_tweets_nitter_rss("elonmusk", limit=2, health=hs, req_fn=req_fn),
            "parallel_fetch": lambda: _read_parallel_fetch(PROBE_WEB_URL, req_fn=req_fn),
            "keenable_fetch": lambda: _read_keenable_fetch(PROBE_WEB_URL, req_fn=req_fn),
            "context_scrape": lambda: _read_context_scrape(PROBE_WEB_URL, req_fn=req_fn),
            "gainflow_scrape": lambda: _read_gainflow_scrape(PROBE_WEB_URL, req_fn=req_fn),
            "markdown_new": lambda: _read_markdown_new(PROBE_WEB_URL, req_fn=req_fn),
            "firecrawl_scrape": lambda: _read_firecrawl_scrape(PROBE_WEB_URL, req_fn=req_fn),
            "defuddle": lambda: _read_defuddle(PROBE_WEB_URL, req_fn=req_fn),
            "you_extract": lambda: _read_you_extract(PROBE_WEB_URL, req_fn=req_fn),
            "aivibe_fetch": lambda: _read_aivibe_fetch(PROBE_WEB_URL, req_fn=req_fn),
            "epochal_fetch": lambda: _read_epochal_fetch(PROBE_WEB_URL, req_fn=req_fn),
            "exa_fetch": lambda: _read_exa_fetch(PROBE_WEB_URL, req_fn=req_fn),
            "jina_free": lambda: _read_jina(PROBE_WEB_URL, api_key="", req_fn=req_fn),
            "direct_html": lambda: _read_direct_html(PROBE_WEB_URL, req_fn=req_fn),
            "trends24": lambda: fetch_x_trends_free("global", count=3, req_fn=req_fn),
            "google_news": lambda: search_google_news("AI", lang="en", limit=3, req_fn=req_fn),
            "agentsearch_news": lambda: search_agentsearch_news("AI", limit=3, req_fn=req_fn),
            "newsnow": lambda: fetch_newsnow_hot("weibo", limit=3, req_fn=req_fn),
            "hn": lambda: search_hn("AI", limit=3, req_fn=req_fn),
            "github": lambda: search_github("open-x-search", limit=2, req_fn=req_fn),
            "github_issues": lambda: search_github_issues("mcp search", limit=2, req_fn=req_fn),
            "stackexchange": lambda: search_stackexchange("python asyncio", limit=2, req_fn=req_fn),
            "npm": lambda: search_npm("mcp", limit=2, req_fn=req_fn),
            "crates": lambda: search_crates("tokio", limit=2, req_fn=req_fn),
            "dockerhub": lambda: search_dockerhub("nginx", limit=2, req_fn=req_fn),
            "nuget": lambda: search_nuget("openai", limit=2, req_fn=req_fn),
            "packagist": lambda: search_packagist("openai", limit=2, req_fn=req_fn),
            "rubygems": lambda: search_rubygems("openai", limit=2, req_fn=req_fn),
            "hf_models": lambda: search_hf_models("qwen", limit=2, req_fn=req_fn),
            "hf_spaces": lambda: search_hf_spaces("agent", limit=2, req_fn=req_fn),
            "hf_datasets": lambda: search_hf_datasets("reasoning", limit=2, req_fn=req_fn),
            "lobsters": lambda: fetch_lobsters_hot(limit=3, req_fn=req_fn),
            "hf_papers": lambda: search_hf_papers("agent", limit=2, req_fn=req_fn),
            "arxiv": lambda: search_arxiv("agent", limit=2, req_fn=req_fn),
            "openalex": lambda: search_openalex("llm agent", limit=2, req_fn=req_fn),
            "europepmc": lambda: search_europepmc("large language model", limit=2, req_fn=req_fn),
            "pubmed": lambda: search_pubmed("large language model", limit=2, req_fn=req_fn),
            "crossref": lambda: search_crossref("llm agent", limit=2, req_fn=req_fn),
            "wikipedia": lambda: search_wikipedia("Artificial intelligence", lang="en", limit=2, req_fn=req_fn),
        }
        # Probe vxtwitter directly so it doesn't silently hit fxembed first
        def _probe_vxtwitter() -> int:
            _, _, raw = req_fn(f"https://api.vxtwitter.com/jack/status/{PROBE_TWEET_ID}", headers={"User-Agent": "curl/8.0"}, timeout=10.0)
            import json
            d = json.loads(raw.decode("utf-8", "replace"))
            txt = (d.get("tweet") or {}).get("text") if isinstance(d.get("tweet"), dict) else d.get("text")
            if not txt:
                raise SearchError("VxTwitter returned empty tweet text", code=502)
            return len(str(txt))

        probes["vxtwitter"] = _probe_vxtwitter

        if get_secret("MONID_API_KEY"):
            probes["monid_x_free"] = lambda: search_monid_x_free("OpenAI", limit=2, req_fn=req_fn)
            probes["monid_tinyfish_free"] = lambda: search_monid_tinyfish_free("AI agent", limit=2, req_fn=req_fn)
            probes["monid_tinyfish_fetch"] = lambda: _read_monid_tinyfish_fetch(PROBE_WEB_URL, req_fn=req_fn)
            probes["monid_reddit_free"] = lambda: search_monid_reddit_free("AI agent", limit=2, req_fn=req_fn)
        if get_secret("KEENABLE_API_KEY"):
            probes["keenable_key"] = lambda: search_keenable_key("AI agent", limit=2, req_fn=req_fn)
        if get_secret("ATEVE_API_KEY"):
            probes["ateve"] = lambda: search_ateve_key("AI agent", limit=2, req_fn=req_fn)
        if get_secret("TREG_API_KEY"):
            probes["treg_free"] = lambda: search_treg_google_free("AI agent", limit=2, req_fn=req_fn)
        if get_secret("TINYFISH_API_KEY"):
            probes["tinyfish"] = lambda: search_tinyfish_key("AI agent", limit=2, req_fn=req_fn)
        if get_secret("CONTEXT_DEV_API_KEY"):
            probes["context_dev"] = lambda: search_context_key("AI agent", limit=2, req_fn=req_fn)
        if get_secret("EPOCHAL_API_KEY"):
            probes["epochal_key"] = lambda: search_epochal_key("AI agent", limit=2, req_fn=req_fn)
        if get_secret("GAINFLOW_API_KEY"):
            probes["gainflow_key"] = lambda: search_gainflow_key("AI agent", limit=2, req_fn=req_fn)
        if get_secret("TAVILY_API_KEY"):
            probes["tavily"] = lambda: search_tavily_key("AI agent", limit=2, req_fn=req_fn)
        if get_secret("EXA_API_KEY"):
            probes["exa"] = lambda: search_exa_key("AI agent", limit=2, req_fn=req_fn)
        if get_secret("SERPER_API_KEY"):
            probes["serper"] = lambda: search_serper_key("AI agent", limit=2, req_fn=req_fn)
        if get_secret("FIRECRAWL_API_KEY"):
            probes["firecrawl"] = lambda: search_firecrawl_key("AI agent", limit=2, req_fn=req_fn)
        if get_secret("JINA_API_KEY"):
            probes["jina"] = lambda: search_jina_key("AI agent", limit=2, req_fn=req_fn)
        if get_secret("LINKUP_API_KEY"):
            probes["linkup"] = lambda: search_linkup_key("AI agent", limit=2, req_fn=req_fn)
        if get_secret("LANGSEARCH_API_KEY"):
            probes["langsearch"] = lambda: search_langsearch_key("AI agent", limit=2, req_fn=req_fn)
        if get_secret("TWITTERAPI_IO_KEY"):
            probes["twitterapi_io"] = lambda: fetch_twitterapi_balance(req_fn=req_fn)

        def _probe_one(pid: str, fn) -> tuple[str, dict[str, Any]]:
            t0 = time.time()
            try:
                res = fn()
                ms = int((time.time() - t0) * 1000)
                cnt = _count_probe_output(res)
                if cnt > 0:
                    hs.record_success(pid, ms)
                    return pid, {"ok": True, "items": cnt, "latency_ms": ms, "error_kind": "ok"}
                hs.record_empty(pid, ms)
                return pid, {"ok": False, "items": 0, "latency_ms": ms, "error_kind": "empty", "error": "empty results"}
            except Exception as e:
                ms = int((time.time() - t0) * 1000)
                kind = _classify_error(e)
                hs.record_failure(pid, code=getattr(e, "code", None), error=str(e), retry_after=getattr(e, "retry_after", None))
                return pid, {"ok": False, "items": 0, "latency_ms": ms, "error_kind": kind, "error": str(e)[:140]}

        with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
            futs = [pool.submit(_probe_one, pid, fn) for pid, fn in probes.items()]
            for fut in concurrent.futures.as_completed(futs):
                pid, res = fut.result()
                live_results[pid] = res

    tier0_rows: list[dict[str, Any]] = []
    tier1_rows: list[dict[str, Any]] = []

    for spec in PROVIDER_CATALOG:
        st = hs.status(spec.id)
        eff_w = hs.effective_weight(spec.id, WEIGHT_MAP.get(spec.id, spec.weight))
        if spec.tier == 0:
            tier0_rows.append({
                "id": spec.id,
                "name": spec.name,
                "capabilities": list(spec.capabilities),
                "status": spec.status,
                "state": st["state"],
                "remaining_sec": st["remaining_sec"],
                "avg_latency_ms": st["avg_latency_ms"],
                "base_weight": spec.weight,
                "effective_weight": eff_w,
                "success_rate": st["success_rate"],
                "highlight": spec.highlight,
            })
        else:
            val = get_secret(spec.env_key) if spec.env_key else ""
            row_state = "discontinued" if spec.status == "discontinued" else (st["state"] if val else "unconfigured")
            tier1_rows.append({
                "id": spec.id,
                "name": spec.name,
                "env_key": spec.env_key,
                "configured": bool(val),
                "masked": mask_value(val),
                "capabilities": list(spec.capabilities),
                "status": spec.status,
                "free_quota": spec.free_quota,
                "signup_url": spec.signup_url,
                "base_weight": spec.weight,
                "effective_weight": eff_w,
                "highlight": spec.highlight,
                "state": row_state,
            })

    active_tier1 = [r for r in tier1_rows if r["status"] != "discontinued"]
    configured_tier1 = [r for r in active_tier1 if r["configured"]]
    missing_top_recs = [
        r for r in active_tier1
        if not r["configured"] and r["id"] in ("keenable_key", "ateve", "treg_free", "monid_x_free", "tinyfish", "context_dev", "serper", "tavily", "exa", "firecrawl")
    ]

    return {
        "config_file": str(get_config_file()),
        "summary": {
            "tier0_total": len(tier0_rows),
            "tier0_healthy": sum(1 for r in tier0_rows if r["state"] not in ("cooldown", "discontinued")),
            "tier0_cooldown": sum(1 for r in tier0_rows if r["state"] == "cooldown"),
            "tier1_configured": len(configured_tier1),
            "tier1_total": len(active_tier1),
        },
        "tier0_free_channels": tier0_rows,
        "tier1_free_key_channels": tier1_rows,
        "recommended_next_keys": missing_top_recs,
        "live_probe": live_results,
    }


def format_doctor_text(report: dict[str, Any]) -> str:
    s = report["summary"]
    lines = [
        "=== Open X Search — Channel & Key Status ===",
        f"Config file : {report['config_file']}",
        f"Out-of-box  : {s['tier0_total']} zero-key free channels ({s['tier0_healthy']} active, {s['tier0_cooldown']} cooling down)",
        f"Free Keys   : {s['tier1_configured']}/{s['tier1_total']} active no-credit-card upgrade channels configured",
        "",
        "--- Tier 0: Zero-Key Free Channels (Ordered by Reliability & Effective Weight) ---",
    ]
    live = report.get("live_probe") or {}
    for r in report["tier0_free_channels"]:
        if r["state"] == "healthy":
            icon = "[OK]"
        elif r["state"] == "half_open":
            icon = "[HALF]"
        elif r["state"] == "discontinued":
            icon = "[GONE]"
        else:
            icon = f"[COOL {int(r['remaining_sec'])}s]"
        live_tag = ""
        if r["id"] in live:
            lr = live[r["id"]]
            if lr["ok"]:
                live_tag = f" | live: OK ({lr.get('items', 0)}) {lr['latency_ms']}ms"
            else:
                live_tag = f" | live: [{lr.get('error_kind', 'err')}] {lr['error'][:48]}"
        caps = ",".join(r["capabilities"])
        w_tag = f"w={r.get('effective_weight', r.get('base_weight', 1.0)):.2f}"
        lines.append(f"  {icon:12s} {r['id']:18s} {w_tag:6s} ({caps}){live_tag}")

    lines.append("")
    lines.append("--- Tier 1: Optional 1-Minute FREE Keys (No Credit Card Required) ---")
    for r in report["tier1_free_key_channels"]:
        if r.get("status") == "discontinued":
            lines.append(f"  [DISC] {r['name']:28s} | {r['free_quota']}")
            continue
        mark = "[ON ]" if r["configured"] else "[OFF]"
        key_info = r["masked"] if r["configured"] else r["env_key"]
        live_tag = ""
        if r["id"] in live:
            lr = live[r["id"]]
            live_tag = f" | live: OK ({lr.get('items', 0)}) {lr['latency_ms']}ms" if lr["ok"] else f" | live: {lr['error'][:48]}"
        lines.append(f"  {mark} {r['name']:28s} | {key_info}{live_tag}")
        if not r["configured"]:
            lines.append(f"        Free quota : {r['free_quota']}")
            lines.append(f"        Unlocks    : {r['highlight']}")
            lines.append(f"        Get key    : {r['signup_url']}")

    recs = report.get("recommended_next_keys") or []
    if recs:
        lines.append("")
        lines.append("Quick setup tip (never touches git, stored locally):")
        lines.append(f"  xsearch setup --set {recs[0]['env_key']}=<YOUR_FREE_KEY>")
    else:
        lines.append("")
        lines.append("Top recommended free-key channels are configured and ready.")
    return "\n".join(lines)
