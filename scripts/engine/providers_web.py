"""Web & multi-engine search adapters: Tier 0 zero-key pool + Tier 1 free no-card API keys."""

from __future__ import annotations

import json
import re
import threading
import time
import urllib.parse
import xml.etree.ElementTree as ET
from typing import Any

from .config import get_secret
from .http_client import (
    UA_BROWSER,
    UA_CURL,
    UA_PY,
    http_request,
    parse_mcp_sse_json,
    sanitize_text,
    try_extract_tweet_id,
)
from .models import SearchError, SearchItem

PARALLEL_MCP_URL = "https://mcp.parallel.ai/mcp"
KEENABLE_PUBLIC_URL = "https://api.keenable.ai/v1/search/public"
KEENABLE_API_URL = "https://api.keenable.ai/v1/search"
KEENABLE_PUBLIC_FETCH_URL = "https://api.keenable.ai/v1/fetch/public"
KEENABLE_FETCH_URL = "https://api.keenable.ai/v1/fetch"
ATEVE_SEARCH_URL = "https://api.ateve.ai/v1/search"
ATEVE_FETCH_URL = "https://api.ateve.ai/v1/fetch"
EXA_MCP_URL = "https://mcp.exa.ai/mcp"
YOU_MCP_URL = "https://api.you.com/mcp/free"
TAVILY_API_URL = "https://api.tavily.com/search"
FIRECRAWL_MCP_URL = "https://mcp.firecrawl.dev/v2/mcp"
FIRECRAWL_API_URL = "https://api.firecrawl.dev/v1/search"
EXA_API_URL = "https://api.exa.ai/search"
SERPER_API_URL = "https://google.serper.dev/search"
LINKUP_API_URL = "https://api.linkup.so/v1/search"
LANGSEARCH_API_URL = "https://api.langsearch.com/v1/web-search"
TINYFISH_SEARCH_URL = "https://api.search.tinyfish.ai"
TINYFISH_FETCH_URL = "https://api.fetch.tinyfish.ai"
CONTEXT_SEARCH_URL = "https://api.context.dev/v1/search"
CONTEXT_SCRAPE_URL = "https://api.context.dev/v1/web/scrape"
EPOCHAL_SEARCH_URL = "https://api.epochal.com/v1/search"
EPOCHAL_FETCH_URL = "https://api.epochal.com/v1/fetch"
GAINFLOW_SEARCH_URL = "https://api.gainflow.ai/v1/search"
GAINFLOW_SCRAPE_URL = "https://api.gainflow.ai/v1/scrape"
SCAFF_SEARCH_URL = "https://search.scaff.dev/api/search"
AGENTSEARCH_MCP_URL = "https://relay.agentsearchhq.com/mcp"
AIVIBE_MCP_URL = "https://search.ai-vibe.org/gradio_api/mcp/"
TREG_CALL_BASE = "https://treg.to/call"
FREESERP_API_URL = "https://freeserp.ai/api.php"
MONID_API_BASE = "https://api.monid.ai"


_NOISE_URL_RE = re.compile(
    r"^https?://(?:www\.|mobile\.)?(?:x|twitter)\.com/i/(?:jf/onboarding|flow/login|redirect)\b",
    re.I,
)


def _is_noise_url(url: str) -> bool:
    return bool(_NOISE_URL_RE.match((url or "").strip()))


def _extract_firecrawl_rows(parsed: Any) -> list[dict[str, Any]]:
    """Support both Firecrawl v2 nested `data.{web,news}` dicts and legacy `data` list payloads."""
    if isinstance(parsed, list):
        return [r for r in parsed if isinstance(r, dict)]
    if not isinstance(parsed, dict):
        return []
    data = parsed.get("data")
    if isinstance(data, list):
        return [r for r in data if isinstance(r, dict)]
    if isinstance(data, dict):
        rows: list[dict[str, Any]] = []
        for key in ("web", "news", "results"):
            part = data.get(key)
            if isinstance(part, list):
                rows.extend(r for r in part if isinstance(r, dict))
        return rows
    results = parsed.get("results")
    if isinstance(results, list):
        return [r for r in results if isinstance(r, dict)]
    return []


_X_CHROME_NOISE_RE = re.compile(
    r"(?:\[\s*(?:Log\s*in|Sign\s*up)\s*\]\([^)]+\)\s*)+",
    re.I,
)


def _clean_x_snippet(text: str) -> str:
    cleaned = _X_CHROME_NOISE_RE.sub("", sanitize_text(text)).strip()
    return re.sub(r"\s+", " ", cleaned)


def _make_item(source: str, title: str, url: str, snippet: str = "", published: str = "") -> SearchItem:
    clean_url = (url or "").strip()
    parsed_x = try_extract_tweet_id(clean_url)
    if parsed_x:
        handle, tid = parsed_x
        return SearchItem(
            title=sanitize_text(title),
            url=f"https://x.com/{handle or 'i'}/status/{tid}",
            snippet=_clean_x_snippet(snippet)[:420],
            source=source,
            sources=[source],
            published=sanitize_text(published),
            kind="x",
            tweet_id=tid,
            author=handle or "",
        )
    return SearchItem(
        title=sanitize_text(title),
        url=clean_url,
        snippet=sanitize_text(snippet)[:420],
        source=source,
        sources=[source],
        published=sanitize_text(published),
        kind="web",
    )


# ==================== TIER 0: ZERO-KEY CHANNELS ====================


def search_parallel_free(query: str, *, limit: int = 10, req_fn=http_request, timeout: float = 15.0) -> list[SearchItem]:
    """Parallel hosted keyless MCP (web_search) — fast proxy-resilient EN/CN & site:x.com JSON search."""
    m_after = re.search(r"\bafter:(\d{4}-\d{2}-\d{2})\b", query, re.I)
    objective = (
        f"Recent results published on or after {m_after.group(1)}: {query[:240]}"
        if m_after
        else query[:300]
    )
    body = json.dumps({
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {
            "name": "web_search",
            "arguments": {
                "objective": objective,
                "search_queries": [query[:260]],
            },
        },
    }).encode("utf-8")
    _, _, raw = req_fn(
        PARALLEL_MCP_URL,
        method="POST",
        body=body,
        headers={
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "User-Agent": UA_PY,
        },
        timeout=timeout,
    )
    obj = parse_mcp_sse_json(raw.decode("utf-8", "replace"))
    res_obj = obj.get("result") or {}
    content = res_obj.get("content") or []
    txt_all = "\n".join(str(c.get("text") or "") for c in content if isinstance(c, dict)).strip()
    if res_obj.get("isError"):
        code = 429 if ("rate" in txt_all.lower() or "limit" in txt_all.lower()) else 503
        raise SearchError(txt_all[:180] or "Parallel MCP error", code=code)
    out: list[SearchItem] = []
    try:
        parsed = json.loads(txt_all) if txt_all else {}
    except json.JSONDecodeError:
        parsed = {}
    rows = parsed.get("results") or [] if isinstance(parsed, dict) else []
    for r in rows[:limit]:
        if not isinstance(r, dict):
            continue
        u = str(r.get("url") or "").strip()
        if not u or _is_noise_url(u):
            continue
        excerpts = r.get("excerpts") or []
        snip = " ".join(str(x).strip() for x in excerpts if x) if isinstance(excerpts, list) else str(excerpts or "")
        out.append(
            _make_item(
                "parallel_free",
                r.get("title") or "",
                u,
                snip,
                r.get("publish_date") or "",
            )
        )
    return out


