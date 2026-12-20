"""X / Twitter dedicated providers: FxEmbed, VxTwitter, Syndication, TwitterAPI.io, Nitter RSS, X Trends."""

from __future__ import annotations

import json
import re
import time
import urllib.parse
import xml.etree.ElementTree as ET
from typing import Any

from .config import get_secret
from .health import HealthStore
from .http_client import (
    UA_BROWSER,
    UA_CURL,
    UA_PY,
    http_request,
    parse_handle,
    parse_tweet_ref,
    sanitize_text,
)
from .models import ReadDocument, SearchError, SearchItem

FX_V1 = "https://api.fxtwitter.com"
FX_V2 = "https://api.fxtwitter.com/2"
VX_V1 = "https://api.vxtwitter.com"
SYND_URL = "https://cdn.syndication.twimg.com/tweet-result"
TWAPI_BASE = "https://api.twitterapi.io"

DEFAULT_TWAPI_MIN_INTERVAL = 5.2
MAX_TWAPI_QUERY_LEN = 512

WOEID_MAP: dict[str, int] = {
    "global": 1,
    "world": 1,
    "worldwide": 1,
    "us": 23424977,
    "usa": 23424977,
    "hk": 24865698,
    "hongkong": 24865698,
    "tw": 23424971,
    "taiwan": 23424971,
    "jp": 23424856,
    "japan": 23424856,
    "uk": 23424975,
    "sg": 23424948,
}

TRENDS24_REGION_SLUG: dict[str, str] = {
    "global": "",
    "world": "",
    "worldwide": "",
    "us": "united-states/",
    "usa": "united-states/",
    "jp": "japan/",
    "japan": "japan/",
    "uk": "united-kingdom/",
    "sg": "singapore/",
    "tw": "taiwan/",
    "hk": "hong-kong/",
}

NITTER_MIRRORS: tuple[str, ...] = (
    "nitter.tiekoetter.com",
    "nitter.privacyredirect.com",
    "nitter.poast.org",
    "nitter.space",
    "xcancel.com",
    "lightbrd.com",
)


def extract_article_text(article: dict[str, Any] | None) -> str:
    if not article or not isinstance(article, dict):
        return ""
    blocks = (article.get("content") or {}).get("blocks") or []
    title = sanitize_text(article.get("title") or "")
    parts = [f"# {title}"] if title else []
    for b in blocks:
        if isinstance(b, dict):
            txt = sanitize_text(b.get("text") or "").strip()
            if txt:
                btype = str(b.get("type") or "")
                if btype.startswith("header-"):
                    parts.append(f"## {txt}")
                elif btype == "blockquote":
                    parts.append(f"> {txt}")
                else:
                    parts.append(txt)
    return "\n\n".join(parts)


def _normalise_syndication(d: dict[str, Any]) -> dict[str, Any]:
    u = d.get("user") or {}
    return {
        "url": f"https://x.com/{u.get('screen_name')}/status/{d.get('id_str')}",
        "id": str(d.get("id_str") or ""),
        "text": sanitize_text(d.get("full_text") or d.get("text") or ""),
        "created_at": d.get("created_at") or "",
        "likes": d.get("favorite_count"),
        "retweets": d.get("retweet_count"),
        "replies": d.get("conversation_count"),
        "quotes": None,
        "bookmarks": None,
        "views": None,
        "author": {
            "name": sanitize_text(u.get("name")),
            "screen_name": sanitize_text(u.get("screen_name")),
            "followers": u.get("followers_count"),
        },
        "media": d.get("media") or {},
    }


def _extract_media_urls(media: Any) -> list[str]:
    urls: list[str] = []
    if isinstance(media, dict):
        for kind in ("videos", "photos", "all"):
            for item in (media.get(kind) or []):
                if isinstance(item, dict) and item.get("url"):
                    urls.append(str(item["url"]))
    elif isinstance(media, list):
        for item in media:
            if isinstance(item, dict):
                u = item.get("url") or item.get("media_url_https")
                if u:
                    urls.append(str(u))
    return list(dict.fromkeys(urls))


