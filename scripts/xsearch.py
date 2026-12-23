#!/usr/bin/env python3
"""Open X Search — Unified zero-friction X + Web meta-search & universal reader CLI.

Zero pip dependencies required (Python 3.10+ stdlib only).
Zero browser cookies, zero Tor, automatic circuit-breaker & silent multi-engine deduplication.
"""

from __future__ import annotations

import argparse
import getpass
import json
import sys
from pathlib import Path
from typing import Any, Callable

if sys.version_info < (3, 10):
    sys.stderr.write("error: open-x-search requires Python 3.10 or newer.\n")
    raise SystemExit(1)

# Allow running directly as `python scripts/xsearch.py` from any working directory
_SCRIPTS_DIR = Path(__file__).resolve().parent
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

from engine import __version__  # noqa: E402
from engine.catalog import PROVIDER_CATALOG  # noqa: E402
from engine.config import MANAGED_KEYS, list_configured_keys, set_secret  # noqa: E402
from engine.doctor import build_doctor_report, format_doctor_text  # noqa: E402
from engine.health import HealthStore  # noqa: E402
from engine.mcp_server import serve_stdio  # noqa: E402
from engine.models import ReadDocument, SearchError  # noqa: E402
from engine.orchestrator import SearchOrchestrator  # noqa: E402
from engine.providers_x import fetch_twitterapi_balance  # noqa: E402

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass


def _fmt_metrics(it: dict[str, Any]) -> str:
    parts = []
    for k, lbl in (("likes", "likes"), ("retweets", "rt"), ("replies", "rep"), ("bookmarks", "bm"), ("views", "views")):
        v = it.get(k)
        if v is not None:
            parts.append(f"{lbl}={v}")
    return " ".join(parts)


def _print_search_results(res: dict[str, Any], *, verbose: bool = False, show_first_run_tip: bool = False) -> None:
    items = res.get("items") or []
    if not items:
        print(f"No results found for {res.get('query')!r}.")
        print("Tip: Try broader keywords, or run `xsearch doctor --live` to inspect channel reachability.")
        if verbose:
            print("meta:", json.dumps(res.get("meta"), ensure_ascii=False))
        return

    print(f"Found {len(items)} deduplicated results for {res['query']!r} ({res.get('elapsed_ms', 0)}ms)\n")
    for idx, it in enumerate(items, 1):
        title = (it.get("title") or it.get("url") or "").replace("\n", " ").strip()
        pub = f" | {it['published']}" if it.get("published") else ""
        metrics = _fmt_metrics(it)
        metric_str = f" | {metrics}" if metrics else ""
        print(f"{idx}. {title}{pub}{metric_str}")
        print(f"   {it.get('url')}")
        snip = (it.get("snippet") or "").replace("\r", "").replace("\n", " ").strip()
        if snip and snip != title:
            print(f"   {snip[:300]}")
        if verbose:
            print(f"   [sources={','.join(it.get('sources') or [])} score={it.get('score')}]")
        print()

    if show_first_run_tip:
        t0 = sum(1 for p in PROVIDER_CATALOG if p.tier == 0 and p.status != "discontinued")
        t1 = sum(1 for p in PROVIDER_CATALOG if p.tier == 1 and p.status != "discontinued")
        print(f"Tip: {t0} zero-key free channels are active. Run `xsearch doctor` to see {t1} optional free no-card keys.")

    if verbose:
        print("--- engine execution trace ---")
        print(json.dumps(res.get("meta"), ensure_ascii=False, indent=2))


def _print_read_doc(doc: ReadDocument) -> None:
    print(f"# {doc.title}")
    print(f"URL: {doc.url}")
    if doc.author:
        print(f"Author: {doc.author_name} (@{doc.author})")
    if doc.created_at:
        print(f"Date: {doc.created_at}")
    if doc.metrics:
        m_str = " ".join(f"{k}={v}" for k, v in doc.metrics.items())
        print(f"Metrics: {m_str}")
    print()
    print(doc.content)
    if doc.quote:
        print(f"\n> Quoted @{doc.quote.get('author')}: {doc.quote.get('text')}")
    if doc.media_urls:
        print("\nMedia:")
        for u in doc.media_urls:
            print(f"  - {u}")


def cmd_x(args: argparse.Namespace) -> None:
    hs = HealthStore()
    first_run = (not hs.path.exists()) and (not list_configured_keys())
    orch = SearchOrchestrator(health=hs)
    res = orch.search_x(
        args.query,
        cn=args.cn,
        lang=args.lang,
        hours=args.hours,
        min_likes=args.min_likes,
        min_retweets=args.min_retweets,
        from_user=args.from_user,
        with_rt=args.with_rt,
        sort=args.sort,
        limit=args.limit,
        free_only=args.free_only,
        enrich=not args.no_enrich,
        ignore_cooldown=args.ignore_cooldown,
    )
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        _print_search_results(res, verbose=args.verbose, show_first_run_tip=first_run)


