"""Universal zero-friction URL reader: auto-routes X posts/articles vs web pages with multi-mirror fallback."""

from __future__ import annotations

import json
import re
import time
from html.parser import HTMLParser

from .catalog import WEIGHT_MAP
from .config import get_secret
from .health import HealthStore
from .http_client import (
    UA_BROWSER,
    UA_CURL,
    UA_PY,
    http_request,
    is_safe_http_url,
    parse_mcp_sse_json,
    sanitize_text,
    try_extract_tweet_id,
)
from .models import ReadDocument, SearchError
from .providers_web import (
    ATEVE_FETCH_URL,
    CONTEXT_SCRAPE_URL,
    EPOCHAL_FETCH_URL,
    EXA_MCP_URL,
    FIRECRAWL_MCP_URL,
    GAINFLOW_SCRAPE_URL,
    KEENABLE_FETCH_URL,
    KEENABLE_PUBLIC_FETCH_URL,
    PARALLEL_MCP_URL,
    TINYFISH_FETCH_URL,
    YOU_MCP_URL,
    call_aivibe_mcp,
    monid_run,
    treg_call_free,
)
from .providers_x import read_x_post


class _SimpleHTMLTextExtractor(HTMLParser):
    """Stdlib-only fallback extractor stripping scripts, styles, navs, and footers."""

    SKIP_TAGS = {"script", "style", "noscript", "svg", "nav", "footer", "aside", "iframe"}
    BLOCK_TAGS = {"p", "div", "article", "section", "h1", "h2", "h3", "h4", "li", "br", "tr", "blockquote", "pre"}

    def __init__(self) -> None:
        super().__init__()
        self._skip_depth = 0
        self._in_title = False
        self.title_parts: list[str] = []
        self.chunks: list[str] = []

    def handle_starttag(self, tag: str, attrs) -> None:
        t = tag.lower()
        if t in self.SKIP_TAGS:
            self._skip_depth += 1
        elif t == "title":
            self._in_title = True
        elif self._skip_depth == 0 and t in self.BLOCK_TAGS:
            self.chunks.append("\n")

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in self.SKIP_TAGS and self._skip_depth > 0:
            self._skip_depth -= 1
        elif t == "title":
            self._in_title = False
        elif self._skip_depth == 0 and t in self.BLOCK_TAGS:
            self.chunks.append("\n")

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self.title_parts.append(data)
        elif self._skip_depth == 0:
            self.chunks.append(data)

    def result(self) -> tuple[str, str]:
        title = sanitize_text("".join(self.title_parts)).strip()
        text = sanitize_text("".join(self.chunks))
        lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in text.splitlines()]
        cleaned = "\n".join(ln for ln in lines if ln)
        return title, re.sub(r"\n{3,}", "\n\n", cleaned)


_BOT_WALL_PHRASES = (
    "just a moment...",
    "attention required! | cloudflare",
    "verify you are human",
    "enable javascript and cookies to continue",
    "checking your browser before accessing",
    "making sure you're not a bot",
    "cf-browser-verification",
    "ddos-guard",
    "please stand by, while we are checking your browser",
)


def _is_bot_wall_content(title: str, body: str) -> bool:
    """Detect Cloudflare/Turnstile/bot-challenge interstitial pages masquerading as HTTP 200 content."""
    if len(body or "") > 3200:
        return False
    low = f"{title or ''}\n{body or ''}".lower()
    if any(p in low for p in _BOT_WALL_PHRASES):
        return True
    if "cloudflare" in low and ("ray id" in low or "security check" in low or "blocked" in low):
        return True
    return False


def _trim_doc(doc: ReadDocument, max_chars: int) -> ReadDocument:
    if max_chars > 0 and len(doc.content) > max_chars:
        doc.content = doc.content[:max_chars].rstrip() + f"\n\n... [truncated at {max_chars} chars]"
        doc.truncated = True
    return doc


def _read_parallel_fetch(url: str, *, req_fn=http_request, timeout: float = 15.0) -> ReadDocument:
    """Parallel hosted keyless MCP (web_fetch) — sub-second clean full-page Markdown extraction."""
    payload = json.dumps({
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {"name": "web_fetch", "arguments": {"urls": [url], "full_content": True}},
    }).encode("utf-8")
    _, _, raw = req_fn(
        PARALLEL_MCP_URL,
        method="POST",
        body=payload,
        headers={"Content-Type": "application/json", "Accept": "application/json, text/event-stream", "User-Agent": UA_PY},
        timeout=timeout,
    )
    obj = parse_mcp_sse_json(raw.decode("utf-8", "replace"))
    res = obj.get("result") or {}
    content = res.get("content") or []
    txt = "\n".join(str(c.get("text") or "") for c in content if isinstance(c, dict)).strip()
    if res.get("isError") or not txt:
        code = 429 if ("rate" in txt.lower() or "limit" in txt.lower()) else 503
        raise SearchError(txt[:160] or "Parallel web_fetch failed", code=code)
    parsed = json.loads(txt)
    rows = parsed.get("results") or [] if isinstance(parsed, dict) else []
    if not rows or not isinstance(rows[0], dict):
        raise SearchError("Parallel web_fetch returned empty results", code=502)
    row = rows[0]
    full_md = str(row.get("full_content") or "").strip()
    if full_md:
        body = full_md
    else:
        excerpts = row.get("excerpts") or []
        body = "\n\n".join(str(x).strip() for x in excerpts if x) if isinstance(excerpts, list) else str(excerpts or "")
    body = sanitize_text(body).strip()
    if len(body) < 40:
        raise SearchError("Parallel web_fetch returned too little content", code=502)
    title = sanitize_text(row.get("title") or "").strip() or url
    return ReadDocument(url=url, title=title, content=body, source="parallel_fetch", kind="web")