def _normalise_vxtwitter(d: dict[str, Any]) -> dict[str, Any]:
    """Normalize top-level api.vxtwitter.com JSON into FxEmbed-compatible dict."""
    screen_name = sanitize_text(d.get("user_screen_name") or "")
    tid = str(d.get("tweetID") or d.get("conversationID") or "")
    quote = None
    qrt = d.get("qrt")
    if isinstance(qrt, dict) and (qrt.get("text") or qrt.get("tweetID")):
        q_handle = sanitize_text(qrt.get("user_screen_name") or "")
        quote = {
            "author": {"screen_name": q_handle, "name": sanitize_text(qrt.get("user_name") or "")},
            "url": str(qrt.get("tweetURL") or (f"https://x.com/{q_handle or 'i'}/status/{qrt.get('tweetID')}" if qrt.get("tweetID") else "")),
            "text": sanitize_text(qrt.get("text") or ""),
        }
    media_urls = d.get("mediaURLs") or []
    media_list = [{"url": str(u)} for u in media_urls if u] if isinstance(media_urls, list) else []
    return {
        "url": str(d.get("tweetURL") or (f"https://x.com/{screen_name or 'i'}/status/{tid}" if tid else "")),
        "id": tid,
        "text": sanitize_text(d.get("text") or ""),
        "created_at": str(d.get("date") or ""),
        "likes": d.get("likes"),
        "retweets": d.get("retweets"),
        "replies": d.get("replies"),
        "quotes": None,
        "bookmarks": None,
        "views": d.get("views"),
        "author": {
            "name": sanitize_text(d.get("user_name") or ""),
            "screen_name": screen_name,
        },
        "media": media_list,
        "article": d.get("article"),
        "quote": quote,
    }


def fetch_tweet_raw(
    ref: str,
    *,
    health: HealthStore | None = None,
    req_fn=http_request,
    timeout: float = 14.0,
) -> dict[str, Any]:
    """Read one X post or X Article via $0 FxEmbed -> VxTwitter -> Twitter Syndication."""
    handle, tid = parse_tweet_ref(ref)
    source_urls = {
        "fxembed": f"{FX_V1}/{handle}/status/{tid}" if handle else f"{FX_V1}/i/status/{tid}",
        "vxtwitter": f"{VX_V1}/{handle}/status/{tid}" if handle else f"{VX_V1}/i/status/{tid}",
        "syndication": f"{SYND_URL}?id={tid}&lang=en&token=a",
    }
    base_order = ("fxembed", "vxtwitter", "syndication")
    base_weights = {"fxembed": 1.55, "vxtwitter": 1.20, "syndication": 0.45}
    ordered_names = health.rank_providers(base_order, base_weights) if health else list(base_order)

    errors: list[str] = []
    for name in ordered_names:
        url = source_urls[name]
        t0 = time.time()
        try:
            _, _, raw = req_fn(url, headers={"User-Agent": UA_CURL, "Accept": "*/*"}, timeout=timeout)
            data = json.loads(raw.decode("utf-8", "replace"))
            if name == "syndication":
                if data.get("__typename") == "Tweet":
                    norm = _normalise_syndication(data)
                    norm["_source"] = name
                    if health:
                        health.record_success(name, (time.time() - t0) * 1000)
                    return norm
            elif name == "vxtwitter":
                if isinstance(data.get("tweet"), dict):
                    tw = data["tweet"]
                    tw["_source"] = name
                    tw["text"] = sanitize_text(tw.get("text") or "")
                    if health:
                        health.record_success(name, (time.time() - t0) * 1000)
                    return tw
                if isinstance(data, dict) and (data.get("text") is not None or data.get("tweetID")):
                    norm = _normalise_vxtwitter(data)
                    norm["_source"] = name
                    if health:
                        health.record_success(name, (time.time() - t0) * 1000)
                    return norm
            else:
                tw = data.get("tweet")
                if isinstance(tw, dict):
                    tw["_source"] = name
                    tw["text"] = sanitize_text(tw.get("text") or "")
                    if health:
                        health.record_success(name, (time.time() - t0) * 1000)
                    return tw
            errors.append(f"{name}: empty payload")
        except SearchError as e:
            errors.append(f"{name}: {e}")
            # Do not poison mirror health on a single deleted/missing tweet (404)
            if health and e.code in (401, 403, 410, 429, 500, 502, 503, 504):
                health.record_failure(name, code=e.code, error=str(e), retry_after=e.retry_after)
        except Exception as e:
            errors.append(f"{name}: {e}")
    raise SearchError("Failed to read X post across all free mirrors: " + "; ".join(errors))


