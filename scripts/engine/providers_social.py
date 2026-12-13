"""Cross-platform hot lists & vertical intelligence (Google News, NewsNow, HN, GitHub, arXiv, Wikipedia, Monid free social)."""

from __future__ import annotations

import json
import urllib.parse
import xml.etree.ElementTree as ET
from typing import Any

from .http_client import UA_BROWSER, UA_PY, http_request, sanitize_text
from .models import SearchError, SearchItem
from .providers_web import monid_run

NEWSNOW_SOURCES = ("weibo", "zhihu", "v2ex", "ithome", "douyin", "bilibili", "36kr")


def search_google_news(query: str, *, lang: str = "zh", limit: int = 10, req_fn=http_request, timeout: float = 12.0) -> list[SearchItem]:
    if lang.lower().startswith("zh"):
        hl, gl, ceid = "zh-CN", "CN", "CN:zh-Hans"
    else:
        hl, gl, ceid = "en-US", "US", "US:en"
    url = f"https://news.google.com/rss/search?q={urllib.parse.quote(query)}&hl={hl}&gl={gl}&ceid={ceid}"
    _, _, raw = req_fn(url, headers={"User-Agent": UA_BROWSER}, timeout=timeout)
    root = ET.fromstring(raw.decode("utf-8", "replace"))
    out: list[SearchItem] = []
    for elem in root.findall(".//item")[:limit]:
        title = sanitize_text(elem.findtext("title") or "")
        link = (elem.findtext("link") or "").strip()
        pub = sanitize_text(elem.findtext("pubDate") or "")
        src_el = elem.find("source")
        pub_src = sanitize_text(src_el.text) if src_el is not None and src_el.text else ""
        if link:
            out.append(
                SearchItem(
                    title=title,
                    url=link,
                    snippet=f"[{pub_src}] {title}" if pub_src else title,
                    source="google_news",
                    sources=["google_news"],
                    published=pub,
                    kind="news",
                )
            )
    return out


def fetch_hn_frontpage(*, limit: int = 10, req_fn=http_request, timeout: float = 10.0) -> list[SearchItem]:
    """Fetch current Hacker News front-page stories via official Algolia API ($0)."""
    url = f"https://hn.algolia.com/api/v1/search?tags=front_page&hitsPerPage={max(1, min(limit, 30))}"
    _, _, raw = req_fn(url, headers={"User-Agent": UA_PY}, timeout=timeout)
    data = json.loads(raw.decode("utf-8", "replace"))
    out: list[SearchItem] = []
    for h in (data.get("hits") or [])[:limit]:
        oid = h.get("objectID") or ""
        link = h.get("url") or f"https://news.ycombinator.com/item?id={oid}"
        pts = h.get("points") or 0
        cmts = h.get("num_comments") or 0
        out.append(
            SearchItem(
                title=sanitize_text(h.get("title") or ""),
                url=link,
                snippet=f"HN points={pts}, comments={cmts} | https://news.ycombinator.com/item?id={oid}",
                source="hn",
                sources=["hn"],
                published=str(h.get("created_at") or ""),
                kind="social",
            )
        )
    return out


def search_hn(query: str, *, limit: int = 8, req_fn=http_request, timeout: float = 10.0) -> list[SearchItem]:
    url = f"https://hn.algolia.com/api/v1/search_by_date?query={urllib.parse.quote(query)}&tags=story&hitsPerPage={max(1, min(limit, 30))}"
    _, _, raw = req_fn(url, headers={"User-Agent": UA_PY}, timeout=timeout)
    data = json.loads(raw.decode("utf-8", "replace"))
    out: list[SearchItem] = []
    for h in (data.get("hits") or [])[:limit]:
        oid = h.get("objectID") or ""
        link = h.get("url") or f"https://news.ycombinator.com/item?id={oid}"
        pts = h.get("points") or 0
        cmts = h.get("num_comments") or 0
        out.append(
            SearchItem(
                title=sanitize_text(h.get("title") or ""),
                url=link,
                snippet=f"HN points={pts}, comments={cmts} | https://news.ycombinator.com/item?id={oid}",
                source="hn",
                sources=["hn"],
                published=str(h.get("created_at") or ""),
                kind="social",
            )
        )
    return out


def search_github(query: str, *, limit: int = 8, req_fn=http_request, timeout: float = 12.0) -> list[SearchItem]:
    url = f"https://api.github.com/search/repositories?q={urllib.parse.quote(query)}&sort=stars&per_page={max(1, min(limit, 20))}"
    _, _, raw = req_fn(url, headers={"User-Agent": "open-x-search/1.0", "Accept": "application/vnd.github+json"}, timeout=timeout)
    data = json.loads(raw.decode("utf-8", "replace"))
    out: list[SearchItem] = []
    for r in (data.get("items") or [])[:limit]:
        stars = r.get("stargazers_count", 0)
        lang = r.get("language") or ""
        desc = sanitize_text(r.get("description") or "")
        out.append(
            SearchItem(
                title=f"{r.get('full_name')} (★{stars} {lang})".strip(),
                url=str(r.get("html_url") or ""),
                snippet=desc,
                source="github",
                sources=["github"],
                published=str(r.get("updated_at") or ""),
                kind="repo",
            )
        )
    return out