def _read_you_extract(url: str, *, req_fn=http_request, timeout: float = 15.0) -> ReadDocument:
    """You.com hosted keyless MCP (you-extract) — clean EN/CN full-page Markdown reader."""
    payload = json.dumps({
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {"name": "you-extract", "arguments": {"url": url}},
    }).encode("utf-8")
    _, _, raw = req_fn(
        YOU_MCP_URL,
        method="POST",
        body=payload,
        headers={"Content-Type": "application/json", "Accept": "application/json, text/event-stream", "User-Agent": UA_PY},
        timeout=timeout,
    )
    obj = parse_mcp_sse_json(raw.decode("utf-8", "replace"))
    res = obj.get("result") or {}
    content = res.get("content") or []
    txt = "\n".join(str(c.get("text") or "") for c in content if isinstance(c, dict)).strip()
    if res.get("isError") or not txt:
        code = 429 if ("rate" in txt.lower() or "limit" in txt.lower()) else 503
        raise SearchError(txt[:160] or "You.com you-extract failed", code=code)
    title = ""
    body = txt
    try:
        parsed = json.loads(txt)
        if isinstance(parsed, dict):
            out = parsed.get("output") if isinstance(parsed.get("output"), dict) else parsed
            contents = out.get("contents") if isinstance(out.get("contents"), dict) else out
            fp = contents.get("full_page") if isinstance(contents.get("full_page"), dict) else contents
            body = str(fp.get("markdown") or fp.get("text") or out.get("markdown") or "")
            title = str(fp.get("title") or out.get("title") or "")
    except json.JSONDecodeError:
        pass
    body = sanitize_text(body).strip()
    if len(body) < 40:
        raise SearchError("You.com you-extract returned too little content", code=502)
    if not title:
        hm = re.search(r"^#\s+(.+)$", body, re.M)
        if hm:
            title = hm.group(1).strip()
    return ReadDocument(url=url, title=sanitize_text(title).strip() or url, content=body, source="you_extract", kind="web")


def _read_context_scrape(url: str, *, api_key: str = "", req_fn=http_request, timeout: float = 15.0) -> ReadDocument:
    """Context.dev web/scrape REST API (works keyless out of the box or with CONTEXT_DEV_API_KEY)."""
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json",
        "User-Agent": "open-x-search/1.3 (+https://github.com/whiteboxlab/open-x-search)",
    }
    secrets: tuple[str, ...] = ()
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
        secrets = (api_key,)
    payload = json.dumps({"url": url, "formats": {"markdown": True}}).encode("utf-8")
    _, _, raw = req_fn(CONTEXT_SCRAPE_URL, method="POST", body=payload, headers=headers, timeout=timeout, secrets=secrets)
    data = json.loads(raw.decode("utf-8", "replace"))
    md_obj = data.get("markdown") if isinstance(data, dict) else None
    body = str(md_obj.get("data") or "") if isinstance(md_obj, dict) else str(md_obj or "")
    body = sanitize_text(body).strip()
    if len(body) < 40:
        raise SearchError("Context.dev scrape returned too little content", code=502)
    meta = data.get("metadata") if isinstance(data.get("metadata"), dict) else {}
    title = sanitize_text(meta.get("title") or data.get("title") or "").strip()
    if not title:
        hm = re.search(r"^#\s+(.+)$", body, re.M)
        if hm:
            title = hm.group(1).strip()
    return ReadDocument(
        url=url,
        title=title or url,
        content=body,
        source="context_dev" if api_key else "context_scrape",
        kind="web",
    )