def read_x_post(
    ref: str,
    *,
    health: HealthStore | None = None,
    req_fn=http_request,
    timeout: float = 14.0,
) -> ReadDocument:
    tw = fetch_tweet_raw(ref, health=health, req_fn=req_fn, timeout=timeout)
    a = tw.get("author") or {}
    author = sanitize_text(a.get("screen_name") or "")
    author_name = sanitize_text(a.get("name") or "")
    text = sanitize_text(tw.get("text") or "").strip()
    article_md = extract_article_text(tw.get("article"))
    is_article = bool(article_md)
    title = sanitize_text((tw.get("article") or {}).get("title") or "") if is_article else f"@{author}: {text[:80]}"
    # Avoid duplicating bare x.com/i/article/... link above the article title
    if is_article and re.fullmatch(r"https?://(?:x|twitter)\.com/i/article/\d+\S*", text.strip(), re.I):
        full_content = article_md
    else:
        full_content = (text + ("\n\n" + article_md if article_md else "")).strip()

    quote = None
    if isinstance(tw.get("quote"), dict):
        q = tw["quote"]
        qa = q.get("author") or {}
        quote = {
            "author": sanitize_text(qa.get("screen_name") or ""),
            "url": q.get("url") or "",
            "text": sanitize_text(q.get("text") or ""),
        }

    metrics = {
        k: tw.get(k)
        for k in ("likes", "retweets", "replies", "quotes", "bookmarks", "views")
        if tw.get(k) is not None
    }
    return ReadDocument(
        url=str(tw.get("url") or f"https://x.com/{author or 'i'}/status/{tw.get('id')}"),
        title=title,
        content=full_content,
        source=str(tw.get("_source") or "fxembed"),
        kind="x_article" if is_article else "x",
        author=author,
        author_name=author_name,
        created_at=str(tw.get("created_at") or ""),
        metrics=metrics,
        media_urls=_extract_media_urls(tw.get("media")),
        quote=quote,
    )


def fetch_thread_free(ref: str, *, req_fn=http_request, timeout: float = 15.0) -> list[dict[str, Any]]:
    _, tid = parse_tweet_ref(ref)
    _, _, raw = req_fn(f"{FX_V2}/thread/{tid}", headers={"User-Agent": UA_CURL, "Accept": "*/*"}, timeout=timeout)
    data = json.loads(raw.decode("utf-8", "replace"))
    posts = data.get("thread") or []
    out: list[dict[str, Any]] = []
    for s in posts:
        if not isinstance(s, dict):
            continue
        a = s.get("author") or {}
        out.append({
            "id": str(s.get("id") or ""),
            "author": sanitize_text(a.get("screen_name") or ""),
            "author_name": sanitize_text(a.get("name") or ""),
            "created_at": s.get("created_at") or "",
            "text": sanitize_text(s.get("text") or ""),
            "likes": s.get("likes"),
            "reposts": s.get("reposts", s.get("retweets")),
            "replies": s.get("replies"),
            "views": s.get("views"),
        })
    return out


def fetch_replies_free(ref: str, *, count: int = 20, req_fn=http_request, timeout: float = 15.0) -> dict[str, Any]:
    _, tid = parse_tweet_ref(ref)
    _, _, raw = req_fn(f"{FX_V2}/conversation/{tid}", headers={"User-Agent": UA_CURL, "Accept": "*/*"}, timeout=timeout)
    data = json.loads(raw.decode("utf-8", "replace"))
    root = data.get("status") or {}
    replies = (data.get("replies") or [])[:count]
    clean_replies = []
    for r in replies:
        if not isinstance(r, dict):
            continue
        a = r.get("author") or {}
        clean_replies.append({
            "id": str(r.get("id") or ""),
            "author": sanitize_text(a.get("screen_name") or ""),
            "author_name": sanitize_text(a.get("name") or ""),
            "created_at": r.get("created_at") or "",
            "text": sanitize_text(r.get("text") or ""),
            "likes": r.get("likes"),
            "replies": r.get("replies"),
        })
    ra = root.get("author") or {}
    return {
        "root": {
            "id": str(root.get("id") or tid),
            "author": sanitize_text(ra.get("screen_name") or ""),
            "text": sanitize_text(root.get("text") or ""),
            "likes": root.get("likes"),
            "views": root.get("views"),
        },
        "replies": clean_replies,
    }


