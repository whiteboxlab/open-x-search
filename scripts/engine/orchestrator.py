"""Zero-friction concurrent fan-out orchestrator with silent failover & automatic X enrichment."""

from __future__ import annotations

import concurrent.futures
import time
from typing import Any, Callable

from .catalog import DISCONTINUED_IDS, WEIGHT_MAP
from .config import get_secret
from .dedup import filter_items, fuse_and_deduplicate, parse_published_timestamp, tweet_id_to_timestamp
from .health import HealthStore
from .http_client import http_request, parse_handle
from .models import ReadDocument, SearchError, SearchItem
from .providers_read import read_any_url
from .providers_social import (
    NEWSNOW_SOURCES,
    fetch_hf_daily_papers,
    fetch_hn_frontpage,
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
    search_searxng,
    search_serper_key,
    search_tavily_key,
    search_tavily_keyless,
    search_tinyfish_key,
    search_treg_google_free,
    search_treg_x_free,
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
    max_workers: int = 10,
    ignore_cooldown: bool = False,
    soft_deadline_sec: float | None = None,
    min_fast_providers: int = 3,
) -> tuple[dict[str, list[SearchItem]], dict[str, str], list[str]]:
    """Concurrently execute all eligible providers; failed/429 channels silently cool down.

    When `soft_deadline_sec` is set and at least `min_fast_providers` channels already
    returned non-empty results, returns early instead of blocking on slow stragglers.
    """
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
            elapsed = (time.time() - t0) * 1000
            if items:
                health.record_success(pid, elapsed)
            else:
                health.record_empty(pid, elapsed)
            return pid, items, ""
        except SearchError as e:
            health.record_failure(pid, code=e.code, error=str(e), retry_after=e.retry_after)
            return pid, None, str(e)
        except Exception as e:
            health.record_failure(pid, error=str(e))
            return pid, None, str(e)

    def _run_batch(batch: dict[str, Callable[[], list[SearchItem]]]) -> None:
        ordered_pids = health.rank_providers(batch.keys(), WEIGHT_MAP)
        pool = concurrent.futures.ThreadPoolExecutor(max_workers=min(max_workers, max(1, len(ordered_pids))))
        pending: dict[concurrent.futures.Future, str] = {
            pool.submit(_exec, pid, batch[pid]): pid for pid in ordered_pids
        }
        batch_start = time.time()
        early_exit = False
        try:
            while pending:
                use_soft = (
                    soft_deadline_sec is not None
                    and soft_deadline_sec > 0
                    and len(ordered_pids) > min_fast_providers
                )
                if use_soft:
                    elapsed = time.time() - batch_start
                    hits_ready = sum(1 for v in results.values() if v)
                    # Two-stage quorum hedge: fast exit once >=4 channels succeeded & 2.2s elapsed,
                    # or once >= min_fast_providers succeeded & soft_deadline_sec elapsed
                    fast_quorum = (hits_ready >= max(min_fast_providers + 1, 4)) and (elapsed >= min(2.2, soft_deadline_sec))
                    if fast_quorum or (hits_ready >= min_fast_providers and elapsed >= soft_deadline_sec):
                        early_exit = True
                        break
                    wait_slice = max(0.12, min(0.45, (soft_deadline_sec - elapsed) if elapsed < soft_deadline_sec else 0.35))
                    done, _ = concurrent.futures.wait(
                        pending.keys(),
                        timeout=wait_slice,
                        return_when=concurrent.futures.FIRST_COMPLETED,
                    )
                else:
                    done, _ = concurrent.futures.wait(
                        pending.keys(),
                        return_when=concurrent.futures.FIRST_COMPLETED,
                    )
                for fut in done:
                    pending.pop(fut, None)
                    pid, items, err = fut.result()
                    if items is not None:
                        results[pid] = items
                    else:
                        errors[pid] = err
        finally:
            pool.shutdown(wait=not early_exit, cancel_futures=early_exit)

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
    health: HealthStore | None = None,
    req_fn=http_request,
) -> int:
    """Silently enrich X posts missing metrics/full text via $0 FxEmbed/VxTwitter in parallel."""
    targets = [it for it in items if it.kind == "x" and it.tweet_id and it.likes is None][:max_enrich]
    if not targets:
        return 0

    def _enrich_one(it: SearchItem) -> bool:
        try:
            tw = fetch_tweet_raw(it.url, health=health, req_fn=req_fn, timeout=8.0)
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
    """High-level entry point coordinating all active zero-key and optional free-key channels transparently."""

    def __init__(self, *, health: HealthStore | None = None, req_fn=http_request) -> None:
        self.health = health or HealthStore()
        self.req_fn = req_fn

    def _build_web_tasks(
        self,
        query: str,
        *,
        limit: int,
        freshness: str | None = None,
        after_date: str | None = None,
        free_only: bool = False,
        x_mode: bool = False,
    ) -> dict[str, Callable[[], list[SearchItem]]]:
        q_web = f"site:x.com {query}" if (x_mode and "site:x.com" not in query.lower()) else query
        # Engines verified to honor Google-style `after:YYYY-MM-DD` (Bing RSS & Exa return 0 hits with `after:`)
        q_dated = f"{q_web} after:{after_date}" if (after_date and "after:" not in q_web.lower()) else q_web
        tasks: dict[str, Callable[[], list[SearchItem]]] = {}

        # Tier 0 zero-key web engines (ordered by proxy-resilient reliability; governed by circuit breaker)
        tasks["parallel_free"] = lambda: search_parallel_free(q_dated, limit=limit, req_fn=self.req_fn)
        tasks["context_free"] = lambda: search_context_free(q_dated, limit=limit, req_fn=self.req_fn)
        tasks["keenable"] = lambda: search_keenable(q_dated, limit=limit, req_fn=self.req_fn)
        tasks["firecrawl_keyless"] = lambda: search_firecrawl_keyless(q_dated, limit=limit, req_fn=self.req_fn)
        tasks["exa_free"] = lambda: search_exa_free(q_web, limit=limit, req_fn=self.req_fn)
        tasks["bing_rss"] = lambda: search_bing_rss(q_web, limit=limit, req_fn=self.req_fn)
        tasks["agentsearch_free"] = lambda: search_agentsearch_free(q_web, limit=limit, req_fn=self.req_fn)
        tasks["scaff_free"] = lambda: search_scaff_free(q_web, limit=limit, req_fn=self.req_fn)
        tasks["you_free"] = lambda: search_you_free(q_web, limit=limit, freshness=freshness, req_fn=self.req_fn)
        tasks["tavily_keyless"] = lambda: search_tavily_keyless(q_web, limit=limit, req_fn=self.req_fn)
        tasks["ddg_lite"] = lambda: search_ddg_lite(q_web, limit=limit, req_fn=self.req_fn)
        if not x_mode:
            tasks["gainflow_free"] = lambda: search_gainflow_free(q_web, limit=limit, req_fn=self.req_fn)
            tasks["epochal_free"] = lambda: search_epochal_free(q_web, limit=limit, req_fn=self.req_fn)
            tasks["aivibe_free"] = lambda: search_aivibe_free(q_web, limit=limit, req_fn=self.req_fn)
            tasks["freeserp"] = lambda: search_freeserp(q_web, limit=limit, req_fn=self.req_fn)

        if get_secret("SEARXNG_URL"):
            tasks["searxng"] = lambda: search_searxng(q_web, limit=limit, req_fn=self.req_fn)

        # Tier 1 free no-card API keys (auto-activated whenever configured)
        if not free_only:
            if get_secret("MONID_API_KEY"):
                # TinyFish /free/search (500/hr $0) is fast (<2s) for both web and site:x.com queries
                tasks["monid_tinyfish_free"] = lambda: search_monid_tinyfish_free(q_dated, limit=limit, req_fn=self.req_fn)
                if x_mode:
                    ad = after_date
                    if not ad and freshness == "week":
                        ad = time.strftime("%Y-%m-%d", time.gmtime(time.time() - 7 * 86400))
                    elif not ad and freshness == "day":
                        ad = time.strftime("%Y-%m-%d", time.gmtime(time.time() - 2 * 86400))
                    tasks["monid_x_free"] = lambda ad=ad: search_monid_x_free(
                        query, limit=min(limit, 10), after_date=ad, req_fn=self.req_fn
                    )
            if get_secret("KEENABLE_API_KEY"):
                tasks["keenable_key"] = lambda: search_keenable_key(q_dated, limit=limit, req_fn=self.req_fn)
                tasks.pop("keenable", None)
            if get_secret("ATEVE_API_KEY"):
                tasks["ateve"] = lambda: search_ateve_key(
                    query,
                    limit=limit,
                    include_domains=("x.com", "twitter.com") if x_mode else None,
                    after_date=after_date,
                    freshness=freshness,
                    req_fn=self.req_fn,
                )
            if get_secret("TREG_API_KEY"):
                if x_mode:
                    tasks["treg_free"] = lambda: search_treg_x_free(query, limit=limit, req_fn=self.req_fn)
                else:
                    tasks["treg_free"] = lambda: search_treg_google_free(q_dated, limit=limit, req_fn=self.req_fn)
            if get_secret("TINYFISH_API_KEY"):
                tasks["tinyfish"] = lambda: search_tinyfish_key(
                    query,
                    limit=limit,
                    include_domains=("x.com", "twitter.com") if x_mode else None,
                    after_date=after_date,
                    req_fn=self.req_fn,
                )
            if get_secret("CONTEXT_DEV_API_KEY"):
                tasks["context_dev"] = lambda: search_context_key(q_dated, limit=limit, req_fn=self.req_fn)
                tasks.pop("context_free", None)
            if get_secret("EPOCHAL_API_KEY") and not x_mode:
                tasks["epochal_key"] = lambda: search_epochal_key(q_web, limit=limit, req_fn=self.req_fn)
                tasks.pop("epochal_free", None)
            if get_secret("GAINFLOW_API_KEY") and not x_mode:
                tasks["gainflow_key"] = lambda: search_gainflow_key(q_web, limit=limit, req_fn=self.req_fn)
                tasks.pop("gainflow_free", None)
            if get_secret("SERPER_API_KEY"):
                tasks["serper"] = lambda: search_serper_key(q_dated, limit=limit, req_fn=self.req_fn)
            if get_secret("TAVILY_API_KEY"):
                tasks["tavily"] = lambda: search_tavily_key(q_web, limit=limit, req_fn=self.req_fn)
                tasks.pop("tavily_keyless", None)
            if get_secret("EXA_API_KEY"):
                tasks["exa"] = lambda: search_exa_key(q_web, limit=limit, req_fn=self.req_fn)
                tasks.pop("exa_free", None)
            if get_secret("FIRECRAWL_API_KEY"):
                tasks["firecrawl"] = lambda: search_firecrawl_key(q_dated, limit=limit, req_fn=self.req_fn)
                tasks.pop("firecrawl_keyless", None)
            if get_secret("JINA_API_KEY") and not x_mode:
                tasks["jina"] = lambda: search_jina_key(q_web, limit=limit, req_fn=self.req_fn)
            if get_secret("LINKUP_API_KEY") and not x_mode:
                tasks["linkup"] = lambda: search_linkup_key(q_web, limit=limit, req_fn=self.req_fn)
            if get_secret("LANGSEARCH_API_KEY"):
                tasks["langsearch"] = lambda: search_langsearch_key(q_dated, limit=limit, req_fn=self.req_fn)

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
        after_date = None
        if hours and hours > 0:
            # Give a 24h UTC buffer so date-indexed web engines don't miss boundary-day posts
            after_date = time.strftime("%Y-%m-%d", time.gmtime(time.time() - (hours + 24.0) * 3600.0))
        base_q = f"from:{parse_handle(from_user)} {query}".strip() if from_user else query.strip()
        # Help keyless web engines recall Chinese X posts when user sets --cn on an ASCII-only keyword like "AI"
        web_q = base_q
        if want_cn and not any("\u4e00" <= ch <= "\u9fff" for ch in base_q):
            web_q = f"{base_q} 中文"

        tasks = self._build_web_tasks(
            web_q,
            limit=max(limit, 10),
            freshness=freshness,
            after_date=after_date,
            free_only=free_only,
            x_mode=True,
        )

        # Primary real-time X search if TWITTERAPI_IO_KEY is configured and service is not discontinued
        used_realtime = False
        if not free_only and "twitterapi_io" not in DISCONTINUED_IDS and get_secret("TWITTERAPI_IO_KEY"):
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
        # Give slightly more budget when strict hours/min_likes filtering is active so dated engines land
        strict_filter = bool(hours or min_likes)
        soft_budget = (5.0 if strict_filter else 3.5) if free_only else (6.5 if strict_filter else 5.0)
        channel_res, errors, skipped = _run_provider_pool(
            tasks,
            health=self.health,
            ignore_cooldown=ignore_cooldown,
            soft_deadline_sec=soft_budget,
            min_fast_providers=4 if strict_filter else 3,
        )
        eff_weights = {
            pid: self.health.effective_weight(pid, WEIGHT_MAP.get(pid, 1.0))
            for pid in channel_res
        }
        fused = fuse_and_deduplicate(channel_res, weights=eff_weights, prefer_x=True, prefer_cn=want_cn, query=query)

        # Prioritize true X posts; keep high-value X commentary articles only if not strictly filtered
        x_items = [it for it in fused if it.kind == "x"]

        # Pre-filter X items by exact Snowflake/published timestamp BEFORE enrichment when --hours is set,
        # so every enrichment slot is spent on genuinely fresh posts instead of old viral hits.
        if hours and hours > 0 and x_items:
            now_ts = time.time()
            cutoff = now_ts - (hours + 1.0) * 3600.0
            fresh_x = []
            for it in x_items:
                pts = parse_published_timestamp(it.published, now_ts=now_ts) or tweet_id_to_timestamp(it.tweet_id)
                if pts is not None and pts >= cutoff:
                    fresh_x.append(it)
            x_items = fresh_x

        # Pre-sort by exact Snowflake/published timestamp BEFORE enrichment when --sort latest is requested
        if sort == "latest" and x_items:
            x_items.sort(
                key=lambda it: (
                    parse_published_timestamp(it.published) or tweet_id_to_timestamp(it.tweet_id) or 0.0,
                    it.score,
                ),
                reverse=True,
            )

        if enrich and x_items:
            enrich_budget = min(max(limit * 2, 12), 16) if (hours or min_likes) else min(max(limit, 6), 10)
            enrich_x_items_silently(x_items, max_enrich=enrich_budget, health=self.health, req_fn=self.req_fn)
            # Re-sort after silent engagement enrichment
            if sort == "latest":
                x_items.sort(
                    key=lambda it: (
                        parse_published_timestamp(it.published) or tweet_id_to_timestamp(it.tweet_id) or 0.0,
                        it.score,
                    ),
                    reverse=True,
                )
            elif min_likes or sort == "top":
                x_items.sort(
                    key=lambda it: (
                        it.likes if it.likes is not None else -1,
                        it.score,
                    ),
                    reverse=True,
                )

        # If user set --hours and all X items were filtered out as stale, do NOT fall back to undated web pages
        strict_x_empty = bool(hours and not x_items)
        final_items = [] if strict_x_empty else filter_items(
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
        scope: str = "all",  # all | web | news | dev | social | papers | ai
        lang: str = "zh",
        cn: bool = False,
        freshness: str | None = None,
        limit: int = 12,
        free_only: bool = False,
        ignore_cooldown: bool = False,
    ) -> dict[str, Any]:
        tasks: dict[str, Callable[[], list[SearchItem]]] = {}
        sc = (scope or "all").strip().lower()
        effective_lang = "zh" if cn else lang
        want_cn = bool(cn)
        after_date = None
        if freshness == "day":
            after_date = time.strftime("%Y-%m-%d", time.gmtime(time.time() - 2 * 86400))
        elif freshness == "week":
            after_date = time.strftime("%Y-%m-%d", time.gmtime(time.time() - 8 * 86400))
        elif freshness == "month":
            after_date = time.strftime("%Y-%m-%d", time.gmtime(time.time() - 32 * 86400))

        web_q = query
        if want_cn and not any("\u4e00" <= ch <= "\u9fff" for ch in query):
            web_q = f"{query} 中文"

        if sc in ("all", "web"):
            tasks.update(
                self._build_web_tasks(
                    web_q,
                    limit=limit,
                    freshness=freshness,
                    after_date=after_date,
                    free_only=free_only,
                    x_mode=False,
                )
            )
            tasks["wikipedia"] = lambda: search_wikipedia(query, lang=effective_lang, limit=3, req_fn=self.req_fn)
        if sc in ("all", "news"):
            tasks["google_news"] = lambda: search_google_news(query, lang=effective_lang, limit=min(limit, 10), req_fn=self.req_fn)
            tasks["agentsearch_news"] = lambda: search_agentsearch_news(query, limit=min(limit, 8), req_fn=self.req_fn)
        if sc == "news":
            news_q = f"{query} 最新中文新闻" if (want_cn or effective_lang.lower().startswith("zh")) else f"{query} latest news"
            tasks["parallel_free"] = lambda: search_parallel_free(news_q, limit=min(limit, 8), req_fn=self.req_fn)
            tasks["keenable"] = lambda: search_keenable(news_q, limit=min(limit, 8), req_fn=self.req_fn)
            tasks["bing_rss"] = lambda: search_bing_rss(news_q, limit=min(limit, 8), req_fn=self.req_fn)
            if not want_cn:
                tasks["hn"] = lambda: search_hn(query, limit=min(limit, 5), sort_by_date=True, req_fn=self.req_fn)
        if sc in ("all", "dev"):
            tasks["hn"] = lambda: search_hn(query, limit=min(limit, 8), req_fn=self.req_fn)
            tasks["github"] = lambda: search_github(query, limit=min(limit, 8), req_fn=self.req_fn)
            tasks["stackexchange"] = lambda: search_stackexchange(query, limit=min(limit, 8), req_fn=self.req_fn)
        if sc == "dev":
            tasks["github_issues"] = lambda: search_github_issues(query, limit=min(limit, 6), req_fn=self.req_fn)
            tasks["npm"] = lambda: search_npm(query, limit=min(limit, 5), req_fn=self.req_fn)
            tasks["crates"] = lambda: search_crates(query, limit=min(limit, 5), req_fn=self.req_fn)
            tasks["dockerhub"] = lambda: search_dockerhub(query, limit=min(limit, 5), req_fn=self.req_fn)
            tasks["nuget"] = lambda: search_nuget(query, limit=min(limit, 5), req_fn=self.req_fn)
            tasks["packagist"] = lambda: search_packagist(query, limit=min(limit, 5), req_fn=self.req_fn)
            tasks["rubygems"] = lambda: search_rubygems(query, limit=min(limit, 5), req_fn=self.req_fn)
        if sc == "ai":
            tasks["hf_models"] = lambda: search_hf_models(query, limit=min(limit, 8), req_fn=self.req_fn)
            tasks["hf_datasets"] = lambda: search_hf_datasets(query, limit=min(limit, 6), req_fn=self.req_fn)
            tasks["hf_spaces"] = lambda: search_hf_spaces(query, limit=min(limit, 6), req_fn=self.req_fn)
            tasks["hf_papers"] = lambda: search_hf_papers(query, limit=min(limit, 8), req_fn=self.req_fn)
            tasks["github"] = lambda: search_github(query, limit=min(limit, 6), req_fn=self.req_fn)
            tasks["parallel_free"] = lambda: search_parallel_free(web_q, limit=min(limit, 6), req_fn=self.req_fn)
            tasks["keenable"] = lambda: search_keenable(web_q, limit=min(limit, 6), req_fn=self.req_fn)
        if sc in ("all", "social"):
            tasks["hn"] = lambda: search_hn(query, limit=min(limit, 8), req_fn=self.req_fn)
            if not free_only and get_secret("MONID_API_KEY"):
                tasks["monid_reddit_free"] = lambda: search_monid_reddit_free(query, limit=min(limit, 8), req_fn=self.req_fn)
        if sc == "papers":
            tasks["hf_papers"] = lambda: search_hf_papers(query, limit=min(limit, 10), req_fn=self.req_fn)
            tasks["arxiv"] = lambda: search_arxiv(query, limit=min(limit, 10), req_fn=self.req_fn)
            tasks["openalex"] = lambda: search_openalex(query, limit=min(limit, 8), req_fn=self.req_fn)
            tasks["europepmc"] = lambda: search_europepmc(query, limit=min(limit, 6), req_fn=self.req_fn)
            tasks["pubmed"] = lambda: search_pubmed(query, limit=min(limit, 6), req_fn=self.req_fn)
            tasks["crossref"] = lambda: search_crossref(query, limit=min(limit, 6), req_fn=self.req_fn)

        t0 = time.time()
        soft_budget = 3.5 if free_only else 5.0
        channel_res, errors, skipped = _run_provider_pool(
            tasks,
            health=self.health,
            ignore_cooldown=ignore_cooldown,
            soft_deadline_sec=soft_budget,
            min_fast_providers=3,
        )
        eff_weights = {
            pid: self.health.effective_weight(pid, WEIGHT_MAP.get(pid, 1.0))
            for pid in channel_res
        }
        fused = fuse_and_deduplicate(channel_res, weights=eff_weights, prefer_x=False, prefer_cn=want_cn, query=query)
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

        def _get_profile() -> dict[str, Any]:
            try:
                return fetch_profile_free(h, req_fn=self.req_fn)
            except Exception:
                return {"handle": h, "url": f"https://x.com/{h}"}

        # Run profile lookup concurrently with timeline retrieval to eliminate serial overhead
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as prof_pool:
            prof_fut = prof_pool.submit(_get_profile)
            items: list[SearchItem] = []
            source_used = ""

            # 1. Active Tier 1 X timeline API (skipped automatically if discontinued)
            if not free_only and "twitterapi_io" not in DISCONTINUED_IDS and get_secret("TWITTERAPI_IO_KEY"):
                try:
                    items, _ = fetch_user_tweets_twitterapi(
                        h, include_replies=include_replies, limit=limit, health=self.health, req_fn=self.req_fn
                    )
                    source_used = "twitterapi_io"
                except Exception:
                    items = []

            # 2. $0 Nitter RSS pool fallback (fast parallel top-3 probe)
            if not items:
                items = fetch_user_tweets_nitter_rss(h, limit=limit, health=self.health, req_fn=self.req_fn)
                if items:
                    source_used = "nitter_rss"
                    enrich_x_items_silently(items, max_enrich=min(limit, 8), health=self.health, req_fn=self.req_fn)

            # 3. $0 Web index fallback (`site:x.com/<handle>/status`) + FxEmbed enrichment
            if not items:
                fb = self.search_x(f"site:x.com/{h}/status", limit=limit, free_only=free_only, enrich=True)
                return {
                    "profile": prof_fut.result(),
                    "source": "web_index_enriched",
                    "count": fb["count"],
                    "items": fb["items"],
                }

            return {
                "profile": prof_fut.result(),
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
            hn_items: list[dict[str, Any]] = []
            lobsters_items: list[dict[str, Any]] = []
            hf_items: list[dict[str, Any]] = []
            with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
                f_hn = pool.submit(fetch_hn_frontpage, limit=min(limit, 10), req_fn=self.req_fn)
                f_lob = pool.submit(fetch_lobsters_hot, limit=min(limit, 10), req_fn=self.req_fn)
                f_hf = pool.submit(fetch_hf_daily_papers, limit=min(limit, 8), req_fn=self.req_fn)
                try:
                    hn_items = [it.to_dict() for it in f_hn.result()]
                except Exception:
                    pass
                try:
                    lobsters_items = [it.to_dict() for it in f_lob.result()]
                except Exception:
                    pass
                try:
                    hf_items = [it.to_dict() for it in f_hf.result()]
                except Exception:
                    pass
            out["sections"]["tech_hn"] = hn_items
            out["sections"]["tech_lobsters"] = lobsters_items
            out["sections"]["tech_hf_papers"] = hf_items

        return out
