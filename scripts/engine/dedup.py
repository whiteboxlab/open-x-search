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
    "mx",
}
TWITTER_SNOWFLAKE_EPOCH_MS = 1288834974657


def tweet_id_to_timestamp(tweet_id: str) -> float | None:
    """Decode exact Unix creation timestamp from a 64-bit Twitter/X Snowflake ID in 0ms."""
    raw = (tweet_id or "").strip()
    if not raw.isdigit():
        return None
    val = int(raw)
    # Pre-Snowflake IDs (< ~2010-11, < 10^14) do not encode timestamps
    if val < 100_000_000_000_000:
        return None
    ms = (val >> 22) + TWITTER_SNOWFLAKE_EPOCH_MS
    ts = ms / 1000.0
    # Sanity bounds: between 2010-01-01 and 2045-01-01
    if 1262304000.0 <= ts <= 2366841600.0:
        return ts
    return None


def tweet_id_to_iso(tweet_id: str) -> str:
    ts = tweet_id_to_timestamp(tweet_id)
    if ts is None:
        return ""
    return datetime.fromtimestamp(ts, tz=timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


ARXIV_ID_RE = re.compile(
    r"(?:https?://)?(?:www\.)?(?:arxiv\.org/(?:abs|pdf|html)|huggingface\.co/papers)/(\d{4}\.\d{4,5})(?:v\d+)?(?:\.pdf)?(?:[/?#].*)?$",
    re.I,
)
WORD_TOKEN_RE = re.compile(r"[a-z0-9][a-z0-9_.\-]{1,}", re.I)
CJK_RUN_RE = re.compile(r"[\u4e00-\u9fff]{2,}")


def _extract_query_terms(query: str) -> list[str]:
    """Extract normalized EN words and CJK bigrams/phrases for lightweight relevance scoring."""
    raw = (query or "").strip().lower()
    if not raw:
        return []
    # Strip search operators like site:x.com, from:user, lang:zh
    cleaned = re.sub(r"\b[a-z_]+:\S+", " ", raw)
    terms: list[str] = []
    stop = {"the", "and", "for", "with", "from", "that", "this", "what", "how", "are", "was", "were", "site", "com"}
    for w in WORD_TOKEN_RE.findall(cleaned):
        if len(w) >= 2 and w not in stop:
            terms.append(w)
    for run in CJK_RUN_RE.findall(cleaned):
        terms.append(run)
        if len(run) > 2:
            for i in range(len(run) - 1):
                terms.append(run[i : i + 2])
    return list(dict.fromkeys(terms))[:16]


def _query_relevance_multiplier(item: SearchItem, terms: list[str]) -> float:
    if not terms:
        return 1.0
    title_l = (item.title or "").lower()
    body_l = f"{title_l} {(item.snippet or '').lower()} {(item.url or '').lower()}"
    title_hits = sum(1 for t in terms if t in title_l)
    body_hits = sum(1 for t in terms if t in body_l)
    if body_hits == 0:
        return 0.72
    cov = body_hits / len(terms)
    title_cov = title_hits / len(terms)
    return min(1.32, 0.90 + 0.24 * cov + 0.22 * title_cov)


def canonicalize_url(url: str) -> tuple[str, str]:
    """Return (canonical_url, dedup_key).

    Normalizes all X / Twitter / FxTwitter / VxTwitter / Nitter status URLs into a
    single canonical tweet key (`tweet:<id>`) and collapses arXiv + Hugging Face
    paper URLs into `arxiv:<id>` so cross-engine duplicates always merge cleanly.
    """
    raw = (url or "").strip()
    if not raw:
        return "", ""

    parsed_x = try_extract_tweet_id(raw)
    if parsed_x:
        handle, tid = parsed_x
        norm_url = f"https://x.com/{handle}/status/{tid}" if handle else f"https://x.com/i/status/{tid}"
        return norm_url, f"tweet:{tid}"

    m_arxiv = ARXIV_ID_RE.match(raw)
    if m_arxiv:
        aid = m_arxiv.group(1)
        return raw, f"arxiv:{aid}"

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
    # Preserve meaningful query params (e.g. YouTube ?v=xxx), drop tracking params (and X ?lang= locale dupes)
    q_pairs = urllib.parse.parse_qsl(p.query, keep_blank_values=False)
    drop = TRACKING_PARAMS | ({"lang", "hl", "gl"} if netloc == "x.com" else set())
    clean_q = [(k, v) for k, v in q_pairs if k.lower() not in drop]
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
    prefer_cn: bool = False,
    query: str = "",
) -> list[SearchItem]:
    """Deduplicate items across multiple engines and rank with weighted RRF + relevance + engagement."""
    w_map = weights or {}
    q_terms = _extract_query_terms(query)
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
                # Upgrade mirror/nitter URL to clean x.com URL and populate exact Snowflake timestamp if missing
                if key.startswith("tweet:"):
                    item.url = norm_url
                    item.kind = "x"
                    if not item.tweet_id:
                        item.tweet_id = key.split(":", 1)[1]
                    if not item.published and item.tweet_id:
                        item.published = tweet_id_to_iso(item.tweet_id)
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
        # Lightweight query-term relevance alignment (prevents off-topic high-star drift)
        if q_terms:
            base *= _query_relevance_multiplier(item, q_terms)
        # X-focused mode boosts genuine X posts and high-engagement posts
        if prefer_x and item.kind == "x":
            base *= 1.25
        # Explicit Chinese preference boosts CJK items without dropping zero-CN fallbacks completely
        if prefer_cn:
            blob = f"{item.title} {item.snippet}"
            base *= 1.38 if CJK_RE.search(blob) else 0.72
        if item.likes is not None and item.likes > 0:
            base += 0.008 * math.log10(item.likes + 1.0)
        if item.views is not None and item.views > 0:
            base += 0.003 * math.log10(item.views + 1.0)
        item.score = round(base, 5)
        ranked.append(item)

    ranked.sort(key=lambda x: x.score, reverse=True)
    return ranked