def fetch_profile_free(handle: str, *, req_fn=http_request, timeout: float = 12.0) -> dict[str, Any]:
    """Use FxEmbed v1 profile endpoint (far more reliable than v2)."""
    h = parse_handle(handle)
    _, _, raw = req_fn(f"{FX_V1}/{h}", headers={"User-Agent": UA_CURL, "Accept": "*/*"}, timeout=timeout)
    d = json.loads(raw.decode("utf-8", "replace"))
    u = d.get("user") or d
    return {
        "handle": sanitize_text(u.get("screen_name") or h),
        "name": sanitize_text(u.get("name") or ""),
        "id": str(u.get("id") or ""),
        "followers": u.get("followers"),
        "following": u.get("following"),
        "statuses": u.get("statuses", u.get("tweets")),
        "description": sanitize_text(u.get("description") or ""),
        "url": f"https://x.com/{h}",
    }


# -------------------- TwitterAPI.io --------------------


def build_x_advanced_query(
    query: str,
    *,
    lang: str | None = None,
    hours: float | None = None,
    min_likes: int | None = None,
    min_retweets: int | None = None,
    no_rt: bool = True,
    from_user: str | None = None,
    now_ts: float | None = None,
) -> str:
    base = (query or "").strip()
    if not base and not from_user:
        raise SearchError("Search query cannot be empty.")
    parts = [base] if base else []
    lower = base.lower()

    if from_user:
        h = parse_handle(from_user)
        if f"from:{h.lower()}" not in lower:
            parts.append(f"from:{h}")
    if lang and not re.search(r"\blang:[a-z\-]+\b", lower):
        parts.append(f"lang:{lang.strip().lower()}")
    if min_likes is not None and min_likes > 0 and "min_faves:" not in lower:
        parts.append(f"min_faves:{min_likes}")
    if min_retweets is not None and min_retweets > 0 and "min_retweets:" not in lower:
        parts.append(f"min_retweets:{min_retweets}")
    if hours is not None:
        if hours <= 0:
            raise SearchError("--hours must be > 0")
        if "since_time:" not in lower and "since:" not in lower:
            ts = int((now_ts if now_ts is not None else time.time()) - hours * 3600)
            parts.append(f"since_time:{ts}")
    if no_rt and "filter:retweets" not in lower and "include:nativeretweets" not in lower:
        parts.append("-filter:retweets")

    final_q = " ".join(parts).strip()
    if len(final_q) > MAX_TWAPI_QUERY_LEN:
        raise SearchError(f"Query length {len(final_q)} exceeds TwitterAPI.io limit ({MAX_TWAPI_QUERY_LEN}).")
    return final_q


def twapi_request(
    path: str,
    params: dict[str, Any] | None = None,
    *,
    api_key: str | None = None,
    health: HealthStore | None = None,
    min_interval: float = DEFAULT_TWAPI_MIN_INTERVAL,
    req_fn=http_request,
    sleep_fn=time.sleep,
) -> dict[str, Any]:
    key = (api_key if api_key is not None else get_secret("TWITTERAPI_IO_KEY")).strip()
    if not key:
        raise SearchError("TWITTERAPI_IO_KEY not configured.", code=401)

    qs = urllib.parse.urlencode({k: v for k, v in (params or {}).items() if v is not None and v != ""})
    url = f"{TWAPI_BASE}{path}" + (f"?{qs}" if qs else "")
    headers = {"X-API-Key": key, "Accept": "application/json", "User-Agent": UA_PY}

    if health and min_interval > 0:
        health.throttle("twitterapi_io", min_interval, sleep_fn=sleep_fn)

    for attempt in range(2):
        try:
            _, _, raw = req_fn(url, headers=headers, timeout=20.0, secrets=(key,))
            return json.loads(raw.decode("utf-8", "replace"))
        except SearchError as e:
            if e.code == 429 and attempt == 0:
                wait = min(max(e.retry_after or 5.5, 1.0), 12.0)
                sleep_fn(wait)
                continue
            raise
    raise SearchError("TwitterAPI.io rate limited after retry.", code=429)


def _normalise_twapi_item(tw: dict[str, Any]) -> SearchItem:
    author = tw.get("author") or {}
    handle = sanitize_text(author.get("userName") or author.get("screen_name") or "")
    author_name = sanitize_text(author.get("name") or "")
    tid = str(tw.get("id") or "")
    url = str(tw.get("url") or (f"https://x.com/{handle or 'i'}/status/{tid}" if tid else ""))
    text = sanitize_text(tw.get("text") or "")
    title = f"@{handle}: {text[:80]}" if handle else text[:80]
    return SearchItem(
        title=title,
        url=url,
        snippet=text,
        source="twitterapi_io",
        sources=["twitterapi_io"],
        published=str(tw.get("createdAt") or tw.get("created_at") or ""),
        kind="x",
        tweet_id=tid,
        author=handle,
        author_name=author_name,
        likes=tw.get("likeCount", tw.get("likes")),
        retweets=tw.get("retweetCount", tw.get("reposts")),
        replies=tw.get("replyCount", tw.get("replies")),
        bookmarks=tw.get("bookmarkCount", tw.get("bookmarks")),
        views=tw.get("viewCount", tw.get("views")),
    )


