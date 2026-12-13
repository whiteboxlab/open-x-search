"""Zero-friction concurrent fan-out orchestrator with silent failover & automatic X enrichment."""

from __future__ import annotations

import concurrent.futures
import time
from typing import Any, Callable

from .catalog import WEIGHT_MAP
from .config import get_secret
from .dedup import filter_items, fuse_and_deduplicate
from .health import HealthStore
from .http_client import http_request, parse_handle
from .models import ReadDocument, SearchError, SearchItem
from .providers_read import read_any_url
from .providers_social import (
    NEWSNOW_SOURCES,
    fetch_hn_frontpage,
    fetch_newsnow_hot,
    search_arxiv,
    search_github,
    search_google_news,
    search_hn,
    search_monid_reddit_free,
    search_wikipedia,
)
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
    search_monid_tinyfish_free,
    search_monid_x_free,
    search_searxng,
    search_serper_key,
    search_tavily_key,
    search_tavily_keyless,
    search_you_free,
)
from .providers_x import (
    fetch_profile_free,
    fetch_replies_free,
    fetch_thread_free,
    fetch_tweet_raw,
    fetch_user_tweets_nitter_rss,
    fetch_user_tweets_twitterapi,
    fetch_x_trends_free,
    fetch_x_trends_twitterapi,
    search_twitterapi,
)


def _run_provider_pool(
    tasks: dict[str, Callable[[], list[SearchItem]]],
    *,
    health: HealthStore,
    max_workers: int = 8,
    ignore_cooldown: bool = False,
) -> tuple[dict[str, list[SearchItem]], dict[str, str], list[str]]:
    """Concurrently execute all eligible providers; failed/429 channels silently cool down."""
    results: dict[str, list[SearchItem]] = {}
    errors: dict[str, str] = {}
    skipped: list[str] = []

    runnable: dict[str, Callable[[], list[SearchItem]]] = {}
    for pid, fn in tasks.items():
        if health.should_skip(pid, ignore_cooldown=ignore_cooldown):
            skipped.append(pid)
        else:
            runnable[pid] = fn

    # Emergency rescue: if EVERY single provider is in cooldown, probe them all anyway
    if not runnable and tasks:
        runnable = dict(tasks)
        skipped.clear()

    def _exec(pid: str, fn: Callable[[], list[SearchItem]]) -> tuple[str, list[SearchItem] | None, str]:
        t0 = time.time()
        try:
            items = fn()
            health.record_success(pid, (time.time() - t0) * 1000)
            return pid, items, ""
        except SearchError as e:
            health.record_failure(pid, code=e.code, error=str(e), retry_after=e.retry_after)
            return pid, None, str(e)
        except Exception as e:
            health.record_failure(pid, error=str(e))
            return pid, None, str(e)

    def _run_batch(batch: dict[str, Callable[[], list[SearchItem]]]) -> None:
        with concurrent.futures.ThreadPoolExecutor(max_workers=min(max_workers, max(1, len(batch)))) as pool:
            futs = [pool.submit(_exec, pid, fn) for pid, fn in batch.items()]
            for fut in concurrent.futures.as_completed(futs):
                pid, items, err = fut.result()
                if items is not None:
                    results[pid] = items
                else:
                    errors[pid] = err

    _run_batch(runnable)

    # Second-stage zero-result rescue: if active channels produced 0 items, probe cooling channels too
    total_hits = sum(len(v) for v in results.values())
    if total_hits == 0 and skipped:
        rescue_batch = {pid: tasks[pid] for pid in skipped if pid in tasks}
        skipped.clear()
        if rescue_batch:
            _run_batch(rescue_batch)

    return results, errors, skipped


def enrich_x_items_silently(
    items: list[SearchItem],
    *,
    max_enrich: int = 8,
    req_fn=http_request,
) -> int:
    """Silently enrich X posts missing metrics/full text via $0 FxEmbed v1 in parallel."""
    targets = [it for it in items if it.kind == "x" and it.tweet_id and it.likes is None][:max_enrich]
    if not targets:
        return 0

    def _enrich_one(it: SearchItem) -> bool:
        try:
            tw = fetch_tweet_raw(it.url, req_fn=req_fn, timeout=8.0)
            a = tw.get("author") or {}
            if a.get("screen_name"):
                it.author = str(a["screen_name"])
                it.url = f"https://x.com/{it.author}/status/{it.tweet_id}"
                it.canonical_url = it.url
            if a.get("name"):
                it.author_name = str(a["name"])
            if tw.get("text"):
                it.snippet = str(tw["text"])
                it.title = f"@{it.author}: {it.snippet[:80]}" if it.author else it.snippet[:80]
            if tw.get("created_at") and not it.published:
                it.published = str(tw["created_at"])
            for src_k, dst_k in (
                ("likes", "likes"),
                ("retweets", "retweets"),
                ("replies", "replies"),
                ("bookmarks", "bookmarks"),
                ("views", "views"),
            ):
                if tw.get(src_k) is not None:
                    setattr(it, dst_k, tw.get(src_k))
            if tw.get("article"):
                it.is_article = True
                art_title = (tw["article"] or {}).get("title")
                if art_title:
                    it.title = f"[X Article] {art_title}"
            return True
        except Exception:
            return False

    enriched = 0
    with concurrent.futures.ThreadPoolExecutor(max_workers=min(6, len(targets))) as pool:
        for ok in pool.map(_enrich_one, targets):
            if ok:
                enriched += 1
    return enriched


