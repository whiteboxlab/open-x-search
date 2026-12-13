"""Universal zero-friction URL reader: auto-routes X posts/articles vs web pages with multi-mirror fallback."""

from __future__ import annotations

import json
import re
import time
from html.parser import HTMLParser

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
from .providers_web import EXA_MCP_URL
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


def _trim_doc(doc: ReadDocument, max_chars: int) -> ReadDocument:
    if max_chars > 0 and len(doc.content) > max_chars:
        doc.content = doc.content[:max_chars].rstrip() + f"\n\n... [truncated at {max_chars} chars]"
        doc.truncated = True
    return doc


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
        return _trim_doc(read_x_post(raw, req_fn=req_fn), max_chars)

    if not is_safe_http_url(raw):
        raise SearchError(f"Unsafe or unsupported URL (only public http/https URLs allowed): {raw!r}")

    # 2. Fast-path clean README for GitHub repository root URLs
    gh_doc = _read_github_readme(raw, req_fn=req_fn)
    if gh_doc is not None:
        return _trim_doc(gh_doc, max_chars)

    jina_key = get_secret("JINA_API_KEY")
    cascade: list[tuple[str, Any]] = []
    if jina_key:
        cascade.append(("jina_reader", lambda: _read_jina(raw, api_key=jina_key, req_fn=req_fn)))
    cascade.extend([
        ("markdown_new", lambda: _read_markdown_new(raw, req_fn=req_fn)),
        ("defuddle", lambda: _read_defuddle(raw, req_fn=req_fn)),
        ("exa_fetch", lambda: _read_exa_fetch(raw, req_fn=req_fn)),
        ("jina_free", lambda: _read_jina(raw, api_key="", req_fn=req_fn)),
        ("direct_html", lambda: _read_direct_html(raw, req_fn=req_fn)),
    ])

    errors: list[str] = []
    for pid, fn in cascade:
        if pid != "direct_html" and health and health.should_skip(pid):
            continue
        t0 = time.time()
        try:
            doc = fn()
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