def cmd_search(args: argparse.Namespace) -> None:
    hs = HealthStore()
    first_run = (not hs.path.exists()) and (not list_configured_keys())
    orch = SearchOrchestrator(health=hs)
    res = orch.search_web(
        args.query,
        scope=args.scope,
        lang="zh" if args.cn else args.lang,
        cn=args.cn,
        freshness=args.freshness,
        limit=args.limit,
        free_only=args.free_only,
        ignore_cooldown=args.ignore_cooldown,
    )
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        _print_search_results(res, verbose=args.verbose, show_first_run_tip=first_run)


def cmd_read(args: argparse.Namespace) -> None:
    orch = SearchOrchestrator()
    doc = orch.read(args.url, max_chars=args.max_chars)
    if args.json:
        print(json.dumps(doc.to_dict(), ensure_ascii=False, indent=2))
    else:
        _print_read_doc(doc)


def cmd_thread(args: argparse.Namespace) -> None:
    orch = SearchOrchestrator()
    posts = orch.thread(args.ref)
    if args.json:
        print(json.dumps({"count": len(posts), "thread": posts}, ensure_ascii=False, indent=2))
        return
    print(f"Thread ({len(posts)} posts):\n")
    for i, p in enumerate(posts, 1):
        print(f"{i}. @{p['author']} ({p['created_at']}) [likes={p.get('likes')} views={p.get('views')}]")
        print(f"   {p['text']}\n")


def cmd_replies(args: argparse.Namespace) -> None:
    orch = SearchOrchestrator()
    data = orch.replies(args.ref, count=args.count)
    if args.json:
        print(json.dumps(data, ensure_ascii=False, indent=2))
        return
    root = data["root"]
    print(f"ROOT @{root['author']} [likes={root.get('likes')} views={root.get('views')}]:")
    print(f"  {root['text']}\n")
    replies = data["replies"]
    print(f"Replies ({len(replies)}):")
    for r in replies:
        print(f"- @{r['author']} [likes={r.get('likes')}]: {r['text'].replace(chr(10), ' ')}")


def cmd_user(args: argparse.Namespace) -> None:
    orch = SearchOrchestrator()
    data = orch.monitor_user(
        args.handle,
        limit=args.limit,
        include_replies=args.include_replies,
        free_only=args.free_only,
    )
    if args.json:
        print(json.dumps(data, ensure_ascii=False, indent=2))
        return
    prof = data.get("profile") or {}
    print(f"@{prof.get('handle')} ({prof.get('name', '')}) | followers={prof.get('followers')} | {prof.get('url')}")
    if prof.get("description"):
        print(f"Bio: {prof['description']}")
    print()
    items = data.get("items") or []
    for i, it in enumerate(items, 1):
        m = _fmt_metrics(it)
        print(f"{i}. {it.get('published', '')} | {m}")
        print(f"   {it.get('url')}")
        print(f"   {(it.get('snippet') or '').replace(chr(10), ' ')[:280]}\n")


def cmd_trends(args: argparse.Namespace) -> None:
    orch = SearchOrchestrator()
    data = orch.get_trends(source=args.source, region=args.region, platform=args.platform, limit=args.limit)
    if args.json:
        print(json.dumps(data, ensure_ascii=False, indent=2))
        return
    sections = data.get("sections") or {}
    if "x_trends" in sections:
        print(f"=== X Trends ({args.region}) ===")
        for i, t in enumerate(sections["x_trends"], 1):
            print(f"  {i:2d}. {t['name']}")
        print()
    if "cn_hotlists" in sections:
        for board, rows in sections["cn_hotlists"].items():
            print(f"=== CN Hotlist: {board} ===")
            for i, r in enumerate(rows, 1):
                print(f"  {i:2d}. {r['name']}")
            print()
    if "tech_hn" in sections:
        print("=== Hacker News (AI/Tech) ===")
        for i, r in enumerate(sections["tech_hn"], 1):
            print(f"  {i:2d}. {r['title']} ({r['url']})")
        print()
    if sections.get("tech_lobsters"):
        print("=== Lobste.rs (Systems/Dev) ===")
        for i, r in enumerate(sections["tech_lobsters"], 1):
            print(f"  {i:2d}. {r['title']} ({r['url']})")
        print()
    if sections.get("tech_hf_papers"):
        print("=== Hugging Face Daily Papers ===")
        for i, r in enumerate(sections["tech_hf_papers"], 1):
            print(f"  {i:2d}. {r['title']} ({r['url']})")