class SearchOrchestrator:
    """High-level entry point coordinating all 26 channels transparently."""

    def __init__(self, *, health: HealthStore | None = None, req_fn=http_request) -> None:
        self.health = health or HealthStore()
        self.req_fn = req_fn

    def _build_web_tasks(
        self,
        query: str,
        *,
        limit: int,
        freshness: str | None = None,
        free_only: bool = False,
        x_mode: bool = False,
    ) -> dict[str, Callable[[], list[SearchItem]]]:
        q_web = f"site:x.com {query}" if (x_mode and "site:x.com" not in query.lower()) else query
        tasks: dict[str, Callable[[], list[SearchItem]]] = {}

        # Tier 0 zero-key web engines (never discarded; governed by circuit breaker)
        tasks["keenable"] = lambda: search_keenable(q_web, limit=limit, req_fn=self.req_fn)
        tasks["exa_free"] = lambda: search_exa_free(q_web, limit=limit, req_fn=self.req_fn)
        tasks["bing_rss"] = lambda: search_bing_rss(q_web, limit=limit, req_fn=self.req_fn)
        tasks["ddg_lite"] = lambda: search_ddg_lite(q_web, limit=limit, req_fn=self.req_fn)
        tasks["you_free"] = lambda: search_you_free(q_web, limit=limit, freshness=freshness, req_fn=self.req_fn)
        tasks["tavily_keyless"] = lambda: search_tavily_keyless(q_web, limit=limit, req_fn=self.req_fn)
        tasks["firecrawl_keyless"] = lambda: search_firecrawl_keyless(q_web, limit=limit, req_fn=self.req_fn)

        if get_secret("SEARXNG_URL"):
            tasks["searxng"] = lambda: search_searxng(q_web, limit=limit, req_fn=self.req_fn)

        # Tier 1 free no-card API keys (auto-activated whenever configured)
        if not free_only:
            if get_secret("MONID_API_KEY"):
                if x_mode:
                    # Skip slow Google-index polling when fast real-time TwitterAPI.io is active with tight hours filter
                    skip_slow_monid = bool(get_secret("TWITTERAPI_IO_KEY")) and freshness == "day"
                    if not skip_slow_monid:
                        after_d = None
                        if freshness == "week":
                            after_d = time.strftime("%Y-%m-%d", time.gmtime(time.time() - 7 * 86400))
                        elif freshness == "day":
                            after_d = time.strftime("%Y-%m-%d", time.gmtime(time.time() - 2 * 86400))
                        tasks["monid_x_free"] = lambda ad=after_d: search_monid_x_free(
                            query, limit=min(limit, 10), after_date=ad, req_fn=self.req_fn
                        )
                else:
                    tasks["monid_tinyfish_free"] = lambda: search_monid_tinyfish_free(q_web, limit=limit, req_fn=self.req_fn)
            if get_secret("SERPER_API_KEY"):
                tasks["serper"] = lambda: search_serper_key(q_web, limit=limit, req_fn=self.req_fn)
            if get_secret("TAVILY_API_KEY"):
                tasks["tavily"] = lambda: search_tavily_key(q_web, limit=limit, req_fn=self.req_fn)
                tasks.pop("tavily_keyless", None)
            if get_secret("EXA_API_KEY"):
                tasks["exa"] = lambda: search_exa_key(q_web, limit=limit, req_fn=self.req_fn)
                tasks.pop("exa_free", None)
            if get_secret("FIRECRAWL_API_KEY"):
                tasks["firecrawl"] = lambda: search_firecrawl_key(q_web, limit=limit, req_fn=self.req_fn)
                tasks.pop("firecrawl_keyless", None)
            if get_secret("JINA_API_KEY") and not x_mode:
                tasks["jina"] = lambda: search_jina_key(q_web, limit=limit, req_fn=self.req_fn)
            if get_secret("LINKUP_API_KEY") and not x_mode:
                tasks["linkup"] = lambda: search_linkup_key(q_web, limit=limit, req_fn=self.req_fn)

        return tasks

    def search_x(
        self,
        query: str,
        *,
        cn: bool = False,
        lang: str | None = None,
        hours: float | None = None,
        min_likes: int | None = None,
        min_retweets: int | None = None,
        from_user: str | None = None,
        with_rt: bool = False,
        sort: str = "top",
        limit: int = 10,
        free_only: bool = False,
        enrich: bool = True,
        ignore_cooldown: bool = False,
    ) -> dict[str, Any]:
        target_lang = "zh" if cn else lang
        want_cn = bool(cn or (target_lang and target_lang.lower().startswith("zh")))
        freshness = "day" if (hours and hours <= 72) else ("week" if (hours and hours <= 240) else None)
        base_q = f"from:{parse_handle(from_user)} {query}".strip() if from_user else query.strip()
        # Help keyless web engines recall Chinese X posts when user sets --cn on an ASCII-only keyword like "AI"
        web_q = base_q
        if want_cn and not any("\u4e00" <= ch <= "\u9fff" for ch in base_q):
            web_q = f"{base_q} 中文"

        tasks = self._build_web_tasks(web_q, limit=max(limit, 10), freshness=freshness, free_only=free_only, x_mode=True)

        # Primary real-time X search if TWITTERAPI_IO_KEY is configured and not --free-only
        used_realtime = False
        if not free_only and get_secret("TWITTERAPI_IO_KEY"):
            used_realtime = True
            tasks["twitterapi_io"] = lambda: search_twitterapi(
                query,
                lang=target_lang,
                hours=hours,
                min_likes=min_likes,
                min_retweets=min_retweets,
                no_rt=not with_rt,
                from_user=from_user,
                sort=sort,
                limit=max(limit, 15),
                health=self.health,
                req_fn=self.req_fn,
            )[0]

        t0 = time.time()
        channel_res, errors, skipped = _run_provider_pool(tasks, health=self.health, ignore_cooldown=ignore_cooldown)
        fused = fuse_and_deduplicate(channel_res, weights=WEIGHT_MAP, prefer_x=True)

        # Prioritize true X posts; keep high-value X commentary articles only if not strictly filtered
        x_items = [it for it in fused if it.kind == "x"]
        if enrich and x_items:
            enrich_x_items_silently(x_items, max_enrich=min(max(limit, 6), 10), req_fn=self.req_fn)
            # Re-sort after silent engagement enrichment
            if min_likes or sort == "top":
                x_items.sort(
                    key=lambda it: (
                        it.likes if it.likes is not None else -1,
                        it.score,
                    ),
                    reverse=True,
                )

        final_items = filter_items(
            x_items if x_items else fused,
            x_only=bool(x_items),
            min_likes=min_likes,
            max_age_hours=hours,
            require_cn=bool(cn or (target_lang and target_lang.lower().startswith("zh"))),
            limit=limit,
        )
        elapsed_ms = int((time.time() - t0) * 1000)

        return {
            "query": query,
            "mode": "x",
            "realtime_enabled": used_realtime,
            "count": len(final_items),
            "elapsed_ms": elapsed_ms,
            "items": [it.to_dict() for it in final_items],
            "meta": {
                "succeeded": sorted(k for k, v in channel_res.items() if v),
                "empty": sorted(k for k, v in channel_res.items() if not v),
                "failed": errors,
                "cooldown_skipped": sorted(skipped),
            },
        }

    def search_web(
        self,
        query: str,
        *,
        scope: str = "all",  # all | web | news | dev | social | papers
        lang: str = "zh",
        freshness: str | None = None,
        limit: int = 12,
        free_only: bool = False,
        ignore_cooldown: bool = False,
    ) -> dict[str, Any]:
        tasks: dict[str, Callable[[], list[SearchItem]]] = {}
        sc = (scope or "all").strip().lower()

        if sc in ("all", "web"):
            tasks.update(self._build_web_tasks(query, limit=limit, freshness=freshness, free_only=free_only, x_mode=False))
            tasks["wikipedia"] = lambda: search_wikipedia(query, lang=lang, limit=3, req_fn=self.req_fn)
        if sc in ("all", "news"):
            tasks["google_news"] = lambda: search_google_news(query, lang=lang, limit=min(limit, 10), req_fn=self.req_fn)
        if sc in ("all", "dev"):
            tasks["hn"] = lambda: search_hn(query, limit=min(limit, 8), req_fn=self.req_fn)
            tasks["github"] = lambda: search_github(query, limit=min(limit, 8), req_fn=self.req_fn)
        if sc in ("all", "social"):
            tasks["hn"] = lambda: search_hn(query, limit=min(limit, 8), req_fn=self.req_fn)
            if not free_only and get_secret("MONID_API_KEY"):
                tasks["monid_reddit_free"] = lambda: search_monid_reddit_free(query, limit=min(limit, 8), req_fn=self.req_fn)
        if sc == "papers":
            tasks["arxiv"] = lambda: search_arxiv(query, limit=min(limit, 10), req_fn=self.req_fn)

        t0 = time.time()
        channel_res, errors, skipped = _run_provider_pool(tasks, health=self.health, ignore_cooldown=ignore_cooldown)
        fused = fuse_and_deduplicate(channel_res, weights=WEIGHT_MAP, prefer_x=False)
        final_items = fused[:limit]
        elapsed_ms = int((time.time() - t0) * 1000)

        return {
            "query": query,
            "mode": f"web:{sc}",
            "count": len(final_items),
            "elapsed_ms": elapsed_ms,
            "items": [it.to_dict() for it in final_items],
            "meta": {
                "succeeded": sorted(k for k, v in channel_res.items() if v),
                "empty": sorted(k for k, v in channel_res.items() if not v),
                "failed": errors,
                "cooldown_skipped": sorted(skipped),
            },
        }

    def read(self, ref: str, *, max_chars: int = 16000) -> ReadDocument:
        return read_any_url(ref, max_chars=max_chars, health=self.health, req_fn=self.req_fn)

    def thread(self, ref: str) -> list[dict[str, Any]]:
        return fetch_thread_free(ref, req_fn=self.req_fn)

    def replies(self, ref: str, *, count: int = 20) -> dict[str, Any]:
        return fetch_replies_free(ref, count=count, req_fn=self.req_fn)

    def monitor_user(
        self,
        handle: str,
        *,
        limit: int = 10,
        include_replies: bool = False,
        free_only: bool = False,
    ) -> dict[str, Any]:
        h = parse_handle(handle)
        profile = None
        try:
            profile = fetch_profile_free(h, req_fn=self.req_fn)
        except Exception:
            profile = {"handle": h, "url": f"https://x.com/{h}"}

        items: list[SearchItem] = []
        source_used = ""

        # 1. Rock-solid TwitterAPI.io last_tweets when configured
        if not free_only and get_secret("TWITTERAPI_IO_KEY"):
            try:
                items, _ = fetch_user_tweets_twitterapi(
                    h, include_replies=include_replies, limit=limit, health=self.health, req_fn=self.req_fn
                )
                source_used = "twitterapi_io"
            except Exception:
                items = []

        # 2. $0 Nitter RSS pool fallback
        if not items:
            items = fetch_user_tweets_nitter_rss(h, limit=limit, health=self.health, req_fn=self.req_fn)
            if items:
                source_used = "nitter_rss"
                enrich_x_items_silently(items, max_enrich=min(limit, 8), req_fn=self.req_fn)

        # 3. $0 Web index fallback (`site:x.com/<handle>/status`) + FxEmbed enrichment
        if not items:
            fb = self.search_x(f"site:x.com/{h}/status", limit=limit, free_only=True, enrich=True)
            return {
                "profile": profile,
                "source": "web_index_enriched",
                "count": fb["count"],
                "items": fb["items"],
            }

        return {
            "profile": profile,
            "source": source_used,
            "count": len(items),
            "items": [it.to_dict() for it in items[:limit]],
        }

    def get_trends(
        self,
        *,
        source: str = "x",  # x | cn | tech | all
        region: str = "global",
        platform: str = "weibo",
        limit: int = 15,
    ) -> dict[str, Any]:
        out: dict[str, Any] = {"source": source, "region": region, "sections": {}}
        src = (source or "x").strip().lower()

        if src in ("x", "all"):
            try:
                out["sections"]["x_trends"] = fetch_x_trends_free(region=region, count=limit, req_fn=self.req_fn)
            except Exception:
                if get_secret("TWITTERAPI_IO_KEY"):
                    out["sections"]["x_trends"] = fetch_x_trends_twitterapi(
                        region=region, count=limit, health=self.health, req_fn=self.req_fn
                    )
                else:
                    out["sections"]["x_trends"] = []

        if src in ("cn", "all"):
            boards = (platform,) if platform in NEWSNOW_SOURCES and src == "cn" else ("weibo", "zhihu", "v2ex", "ithome")
            cn_data: dict[str, list[dict[str, Any]]] = {}
            with concurrent.futures.ThreadPoolExecutor(max_workers=len(boards)) as pool:
                fmap = {pool.submit(fetch_newsnow_hot, b, limit=limit, req_fn=self.req_fn): b for b in boards}
                for fut in concurrent.futures.as_completed(fmap):
                    b = fmap[fut]
                    try:
                        cn_data[b] = fut.result()
                    except Exception:
                        cn_data[b] = []
            out["sections"]["cn_hotlists"] = cn_data

        if src in ("tech", "all"):
            hn_items = []
            try:
                hn_items = [it.to_dict() for it in fetch_hn_frontpage(limit=min(limit, 10), req_fn=self.req_fn)]
            except Exception:
                pass
            out["sections"]["tech_hn"] = hn_items

        return out
