"""Diagnostic doctor & progressive onboarding guide (Tier 0 free vs Tier 1 no-card free keys)."""

from __future__ import annotations

import concurrent.futures
import time
from typing import Any

from .catalog import PROVIDER_CATALOG
from .config import get_config_file, get_secret, mask_value
from .health import HealthStore
from .http_client import http_request
from .providers_read import read_any_url
from .providers_social import fetch_newsnow_hot, search_arxiv, search_google_news, search_hn
from .providers_web import (
    search_bing_rss,
    search_ddg_lite,
    search_exa_free,
    search_exa_key,
    search_firecrawl_key,
    search_firecrawl_keyless,
    search_jina_key,
    search_keenable,
    search_linkup_key,
    search_monid_x_free,
    search_serper_key,
    search_tavily_key,
    search_tavily_keyless,
    search_you_free,
)
from .providers_x import fetch_profile_free, fetch_twitterapi_balance, fetch_x_trends_free


def build_doctor_report(*, health: HealthStore | None = None, live: bool = False, req_fn=http_request) -> dict[str, Any]:
    hs = health or HealthStore()
    tier0_rows: list[dict[str, Any]] = []
    tier1_rows: list[dict[str, Any]] = []

    for spec in PROVIDER_CATALOG:
        st = hs.status(spec.id)
        if spec.tier == 0:
            tier0_rows.append({
                "id": spec.id,
                "name": spec.name,
                "capabilities": list(spec.capabilities),
                "state": st["state"],
                "remaining_sec": st["remaining_sec"],
                "avg_latency_ms": st["avg_latency_ms"],
                "highlight": spec.highlight,
            })
        else:
            val = get_secret(spec.env_key) if spec.env_key else ""
            tier1_rows.append({
                "id": spec.id,
                "name": spec.name,
                "env_key": spec.env_key,
                "configured": bool(val),
                "masked": mask_value(val),
                "capabilities": list(spec.capabilities),
                "free_quota": spec.free_quota,
                "signup_url": spec.signup_url,
                "highlight": spec.highlight,
                "state": st["state"] if val else "unconfigured",
            })

    live_results: dict[str, dict[str, Any]] = {}
    if live:
        probes = {
            "keenable": lambda: search_keenable("AI agent", limit=2, req_fn=req_fn),
            "exa_free": lambda: search_exa_free("AI agent", limit=2, req_fn=req_fn),
            "bing_rss": lambda: search_bing_rss("AI agent", limit=2, req_fn=req_fn),
            "ddg_lite": lambda: search_ddg_lite("AI agent", limit=2, req_fn=req_fn),
            "you_free": lambda: search_you_free("AI agent", limit=2, req_fn=req_fn),
            "tavily_keyless": lambda: search_tavily_keyless("AI agent", limit=2, req_fn=req_fn),
            "firecrawl_keyless": lambda: search_firecrawl_keyless("AI agent", limit=2, req_fn=req_fn),
            "fxembed": lambda: fetch_profile_free("elonmusk", req_fn=req_fn),
            "markdown_new": lambda: read_any_url("https://example.com", max_chars=200, health=hs, req_fn=req_fn),
            "trends24": lambda: fetch_x_trends_free("global", count=3, req_fn=req_fn),
            "google_news": lambda: search_google_news("AI", lang="en", limit=2, req_fn=req_fn),
            "newsnow": lambda: fetch_newsnow_hot("weibo", limit=2, req_fn=req_fn),
            "hn": lambda: search_hn("AI", limit=2, req_fn=req_fn),
            "arxiv": lambda: search_arxiv("agent", limit=2, req_fn=req_fn),
        }
        if get_secret("TWITTERAPI_IO_KEY"):
            probes["twitterapi_io"] = lambda: fetch_twitterapi_balance(req_fn=req_fn)
        if get_secret("MONID_API_KEY"):
            probes["monid_x_free"] = lambda: search_monid_x_free("OpenAI", limit=2, req_fn=req_fn)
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

        def _probe_one(pid: str, fn) -> tuple[str, dict[str, Any]]:
            t0 = time.time()
            try:
                fn()
                ms = int((time.time() - t0) * 1000)
                hs.record_success(pid, ms)
                return pid, {"ok": True, "latency_ms": ms}
            except Exception as e:
                ms = int((time.time() - t0) * 1000)
                return pid, {"ok": False, "latency_ms": ms, "error": str(e)[:120]}

        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            futs = [pool.submit(_probe_one, pid, fn) for pid, fn in probes.items()]
            for fut in concurrent.futures.as_completed(futs):
                pid, res = fut.result()
                live_results[pid] = res

    configured_tier1 = [r for r in tier1_rows if r["configured"]]
    missing_top_recs = [
        r for r in tier1_rows
        if not r["configured"] and r["id"] in ("twitterapi_io", "monid_x_free", "tavily", "exa", "serper")
    ]

    return {
        "config_file": str(get_config_file()),
        "summary": {
            "tier0_total": len(tier0_rows),
            "tier0_healthy": sum(1 for r in tier0_rows if r["state"] != "cooldown"),
            "tier0_cooldown": sum(1 for r in tier0_rows if r["state"] == "cooldown"),
            "tier1_configured": len(configured_tier1),
            "tier1_total": len(tier1_rows),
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
        f"Free Keys   : {s['tier1_configured']}/{s['tier1_total']} no-credit-card upgrade channels configured",
        "",
        "--- Tier 0: Zero-Key Free Channels (Always On, Zero Login) ---",
    ]
    live = report.get("live_probe") or {}
    for r in report["tier0_free_channels"]:
        icon = "[OK]" if r["state"] == "healthy" else ("[HALF]" if r["state"] == "half_open" else f"[COOL {int(r['remaining_sec'])}s]")
        live_tag = ""
        if r["id"] in live:
            lr = live[r["id"]]
            live_tag = f" | live: OK {lr['latency_ms']}ms" if lr["ok"] else f" | live: {lr['error'][:50]}"
        caps = ",".join(r["capabilities"])
        lines.append(f"  {icon:12s} {r['id']:18s} ({caps}){live_tag}")

    lines.append("")
    lines.append("--- Tier 1: Optional 1-Minute FREE Keys (No Credit Card Required) ---")
    for r in report["tier1_free_key_channels"]:
        mark = "[ON ]" if r["configured"] else "[OFF]"
        key_info = r["masked"] if r["configured"] else r["env_key"]
        live_tag = ""
        if r["id"] in live:
            lr = live[r["id"]]
            live_tag = f" | live: OK {lr['latency_ms']}ms" if lr["ok"] else f" | live: {lr['error'][:50]}"
        lines.append(f"  {mark} {r['name']:28s} | {key_info}{live_tag}")
        if not r["configured"]:
            lines.append(f"        Free quota : {r['free_quota']}")
            lines.append(f"        Unlocks    : {r['highlight']}")
            lines.append(f"        Get key    : {r['signup_url']}")

    recs = report.get("recommended_next_keys") or []
    if recs:
        lines.append("")
        lines.append("Quick setup tip (never touches git, stored locally):")
        lines.append(f"  python scripts/xsearch.py setup --set {recs[0]['env_key']}=<YOUR_FREE_KEY>")
    else:
        lines.append("")
        lines.append("Top recommended free-key channels are configured and ready.")
    return "\n".join(lines)
