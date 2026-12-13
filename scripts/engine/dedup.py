"""URL canonicalization, cross-source deduplication, and Reciprocal Rank Fusion (RRF)."""

from __future__ import annotations

import email.utils
import math
import re
import time
import urllib.parse
from datetime import datetime, timezone
from typing import Iterable

from .http_client import try_extract_tweet_id
from .models import SearchItem

CJK_RE = re.compile(r"[\u4e00-\u9fff]")

TRACKING_PARAMS = {
    "utm_source",
    "utm_medium",
    "utm_campaign",
    "utm_term",
    "utm_content",
    "spm",
    "from",
    "s",
    "t",
    "ref",
    "ref_src",
    "ref_url",
    "fbclid",
    "gclid",
    "mc_cid",
    "mc_eid",
    "si",
}


def canonicalize_url(url: str) -> tuple[str, str]:
    """Return (canonical_url, dedup_key).

    Normalizes all X / Twitter / FxTwitter / VxTwitter / Nitter status URLs into a
    single canonical tweet key (`tweet:<id>`) so cross-engine duplicates always collapse.
    """
    raw = (url or "").strip()
    if not raw:
        return "", ""

    parsed_x = try_extract_tweet_id(raw)
    if parsed_x:
        handle, tid = parsed_x
        norm_url = f"https://x.com/{handle}/status/{tid}" if handle else f"https://x.com/i/status/{tid}"
        return norm_url, f"tweet:{tid}"

    p = urllib.parse.urlsplit(raw)
    scheme = (p.scheme or "https").lower()
    netloc = p.netloc.lower()
    if netloc.startswith("www."):
        netloc = netloc[4:]
    elif netloc.startswith("mobile."):
        netloc = netloc[7:]
    if netloc == "twitter.com":
        netloc = "x.com"

    path = p.path.rstrip("/") or ""
    # Preserve meaningful query params (e.g. YouTube ?v=xxx), drop tracking params
    q_pairs = urllib.parse.parse_qsl(p.query, keep_blank_values=False)
    clean_q = [(k, v) for k, v in q_pairs if k.lower() not in TRACKING_PARAMS]
    clean_q.sort()
    query = urllib.parse.urlencode(clean_q)
    norm_url = urllib.parse.urlunsplit((scheme, netloc, path, query, ""))
    dedup_key = f"{netloc}{path}" + (f"?{query}" if query else "")
    return norm_url, dedup_key


def _pick_better_text(a: str, b: str) -> str:
    sa, sb = (a or "").strip(), (b or "").strip()
    if not sa:
        return sb
    if not sb:
        return sa
    return sb if len(sb) > len(sa) * 1.15 else sa


def fuse_and_deduplicate(
    channel_results: dict[str, list[SearchItem]],
    *,
    weights: dict[str, float] | None = None,
    rrf_k: float = 30.0,
    prefer_x: bool = False,
) -> list[SearchItem]:
    """Deduplicate items across multiple engines and rank with weighted RRF + engagement bonus."""
    w_map = weights or {}
    merged: dict[str, SearchItem] = {}
    scores: dict[str, float] = {}

    for channel_id, items in channel_results.items():
        w = float(w_map.get(channel_id, 1.0))
        seen_in_channel: set[str] = set()
        for rank, item in enumerate(items, start=1):
            norm_url, key = canonicalize_url(item.url)
            if not key or key in seen_in_channel:
                continue
            seen_in_channel.add(key)

            rrf_add = w / (rrf_k + rank)
            scores[key] = scores.get(key, 0.0) + rrf_add

            if key not in merged:
                item.canonical_url = norm_url
                # Upgrade mirror/nitter URL to clean x.com URL
                if key.startswith("tweet:"):
                    item.url = norm_url
                    item.kind = "x"
                    if not item.tweet_id:
                        item.tweet_id = key.split(":", 1)[1]
                item.sources = [channel_id] if not item.sources else list(dict.fromkeys(item.sources + [channel_id]))
                if not item.source:
                    item.source = channel_id
                merged[key] = item
            else:
                existing = merged[key]
                if channel_id not in existing.sources:
                    existing.sources.append(channel_id)
                existing.title = _pick_better_text(existing.title, item.title)
                existing.snippet = _pick_better_text(existing.snippet, item.snippet)
                if not existing.published and item.published:
                    existing.published = item.published
                # Merge richer X metrics if available
                if item.author and (not existing.author or existing.author == "i"):
                    existing.author = item.author
                    if existing.tweet_id:
                        existing.url = f"https://x.com/{item.author}/status/{existing.tweet_id}"
                        existing.canonical_url = existing.url
                if item.author_name and not existing.author_name:
                    existing.author_name = item.author_name
                for metric in ("likes", "retweets", "replies", "bookmarks", "views"):
                    nv = getattr(item, metric)
                    ev = getattr(existing, metric)
                    if nv is not None and (ev is None or nv > ev):
                        setattr(existing, metric, nv)
                if item.is_article:
                    existing.is_article = True
                if item.media_urls:
                    existing.media_urls = list(dict.fromkeys(existing.media_urls + item.media_urls))

    ranked: list[SearchItem] = []
    for key, item in merged.items():
        base = scores[key]
        # Cross-source corroboration bonus
        if len(item.sources) >= 2:
            base *= 1.0 + 0.12 * min(len(item.sources) - 1, 3)
        # X-focused mode boosts genuine X posts and high-engagement posts
        if prefer_x and item.kind == "x":
            base *= 1.25
        if item.likes is not None and item.likes > 0:
            base += 0.008 * math.log10(item.likes + 1.0)
        if item.views is not None and item.views > 0:
            base += 0.003 * math.log10(item.views + 1.0)
        item.score = round(base, 5)
        ranked.append(item)

    ranked.sort(key=lambda x: x.score, reverse=True)
    return ranked


def parse_published_timestamp(published: str) -> float | None:
    """Parse ISO-8601 or Twitter RFC-2822 date strings into Unix epoch seconds."""
    raw = (published or "").strip()
    if not raw:
        return None
    # ISO-8601 (e.g. 2026-12-08T17:05:19.000Z or 2026-12-08T17:05:19)
    try:
        iso = raw[:-1] + "+00:00" if raw.endswith("Z") else raw
        dt = datetime.fromisoformat(iso)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.timestamp()
    except ValueError:
        pass
    # RFC-2822 / Twitter created_at (e.g. Fri Dec 11 16:58:00 +0000 2026)
    try:
        dt = email.utils.parsedate_to_datetime(raw)
        if dt is not None:
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.timestamp()
    except Exception:
        pass
    return None


def filter_items(
    items: Iterable[SearchItem],
    *,
    x_only: bool = False,
    min_likes: int | None = None,
    max_age_hours: float | None = None,
    require_cn: bool = False,
    limit: int = 10,
    now_ts: float | None = None,
) -> list[SearchItem]:
    now = now_ts if now_ts is not None else time.time()
    cutoff = (now - (max_age_hours + 1.0) * 3600.0) if (max_age_hours is not None and max_age_hours > 0) else None
    out: list[SearchItem] = []
    for it in items:
        if x_only and it.kind != "x":
            continue
        if min_likes is not None and min_likes > 0:
            if it.likes is None or it.likes < min_likes:
                continue
        if require_cn:
            blob = f"{it.title} {it.snippet}"
            if not CJK_RE.search(blob):
                continue
        if cutoff is not None:
            pub_ts = parse_published_timestamp(it.published)
            if pub_ts is not None and pub_ts < cutoff:
                continue
        out.append(it)
        if len(out) >= limit:
            break
    return out