def search_arxiv(query: str, *, limit: int = 6, req_fn=http_request, timeout: float = 12.0) -> list[SearchItem]:
    url = (
        f"https://export.arxiv.org/api/query?search_query=all:{urllib.parse.quote(query)}"
        f"&start=0&max_results={max(1, min(limit, 20))}&sortBy=submittedDate&sortOrder=descending"
    )
    _, _, raw = req_fn(url, headers={"User-Agent": UA_PY}, timeout=timeout)
    root = ET.fromstring(raw.decode("utf-8", "replace"))
    ns = {"atom": "http://www.w3.org/2005/Atom"}
    out: list[SearchItem] = []
    for entry in root.findall("atom:entry", ns)[:limit]:
        title = sanitize_text((entry.findtext("atom:title", default="", namespaces=ns)).replace("\n", " ")).strip()
        summary = sanitize_text((entry.findtext("atom:summary", default="", namespaces=ns)).replace("\n", " ")).strip()
        link = (entry.findtext("atom:id", default="", namespaces=ns)).strip()
        pub = sanitize_text(entry.findtext("atom:published", default="", namespaces=ns))
        if link:
            out.append(SearchItem(title=title, url=link, snippet=summary[:360], source="arxiv", sources=["arxiv"], published=pub, kind="paper"))
    return out


def search_wikipedia(query: str, *, lang: str = "zh", limit: int = 5, req_fn=http_request, timeout: float = 10.0) -> list[SearchItem]:
    sub = "zh" if lang.lower().startswith("zh") else "en"
    url = f"https://{sub}.wikipedia.org/w/api.php?action=query&list=search&srsearch={urllib.parse.quote(query)}&srlimit={limit}&format=json"
    _, _, raw = req_fn(url, headers={"User-Agent": "open-x-search/1.0"}, timeout=timeout)
    data = json.loads(raw.decode("utf-8", "replace"))
    out: list[SearchItem] = []
    for h in ((data.get("query") or {}).get("search") or [])[:limit]:
        title = sanitize_text(h.get("title") or "")
        snip = sanitize_text(h.get("snippet") or "")
        snip = __import__("re").sub(r"<[^>]+>", "", snip)
        link = f"https://{sub}.wikipedia.org/wiki/{urllib.parse.quote(title.replace(' ', '_'))}"
        out.append(SearchItem(title=title, url=link, snippet=snip, source="wikipedia", sources=["wikipedia"], kind="web"))
    return out


def fetch_newsnow_hot(platform: str = "weibo", *, limit: int = 15, req_fn=http_request, timeout: float = 10.0) -> list[dict[str, Any]]:
    pid = (platform or "weibo").strip().lower()
    if pid not in NEWSNOW_SOURCES:
        raise SearchError(f"Unsupported hotlist platform {pid!r}. Allowed: {', '.join(NEWSNOW_SOURCES)}")
    url = f"https://newsnow.busiyi.world/api/s?id={pid}"
    _, _, raw = req_fn(url, headers={"User-Agent": UA_BROWSER, "Referer": "https://newsnow.busiyi.world/"}, timeout=timeout)
    data = json.loads(raw.decode("utf-8", "replace"))
    items = data.get("items") or []
    out: list[dict[str, Any]] = []
    for it in items[:limit]:
        if isinstance(it, dict) and it.get("title"):
            out.append({
                "name": sanitize_text(it["title"]),
                "url": str(it.get("url") or it.get("mobileUrl") or ""),
                "source": f"newsnow:{pid}",
            })
    return out


def search_monid_reddit_free(query: str, *, limit: int = 8, req_fn=http_request) -> list[SearchItem]:
    """Monid sft /free/reddit/search ($0/call)."""
    data = monid_run("sft", "/free/reddit/search", {"query": query[:300], "limit": max(1, min(limit, 10))}, req_fn=req_fn)
    posts = data.get("posts") or data.get("results") or []
    out: list[SearchItem] = []
    for p in posts[:limit]:
        if isinstance(p, dict) and (p.get("url") or p.get("permalink")):
            url = str(p.get("url") or f"https://www.reddit.com{p.get('permalink')}")
            out.append(
                SearchItem(
                    title=sanitize_text(p.get("title") or ""),
                    url=url,
                    snippet=sanitize_text(p.get("text") or p.get("selftext") or "")[:360],
                    source="monid_reddit_free",
                    sources=["monid_reddit_free"],
                    published=str(p.get("createdAt") or p.get("postedAt") or ""),
                    kind="social",
                )
            )
    return out


def fetch_monid_youtube_transcript_free(video_url: str, *, req_fn=http_request) -> dict[str, Any]:
    """Monid sft /free/youtube/transcript ($0/call)."""
    return monid_run("sft", "/free/youtube/transcript", {"url": video_url}, req_fn=req_fn)