def search_keenable(
    query: str,
    *,
    limit: int = 10,
    api_key: str = "",
    req_fn=http_request,
    timeout: float = 14.0,
) -> list[SearchItem]:
    """Keenable official JSON search API (keyless /v1/search/public or keyed /v1/search with native site & published_after)."""
    clean_q = (query or "").strip()
    payload: dict[str, Any] = {"max_results": max(1, min(limit, 20))}
    m_site = re.search(r"\bsite:([A-Za-z0-9._\-]+)\b", clean_q, re.I)
    if m_site:
        site_dom = m_site.group(1).lower()
        if site_dom == "twitter.com":
            site_dom = "x.com"
        stripped = re.sub(r"\bsite:[A-Za-z0-9._\-]+\b", "", clean_q, count=1, flags=re.I)
        stripped = re.sub(r"\s+", " ", stripped).strip()
        if stripped:
            clean_q = stripped
            payload["site"] = site_dom
    m_after = re.search(r"\bafter:(\d{4}-\d{2}-\d{2})\b", clean_q, re.I)
    if m_after:
        payload["published_after"] = m_after.group(1)
        stripped = re.sub(r"\bafter:\d{4}-\d{2}-\d{2}\b", "", clean_q, count=1, flags=re.I)
        stripped = re.sub(r"\s+", " ", stripped).strip()
        if stripped:
            clean_q = stripped
    payload["query"] = clean_q
    source = "keenable_key" if api_key else "keenable"
    url = KEENABLE_API_URL if api_key else KEENABLE_PUBLIC_URL
    headers = {
        "Content-Type": "application/json",
        "X-Keenable-Title": "open-x-search",
        "User-Agent": "open-x-search/1.4 (+https://github.com/whiteboxlab/open-x-search)",
        "Accept": "application/json",
    }
    secrets: tuple[str, ...] = ()
    if api_key:
        headers["X-API-Key"] = api_key
        secrets = (api_key,)
    _, _, raw = req_fn(
        url,
        method="POST",
        body=json.dumps(payload).encode("utf-8"),
        headers=headers,
        timeout=timeout,
        secrets=secrets,
    )
    data = json.loads(raw.decode("utf-8", "replace"))
    rows = data.get("results") or []
    out: list[SearchItem] = []
    for r in rows[:limit]:
        if not isinstance(r, dict) or not r.get("url") or _is_noise_url(str(r.get("url"))):
            continue
        out.append(
            _make_item(
                source,
                r.get("title") or "",
                r.get("url") or "",
                r.get("snippet") or r.get("description") or "",
                r.get("published_at") or r.get("published") or r.get("date") or "",
            )
        )
    return out


def search_keenable_key(query: str, *, limit: int = 10, req_fn=http_request, timeout: float = 14.0) -> list[SearchItem]:
    key = get_secret("KEENABLE_API_KEY")
    if not key:
        raise SearchError("KEENABLE_API_KEY not configured.", code=401)
    return search_keenable(query, limit=limit, api_key=key, req_fn=req_fn, timeout=timeout)


def search_exa_free(query: str, *, limit: int = 10, req_fn=http_request, timeout: float = 16.0) -> list[SearchItem]:
    """Exa anonymous hosted MCP (web_search_exa)."""
    body = json.dumps({
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {"name": "web_search_exa", "arguments": {"query": query, "numResults": max(1, min(limit, 20))}},
    }).encode("utf-8")
    _, _, raw = req_fn(
        EXA_MCP_URL,
        method="POST",
        body=body,
        headers={"Content-Type": "application/json", "Accept": "application/json, text/event-stream", "User-Agent": UA_PY},
        timeout=timeout,
    )
    obj = parse_mcp_sse_json(raw.decode("utf-8", "replace"))
    res_obj = obj.get("result") or {}
    content = res_obj.get("content") or []
    if res_obj.get("isError"):
        msg = " ".join(str(c.get("text") or "") for c in content if isinstance(c, dict)).strip()
        code = 429 if "rate" in msg.lower() else 503
        raise SearchError(msg or "Exa MCP error", code=code)
    out: list[SearchItem] = []
    for item in content:
        txt = item.get("text") if isinstance(item, dict) else ""
        if not txt:
            continue
        for blk in re.split(r"\n(?=Title:\s)", txt):
            tm = re.search(r"^Title:\s*(.+)$", blk, re.M)
            um = re.search(r"^URL:\s*(\S+)$", blk, re.M)
            dm = re.search(r"^Published Date:\s*(.+)$", blk, re.M)
            txm = re.search(r"^Text:\s*([\s\S]+)$", blk, re.M)
            if um and not _is_noise_url(um.group(1).strip()):
                out.append(
                    _make_item(
                        "exa_free",
                        tm.group(1).strip() if tm else "",
                        um.group(1).strip(),
                        (txm.group(1).strip() if txm else "")[:400],
                        dm.group(1).strip() if dm else "",
                    )
                )
    return out[:limit]


def search_bing_rss(query: str, *, limit: int = 10, req_fn=http_request, timeout: float = 12.0) -> list[SearchItem]:
    """Bing RSS search endpoint — zero captcha, fast, EN/CN + site:x.com."""
    url = f"https://www.bing.com/search?format=rss&q={urllib.parse.quote(query)}"
    _, _, raw = req_fn(url, headers={"User-Agent": UA_BROWSER, "Accept": "application/rss+xml, application/xml"}, timeout=timeout)
    text = raw.decode("utf-8", "replace")
    if "<item>" not in text:
        return []
    root = ET.fromstring(text)
    out: list[SearchItem] = []
    for elem in root.findall(".//item")[:limit]:
        title = elem.findtext("title") or ""
        link = (elem.findtext("link") or "").strip()
        desc = elem.findtext("description") or ""
        pub = elem.findtext("pubDate") or ""
        if link and not _is_noise_url(link):
            out.append(_make_item("bing_rss", title, link, desc, pub))
    return out