def search_twitterapi(
    query: str,
    *,
    lang: str | None = None,
    hours: float | None = None,
    min_likes: int | None = None,
    min_retweets: int | None = None,
    no_rt: bool = True,
    from_user: str | None = None,
    sort: str = "top",
    limit: int = 10,
    cursor: str = "",
    health: HealthStore | None = None,
    min_interval: float = DEFAULT_TWAPI_MIN_INTERVAL,
    req_fn=http_request,
) -> tuple[list[SearchItem], str]:
    q = build_x_advanced_query(
        query,
        lang=lang,
        hours=hours,
        min_likes=min_likes,
        min_retweets=min_retweets,
        no_rt=no_rt,
        from_user=from_user,
    )
    qtype = "Latest" if sort.lower() == "latest" else "Top"
    d = twapi_request(
        "/twitter/tweet/advanced_search",
        params={"query": q, "queryType": qtype, "cursor": cursor},
        health=health,
        min_interval=min_interval,
        req_fn=req_fn,
    )
    raw_list = d.get("tweets") or ((d.get("data") or {}).get("tweets") if isinstance(d.get("data"), dict) else []) or []
    items = [_normalise_twapi_item(t) for t in raw_list if isinstance(t, dict)][:limit]
    next_cursor = str(d.get("next_cursor") or "")
    return items, next_cursor


def fetch_user_tweets_twitterapi(
    handle: str,
    *,
    include_replies: bool = False,
    limit: int = 10,
    cursor: str = "",
    health: HealthStore | None = None,
    min_interval: float = DEFAULT_TWAPI_MIN_INTERVAL,
    req_fn=http_request,
) -> tuple[list[SearchItem], str]:
    h = parse_handle(handle)
    d = twapi_request(
        "/twitter/user/last_tweets",
        params={"userName": h, "includeReplies": "true" if include_replies else "false", "cursor": cursor},
        health=health,
        min_interval=min_interval,
        req_fn=req_fn,
    )
    raw_list = d.get("tweets") or ((d.get("data") or {}).get("tweets") if isinstance(d.get("data"), dict) else []) or []
    items = [_normalise_twapi_item(t) for t in raw_list if isinstance(t, dict)][:limit]
    return items, str(d.get("next_cursor") or "")


def fetch_twitterapi_balance(*, api_key: str | None = None, req_fn=http_request) -> dict[str, Any]:
    d = twapi_request("/oapi/my/info", api_key=api_key, min_interval=0.0, req_fn=req_fn)
    recharge = int(d.get("recharge_credits") or 0)
    bonus = int(d.get("total_bonus_credits") or d.get("bonus_credits") or 0)
    total = recharge + bonus
    return {
        "total_credits": total,
        "bonus_credits": bonus,
        "recharge_credits": recharge,
        "approx_tweets_remaining": total // 15,
    }


def fetch_x_trends_twitterapi(region: str = "global", count: int = 20, *, health: HealthStore | None = None, req_fn=http_request) -> list[dict[str, Any]]:
    raw = (region or "global").strip().lower()
    woeid = int(raw) if raw.isdigit() else WOEID_MAP.get(raw, 1)
    d = twapi_request("/twitter/trends", params={"woeid": woeid, "count": max(10, min(count, 50))}, health=health, req_fn=req_fn)
    trends = d.get("trends") or []
    out: list[dict[str, Any]] = []
    for t in trends[:count]:
        name = sanitize_text(t.get("name") or (t.get("trend") or {}).get("name") or "") if isinstance(t, dict) else sanitize_text(t)
        if name:
            out.append({"name": name, "source": "twitterapi_io", "region": raw})
    return out


# -------------------- Free Nitter RSS + Free X Trends --------------------