def _read_epochal_fetch(url: str, *, api_key: str = "", req_fn=http_request, timeout: float = 15.0) -> ReadDocument:
    """Epochal REST fetch (`x-api-key: keyless` or optional EPOCHAL_API_KEY) with structured metadata."""
    payload = json.dumps({"url": url}).encode("utf-8")
    _, _, raw = req_fn(
        EPOCHAL_FETCH_URL,
        method="POST",
        body=payload,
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
    if not isinstance(data, dict) or data.get("status") == "error":
        raise SearchError(str(data.get("error") or data.get("message") or "Epochal fetch unavailable")[:160], code=502)
    body = sanitize_text(data.get("content") or "").strip()
    if len(body) < 40:
        raise SearchError("Epochal fetch returned too little content", code=502)
    title = sanitize_text(data.get("title") or "").strip() or url
    return ReadDocument(
        url=url,
        title=title,
        content=body,
        source="epochal_key" if api_key else "epochal_fetch",
        kind="web",
        author=sanitize_text(data.get("author") or ""),
        created_at=str(data.get("published_at") or ""),
    )


def _read_gainflow_scrape(url: str, *, api_key: str = "", req_fn=http_request, timeout: float = 15.0) -> ReadDocument:
    """Gainflow REST Markdown scraper (daily-resetting keyless trial or optional GAINFLOW_API_KEY)."""
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json",
        "User-Agent": "open-x-search/1.7 (+https://github.com/whiteboxlab/open-x-search)",
    }
    secrets: tuple[str, ...] = ()
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
        secrets = (api_key,)
    payload = json.dumps({"url": url, "formats": ["markdown"]}).encode("utf-8")
    _, _, raw = req_fn(GAINFLOW_SCRAPE_URL, method="POST", body=payload, headers=headers, timeout=timeout, secrets=secrets)
    data = json.loads(raw.decode("utf-8", "replace"))
    inner = data.get("data") if isinstance(data.get("data"), dict) else data
    body = sanitize_text(inner.get("markdown") or inner.get("content") or "").strip() if isinstance(inner, dict) else ""
    if len(body) < 40:
        raise SearchError("Gainflow scrape returned too little content", code=502)
    title = sanitize_text(inner.get("title") or "").strip() if isinstance(inner, dict) else ""
    if not title:
        hm = re.search(r"^#\s+(.+)$", body, re.M)
        if hm:
            title = hm.group(1).strip()
    return ReadDocument(
        url=url,
        title=title or url,
        content=body,
        source="gainflow_key" if api_key else "gainflow_scrape",
        kind="web",
    )


def _read_keenable_fetch(url: str, *, api_key: str = "", req_fn=http_request, timeout: float = 15.0) -> ReadDocument:
    """Keenable REST page fetch (keyless /v1/fetch/public or keyed /v1/fetch with X-API-Key)."""
    endpoint = KEENABLE_FETCH_URL if api_key else KEENABLE_PUBLIC_FETCH_URL
    headers = {
        "Content-Type": "application/json",
        "X-Keenable-Title": "open-x-search",
        "Accept": "application/json",
        "User-Agent": "open-x-search/1.4 (+https://github.com/whiteboxlab/open-x-search)",
    }
    secrets: tuple[str, ...] = ()
    if api_key:
        headers["X-API-Key"] = api_key
        secrets = (api_key,)
    payload = json.dumps({"urls": [url]}).encode("utf-8")
    _, _, raw = req_fn(endpoint, method="POST", body=payload, headers=headers, timeout=timeout, secrets=secrets)
    data = json.loads(raw.decode("utf-8", "replace"))
    rows = data.get("results") or [] if isinstance(data, dict) else []
    if not rows or not isinstance(rows[0], dict):
        raise SearchError("Keenable fetch returned empty results", code=502)
    row = rows[0]
    if row.get("error"):
        raise SearchError(str(row.get("error"))[:160], code=502)
    body = sanitize_text(row.get("content") or row.get("markdown") or "").strip()
    if len(body) < 40:
        raise SearchError("Keenable fetch returned too little content", code=502)
    title = sanitize_text(row.get("title") or "").strip() or url
    return ReadDocument(
        url=url,
        title=title,
        content=body,
        source="keenable_key" if api_key else "keenable_fetch",
        kind="web",
        created_at=str(row.get("published_at") or ""),
    )