def search_ddg_lite(query: str, *, limit: int = 10, req_fn=http_request, timeout: float = 12.0) -> list[SearchItem]:
    """DuckDuckGo Lite POST endpoint (bypasses html.duckduckgo.com captcha)."""
    body = urllib.parse.urlencode({"q": query}).encode("utf-8")
    _, _, raw = req_fn(
        "https://lite.duckduckgo.com/lite/",
        method="POST",
        body=body,
        headers={
            "User-Agent": UA_BROWSER,
            "Content-Type": "application/x-www-form-urlencoded",
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
        },
        timeout=timeout,
    )
    html_str = raw.decode("utf-8", "replace")
    if "anomaly" in html_str.lower() or "captcha" in html_str.lower():
        raise SearchError("DDG Lite triggered bot challenge", code=429)
    # Extract result-link anchors and adjacent result-snippet cells
    anchors = re.findall(r'<a[^>]+class="[^"]*result-link[^"]*"[^>]+href="([^"]+)"[^>]*>([\s\S]*?)</a>', html_str, re.I)
    snippets = re.findall(r'class="[^"]*result-snippet[^"]*"[^>]*>([\s\S]*?)</td>', html_str, re.I)
    out: list[SearchItem] = []
    for idx, (href, raw_title) in enumerate(anchors[:limit]):
        link = sanitize_text(href).strip()
        # Unwrap DDG /l/?uddg= redirect if present
        if "uddg=" in link:
            qs = urllib.parse.parse_qs(urllib.parse.urlsplit(link).query)
            if qs.get("uddg"):
                link = qs["uddg"][0]
        if link.startswith("//"):
            link = "https:" + link
        if not link.startswith("http") or _is_noise_url(link):
            continue
        title = re.sub(r"<[^>]+>", "", raw_title).strip()
        snip = re.sub(r"<[^>]+>", "", snippets[idx]).strip() if idx < len(snippets) else ""
        out.append(_make_item("ddg_lite", title, link, snip))
    return out


def search_you_free(
    query: str,
    *,
    limit: int = 10,
    freshness: str | None = None,
    req_fn=http_request,
    timeout: float = 15.0,
) -> list[SearchItem]:
    """You.com keyless MCP (auto-cools down on shared IP rate limits, recovers automatically)."""
    args: dict[str, Any] = {"query": query, "count": max(1, min(limit, 30))}
    if freshness in ("day", "week", "month", "year"):
        args["freshness"] = freshness
    body = json.dumps({
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {"name": "you-search", "arguments": args},
    }).encode("utf-8")
    _, _, raw = req_fn(
        YOU_MCP_URL,
        method="POST",
        body=body,
        headers={"Content-Type": "application/json", "Accept": "application/json, text/event-stream", "User-Agent": UA_PY},
        timeout=timeout,
    )
    obj = parse_mcp_sse_json(raw.decode("utf-8", "replace"))
    res_obj = obj.get("result") or {}
    content = res_obj.get("content") or []
    if res_obj.get("isError"):
        msg = " ".join(str(c.get("text") or "") for c in content if isinstance(c, dict)).strip()
        code = 429 if "rate" in msg.lower() or "limit" in msg.lower() else 503
        raise SearchError(msg or "You.com MCP error", code=code)
    out: list[SearchItem] = []
    for item in content:
        txt = item.get("text") if isinstance(item, dict) else ""
        if not txt:
            continue
        try:
            parsed = json.loads(txt)
        except json.JSONDecodeError:
            parsed = None
        if isinstance(parsed, dict):
            web_hits = ((parsed.get("results") or {}).get("web")) or parsed.get("hits") or parsed.get("web") or []
            for h in web_hits[:limit]:
                if not isinstance(h, dict) or not h.get("url"):
                    continue
                snips = h.get("snippets") or []
                snippet = " ".join(str(s) for s in snips if s) if isinstance(snips, list) else str(h.get("description") or "")
                out.append(_make_item("you_free", h.get("title") or "", h["url"], snippet, h.get("page_age") or ""))
    return out[:limit]


def search_tavily_keyless(query: str, *, limit: int = 10, req_fn=http_request, timeout: float = 14.0) -> list[SearchItem]:
    """Tavily keyless mode (works great on clean residential IPs; enters cooldown automatically on 429)."""
    body = json.dumps({"query": query, "max_results": max(1, min(limit, 15)), "search_depth": "basic"}).encode("utf-8")
    _, _, raw = req_fn(
        TAVILY_API_URL,
        method="POST",
        body=body,
        headers={
            "Content-Type": "application/json",
            "X-Tavily-Access-Mode": "keyless",
            "User-Agent": UA_PY,
            "Accept": "application/json",
        },
        timeout=timeout,
    )
    data = json.loads(raw.decode("utf-8", "replace"))
    return [
        _make_item("tavily_keyless", r.get("title") or "", r.get("url") or "", r.get("content") or "", r.get("published_date") or "")
        for r in (data.get("results") or [])[:limit]
        if isinstance(r, dict) and r.get("url")
    ]


def search_firecrawl_keyless(query: str, *, limit: int = 8, req_fn=http_request, timeout: float = 15.0) -> list[SearchItem]:
    """Firecrawl keyless remote MCP (clean IP eligible; uses native includeDomains for site:x.com queries)."""
    fc_args: dict[str, Any] = {"query": query, "limit": max(1, min(limit, 10))}
    if re.search(r"\bsite:(?:x|twitter)\.com\b", query, re.I):
        clean_q = re.sub(r"\bsite:(?:x|twitter)\.com\b", "", query, flags=re.I)
        clean_q = re.sub(r"\s+", " ", clean_q).strip()
        if clean_q:
            fc_args["query"] = clean_q
            fc_args["includeDomains"] = ["x.com", "twitter.com"]
    body = json.dumps({
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {"name": "firecrawl_search", "arguments": fc_args},
    }).encode("utf-8")
    _, _, raw = req_fn(
        FIRECRAWL_MCP_URL,
        method="POST",
        body=body,
        headers={"Content-Type": "application/json", "Accept": "application/json, text/event-stream", "User-Agent": UA_PY},
        timeout=timeout,
    )
    obj = parse_mcp_sse_json(raw.decode("utf-8", "replace"))
    res_obj = obj.get("result") or {}
    content = res_obj.get("content") or []
    txt_all = "\n".join(str(c.get("text") or "") for c in content if isinstance(c, dict))
    if res_obj.get("isError") or "anonymous keyless access is unavailable" in txt_all.lower() or "rate limit" in txt_all.lower():
        raise SearchError(txt_all[:180] or "Firecrawl keyless unavailable", code=429)
    out: list[SearchItem] = []
    try:
        parsed = json.loads(txt_all)
        rows = _extract_firecrawl_rows(parsed)
        for r in rows[:limit]:
            u = str(r.get("url") or "").strip()
            if u and not _is_noise_url(u):
                out.append(
                    _make_item(
                        "firecrawl_keyless",
                        r.get("title") or "",
                        u,
                        r.get("description") or r.get("markdown") or r.get("snippet") or "",
                        r.get("publishedDate") or r.get("date") or "",
                    )
                )
    except json.JSONDecodeError:
        pass
    return out