def fetch_user_tweets_nitter_rss(
    handle: str,
    *,
    limit: int = 10,
    health: HealthStore | None = None,
    req_fn=http_request,
    timeout: float = 4.5,
) -> list[SearchItem]:
    """Try top healthy Nitter mirrors in parallel for $0 RSS timeline (avoids sequential slow stalls)."""
    import concurrent.futures

    h = parse_handle(handle)
    if health:
        pid_map = {f"nitter:{host}": host for host in NITTER_MIRRORS}
        ranked_pids = health.rank_providers(pid_map.keys())
        mirrors = [pid_map[pid] for pid in ranked_pids if not health.should_skip(pid)]
    else:
        mirrors = list(NITTER_MIRRORS)

    if not mirrors:
        return []

    # Probe up to 3 top candidates in parallel (or sequentially if mocked/single)
    batch = mirrors[:3]

    def _probe_host(host: str) -> list[SearchItem]:
        pid = f"nitter:{host}"
        t0 = time.time()
        try:
            _, _, raw = req_fn(f"https://{host}/{h}/rss", headers={"User-Agent": UA_BROWSER}, timeout=timeout)
            text = raw.decode("utf-8", "replace")
            if "<rss" not in text.lower() or "<item>" not in text.lower():
                raise SearchError("Non-RSS response", code=503)
            root = ET.fromstring(text)
            items: list[SearchItem] = []
            for elem in root.findall(".//item")[:limit]:
                title = sanitize_text(elem.findtext("title") or "")
                link = (elem.findtext("link") or "").strip()
                pub = sanitize_text(elem.findtext("pubDate") or "")
                desc = re.sub(r"<[^>]+>", " ", elem.findtext("description") or "")
                desc = sanitize_text(re.sub(r"\s+", " ", desc)).strip()
                tid_m = re.search(r"/status/(\d{10,25})", link)
                tid = tid_m.group(1) if tid_m else ""
                x_url = f"https://x.com/{h}/status/{tid}" if tid else link
                items.append(
                    SearchItem(
                        title=title or f"@{h}: {desc[:80]}",
                        url=x_url,
                        snippet=desc or title,
                        source="nitter_rss",
                        sources=["nitter_rss"],
                        published=pub,
                        kind="x",
                        tweet_id=tid,
                        author=h,
                    )
                )
            if items:
                if health:
                    health.record_success(pid, (time.time() - t0) * 1000)
                return items
            raise SearchError("Empty RSS items", code=503)
        except SearchError as e:
            if health:
                health.record_failure(pid, code=e.code, error=str(e), retry_after=e.retry_after)
            return []
        except Exception as e:
            if health:
                health.record_failure(pid, error=str(e))
            return []

    if req_fn is not http_request:
        # Deterministic sequential path for unit tests with mock req_fn
        for host in mirrors:
            items = _probe_host(host)
            if items:
                return items
        return []

    pool = concurrent.futures.ThreadPoolExecutor(max_workers=len(batch))
    futs = [pool.submit(_probe_host, host) for host in batch]
    try:
        for fut in concurrent.futures.as_completed(futs, timeout=timeout + 1.0):
            items = fut.result()
            if items:
                return items
    except Exception:
        pass
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
    return []


def fetch_x_trends_free(region: str = "global", count: int = 20, *, req_fn=http_request, timeout: float = 12.0) -> list[dict[str, Any]]:
    """Fetch X trending topics via $0 Trends24 -> GetDayTrends."""
    slug = TRENDS24_REGION_SLUG.get((region or "global").strip().lower(), "")
    # 1. Trends24
    try:
        _, _, raw = req_fn(f"https://trends24.in/{slug}", headers={"User-Agent": UA_BROWSER}, timeout=timeout)
        html_str = raw.decode("utf-8", "replace")
        # First trend card list holds the latest hour
        names = re.findall(r'class="trend-link"[^>]*>([^<]+)<', html_str)
        seen: set[str] = set()
        out: list[dict[str, Any]] = []
        for n in names:
            clean = sanitize_text(n).strip()
            if clean and clean.lower() not in seen:
                seen.add(clean.lower())
                out.append({"name": clean, "source": "trends24", "region": region})
                if len(out) >= count:
                    break
        if out:
            return out
    except Exception:
        pass

    # 2. GetDayTrends fallback
    _, _, raw = req_fn(f"https://getdaytrends.com/{slug}", headers={"User-Agent": UA_BROWSER}, timeout=timeout)
    html_str = raw.decode("utf-8", "replace")
    names = re.findall(r'<a[^>]+href="/[^"]*trend/[^"]+"[^>]*>([^<]+)<', html_str)
    seen = set()
    out = []
    for n in names:
        clean = sanitize_text(n).strip()
        if clean and clean.lower() not in seen:
            seen.add(clean.lower())
            out.append({"name": clean, "source": "getdaytrends", "region": region})
            if len(out) >= count:
                break
    return out