def cmd_balance(args: argparse.Namespace) -> None:
    bal = fetch_twitterapi_balance()
    if args.json:
        print(json.dumps(bal, ensure_ascii=False, indent=2))
    else:
        print(
            f"TwitterAPI.io available credits: {bal['total_credits']} "
            f"(bonus={bal['bonus_credits']}, recharge={bal['recharge_credits']}, ~{bal['approx_tweets_remaining']} tweets)"
        )


def cmd_doctor(args: argparse.Namespace) -> None:
    hs = HealthStore()
    if args.reset_cooldown:
        hs.reset()
    report = build_doctor_report(health=hs, live=args.live)
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(format_doctor_text(report))


def interactive_setup(
    *,
    input_fn: Callable[[str], str] = input,
    secret_fn: Callable[[str], str] = getpass.getpass,
    print_fn: Callable[[str], None] = print,
    config_path: Path | None = None,
) -> list[str]:
    """Hidden-input interactive wizard for saving optional free no-card keys without shell history leaks."""
    tier1 = [p for p in PROVIDER_CATALOG if p.tier == 1 and p.env_key and p.status != "discontinued"]
    configured = list_configured_keys(config_path=config_path)
    print_fn("=== Open X Search — Interactive Free Key Setup (No Credit Card Needed) ===")
    print_fn("Enter a number to configure a key (input is hidden), or press Enter / 'q' to finish.\n")
    for idx, p in enumerate(tier1, 1):
        status = f"[ON : {configured[p.env_key]}]" if p.env_key in configured else "[OFF]"
        print_fn(f"  {idx}. {p.name} ({p.env_key}) {status}")
        print_fn(f"     Free quota: {p.free_quota}")
        print_fn(f"     Signup URL: {p.signup_url}")

    saved_keys: list[str] = []
    while True:
        try:
            choice = input_fn(f"\nSelect number (1-{len(tier1)}, or Enter to exit): ").strip()
        except EOFError:
            break
        if not choice or choice.lower() in ("q", "quit", "exit"):
            break
        if not choice.isdigit() or not (1 <= int(choice) <= len(tier1)):
            print_fn("Please enter a valid number or press Enter to exit.")
            continue
        spec = tier1[int(choice) - 1]
        val = secret_fn(f"Paste {spec.env_key} (hidden, empty to cancel): ").strip()
        if not val:
            print_fn("Cancelled.")
            continue
        fp = set_secret(spec.env_key, val, config_path=config_path)
        saved_keys.append(spec.env_key)
        print_fn(f"Saved {spec.env_key} to {fp} (hidden).")
    return saved_keys


def cmd_setup(args: argparse.Namespace) -> None:
    if not args.set_kv and not args.unset and not args.json and sys.stdin.isatty():
        interactive_setup()
        return

    if args.set_kv:
        for item in args.set_kv:
            if "=" not in item:
                raise SearchError(f"Expected KEY=VALUE format, got: {item!r}")
            k, v = item.split("=", 1)
            fp = set_secret(k, v)
            print(f"Saved {k.strip().upper()} to {fp} (value hidden for security).")
    if args.unset:
        for k in args.unset:
            fp = set_secret(k, "")
            print(f"Removed {k.strip().upper()} from {fp}.")
    configured = list_configured_keys()
    if args.json:
        print(json.dumps({"configured": configured, "supported_keys": list(MANAGED_KEYS)}, ensure_ascii=False, indent=2))
    else:
        print("\nConfigured free-key channels (masked):")
        if not configured:
            t0 = sum(1 for p in PROVIDER_CATALOG if p.tier == 0 and p.status != "discontinued")
            print(f"  (none yet — all {t0} Tier 0 zero-key channels still work out of the box)")
        else:
            for k, masked in configured.items():
                print(f"  - {k}: {masked}")