def search_context_free(
    query: str,
    *,
    limit: int = 10,
    api_key: str = "",
    req_fn=http_request,
    timeout: float = 14.0,
) -> list[SearchItem]:
    """Context.dev REST search (works keyless out of the box, or with optional CONTEXT_DEV_API_KEY)."""
    source = "context_dev" if api_key else "context_free"
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json",
        "User-Agent": "open-x-search/1.3 (+https://github.com/whiteboxlab/open-x-search)",
    }
    secrets: tuple[str, ...] = ()
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
        secrets = (api_key,)
    body = json.dumps({"query": query[:500]}).encode("utf-8")
    _, _, raw = req_fn(CONTEXT_SEARCH_URL, method="POST", body=body, headers=headers, timeout=timeout, secrets=secrets)
    data = json.loads(raw.decode("utf-8", "replace"))
    err = data.get("error") if isinstance(data, dict) else None
    if err:
        msg = str(err)
        code = 429 if ("limit" in msg.lower() or "quota" in msg.lower()) else 503
        raise SearchError(msg[:180], code=code)
    rows = data.get("results") or [] if isinstance(data, dict) else []
    return [
        _make_item(
            source,
            r.get("title") or "",
            r.get("url") or "",
            r.get("description") or r.get("snippet") or "",
            r.get("published_at") or "",
        )
        for r in rows[:limit]
        if isinstance(r, dict) and r.get("url") and not _is_noise_url(str(r.get("url")))
    ]


def search_context_key(query: str, *, limit: int = 10, req_fn=http_request, timeout: float = 14.0) -> list[SearchItem]:
    key = get_secret("CONTEXT_DEV_API_KEY")
    if not key:
        raise SearchError("CONTEXT_DEV_API_KEY not configured.", code=401)
    return search_context_free(query, limit=limit, api_key=key, req_fn=req_fn, timeout=timeout)


def search_epochal_free(
    query: str,
    *,
    limit: int = 10,
    api_key: str = "",
    req_fn=http_request,
    timeout: float = 14.0,
) -> list[SearchItem]:
    """Epochal live web search REST API (`x-api-key: keyless` or optional EPOCHAL_API_KEY)."""
    source = "epochal_key" if api_key else "epochal_free"
    body = json.dumps({"query": query[:400], "num_results": max(1, min(limit, 10))}).encode("utf-8")
    _, _, raw = req_fn(
        EPOCHAL_SEARCH_URL,
        method="POST",
        body=body,
        headers={
            "x-api-key": api_key or "keyless",
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": "open-x-search/1.7 (+https://github.com/whiteboxlab/open-x-search)",
        },
        timeout=timeout,
        secrets=(api_key,) if api_key else (),
    )
    data = json.loads(raw.decode("utf-8", "replace"))
    rows = data.get("results") or [] if isinstance(data, dict) else []
    return [
        _make_item(
            source,
            r.get("title") or "",
            r.get("url") or "",
            r.get("snippet") or r.get("description") or "",
            r.get("published_at") or r.get("date") or "",
        )
        for r in rows[:limit]
        if isinstance(r, dict) and r.get("url") and not _is_noise_url(str(r.get("url")))
    ]


def search_epochal_key(query: str, *, limit: int = 10, req_fn=http_request, timeout: float = 14.0) -> list[SearchItem]:
    key = get_secret("EPOCHAL_API_KEY")
    if not key:
        raise SearchError("EPOCHAL_API_KEY not configured.", code=401)
    return search_epochal_free(query, limit=limit, api_key=key, req_fn=req_fn, timeout=timeout)


def search_gainflow_free(
    query: str,
    *,
    limit: int = 10,
    api_key: str = "",
    req_fn=http_request,
    timeout: float = 14.0,
) -> list[SearchItem]:
    """Gainflow REST web search (daily-resetting keyless trial or optional GAINFLOW_API_KEY)."""
    source = "gainflow_key" if api_key else "gainflow_free"
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json",
        "User-Agent": "open-x-search/1.7 (+https://github.com/whiteboxlab/open-x-search)",
    }
    secrets: tuple[str, ...] = ()
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
        secrets = (api_key,)
    body = json.dumps({"query": query[:400], "limit": max(1, min(limit, 10))}).encode("utf-8")
    _, _, raw = req_fn(GAINFLOW_SEARCH_URL, method="POST", body=body, headers=headers, timeout=timeout, secrets=secrets)
    data = json.loads(raw.decode("utf-8", "replace"))
    inner = data.get("data") if isinstance(data.get("data"), dict) else data
    rows = inner.get("results") or [] if isinstance(inner, dict) else []
    return [
        _make_item(
            source,
            r.get("title") or "",
            r.get("url") or "",
            r.get("snippet") or r.get("description") or "",
            r.get("published_at") or r.get("date") or "",
        )
        for r in rows[:limit]
        if isinstance(r, dict) and r.get("url") and not _is_noise_url(str(r.get("url")))
    ]


def search_gainflow_key(query: str, *, limit: int = 10, req_fn=http_request, timeout: float = 14.0) -> list[SearchItem]:
    key = get_secret("GAINFLOW_API_KEY")
    if not key:
        raise SearchError("GAINFLOW_API_KEY not configured.", code=401)
    return search_gainflow_free(query, limit=limit, api_key=key, req_fn=req_fn, timeout=timeout)


def search_scaff_free(query: str, *, limit: int = 10, req_fn=http_request, timeout: float = 14.0) -> list[SearchItem]:
    """Scaff Search keyless public JSON meta-search API."""
    url = f"{SCAFF_SEARCH_URL}?q={urllib.parse.quote(query[:400])}&num={max(1, min(limit, 15))}"
    _, _, raw = req_fn(
        url,
        headers={
            "User-Agent": "open-x-search/1.3 (+https://github.com/whiteboxlab/open-x-search)",
            "Accept": "application/json",
        },
        timeout=timeout,
    )
    data = json.loads(raw.decode("utf-8", "replace"))
    rows = data.get("results") or [] if isinstance(data, dict) else []
    return [
        _make_item(
            "scaff_free",
            r.get("title") or "",
            r.get("url") or "",
            r.get("snippet") or r.get("description") or "",
            r.get("published") or "",
        )
        for r in rows[:limit]
        if isinstance(r, dict) and r.get("url") and not _is_noise_url(str(r.get("url")))
    ]


def _call_agentsearch_tool(
    tool_name: str,
    query: str,
    *,
    source_id: str,
    kind_override: str = "",
    limit: int = 10,
    req_fn=http_request,
    timeout: float = 14.0,
) -> list[SearchItem]:
    """Call AgentSearch hosted keyless MCP (`agentsearch_web_search` or `agentsearch_news_search`)."""
    body = json.dumps({
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {
            "name": tool_name,
            "arguments": {"query": query[:400], "max_results": max(1, min(limit, 15))},
        },
    }).encode("utf-8")
    _, _, raw = req_fn(
        AGENTSEARCH_MCP_URL,
        method="POST",
        body=body,
        headers={
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "User-Agent": "open-x-search/1.5 (+https://github.com/whiteboxlab/open-x-search)",
        },
        timeout=timeout,
    )
    obj = parse_mcp_sse_json(raw.decode("utf-8", "replace"))
    res_obj = obj.get("result") or {}
    content = res_obj.get("content") or []
    txt_all = "\n".join(str(c.get("text") or "") for c in content if isinstance(c, dict)).strip()
    if res_obj.get("isError"):
        code = 429 if ("rate" in txt_all.lower() or "limit" in txt_all.lower() or "quota" in txt_all.lower()) else 503
        raise SearchError(txt_all[:180] or "AgentSearch MCP error", code=code)
    try:
        parsed = json.loads(txt_all) if txt_all else {}
    except json.JSONDecodeError:
        parsed = {}
    rows = parsed.get("results") or [] if isinstance(parsed, dict) else []
    out: list[SearchItem] = []
    for r in rows[:limit]:
        if not isinstance(r, dict):
            continue
        u = str(r.get("url") or "").strip()
        if not u or _is_noise_url(u):
            continue
        item = _make_item(
            source_id,
            r.get("title") or "",
            u,
            r.get("content") or r.get("snippet") or r.get("description") or "",
            r.get("published_date") or r.get("published") or "",
        )
        if kind_override and item.kind != "x":
            item.kind = kind_override
        out.append(item)
    return out