RELATIVE_AGE_RE = re.compile(
    r"^\s*(\d+)\s+(sec(?:ond)?s?|min(?:ute)?s?|hours?|hrs?|days?|weeks?|wks?|months?|mos?|years?|yrs?)\s+ago\s*$",
    re.I,
)


def parse_published_timestamp(published: str, *, now_ts: float | None = None) -> float | None:
    """Parse ISO-8601, Twitter RFC-2822, YYYY-MM-DD, or relative age strings ('2 days ago')."""
    raw = (published or "").strip()
    if not raw:
        return None
    low = raw.lower()
    now = now_ts if now_ts is not None else time.time()
    if low in ("just now", "today"):
        return now
    if low == "yesterday":
        return now - 86400.0
    m_rel = RELATIVE_AGE_RE.match(low)
    if m_rel:
        val = int(m_rel.group(1))
        unit = m_rel.group(2)
        if unit.startswith("sec"):
            return now - val
        if unit.startswith("min"):
            return now - val * 60
        if unit.startswith("h"):
            return now - val * 3600
        if unit.startswith("d"):
            return now - val * 86400
        if unit.startswith("w"):
            return now - val * 7 * 86400
        if unit.startswith("mo"):
            return now - val * 30 * 86400
        if unit.startswith("y"):
            return now - val * 365 * 86400
    # ISO-8601 or YYYY-MM-DD (e.g. 2026-12-08T17:05:19.000Z or 2026-12-19)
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
            pub_ts = parse_published_timestamp(it.published, now_ts=now)
            if pub_ts is None and it.tweet_id:
                pub_ts = tweet_id_to_timestamp(it.tweet_id)
            if pub_ts is not None:
                if pub_ts < cutoff:
                    continue
            elif x_only:
                # Never let undated non-Snowflake X stubs bypass an explicit --hours window
                continue
        out.append(it)
        if len(out) >= limit:
            break
    return out