def _read_ateve_key(url: str, *, api_key: str = "", req_fn=http_request, timeout: float = 16.0) -> ReadDocument:
    """Ateve official Fetch API (1,000 free fetches/day, Markdown body)."""
    key = (api_key or get_secret("ATEVE_API_KEY")).strip()
    if not key:
        raise SearchError("ATEVE_API_KEY not configured.", code=401)
    payload = json.dumps({"url": url}).encode("utf-8")
    _, _, raw = req_fn(
        ATEVE_FETCH_URL,
        method="POST",
        body=payload,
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
    body = sanitize_text(data.get("content") or "").strip() if isinstance(data, dict) else ""
    if len(body) < 40:
        raise SearchError("Ateve fetch returned too little content", code=502)
    title = sanitize_text(data.get("title") or "").strip() or url
    return ReadDocument(url=url, title=title, content=body, source="ateve", kind="web")


def _read_aivibe_fetch(url: str, *, req_fn=http_request, timeout: float = 15.0) -> ReadDocument:
    """Public hosted MCP page reader (`search.ai-vibe.org` fetch tool, JSON mode)."""
    data = call_aivibe_mcp("fetch", {"url": url, "format": "json"}, req_fn=req_fn, timeout=timeout)
    body = sanitize_text(data.get("content") or data.get("markdown") or data.get("raw_text") or "").strip() if isinstance(data, dict) else ""
    if len(body) < 40:
        raise SearchError("AI-Vibe fetch returned too little content", code=502)
    title = sanitize_text(data.get("title") or "").strip() if isinstance(data, dict) else ""
    if not title:
        hm = re.search(r"^#\s+(.+)$", body, re.M)
        if hm:
            title = hm.group(1).strip()
    return ReadDocument(url=url, title=title or url, content=body, source="aivibe_fetch", kind="web")


def _read_treg_extract_free(url: str, *, api_key: str = "", req_fn=http_request, timeout: float = 18.0) -> ReadDocument:
    """Treg `treg.web.extract:free` ($0/call Markdown page extractor, enforces `:free`)."""
    data = treg_call_free("treg.web.extract:free", {"url": url}, api_key=api_key or None, req_fn=req_fn, timeout=timeout)
    inner = data.get("data") if isinstance(data.get("data"), dict) else data
    body = sanitize_text(
        inner.get("markdown") or inner.get("content") or inner.get("text") or data.get("markdown") or data.get("content") or ""
    ).strip()
    if len(body) < 40:
        raise SearchError("Treg extract returned too little content", code=502)
    title = sanitize_text(inner.get("title") or data.get("title") or "").strip()
    if not title:
        hm = re.search(r"^#\s+(.+)$", body, re.M)
        if hm:
            title = hm.group(1).strip()
    return ReadDocument(url=url, title=title or url, content=body, source="treg_free", kind="web")


def _read_tinyfish_key(url: str, *, api_key: str = "", req_fn=http_request, timeout: float = 20.0) -> ReadDocument:
    """TinyFish direct TinyFetch API (permanently free at $0 wallet, 150 URLs/min, headless Markdown)."""
    key = (api_key or get_secret("TINYFISH_API_KEY")).strip()
    if not key:
        raise SearchError("TINYFISH_API_KEY not configured.", code=401)
    payload = json.dumps({"urls": [url], "format": "markdown"}).encode("utf-8")
    _, _, raw = req_fn(
        TINYFISH_FETCH_URL,
        method="POST",
        body=payload,
        headers={
            "X-API-Key": key,
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": UA_PY,
        },
        timeout=timeout,
        secrets=(key,),
    )
    data = json.loads(raw.decode("utf-8", "replace"))
    rows = data.get("results") or [] if isinstance(data, dict) else []
    if not rows or not isinstance(rows[0], dict):
        errs = data.get("errors") if isinstance(data, dict) else None
        raise SearchError(f"TinyFish fetch failed: {errs or 'empty'}", code=502)
    row = rows[0]
    body = sanitize_text(row.get("text") or row.get("markdown") or "").strip()
    if len(body) < 40:
        raise SearchError("TinyFish fetch returned too little content", code=502)
    title = sanitize_text(row.get("title") or "").strip()
    if not title:
        hm = re.search(r"^#\s+(.+)$", body, re.M)
        if hm:
            title = hm.group(1).strip()
    return ReadDocument(url=url, title=title or url, content=body, source="tinyfish", kind="web")


def _read_firecrawl_scrape(url: str, *, req_fn=http_request, timeout: float = 18.0) -> ReadDocument:
    """Firecrawl keyless MCP (firecrawl_scrape) — anti-bot Markdown scraping with zero API key."""
    payload = json.dumps({
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {"name": "firecrawl_scrape", "arguments": {"url": url, "formats": ["markdown"]}},
    }).encode("utf-8")
    _, _, raw = req_fn(
        FIRECRAWL_MCP_URL,
        method="POST",
        body=payload,
        headers={"Content-Type": "application/json", "Accept": "application/json, text/event-stream", "User-Agent": UA_PY},
        timeout=timeout,
    )
    obj = parse_mcp_sse_json(raw.decode("utf-8", "replace"))
    res = obj.get("result") or {}
    content = res.get("content") or []
    txt = "\n".join(str(c.get("text") or "") for c in content if isinstance(c, dict)).strip()
    if res.get("isError") or "anonymous keyless access is unavailable" in txt.lower() or "rate limit" in txt.lower():
        raise SearchError(txt[:160] or "Firecrawl keyless scrape unavailable", code=429)
    title = ""
    body = txt
    try:
        parsed = json.loads(txt)
        if isinstance(parsed, dict):
            data = parsed.get("data") if isinstance(parsed.get("data"), dict) else parsed
            body = str(data.get("markdown") or data.get("content") or "")
            meta = data.get("metadata") if isinstance(data.get("metadata"), dict) else {}
            title = str(meta.get("title") or data.get("title") or "")
    except json.JSONDecodeError:
        pass
    body = sanitize_text(body).strip()
    if len(body) < 40:
        raise SearchError("Firecrawl scrape returned too little content", code=502)
    return ReadDocument(url=url, title=sanitize_text(title).strip() or url, content=body, source="firecrawl_scrape", kind="web")


def _read_monid_tinyfish_fetch(url: str, *, req_fn=http_request) -> ReadDocument:
    """Monid tinyfish /free/fetch ($0/call, 1,000 URLs/day free real-browser Markdown reader)."""
    out = monid_run("tinyfish", "/free/fetch", {"urls": [url], "format": "markdown"}, req_fn=req_fn)
    rows = out.get("results") or [] if isinstance(out, dict) else []
    if not rows or not isinstance(rows[0], dict):
        errs = out.get("errors") if isinstance(out, dict) else None
        raise SearchError(f"TinyFish fetch failed: {errs or 'empty'}", code=502)
    row = rows[0]
    body = sanitize_text(row.get("text") or row.get("markdown") or "").strip()
    if len(body) < 40:
        raise SearchError("TinyFish fetch returned too little content", code=502)
    title = sanitize_text(row.get("title") or "").strip() or url
    return ReadDocument(url=url, title=title, content=body, source="monid_tinyfish_fetch", kind="web")


def _read_markdown_new(url: str, *, req_fn=http_request, timeout: float = 15.0) -> ReadDocument:
    _, _, raw = req_fn(f"https://markdown.new/{url}", headers={"User-Agent": UA_PY, "Accept": "text/plain, text/markdown"}, timeout=timeout)
    text = sanitize_text(raw.decode("utf-8", "replace")).strip()
    if len(text) < 40:
        raise SearchError("markdown.new returned too little content", code=502)
    tm = re.search(r"^Title:\s*(.+)$", text, re.M)
    title = tm.group(1).strip() if tm else ""
    body = re.sub(
        r"^(?:Title:.*\n+\s*)?(?:URL Source:.*\n+\s*)?(?:Markdown Content:\s*\n*)?",
        "",
        text,
        count=1,
    ).strip()
    body = re.sub(r"^---\s*\n[\s\S]*?\n---\s*\n?", "", body, count=1).strip()
    body = re.sub(r"^<!DOCTYPE\s+html>\s*", "", body, count=1, flags=re.I).strip()
    if title.lower() == "converted content":
        title = ""
    return ReadDocument(url=url, title=title or url, content=body or text, source="markdown_new", kind="web")


def _read_defuddle(url: str, *, req_fn=http_request, timeout: float = 15.0) -> ReadDocument:
    stripped = re.sub(r"^https?://", "", url)
    _, _, raw = req_fn(f"https://defuddle.md/{stripped}", headers={"User-Agent": UA_PY, "Accept": "text/plain, text/markdown"}, timeout=timeout)
    text = sanitize_text(raw.decode("utf-8", "replace")).strip()
    if len(text) < 40:
        raise SearchError("defuddle.md returned too little content", code=502)
    tm = re.search(r'^title:\s*"?([^"\n]+)"?$', text, re.M)
    title = tm.group(1).strip() if tm else ""
    body = re.sub(r"^---\s*\n[\s\S]*?\n---\s*\n?", "", text, count=1).strip()
    return ReadDocument(url=url, title=title or url, content=body or text, source="defuddle", kind="web")


def _read_exa_fetch(url: str, *, req_fn=http_request, timeout: float = 18.0) -> ReadDocument:
    payload = json.dumps({
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {"name": "web_fetch_exa", "arguments": {"urls": [url]}},
    }).encode("utf-8")
    _, _, raw = req_fn(
        EXA_MCP_URL,
        method="POST",
        body=payload,
        headers={"Content-Type": "application/json", "Accept": "application/json, text/event-stream", "User-Agent": UA_PY},
        timeout=timeout,
    )
    obj = parse_mcp_sse_json(raw.decode("utf-8", "replace"))
    res = obj.get("result") or {}
    content = res.get("content") or []
    txt = "\n".join(str(c.get("text") or "") for c in content if isinstance(c, dict)).strip()
    if res.get("isError") or len(txt) < 40:
        raise SearchError(txt[:160] or "Exa web_fetch_exa failed", code=503)
    tm = re.search(r"^Title:\s*(.+)$", txt, re.M)
    title = sanitize_text(tm.group(1).strip()) if tm else url
    return ReadDocument(url=url, title=title, content=sanitize_text(txt), source="exa_fetch", kind="web")


def _read_jina(url: str, *, api_key: str = "", req_fn=http_request, timeout: float = 16.0) -> ReadDocument:
    headers = {"User-Agent": UA_CURL, "Accept": "text/plain"}
    secrets: tuple[str, ...] = ()
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
        secrets = (api_key,)
    _, _, raw = req_fn(f"https://r.jina.ai/{url}", headers=headers, timeout=timeout, secrets=secrets)
    text = sanitize_text(raw.decode("utf-8", "replace")).strip()
    if len(text) < 40:
        raise SearchError("Jina reader returned too little content", code=502)
    tm = re.search(r"^Title:\s*(.+)$", text, re.M)
    title = tm.group(1).strip() if tm else url
    return ReadDocument(url=url, title=title, content=text, source="jina_reader" if api_key else "jina_free", kind="web")


def _read_direct_html(url: str, *, req_fn=http_request, timeout: float = 15.0) -> ReadDocument:
    _, _, raw = req_fn(url, headers={"User-Agent": UA_BROWSER, "Accept": "text/html,application/xhtml+xml,*/*"}, timeout=timeout)
    html_str = raw.decode("utf-8", "replace")
    parser = _SimpleHTMLTextExtractor()
    parser.feed(html_str)
    title, text = parser.result()
    if len(text) < 20:
        raise SearchError("Direct HTML extraction yielded empty text", code=502)
    return ReadDocument(url=url, title=title or url, content=text, source="direct_html", kind="web")


GITHUB_REPO_RE = re.compile(r"^https?://(?:www\.)?github\.com/([A-Za-z0-9_.\-]+)/([A-Za-z0-9_.\-]+?)(?:\.git)?/?$", re.I)
GITHUB_BLOB_RE = re.compile(r"^https?://(?:www\.)?github\.com/([A-Za-z0-9_.\-]+)/([A-Za-z0-9_.\-]+)/blob/([^/]+)/(.+?)(?:[?#].*)?$", re.I)
ARXIV_PDF_RE = re.compile(r"^https?://(?:www\.)?arxiv\.org/pdf/(\d{4}\.\d{4,5}(?:v\d+)?)(?:\.pdf)?(?:[?#].*)?$", re.I)
WIKIPEDIA_URL_RE = re.compile(r"^https?://([a-z]{2,3})\.wikipedia\.org/wiki/([^?#]+)", re.I)
HN_ITEM_URL_RE = re.compile(r"^https?://news\.ycombinator\.com/item\?id=(\d+)", re.I)


def _read_hn_item(url: str, *, req_fn=http_request, timeout: float = 10.0) -> ReadDocument | None:
    """Fast-path official Algolia JSON reader for Hacker News stories & top comment trees."""
    m = HN_ITEM_URL_RE.match(url.strip())
    if not m:
        return None
    item_id = m.group(1)
    try:
        _, _, raw = req_fn(
            f"https://hn.algolia.com/api/v1/items/{item_id}",
            headers={"User-Agent": UA_PY, "Accept": "application/json"},
            timeout=timeout,
        )
        data = json.loads(raw.decode("utf-8", "replace"))
        title = sanitize_text(data.get("title") or f"HN Item #{item_id}").strip()
        parts: list[str] = []
        if data.get("url"):
            parts.append(f"Link: {data['url']}")
        meta_bits = []
        if data.get("author"):
            meta_bits.append(f"by {data['author']}")
        if data.get("points") is not None:
            meta_bits.append(f"{data['points']} points")
        if meta_bits:
            parts.append(" | ".join(meta_bits))
        if data.get("text"):
            clean_txt = re.sub(r"<[^>]+>", " ", sanitize_text(data["text"]))
            parts.append(re.sub(r"\s+", " ", clean_txt).strip())

        children = [c for c in (data.get("children") or []) if isinstance(c, dict) and c.get("text")]
        if children:
            parts.append("\n## Top Comments")
            for idx, c in enumerate(children[:15], 1):
                author = sanitize_text(c.get("author") or "anon")
                ctext = re.sub(r"<[^>]+>", " ", sanitize_text(c.get("text") or ""))
                ctext = re.sub(r"\s+", " ", ctext).strip()
                if ctext:
                    parts.append(f"{idx}. **{author}**: {ctext[:500]}")

        content = "\n\n".join(p for p in parts if p).strip()
        if len(content) >= 20:
            return ReadDocument(
                url=url,
                title=title,
                content=content,
                source="hn_api",
                kind="web",
                author=sanitize_text(data.get("author") or ""),
                created_at=str(data.get("created_at") or ""),
            )
    except Exception:
        return None
    return None


def _read_wikipedia_api(url: str, *, req_fn=http_request, timeout: float = 10.0) -> ReadDocument | None:
    """Fast-path full plaintext extract for Wikipedia article URLs via official MediaWiki API."""
    import urllib.parse

    m = WIKIPEDIA_URL_RE.match(url.strip())
    if not m:
        return None
    lang, raw_title = m.group(1).lower(), urllib.parse.unquote(m.group(2))
    if ":" in raw_title and not raw_title.startswith("Category:"):
        return None
    api_url = (
        f"https://{lang}.wikipedia.org/w/api.php?action=query&prop=extracts&explaintext=1"
        f"&redirects=1&titles={urllib.parse.quote(raw_title)}&format=json"
    )
    try:
        _, _, raw = req_fn(api_url, headers={"User-Agent": "open-x-search/1.1", "Accept": "application/json"}, timeout=timeout)
        data = json.loads(raw.decode("utf-8", "replace"))
        pages = (data.get("query") or {}).get("pages") or {}
        for page in pages.values():
            if isinstance(page, dict) and page.get("extract"):
                text = sanitize_text(page["extract"]).strip()
                if len(text) >= 60:
                    return ReadDocument(
                        url=url,
                        title=sanitize_text(page.get("title") or raw_title),
                        content=text,
                        source="wikipedia_api",
                        kind="web",
                    )
    except Exception:
        return None
    return None


def _read_github_blob(url: str, *, req_fn=http_request, timeout: float = 10.0) -> ReadDocument | None:
    """Fast-path clean raw source fetch for GitHub `/blob/<ref>/<path>` URLs."""
    m = GITHUB_BLOB_RE.match(url.strip())
    if not m:
        return None
    owner, repo, ref, fpath = m.groups()
    raw_url = f"https://raw.githubusercontent.com/{owner}/{repo}/{ref}/{fpath}"
    try:
        _, _, raw = req_fn(raw_url, headers={"User-Agent": UA_PY}, timeout=timeout)
        text = sanitize_text(raw.decode("utf-8", "replace")).strip()
        if text:
            return ReadDocument(url=url, title=f"{owner}/{repo}/{fpath}", content=text, source="github_raw", kind="web")
    except Exception:
        return None
    return None


def _normalize_readable_url(url: str) -> str:
    """Convert binary arXiv `/pdf/<id>` links into HTML/abstract pages so Markdown readers extract clean text."""
    m = ARXIV_PDF_RE.match(url.strip())
    if m:
        return f"https://arxiv.org/abs/{m.group(1)}"
    return url


def _read_github_readme(url: str, *, req_fn=http_request, timeout: float = 10.0) -> ReadDocument | None:
    """Fast clean README fetch for GitHub repository root URLs (avoids HTML nav chrome)."""
    m = GITHUB_REPO_RE.match(url.strip())
    if not m:
        return None
    owner, repo = m.group(1), m.group(2)
    for fname in ("README.md", "readme.md", "README.rst"):
        raw_url = f"https://raw.githubusercontent.com/{owner}/{repo}/HEAD/{fname}"
        try:
            _, _, raw = req_fn(raw_url, headers={"User-Agent": UA_PY}, timeout=timeout)
            text = sanitize_text(raw.decode("utf-8", "replace")).strip()
            if len(text) >= 40:
                return ReadDocument(url=url, title=f"{owner}/{repo} ({fname})", content=text, source="github_raw", kind="web")
        except Exception:
            continue
    # Official GitHub REST raw README fallback if raw.githubusercontent.com had a transient network hiccup
    try:
        api_url = f"https://api.github.com/repos/{owner}/{repo}/readme"
        _, _, raw = req_fn(
            api_url,
            headers={"User-Agent": "open-x-search/1.5", "Accept": "application/vnd.github.raw+json"},
            timeout=timeout,
        )
        text = sanitize_text(raw.decode("utf-8", "replace")).strip()
        if len(text) >= 40:
            return ReadDocument(url=url, title=f"{owner}/{repo} (README)", content=text, source="github_api", kind="web")
    except Exception:
        pass
    return None


def read_any_url(
    ref: str,
    *,
    max_chars: int = 16000,
    health: HealthStore | None = None,
    req_fn=http_request,
) -> ReadDocument:
    """Silently route any X post/article OR general web URL through the healthiest free reader cascade."""
    raw = (ref or "").strip()
    if not raw:
        raise SearchError("URL or tweet ID cannot be empty.")

    # 1. X / Twitter post or X Article
    if try_extract_tweet_id(raw):
        return _trim_doc(read_x_post(raw, health=health, req_fn=req_fn), max_chars)

    if not is_safe_http_url(raw):
        raise SearchError(f"Unsafe or unsupported URL (only public http/https URLs allowed): {raw!r}")

    # 2. Fast-path clean README/raw file for GitHub URLs, official API for Wikipedia & Hacker News items
    fast_doc = (
        _read_github_readme(raw, req_fn=req_fn)
        or _read_github_blob(raw, req_fn=req_fn)
        or _read_wikipedia_api(raw, req_fn=req_fn)
        or _read_hn_item(raw, req_fn=req_fn)
    )
    if fast_doc is not None:
        return _trim_doc(fast_doc, max_chars)

    # 3. Rewrite arXiv /pdf/<id> to clean abstract/HTML page to avoid feeding binary PDF bytes to HTML extractors
    target_url = _normalize_readable_url(raw)

    jina_key = get_secret("JINA_API_KEY")
    keenable_key = get_secret("KEENABLE_API_KEY")
    context_key = get_secret("CONTEXT_DEV_API_KEY")
    ateve_key = get_secret("ATEVE_API_KEY")
    epochal_key = get_secret("EPOCHAL_API_KEY")
    gainflow_key = get_secret("GAINFLOW_API_KEY")
    cascade: list[tuple[str, Any]] = []
    if keenable_key:
        cascade.append(("keenable_key", lambda: _read_keenable_fetch(target_url, api_key=keenable_key, req_fn=req_fn)))
    if jina_key:
        cascade.append(("jina_reader", lambda: _read_jina(target_url, api_key=jina_key, req_fn=req_fn)))
    if context_key:
        cascade.append(("context_dev", lambda: _read_context_scrape(target_url, api_key=context_key, req_fn=req_fn)))
    if ateve_key:
        cascade.append(("ateve", lambda: _read_ateve_key(target_url, api_key=ateve_key, req_fn=req_fn)))
    if epochal_key:
        cascade.append(("epochal_key", lambda: _read_epochal_fetch(target_url, api_key=epochal_key, req_fn=req_fn)))
    if gainflow_key:
        cascade.append(("gainflow_key", lambda: _read_gainflow_scrape(target_url, api_key=gainflow_key, req_fn=req_fn)))

    free_readers = {
        "parallel_fetch": lambda: _read_parallel_fetch(target_url, req_fn=req_fn),
        "keenable_fetch": lambda: _read_keenable_fetch(target_url, api_key="", req_fn=req_fn),
        "context_scrape": lambda: _read_context_scrape(target_url, api_key="", req_fn=req_fn),
        "gainflow_scrape": lambda: _read_gainflow_scrape(target_url, api_key="", req_fn=req_fn),
        "markdown_new": lambda: _read_markdown_new(target_url, req_fn=req_fn),
        "firecrawl_scrape": lambda: _read_firecrawl_scrape(target_url, req_fn=req_fn),
        "defuddle": lambda: _read_defuddle(target_url, req_fn=req_fn),
        "you_extract": lambda: _read_you_extract(target_url, req_fn=req_fn),
        "aivibe_fetch": lambda: _read_aivibe_fetch(target_url, req_fn=req_fn),
        "epochal_fetch": lambda: _read_epochal_fetch(target_url, api_key="", req_fn=req_fn),
        "exa_fetch": lambda: _read_exa_fetch(target_url, req_fn=req_fn),
        "jina_free": lambda: _read_jina(target_url, api_key="", req_fn=req_fn),
    }
    if keenable_key:
        free_readers.pop("keenable_fetch", None)
    if context_key:
        free_readers.pop("context_scrape", None)
    if epochal_key:
        free_readers.pop("epochal_fetch", None)
    if gainflow_key:
        free_readers.pop("gainflow_scrape", None)
    ordered_free = health.rank_providers(free_readers.keys(), WEIGHT_MAP) if health else list(free_readers.keys())
    for pid in ordered_free:
        cascade.append((pid, free_readers[pid]))
    treg_key = get_secret("TREG_API_KEY")
    if treg_key:
        cascade.append(("treg_free", lambda: _read_treg_extract_free(target_url, api_key=treg_key, req_fn=req_fn)))
    tinyfish_key = get_secret("TINYFISH_API_KEY")
    if tinyfish_key:
        cascade.append(("tinyfish", lambda: _read_tinyfish_key(target_url, api_key=tinyfish_key, req_fn=req_fn)))
    if get_secret("MONID_API_KEY"):
        cascade.append(("monid_tinyfish_fetch", lambda: _read_monid_tinyfish_fetch(target_url, req_fn=req_fn)))
    cascade.append(("direct_html", lambda: _read_direct_html(target_url, req_fn=req_fn)))

    errors: list[str] = []
    for pid, fn in cascade:
        if pid != "direct_html" and health and health.should_skip(pid):
            continue
        t0 = time.time()
        try:
            doc = fn()
            if _is_bot_wall_content(doc.title, doc.content):
                raise SearchError(f"{pid} returned bot/Cloudflare challenge page", code=403)
            if health:
                health.record_success(pid, (time.time() - t0) * 1000)
            return _trim_doc(doc, max_chars)
        except SearchError as e:
            errors.append(f"{pid}: {e}")
            # Only cool down a reader globally on explicit service-level throttling/auth refusal (429/401/403).
            # A single target site's anti-bot wall returning 500/502/404 must NOT poison the reader for other sites!
            if health and pid != "direct_html" and e.code in (401, 403, 429):
                health.record_failure(pid, code=e.code, error=str(e), retry_after=e.retry_after)
        except Exception as e:
            errors.append(f"{pid}: {e}")

    raise SearchError("All readers failed: " + "; ".join(errors))