def search_agentsearch_free(query: str, *, limit: int = 10, req_fn=http_request, timeout: float = 14.0) -> list[SearchItem]:
    """AgentSearch keyless hosted MCP web & X search."""
    return _call_agentsearch_tool(
        "agentsearch_web_search",
        query,
        source_id="agentsearch_free",
        limit=limit,
        req_fn=req_fn,
        timeout=timeout,
    )


def search_agentsearch_news(query: str, *, limit: int = 8, req_fn=http_request, timeout: float = 14.0) -> list[SearchItem]:
    """AgentSearch keyless hosted MCP live EN/CN news search."""
    return _call_agentsearch_tool(
        "agentsearch_news_search",
        query,
        source_id="agentsearch_news",
        kind_override="news",
        limit=limit,
        req_fn=req_fn,
        timeout=timeout,
    )


_AIVIBE_SESSION_LOCK = threading.Lock()
_AIVIBE_SESSION_ID = ""


def _reset_aivibe_session() -> None:
    global _AIVIBE_SESSION_ID
    with _AIVIBE_SESSION_LOCK:
        _AIVIBE_SESSION_ID = ""


def call_aivibe_mcp(
    tool_name: str,
    arguments: dict[str, Any],
    *,
    req_fn=http_request,
    timeout: float = 14.0,
) -> dict[str, Any]:
    """Call public Streamable-HTTP MCP at search.ai-vibe.org with cached Mcp-Session-Id & auto-reinit."""
    global _AIVIBE_SESSION_ID
    base_hdrs = {
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
        "User-Agent": "open-x-search/1.6 (+https://github.com/whiteboxlab/open-x-search)",
    }

    def _ensure_sid(force: bool = False) -> str:
        global _AIVIBE_SESSION_ID
        # Never leak cached session across mocked unit tests
        use_cache = req_fn is http_request
        if use_cache and not force:
            with _AIVIBE_SESSION_LOCK:
                if _AIVIBE_SESSION_ID:
                    return _AIVIBE_SESSION_ID
        init_body = json.dumps({
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "open-x-search", "version": "1.6"},
            },
        }).encode("utf-8")
        _, resp_hdrs, _ = req_fn(AIVIBE_MCP_URL, method="POST", body=init_body, headers=base_hdrs, timeout=min(timeout, 10.0))
        sid = (resp_hdrs or {}).get("mcp-session-id") or ""
        if use_cache and sid:
            with _AIVIBE_SESSION_LOCK:
                _AIVIBE_SESSION_ID = sid
        return sid

    call_body = json.dumps({
        "jsonrpc": "2.0",
        "id": 2,
        "method": "tools/call",
        "params": {"name": tool_name, "arguments": arguments},
    }).encode("utf-8")

    for attempt in range(2):
        sid = _ensure_sid(force=attempt > 0)
        hdrs = dict(base_hdrs)
        if sid:
            hdrs["Mcp-Session-Id"] = sid
        try:
            _, _, raw = req_fn(AIVIBE_MCP_URL, method="POST", body=call_body, headers=hdrs, timeout=timeout)
            obj = parse_mcp_sse_json(raw.decode("utf-8", "replace"))
            res = obj.get("result") or {}
            content = res.get("content") or []
            txt = "\n".join(str(c.get("text") or "") for c in content if isinstance(c, dict)).strip()
            if res.get("isError"):
                code = 429 if ("rate" in txt.lower() or "limit" in txt.lower()) else 503
                raise SearchError(txt[:180] or "AI-Vibe MCP error", code=code)
            return json.loads(txt) if txt.startswith("{") else {"raw_text": txt}
        except SearchError as e:
            if attempt == 0 and e.code in (400, 404) and ("session" in str(e).lower() or e.code == 400):
                _reset_aivibe_session()
                continue
            raise
    raise SearchError("AI-Vibe MCP session handshake failed", code=503)


def search_aivibe_free(query: str, *, limit: int = 10, req_fn=http_request, timeout: float = 14.0) -> list[SearchItem]:
    """Public hosted multi-engine keyless MCP web search (`search.ai-vibe.org`)."""
    data = call_aivibe_mcp(
        "search",
        {"query": query[:400], "max_results": max(1, min(limit, 15)), "format": "json"},
        req_fn=req_fn,
        timeout=timeout,
    )
    rows = data.get("results") or [] if isinstance(data, dict) else []
    return [
        _make_item(
            "aivibe_free",
            r.get("title") or "",
            r.get("url") or "",
            r.get("snippet") or r.get("description") or r.get("content") or "",
            r.get("published") or r.get("published_at") or r.get("date") or "",
        )
        for r in rows[:limit]
        if isinstance(r, dict) and r.get("url") and not _is_noise_url(str(r.get("url")))
    ]


