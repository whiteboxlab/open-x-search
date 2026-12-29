#!/usr/bin/env python3
"""Channel maintenance, rolling health probe, precheck gate, and privacy auditor for open-x-search.

Pure Python 3.10+ stdlib only. Zero hardcoded local paths or personal secrets.
Stores rolling history outside git inside `get_cache_dir()` (`~/.cache/open-x-search`
or `%LOCALAPPDATA%\\open-x-search`).

Subcommands:
  probe          Run full live channel probe (including site:x.com recall) & append rolling stats.
  precheck       Run probe + upstream watch, write latest_precheck.json, exit 0 to wake agent or 1 to skip (0 tokens).
  mark-evolved   Record completion of an evolution cycle (updates last_evolve_at & upstream head).
  privacy-check  Scan git-tracked & working-tree files for accidental personal paths / proxy / secret leaks.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import json
import re
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

_SCRIPTS_DIR = Path(__file__).resolve().parent
_REPO_ROOT = _SCRIPTS_DIR.parent
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

from engine.catalog import CATALOG_BY_ID, PROVIDER_CATALOG  # noqa: E402
from engine.config import get_cache_dir, get_secret  # noqa: E402
from engine.doctor import build_doctor_report  # noqa: E402
from engine.health import HealthStore  # noqa: E402
from engine.http_client import UA_PY, http_request  # noqa: E402
from engine.providers_web import (  # noqa: E402
    search_agentsearch_free,
    search_bing_rss,
    search_context_free,
    search_exa_free,
    search_firecrawl_keyless,
    search_keenable,
    search_parallel_free,
    search_scaff_free,
    search_tavily_keyless,
)

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

HISTORY_MAX_RUNS = 60
CORE_X_WORKHORSES = (
    "parallel_free",
    "context_free",
    "keenable",
    "exa_free",
    "firecrawl_keyless",
    "agentsearch_free",
    "scaff_free",
    "tavily_keyless",
    "bing_rss",
)
UPSTREAM_WATCH_REPOS: tuple[str, ...] = ()

# Patterns that must never leak into the public repository
PRIVACY_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("windows_user_path", re.compile(r"[A-Za-z]:\\Users\\[^\\\s\"'`]+", re.I)),
    ("windows_user_path_slash", re.compile(r"[A-Za-z]:/Users/[^/\s\"'`]+", re.I)),
    ("macos_user_path", re.compile(r"/Users/[A-Za-z0-9_.\-]+/")),
    ("personal_software_dir", re.compile(r"[A-Za-z]:[/\\]software[/\\]", re.I)),
    ("personal_study_dir", re.compile(r"[A-Za-z]:[/\\]study[/\\]", re.I)),
    ("hardcoded_local_proxy_7897", re.compile(r"127\.0\.0\.1:7897")),
    ("api_key_secret", re.compile(r"\b(?:monid_live_|new1_|tvly-dev-|tvly-prod-|fc-[a-f0-9]{16,}|jina_[a-f0-9]{16,})[A-Za-z0-9_\-]{6,}")),
)


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def history_path(cache_dir: Path | None = None) -> Path:
    return (cache_dir or get_cache_dir()) / "probe_history.json"


def precheck_path(cache_dir: Path | None = None) -> Path:
    return (cache_dir or get_cache_dir()) / "latest_precheck.json"


def load_history(cache_dir: Path | None = None) -> dict[str, Any]:
    fp = history_path(cache_dir)
    try:
        data = json.loads(fp.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return data
    except Exception:
        pass
    return {"runs": [], "last_evolve_at": 0.0, "upstream_heads": {}}


def save_json_atomic(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def fetch_upstream_commits(repos: tuple[str, ...] = UPSTREAM_WATCH_REPOS, *, req_fn=http_request) -> dict[str, dict[str, Any]]:
    """Fetch latest commit metadata of watched public repos via unauthenticated GitHub REST API."""
    out: dict[str, dict[str, Any]] = {}
    for repo in repos:
        try:
            _, _, raw = req_fn(
                f"https://api.github.com/repos/{repo}/commits?per_page=3",
                headers={"User-Agent": "open-x-search/1.1", "Accept": "application/vnd.github+json"},
                timeout=10.0,
            )
            rows = json.loads(raw.decode("utf-8", "replace"))
            if isinstance(rows, list) and rows:
                top = rows[0]
                out[repo] = {
                    "ok": True,
                    "sha": str(top.get("sha") or "")[:12],
                    "date": str(((top.get("commit") or {}).get("author") or {}).get("date") or ""),
                    "message": str(((top.get("commit") or {}).get("message") or "").splitlines()[0])[:120],
                    "recent": [
                        {
                            "sha": str(r.get("sha") or "")[:10],
                            "date": str(((r.get("commit") or {}).get("author") or {}).get("date") or ""),
                            "message": str(((r.get("commit") or {}).get("message") or "").splitlines()[0])[:100],
                        }
                        for r in rows[:3]
                        if isinstance(r, dict)
                    ],
                }
        except Exception as e:
            out[repo] = {"ok": False, "error": str(e)[:120]}
    return out


def probe_x_recall(*, req_fn=http_request) -> dict[str, dict[str, Any]]:
    """Verify real `site:x.com` recall across the core Tier 0 search engines."""
    targets = {
        "parallel_free": lambda: search_parallel_free("site:x.com OpenAI", limit=5, req_fn=req_fn),
        "context_free": lambda: search_context_free("site:x.com OpenAI", limit=5, req_fn=req_fn),
        "keenable": lambda: search_keenable("site:x.com OpenAI", limit=5, req_fn=req_fn),
        "exa_free": lambda: search_exa_free("site:x.com OpenAI", limit=5, req_fn=req_fn),
        "firecrawl_keyless": lambda: search_firecrawl_keyless("site:x.com OpenAI", limit=5, req_fn=req_fn),
        "agentsearch_free": lambda: search_agentsearch_free("site:x.com OpenAI", limit=5, req_fn=req_fn),
        "scaff_free": lambda: search_scaff_free("site:x.com OpenAI", limit=5, req_fn=req_fn),
        "tavily_keyless": lambda: search_tavily_keyless("site:x.com OpenAI", limit=5, req_fn=req_fn),
        "bing_rss": lambda: search_bing_rss("site:x.com OpenAI", limit=5, req_fn=req_fn),
    }
    res: dict[str, dict[str, Any]] = {}

    def _one(pid: str, fn) -> tuple[str, dict[str, Any]]:
        t0 = time.time()
        try:
            items = fn()
            x_cnt = sum(1 for it in items if it.kind == "x")
            return pid, {
                "ok": len(items) > 0,
                "total": len(items),
                "x_posts": x_cnt,
                "latency_ms": int((time.time() - t0) * 1000),
            }
        except Exception as e:
            return pid, {
                "ok": False,
                "total": 0,
                "x_posts": 0,
                "latency_ms": int((time.time() - t0) * 1000),
                "error": str(e)[:120],
            }

    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
        for pid, info in pool.map(lambda kv: _one(*kv), targets.items()):
            res[pid] = info
    return res


def compute_rolling_stats(runs: list[dict[str, Any]], window: int = 14) -> dict[str, dict[str, Any]]:
    """Aggregate rolling success rate, latency, and consecutive non-429 hard/empty streaks."""
    recent = runs[-window:]
    by_pid: dict[str, list[dict[str, Any]]] = {}
    for run in recent:
        live = run.get("live_probe") or {}
        for pid, rec in live.items():
            if isinstance(rec, dict):
                by_pid.setdefault(pid, []).append(rec)

    summary: dict[str, dict[str, Any]] = {}
    for pid, rows in by_pid.items():
        n = len(rows)
        ok_n = sum(1 for r in rows if r.get("ok"))
        rl_n = sum(1 for r in rows if not r.get("ok") and r.get("error_kind") == "rate_limit")
        hard_n = sum(1 for r in rows if not r.get("ok") and r.get("error_kind") in ("hard_fail", "empty", "discontinued"))
        lats = [int(r["latency_ms"]) for r in rows if r.get("ok") and r.get("latency_ms")]
        avg_ms = int(sum(lats) / len(lats)) if lats else 0

        # Consecutive non-429 hard/empty failures from the latest run backwards
        hard_streak = 0
        for r in reversed(rows):
            if not r.get("ok") and r.get("error_kind") in ("hard_fail", "empty", "discontinued"):
                hard_streak += 1
            else:
                break

        summary[pid] = {
            "samples": n,
            "ok": ok_n,
            "rate_limit": rl_n,
            "hard_or_empty": hard_n,
            "success_rate": round(ok_n / n, 3) if n else 0.0,
            "avg_latency_ms": avg_ms,
            "hard_streak": hard_streak,
            "latest_ok": bool(rows[-1].get("ok")) if rows else False,
            "latest_kind": str(rows[-1].get("error_kind") or "") if rows else "",
        }
    return summary


def run_probe(
    *,
    cache_dir: Path | None = None,
    health: HealthStore | None = None,
    req_fn=http_request,
    watch_repos: tuple[str, ...] = UPSTREAM_WATCH_REPOS,
) -> dict[str, Any]:
    hs = health or HealthStore(path=(cache_dir / "health.json") if cache_dir else None)
    doc = build_doctor_report(health=hs, live=True, req_fn=req_fn)
    x_recall = probe_x_recall(req_fn=req_fn)
    upstream = fetch_upstream_commits(watch_repos, req_fn=req_fn) if watch_repos else {}

    now_ts = time.time()
    snapshot = {
        "ts": now_ts,
        "at": utc_now_iso(),
        "live_probe": doc.get("live_probe") or {},
        "x_recall": x_recall,
    }
    hist = load_history(cache_dir)
    runs = list(hist.get("runs") or [])
    runs.append(snapshot)
    hist["runs"] = runs[-HISTORY_MAX_RUNS:]
    save_json_atomic(history_path(cache_dir), hist)

    rolling = compute_rolling_stats(hist["runs"])
    return {
        "checked_at": snapshot["at"],
        "ts": now_ts,
        "summary": doc["summary"],
        "live_probe": snapshot["live_probe"],
        "x_recall": x_recall,
        "rolling_14d": rolling,
        "upstream": upstream,
        "last_evolve_at": float(hist.get("last_evolve_at") or 0.0),
        "saved_upstream_heads": dict(hist.get("upstream_heads") or {}),
    }


def evaluate_precheck(
    probe_result: dict[str, Any],
    *,
    evolve_days: float = 2.0,
    now_ts: float | None = None,
) -> dict[str, Any]:
    """Decide whether to wake the agent session (`wake=True` -> exit 0, `wake=False` -> exit 1)."""
    ts = now_ts if now_ts is not None else time.time()
    last_evolve = float(probe_result.get("last_evolve_at") or 0.0)
    # Trigger 1 hour early so cron jitter never delays a 2-day cadence into 3 days
    due_sec = max(3600.0, evolve_days * 86400.0 - 3600.0)
    evolve_due = (last_evolve <= 0.0) or ((ts - last_evolve) >= due_sec)

    live = probe_result.get("live_probe") or {}
    rolling = probe_result.get("rolling_14d") or {}
    x_recall = probe_result.get("x_recall") or {}

    core_x_ok = [pid for pid in CORE_X_WORKHORSES if (x_recall.get(pid) or {}).get("ok") or (live.get(pid) or {}).get("ok")]
    x_read_ok = [pid for pid in ("fxembed", "vxtwitter") if (live.get(pid) or {}).get("ok")]

    # Flag active, non-degraded channels with >= 3 consecutive hard/empty failures (NOT 429 rate limits!)
    degraded_alerts: list[dict[str, Any]] = []
    for pid, st in rolling.items():
        spec = CATALOG_BY_ID.get(pid)
        if spec and spec.status in ("degraded", "discontinued"):
            continue
        if st.get("hard_streak", 0) >= 3:
            degraded_alerts.append({
                "id": pid,
                "hard_streak": st["hard_streak"],
                "latest_kind": st.get("latest_kind"),
                "success_rate": st.get("success_rate"),
            })

    # Detect new commits on any optionally watched repositories passed at runtime
    upstream_updates: list[dict[str, Any]] = []
    saved_heads = probe_result.get("saved_upstream_heads") or {}
    for repo, info in (probe_result.get("upstream") or {}).items():
        if info.get("ok") and info.get("sha"):
            prev = saved_heads.get(repo)
            if prev and prev != info["sha"]:
                upstream_updates.append({"repo": repo, "old_sha": prev, "new_sha": info["sha"], "message": info.get("message", "")})

    reasons: list[str] = []
    mode = "skip"
    wake = False

    if len(core_x_ok) < 3:
        reasons.append(f"core_x_workhorses_low:{len(core_x_ok)}/{len(CORE_X_WORKHORSES)}")
    if not x_read_ok:
        reasons.append("all_x_readers_failed")
    if degraded_alerts:
        reasons.append("hard_failure_streak:" + ",".join(a["id"] for a in degraded_alerts))

    if evolve_due:
        wake = True
        mode = "evolve"
        reasons.insert(0, f"scheduled_evolve_due_{evolve_days:g}d")
    elif reasons:
        wake = True
        mode = "alert"

    return {
        "checked_at": probe_result["checked_at"],
        "wake": wake,
        "mode": mode,
        "reasons": reasons,
        "core_x_ok": core_x_ok,
        "x_read_ok": x_read_ok,
        "degraded_alerts": degraded_alerts,
        "upstream_updates": upstream_updates,
        "upstream": probe_result.get("upstream") or {},
        "rolling_14d": rolling,
        "live_probe": live,
        "x_recall": x_recall,
    }


def scan_repo_privacy(repo_root: Path = _REPO_ROOT, extra_patterns: tuple[str, ...] = ()) -> list[dict[str, Any]]:
    """Scan git-tracked and untracked non-ignored text files for personal path / secret leaks."""
    patterns = list(PRIVACY_PATTERNS)
    for idx, expr in enumerate(extra_patterns, 1):
        if expr.strip():
            patterns.append((f"custom_ban_{idx}", re.compile(expr.strip(), re.I)))
    files: list[Path] = []
    try:
        proc = subprocess.run(
            ["git", "-C", str(repo_root), "ls-files", "--cached", "--others", "--exclude-standard"],
            capture_output=True,
            text=True,
            check=True,
            timeout=15,
        )
        for rel in proc.stdout.splitlines():
            p = repo_root / rel.strip()
            if p.is_file():
                files.append(p)
    except Exception:
        for p in repo_root.rglob("*"):
            if p.is_file() and ".git" not in p.parts and "__pycache__" not in p.parts:
                files.append(p)

    findings: list[dict[str, Any]] = []
    self_path = Path(__file__).resolve()
    for fp in files:
        if fp.resolve() == self_path:
            continue
        if fp.suffix.lower() in (".png", ".jpg", ".jpeg", ".gif", ".ico", ".woff2", ".pdf", ".zip", ".exe"):
            continue
        try:
            text = fp.read_text(encoding="utf-8", errors="ignore")
        except Exception:
            continue
        for lineno, line in enumerate(text.splitlines(), 1):
            for rule_name, pat in patterns:
                if pat.search(line):
                    findings.append({
                        "file": str(fp.relative_to(repo_root)),
                        "line": lineno,
                        "rule": rule_name,
                        "preview": line.strip()[:120],
                    })
    return findings


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="maintain", description="Open X Search maintenance, rolling probe & privacy gate.")
    sub = p.add_subparsers(dest="cmd", required=True)

    sp_probe = sub.add_parser("probe", help="Run full live channel probe and update rolling history")
    sp_probe.add_argument("--json", action="store_true")
    sp_probe.add_argument("--watch-repo", action="append", default=[], help="Optional owner/repo to monitor via public GitHub API")

    sp_pre = sub.add_parser("precheck", help="Run probe + decide whether to wake automation (exit 0=wake, 1=skip)")
    sp_pre.add_argument("--evolve-days", type=float, default=2.0)
    sp_pre.add_argument("--watch-repo", action="append", default=[], help="Optional owner/repo to monitor via public GitHub API")
    sp_pre.add_argument("--json", action="store_true")

    sp_mark = sub.add_parser("mark-evolved", help="Mark evolution cycle completed and snapshot watched repo heads")
    sp_mark.add_argument("--watch-repo", action="append", default=[], help="Optional owner/repo to snapshot head SHA")
    sp_mark.add_argument("--json", action="store_true")

    sp_priv = sub.add_parser("privacy-check", help="Scan repo for accidental personal paths / proxy / secret leaks")
    sp_priv.add_argument("--ban-pattern", action="append", default=[], help="Optional extra regex pattern to reject")
    sp_priv.add_argument("--json", action="store_true")

    args = p.parse_args(argv)

    def _resolve_watch_repos() -> tuple[str, ...]:
        raw_list = list(getattr(args, "watch_repo", None) or [])
        import os
        env_raw = os.environ.get("OPEN_X_SEARCH_WATCH_REPOS", "").strip()
        if env_raw:
            raw_list.extend(x.strip() for x in env_raw.split(",") if x.strip())
        return tuple(dict.fromkeys(r.strip() for r in raw_list if "/" in r.strip()))

    if args.cmd == "probe":
        res = run_probe(watch_repos=_resolve_watch_repos())
        if args.json:
            print(json.dumps(res, ensure_ascii=False, indent=2))
        else:
            ok_cnt = sum(1 for v in res["live_probe"].values() if v.get("ok"))
            print(f"[{res['checked_at']}] Live probe: {ok_cnt}/{len(res['live_probe'])} OK")
            for pid, st in sorted(res["rolling_14d"].items(), key=lambda kv: (-kv[1]["success_rate"], kv[1]["avg_latency_ms"])):
                print(f"  {pid:22s} rate={st['success_rate']*100:5.1f}% ({st['ok']}/{st['samples']}) avg={st['avg_latency_ms']:5d}ms streak={st['hard_streak']}")
        return 0

    if args.cmd == "precheck":
        res = run_probe(watch_repos=_resolve_watch_repos())
        decision = evaluate_precheck(res, evolve_days=args.evolve_days)
        save_json_atomic(precheck_path(), decision)
        if args.json:
            print(json.dumps(decision, ensure_ascii=False, indent=2))
        else:
            print(
                f"[{decision['checked_at']}] precheck mode={decision['mode']} wake={decision['wake']} "
                f"core_x={len(decision['core_x_ok'])}/{len(CORE_X_WORKHORSES)} reasons={','.join(decision['reasons']) or 'none'}"
            )
        return 0 if decision["wake"] else 1

    if args.cmd == "mark-evolved":
        hist = load_history()
        hist["last_evolve_at"] = time.time()
        hist["last_evolve_iso"] = utc_now_iso()
        watch = _resolve_watch_repos()
        up = fetch_upstream_commits(watch) if watch else {}
        heads = dict(hist.get("upstream_heads") or {})
        for repo, info in up.items():
            if info.get("ok") and info.get("sha"):
                heads[repo] = info["sha"]
        hist["upstream_heads"] = heads
        save_json_atomic(history_path(), hist)
        payload = {"ok": True, "last_evolve_iso": hist["last_evolve_iso"], "upstream_heads": heads}
        if args.json:
            print(json.dumps(payload, ensure_ascii=False, indent=2))
        else:
            print(f"Marked evolved at {hist['last_evolve_iso']} | upstream_heads={heads}")
        return 0

    if args.cmd == "privacy-check":
        import os
        extra = list(args.ban_pattern or [])
        env_ban = os.environ.get("OPEN_X_SEARCH_BAN_PATTERNS", "").strip()
        if env_ban:
            extra.extend(x.strip() for x in env_ban.split(",") if x.strip())
        findings = scan_repo_privacy(extra_patterns=tuple(extra))
        payload = {"ok": len(findings) == 0, "count": len(findings), "findings": findings}
        if args.json:
            print(json.dumps(payload, ensure_ascii=False, indent=2))
        else:
            if not findings:
                print("Privacy check PASSED: 0 personal paths, proxy ports, or secret leaks found.")
            else:
                print(f"Privacy check FAILED ({len(findings)} issues):")
                for f in findings:
                    print(f"  - {f['file']}:{f['line']} [{f['rule']}] {f['preview']}")
        return 0 if not findings else 2

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