def cmd_mcp(_args: argparse.Namespace) -> None:
    raise SystemExit(serve_stdio())


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="xsearch", description="Open X Search — Zero-friction X & Web meta-search engine.")
    p.add_argument("--version", action="version", version=f"open-x-search {__version__}")
    sub = p.add_subparsers(dest="cmd", required=True)

    px = sub.add_parser("x", help="Search X/Twitter across all active channels with deduplication & silent enrichment")
    px.add_argument("query")
    px.add_argument("--cn", action="store_true", help="Filter/bias Chinese posts (lang:zh)")
    px.add_argument("--lang", default=None)
    px.add_argument("--hours", type=float, default=None, help="Recent N hours window")
    px.add_argument("--min-likes", type=int, default=None)
    px.add_argument("--min-retweets", type=int, default=None)
    px.add_argument("--from-user", default=None)
    px.add_argument("--with-rt", action="store_true")
    px.add_argument("--sort", choices=["top", "latest"], default="top")
    px.add_argument("--limit", type=int, default=10)
    px.add_argument("--free-only", action="store_true", help="Use only $0 zero-key channels")
    px.add_argument("--no-enrich", action="store_true", help="Skip silent FxEmbed metric enrichment")
    px.add_argument("--ignore-cooldown", action="store_true", help="Force-probe cooling channels")
    px.add_argument("--verbose", action="store_true", help="Show per-engine diagnostics")
    px.add_argument("--json", action="store_true")
    px.set_defaults(fn=cmd_x)

    ps = sub.add_parser("search", help="Unified multi-engine web/news/dev/social/paper/ai search")
    ps.add_argument("query")
    ps.add_argument("--scope", choices=["all", "web", "news", "dev", "social", "papers", "ai"], default="all")
    ps.add_argument("--cn", action="store_true")
    ps.add_argument("--lang", default="en")
    ps.add_argument("--freshness", choices=["day", "week", "month", "year"], default=None)
    ps.add_argument("--limit", type=int, default=12)
    ps.add_argument("--free-only", action="store_true")
    ps.add_argument("--ignore-cooldown", action="store_true")
    ps.add_argument("--verbose", action="store_true")
    ps.add_argument("--json", action="store_true")
    ps.set_defaults(fn=cmd_search)

    pr = sub.add_parser("read", help="Read any X post, X Article, or webpage as clean Markdown")
    pr.add_argument("url")
    pr.add_argument("--max-chars", type=int, default=16000)
    pr.add_argument("--json", action="store_true")
    pr.set_defaults(fn=cmd_read)

    pth = sub.add_parser("thread", help="Unroll an X thread ($0)")
    pth.add_argument("ref")
    pth.add_argument("--json", action="store_true")
    pth.set_defaults(fn=cmd_thread)

    prep = sub.add_parser("replies", help="Read root X post + comments ($0)")
    prep.add_argument("ref")
    prep.add_argument("--count", type=int, default=20)
    prep.add_argument("--json", action="store_true")
    prep.set_defaults(fn=cmd_replies)

    pu = sub.add_parser("user", help="Monitor an X user's profile and latest posts")
    pu.add_argument("handle")
    pu.add_argument("--limit", type=int, default=10)
    pu.add_argument("--include-replies", action="store_true")
    pu.add_argument("--free-only", action="store_true")
    pu.add_argument("--json", action="store_true")
    pu.set_defaults(fn=cmd_user)

    pt = sub.add_parser("trends", help="Fetch live X trends, CN hotlists, and Hacker News")
    pt.add_argument("--source", choices=["x", "cn", "tech", "all"], default="x")
    pt.add_argument("--region", default="global")
    pt.add_argument("--platform", default="weibo", help="weibo|zhihu|v2ex|ithome|douyin|bilibili|36kr")
    pt.add_argument("--limit", type=int, default=15)
    pt.add_argument("--json", action="store_true")
    pt.set_defaults(fn=cmd_trends)

    pb = sub.add_parser("balance", help="Check remaining TwitterAPI.io free/recharge credits ($0)")
    pb.add_argument("--json", action="store_true")
    pb.set_defaults(fn=cmd_balance)

    pd = sub.add_parser("doctor", help="Inspect zero-key channels, cooldowns & free no-card upgrade keys")
    pd.add_argument("--live", action="store_true", help="Concurrently live-probe all active channels")
    pd.add_argument("--reset-cooldown", action="store_true", help="Clear all cooldown timers before checking")
    pd.add_argument("--json", action="store_true")
    pd.set_defaults(fn=cmd_doctor)

    pset = sub.add_parser("setup", help="Save or remove optional free API keys in local user config")
    pset.add_argument("--set", dest="set_kv", action="append", help="KEY=VALUE (repeatable)")
    pset.add_argument("--unset", action="append", help="Remove KEY (repeatable)")
    pset.add_argument("--json", action="store_true")
    pset.set_defaults(fn=cmd_setup)

    pmcp = sub.add_parser("mcp", help="Run zero-dependency stdio MCP server")
    pmcp.set_defaults(fn=cmd_mcp)

    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        args.fn(args)
        return 0
    except (SearchError, ValueError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