def treg_call_free(
    endpoint_id: str,
    payload: dict[str, Any],
    *,
    api_key: str | None = None,
    req_fn=http_request,
    timeout: float = 16.0,
) -> dict[str, Any]:
    """Call a Treg `:free` endpoint via X-Treg-Token (enforces `:free` suffix so user balance is never billed)."""
    key = (api_key if api_key is not None else get_secret("TREG_API_KEY")).strip()
    if not key:
        raise SearchError("TREG_API_KEY not configured.", code=401)
    eid = endpoint_id.strip()
    if not eid.endswith(":free"):
        eid = f"{eid}:free"
    _, _, raw = req_fn(
        f"{TREG_CALL_BASE}/{eid}",
        method="POST",
        body=json.dumps(payload).encode("utf-8"),
        headers={
            "X-Treg-Token": key,
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": "open-x-search/1.6 (+https://github.com/whiteboxlab/open-x-search)",
        },
        timeout=timeout,
        secrets=(key,),
    )
    data = json.loads(raw.decode("utf-8", "replace"))
    return data if isinstance(data, dict) else {"results": data if isinstance(data, list) else []}


def _extract_treg_rows(data: dict[str, Any]) -> list[dict[str, Any]]:
    for key in ("posts", "tweets", "results", "organic_results", "organic", "items"):
        val = data.get(key)
        if isinstance(val, list):
            return [r for r in val if isinstance(r, dict)]
    inner = data.get("data")
    if isinstance(inner, list):
        return [r for r in inner if isinstance(r, dict)]
    if isinstance(inner, dict):
        return _extract_treg_rows(inner)
    return []


def search_treg_x_free(query: str, *, limit: int = 10, req_fn=http_request, timeout: float = 16.0) -> list[SearchItem]:
    """Treg `treg.x.search.posts:free` ($0/call within 10k/mo free no-card tier)."""
    clean_q = re.sub(r"\bsite:(?:x|twitter)\.com\b", "", query or "", flags=re.I)
    clean_q = re.sub(r"\s+", " ", clean_q).strip() or (query or "").strip()
    data = treg_call_free("treg.x.search.posts:free", {"q": clean_q[:300]}, req_fn=req_fn, timeout=timeout)
    out: list[SearchItem] = []
    for r in _extract_treg_rows(data)[:limit]:
        url = str(r.get("url") or r.get("link") or "").strip()
        author_obj = r.get("author") if isinstance(r.get("author"), dict) else {}
        handle = sanitize_text(author_obj.get("userName") or author_obj.get("screen_name") or author_obj.get("handle") or r.get("username") or r.get("handle") or "")
        tid = str(r.get("id") or r.get("tweet_id") or r.get("id_str") or "").strip()
        if not url and tid:
            url = f"https://x.com/{handle or 'i'}/status/{tid}"
        if not url or _is_noise_url(url):
            continue
        text = sanitize_text(r.get("text") or r.get("full_text") or r.get("snippet") or r.get("description") or "")
        title = sanitize_text(r.get("title") or (f"@{handle}: {text[:80]}" if handle else text[:80]))
        item = _make_item(
            "treg_free",
            title,
            url,
            text,
            str(r.get("created_at") or r.get("createdAt") or r.get("postedAt") or r.get("date") or ""),
        )
        if handle and not item.author:
            item.author = handle
        for dst, src_keys in (
            ("likes", ("likes", "likeCount", "favorite_count")),
            ("retweets", ("retweets", "retweetCount", "reposts")),
            ("replies", ("replies", "replyCount", "comments")),
            ("views", ("views", "viewCount")),
        ):
            for sk in src_keys:
                if r.get(sk) is not None:
                    setattr(item, dst, r.get(sk))
                    break
        out.append(item)
    return out


def search_treg_google_free(query: str, *, limit: int = 10, req_fn=http_request, timeout: float = 16.0) -> list[SearchItem]:
    """Treg `treg.google.serp.organic:free` ($0/call within 10k/mo free no-card tier)."""
    data = treg_call_free("treg.google.serp.organic:free", {"q": (query or "").strip()[:400]}, req_fn=req_fn, timeout=timeout)
    out: list[SearchItem] = []
    for r in _extract_treg_rows(data)[:limit]:
        u = str(r.get("url") or r.get("link") or "").strip()
        if not u or _is_noise_url(u):
            continue
        out.append(
            _make_item(
                "treg_free",
                r.get("title") or "",
                u,
                r.get("snippet") or r.get("description") or "",
                r.get("date") or r.get("published_at") or "",
            )
        )
    return out


def search_freeserp(query: str, *, limit: int = 10, req_fn=http_request, timeout: float = 14.0) -> list[SearchItem]:
    """FreeSerp keyless unlimited 3.1B+ page web index JSON API."""
    url = f"{FREESERP_API_URL}?index=web&q={urllib.parse.quote(query[:400])}&size={max(1, min(limit, 20))}"
    _, _, raw = req_fn(
        url,
        headers={
            "User-Agent": "open-x-search/1.3 (+https://github.com/whiteboxlab/open-x-search)",
            "Accept": "application/json",
        },
        timeout=timeout,
    )
    data = json.loads(raw.decode("utf-8", "replace"))
    rows = data.get("results") or [] if isinstance(data, dict) else []
    return [
        _make_item(
            "freeserp",
            r.get("title") or "",
            r.get("url") or "",
            r.get("snippet") or r.get("description") or "",
            r.get("published_at") or "",
        )
        for r in rows[:limit]
        if isinstance(r, dict) and r.get("url") and not _is_noise_url(str(r.get("url")))
    ]


def search_searxng(query: str, *, limit: int = 10, req_fn=http_request, timeout: float = 12.0) -> list[SearchItem]:
    """Self-hosted or custom SEARXNG_URL JSON search."""
    base = get_secret("SEARXNG_URL").rstrip("/")
    if not base:
        raise SearchError("SEARXNG_URL not configured.", code=401)
    url = f"{base}/search?q={urllib.parse.quote(query)}&format=json"
    _, _, raw = req_fn(url, headers={"User-Agent": UA_BROWSER, "Accept": "application/json"}, timeout=timeout)
    data = json.loads(raw.decode("utf-8", "replace"))
    return [
        _make_item("searxng", r.get("title") or "", r.get("url") or "", r.get("content") or "", r.get("publishedDate") or "")
        for r in (data.get("results") or [])[:limit]
        if isinstance(r, dict) and r.get("url")
    ]


# ==================== TIER 1: FREE NO-CARD API KEY CHANNELS ====================


def monid_run(
    provider: str,
    endpoint: str,
    input_body: dict[str, Any],
    *,
    api_key: str | None = None,
    req_fn=http_request,
    timeout: float = 25.0,
    max_poll: int = 8,
    sleep_fn=time.sleep,
) -> dict[str, Any]:
    """Call Monid REST API directly (pure stdlib, no subprocess overhead)."""
    key = (api_key if api_key is not None else get_secret("MONID_API_KEY")).strip()
    if not key:
        raise SearchError("MONID_API_KEY not configured.", code=401)
    headers = {
        "Authorization": f"Bearer {key}",
        "Content-Type": "application/json",
        "Accept": "application/json",
        "User-Agent": UA_PY,
    }
    payload = json.dumps({"provider": provider, "endpoint": endpoint, "input": input_body}).encode("utf-8")
    _, _, raw = req_fn(f"{MONID_API_BASE}/v1/run", method="POST", body=payload, headers=headers, timeout=timeout, secrets=(key,))
    data = json.loads(raw.decode("utf-8", "replace"))
    status = str(data.get("status") or "").upper()
    if status == "COMPLETED" or "output" in data:
        return data.get("output") if isinstance(data.get("output"), dict) else data
    run_id = data.get("id") or data.get("runId") or data.get("run_id")
    if not run_id:
        return data
    for _ in range(max_poll):
        sleep_fn(1.8)
        _, _, praw = req_fn(f"{MONID_API_BASE}/v1/runs/{run_id}", headers=headers, timeout=timeout, secrets=(key,))
        pdata = json.loads(praw.decode("utf-8", "replace"))
        st = str(pdata.get("status") or "").upper()
        if st == "COMPLETED":
            return pdata.get("output") if isinstance(pdata.get("output"), dict) else pdata
        if st in ("FAILED", "ERROR", "CANCELLED"):
            raise SearchError(f"Monid run failed: {pdata.get('error') or st}", code=502)
    raise SearchError("Monid run timed out while polling.", code=504)


def search_monid_x_free(query: str, *, limit: int = 10, after_date: str | None = None, req_fn=http_request) -> list[SearchItem]:
    """Monid sft /free/x/search ($0/call, 200/day free) — Google-indexed X posts with full metrics."""
    # Strip X-only operators that cause sft/free/x/search to return 404
    clean_q = re.sub(r"\b(?:lang|min_faves|min_retweets|since_time|until_time|since|until|site):\S+", "", query, flags=re.I)
    clean_q = re.sub(r"-?filter:\S+", "", clean_q, flags=re.I)
    clean_q = re.sub(r"\s+", " ", clean_q).strip() or query.strip()
    if after_date and "after:" not in clean_q.lower():
        clean_q = f"{clean_q} after:{after_date}"
    out_data = monid_run("sft", "/free/x/search", {"query": clean_q[:300], "limit": max(1, min(limit, 10))}, req_fn=req_fn)
    posts = out_data.get("posts") or []
    items: list[SearchItem] = []
    for p in posts[:limit]:
        if not isinstance(p, dict) or not p.get("url"):
            continue
        a = p.get("author") or {}
        handle = sanitize_text(a.get("handle") or "")
        text = sanitize_text(p.get("text") or "")
        items.append(
            SearchItem(
                title=f"@{handle}: {text[:80]}" if handle else text[:80],
                url=str(p["url"]),
                snippet=text,
                source="monid_x_free",
                sources=["monid_x_free"],
                published=str(p.get("postedAt") or ""),
                kind="x",
                tweet_id=str(p.get("id") or ""),
                author=handle,
                author_name=sanitize_text(a.get("displayName") or ""),
                likes=p.get("likes"),
                retweets=p.get("reposts"),
                replies=p.get("comments"),
                views=p.get("views"),
            )
        )
    return items


def search_monid_tinyfish_free(query: str, *, limit: int = 10, req_fn=http_request) -> list[SearchItem]:
    """Monid tinyfish /free/search ($0/call, 500/hour free live web & site:x.com search)."""
    out_data = monid_run("tinyfish", "/free/search", {"queryParams": {"query": query[:400]}}, req_fn=req_fn)
    rows = out_data.get("results") or out_data.get("data") or (out_data if isinstance(out_data, list) else [])
    items: list[SearchItem] = []
    for r in rows[:limit]:
        if isinstance(r, dict) and r.get("url") and not _is_noise_url(str(r["url"])):
            items.append(
                _make_item(
                    "monid_tinyfish_free",
                    r.get("title") or "",
                    r["url"],
                    r.get("snippet") or r.get("description") or r.get("content") or "",
                    r.get("publishedDate") or r.get("date") or "",
                )
            )
    return items


def search_tavily_key(query: str, *, limit: int = 10, req_fn=http_request, timeout: float = 15.0) -> list[SearchItem]:
    key = get_secret("TAVILY_API_KEY")
    if not key:
        raise SearchError("TAVILY_API_KEY not configured.", code=401)
    body = json.dumps({"api_key": key, "query": query, "max_results": max(1, min(limit, 20)), "search_depth": "basic"}).encode("utf-8")
    _, _, raw = req_fn(
        TAVILY_API_URL,
        method="POST",
        body=body,
        headers={"Content-Type": "application/json", "User-Agent": UA_PY},
        timeout=timeout,
        secrets=(key,),
    )
    data = json.loads(raw.decode("utf-8", "replace"))
    return [
        _make_item("tavily", r.get("title") or "", r.get("url") or "", r.get("content") or "", r.get("published_date") or "")
        for r in (data.get("results") or [])[:limit]
        if isinstance(r, dict) and r.get("url")
    ]


def search_exa_key(query: str, *, limit: int = 10, req_fn=http_request, timeout: float = 15.0) -> list[SearchItem]:
    key = get_secret("EXA_API_KEY")
    if not key:
        raise SearchError("EXA_API_KEY not configured.", code=401)
    body = json.dumps({"query": query, "numResults": max(1, min(limit, 20)), "contents": {"highlights": True}}).encode("utf-8")
    _, _, raw = req_fn(
        EXA_API_URL,
        method="POST",
        body=body,
        headers={"Content-Type": "application/json", "x-api-key": key, "User-Agent": UA_PY},
        timeout=timeout,
        secrets=(key,),
    )
    data = json.loads(raw.decode("utf-8", "replace"))
    out: list[SearchItem] = []
    for r in (data.get("results") or [])[:limit]:
        if not isinstance(r, dict) or not r.get("url"):
            continue
        hl = r.get("highlights") or []
        snip = " ".join(hl) if isinstance(hl, list) and hl else (r.get("text") or "")
        out.append(_make_item("exa", r.get("title") or "", r["url"], snip, r.get("publishedDate") or ""))
    return out


def search_serper_key(query: str, *, limit: int = 10, req_fn=http_request, timeout: float = 12.0) -> list[SearchItem]:
    key = get_secret("SERPER_API_KEY")
    if not key:
        raise SearchError("SERPER_API_KEY not configured.", code=401)
    body = json.dumps({"q": query, "num": max(1, min(limit, 20))}).encode("utf-8")
    _, _, raw = req_fn(
        SERPER_API_URL,
        method="POST",
        body=body,
        headers={"Content-Type": "application/json", "X-API-KEY": key, "User-Agent": UA_PY},
        timeout=timeout,
        secrets=(key,),
    )
    data = json.loads(raw.decode("utf-8", "replace"))
    return [
        _make_item("serper", r.get("title") or "", r.get("link") or "", r.get("snippet") or "", r.get("date") or "")
        for r in (data.get("organic") or [])[:limit]
        if isinstance(r, dict) and r.get("link")
    ]


def search_firecrawl_key(query: str, *, limit: int = 10, req_fn=http_request, timeout: float = 18.0) -> list[SearchItem]:
    key = get_secret("FIRECRAWL_API_KEY")
    if not key:
        raise SearchError("FIRECRAWL_API_KEY not configured.", code=401)
    body = json.dumps({"query": query, "limit": max(1, min(limit, 15))}).encode("utf-8")
    _, _, raw = req_fn(
        FIRECRAWL_API_URL,
        method="POST",
        body=body,
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {key}", "User-Agent": UA_PY},
        timeout=timeout,
        secrets=(key,),
    )
    data = json.loads(raw.decode("utf-8", "replace"))
    rows = _extract_firecrawl_rows(data)
    return [
        _make_item("firecrawl", r.get("title") or "", r.get("url") or "", r.get("description") or r.get("markdown") or "")
        for r in rows[:limit]
        if r.get("url") and not _is_noise_url(str(r.get("url")))
    ]


def search_jina_key(query: str, *, limit: int = 10, req_fn=http_request, timeout: float = 16.0) -> list[SearchItem]:
    key = get_secret("JINA_API_KEY")
    if not key:
        raise SearchError("JINA_API_KEY not configured.", code=401)
    url = f"https://s.jina.ai/{urllib.parse.quote(query)}"
    _, _, raw = req_fn(
        url,
        headers={"Authorization": f"Bearer {key}", "Accept": "application/json", "User-Agent": UA_CURL},
        timeout=timeout,
        secrets=(key,),
    )
    data = json.loads(raw.decode("utf-8", "replace"))
    return [
        _make_item("jina", r.get("title") or "", r.get("url") or "", r.get("description") or r.get("content") or "")
        for r in (data.get("data") or [])[:limit]
        if isinstance(r, dict) and r.get("url")
    ]


def search_linkup_key(query: str, *, limit: int = 10, req_fn=http_request, timeout: float = 18.0) -> list[SearchItem]:
    key = get_secret("LINKUP_API_KEY")
    if not key:
        raise SearchError("LINKUP_API_KEY not configured.", code=401)
    body = json.dumps({"q": query, "depth": "standard", "outputType": "searchResults"}).encode("utf-8")
    _, _, raw = req_fn(
        LINKUP_API_URL,
        method="POST",
        body=body,
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {key}", "User-Agent": UA_PY},
        timeout=timeout,
        secrets=(key,),
    )
    data = json.loads(raw.decode("utf-8", "replace"))
    return [
        _make_item("linkup", r.get("name") or r.get("title") or "", r.get("url") or "", r.get("content") or "")
        for r in (data.get("results") or [])[:limit]
        if isinstance(r, dict) and r.get("url")
    ]


def search_langsearch_key(query: str, *, limit: int = 10, req_fn=http_request, timeout: float = 15.0) -> list[SearchItem]:
    """LangSearch official AI web search API (free daily no-card tier)."""
    key = get_secret("LANGSEARCH_API_KEY")
    if not key:
        raise SearchError("LANGSEARCH_API_KEY not configured.", code=401)
    body = json.dumps({"query": query, "summary": True, "count": max(1, min(limit, 10))}).encode("utf-8")
    _, _, raw = req_fn(
        LANGSEARCH_API_URL,
        method="POST",
        body=body,
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {key}", "User-Agent": UA_PY},
        timeout=timeout,
        secrets=(key,),
    )
    data = json.loads(raw.decode("utf-8", "replace"))
    web_pages = ((data.get("data") or {}).get("webPages") or {}).get("value") or []
    return [
        _make_item(
            "langsearch",
            r.get("name") or r.get("title") or "",
            r.get("url") or "",
            r.get("summary") or r.get("snippet") or "",
            r.get("datePublished") or "",
        )
        for r in web_pages[:limit]
        if isinstance(r, dict) and r.get("url") and not _is_noise_url(str(r.get("url")))
    ]


def search_tinyfish_key(
    query: str,
    *,
    limit: int = 10,
    include_domains: tuple[str, ...] | None = None,
    after_date: str | None = None,
    lang: str = "",
    domain_type: str = "web",
    req_fn=http_request,
    timeout: float = 16.0,
) -> list[SearchItem]:
    """TinyFish direct TinySearch API (permanently free at $0 wallet, 30 req/min, no card)."""
    key = get_secret("TINYFISH_API_KEY")
    if not key:
        raise SearchError("TINYFISH_API_KEY not configured.", code=401)
    clean_q = query.strip()
    domains = list(include_domains or ())
    if not domains and re.search(r"\bsite:(?:x|twitter)\.com\b", clean_q, re.I):
        stripped = re.sub(r"\bsite:(?:x|twitter)\.com\b", "", clean_q, flags=re.I)
        stripped = re.sub(r"\s+", " ", stripped).strip()
        if stripped:
            clean_q = stripped
            domains = ["x.com", "twitter.com"]
    m_after = re.search(r"\bafter:(\d{4}-\d{2}-\d{2})\b", clean_q, re.I)
    eff_after = after_date
    if m_after:
        if not eff_after:
            eff_after = m_after.group(1)
        clean_q = re.sub(r"\bafter:\d{4}-\d{2}-\d{2}\b", "", clean_q, flags=re.I)
        clean_q = re.sub(r"\s+", " ", clean_q).strip() or query.strip()
    params: dict[str, str] = {"query": clean_q[:1800]}
    if domains:
        params["include_domains"] = ",".join(domains)
    if eff_after and domain_type != "research_paper":
        params["after_date"] = eff_after
    if lang:
        params["language"] = lang.split("-")[0].lower()
    if domain_type in ("web", "news", "research_paper") and domain_type != "web":
        params["domain_type"] = domain_type
    url = f"{TINYFISH_SEARCH_URL}?{urllib.parse.urlencode(params)}"
    _, _, raw = req_fn(
        url,
        headers={"X-API-Key": key, "Accept": "application/json", "User-Agent": UA_PY},
        timeout=timeout,
        secrets=(key,),
    )
    data = json.loads(raw.decode("utf-8", "replace"))
    rows = data.get("results") or []
    return [
        _make_item(
            "tinyfish",
            r.get("title") or "",
            r.get("url") or "",
            r.get("snippet") or r.get("description") or "",
            r.get("date") or "",
        )
        for r in rows[:limit]
        if isinstance(r, dict) and r.get("url") and not _is_noise_url(str(r.get("url")))
    ]


def search_ateve_key(
    query: str,
    *,
    limit: int = 10,
    include_domains: tuple[str, ...] | None = None,
    after_date: str | None = None,
    freshness: str | None = None,
    req_fn=http_request,
    timeout: float = 15.0,
) -> list[SearchItem]:
    """Ateve official AI search API (1,000 free searches/day, no credit card)."""
    key = get_secret("ATEVE_API_KEY")
    if not key:
        raise SearchError("ATEVE_API_KEY not configured.", code=401)
    clean_q = (query or "").strip()
    domains = list(include_domains or ())
    if not domains and re.search(r"\bsite:(?:x|twitter)\.com\b", clean_q, re.I):
        stripped = re.sub(r"\bsite:(?:x|twitter)\.com\b", "", clean_q, flags=re.I)
        stripped = re.sub(r"\s+", " ", stripped).strip()
        if stripped:
            clean_q = stripped
            domains = ["x.com", "twitter.com"]
    eff_after = after_date
    m_after = re.search(r"\bafter:(\d{4}-\d{2}-\d{2})\b", clean_q, re.I)
    if m_after:
        if not eff_after:
            eff_after = m_after.group(1)
        clean_q = re.sub(r"\bafter:\d{4}-\d{2}-\d{2}\b", "", clean_q, flags=re.I)
        clean_q = re.sub(r"\s+", " ", clean_q).strip() or query.strip()
    payload: dict[str, Any] = {"query": clean_q[:1800], "max_results": max(1, min(limit, 25))}
    if domains:
        payload["include_domains"] = domains
    if eff_after:
        payload["date_range"] = f"{eff_after}.."
    elif freshness in ("day", "week", "month", "year"):
        payload["date_range"] = freshness
    _, _, raw = req_fn(
        ATEVE_SEARCH_URL,
        method="POST",
        body=json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": "open-x-search/1.4 (+https://github.com/whiteboxlab/open-x-search)",
        },
        timeout=timeout,
        secrets=(key,),
    )
    data = json.loads(raw.decode("utf-8", "replace"))
    rows = data.get("results") or [] if isinstance(data, dict) else []
    return [
        _make_item(
            "ateve",
            r.get("title") or "",
            r.get("url") or "",
            r.get("snippet") or r.get("description") or "",
            r.get("published_at") or "",
        )
        for r in rows[:limit]
        if isinstance(r, dict) and r.get("url") and not _is_noise_url(str(r.get("url")))
    ]
