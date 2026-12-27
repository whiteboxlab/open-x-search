"""Safe stdlib HTTP client, text sanitization, secret redaction, and URL helpers."""

from __future__ import annotations

import gzip
import html
import json
import re
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib
from typing import Any

from .models import SearchError

UA_PY = "python-urllib/3.13"
UA_CURL = "curl/8.0"
UA_BROWSER = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/134.0.0.0 Safari/537.36"
)

CONTROL_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\u200b-\u200f\u202a-\u202e\ufeff]")
TWEET_URL_RE = re.compile(
    r"(?:https?://)?(?:www\.|mobile\.)?"
    r"(?:x|twitter|fxtwitter|vxtwitter|fixupx|fixvx|xcancel|nitter\.[a-z0-9.\-]+)\.com/"
    r"([A-Za-z0-9_]{1,20})/(?:status(?:es)?|article)/(\d{10,25})",
    re.I,
)
# Also capture non-.com nitter hosts like nitter.poast.org / nitter.net / nitter.space
NITTER_TWEET_RE = re.compile(
    r"(?:https?://)?(?:www\.)?(?:nitter\.[a-z0-9.\-]+|xcancel\.com|lightbrd\.com)/"
    r"([A-Za-z0-9_]{1,20})/status(?:es)?/(\d{10,25})",
    re.I,
)
BARE_ID_RE = re.compile(r"^\d{10,25}$")
HANDLE_URL_RE = re.compile(
    r"(?:https?://)?(?:www\.|mobile\.)?(?:x|twitter)\.com/([A-Za-z0-9_]{1,20})(?:[/?#].*)?$",
    re.I,
)
SAFE_HANDLE_RE = re.compile(r"^[A-Za-z0-9_]{1,20}$")


def sanitize_text(text: Any) -> str:
    if text is None:
        return ""
    return CONTROL_CHARS_RE.sub("", html.unescape(str(text)))


def redact_secrets(text: str, secrets: list[str] | tuple[str, ...] = ()) -> str:
    out = text or ""
    for sec in secrets:
        if sec and len(sec) >= 6:
            out = out.replace(sec, "[REDACTED]")
    # Generic mask for known API key prefixes
    out = re.sub(
        r"\b(?:new1_|monid_live_|tvly-|fc-|jina_|exa_|sk-)[A-Za-z0-9_\-]{10,}\b",
        "[REDACTED]",
        out,
    )
    return out


def parse_tweet_ref(ref: str) -> tuple[str | None, str]:
    raw = (ref or "").strip()
    if not raw:
        raise SearchError("Tweet URL or numeric ID cannot be empty.")
    for pat in (TWEET_URL_RE, NITTER_TWEET_RE):
        m = pat.search(raw)
        if m:
            handle = m.group(1)
            if handle.lower() == "i":
                handle = None
            return handle, m.group(2)
    if BARE_ID_RE.match(raw):
        return None, raw
    raise SearchError(f"Not a valid X/Twitter post URL or 10-25 digit tweet ID: {raw!r}")


def try_extract_tweet_id(url: str) -> tuple[str | None, str] | None:
    try:
        return parse_tweet_ref(url)
    except SearchError:
        return None


def parse_handle(handle: str) -> str:
    raw = (handle or "").strip()
    m = HANDLE_URL_RE.match(raw)
    if m:
        return m.group(1)
    cleaned = raw.lstrip("@").strip()
    if not SAFE_HANDLE_RE.match(cleaned):
        raise SearchError(f"Invalid X username: {handle!r}")
    return cleaned


def is_safe_http_url(url: str) -> bool:
    try:
        p = urllib.parse.urlsplit(url.strip())
    except Exception:
        return False
    if p.scheme not in ("http", "https"):
        return False
    host = (p.hostname or "").lower()
    if not host or host in ("localhost", "127.0.0.1", "0.0.0.0", "::1"):
        return False
    if host.startswith("127.") or host.startswith("10.") or host.startswith("192.168.") or host.startswith("169.254."):
        return False
    if re.match(r"^172\.(1[6-9]|2\d|3[01])\.", host):
        return False
    return True


def _decode_body(raw: bytes, encoding: str) -> bytes:
    enc = (encoding or "").lower()
    if "gzip" in enc:
        try:
            return gzip.decompress(raw)
        except Exception:
            return raw
    if "deflate" in enc:
        try:
            return zlib.decompress(raw)
        except Exception:
            try:
                return zlib.decompress(raw, -zlib.MAX_WBITS)
            except Exception:
                return raw
    return raw


def parse_retry_after(headers: dict[str, str] | None) -> float | None:
    if not headers:
        return None
    ra = headers.get("retry-after")
    if not ra:
        return None
    try:
        val = float(ra.strip())
        return max(1.0, min(val, 3600.0))
    except ValueError:
        return None


_TRANSIENT_NET_KEYWORDS = (
    "unexpected_eof",
    "eof occurred",
    "connection reset",
    "remotedisconnected",
    "incomplete read",
    "badstatusline",
    "10054",
    "forcibly closed",
    "远程主机强迫关闭",
)


def http_request(
    url: str,
    *,
    method: str = "GET",
    headers: dict[str, str] | None = None,
    body: bytes | None = None,
    timeout: float = 15.0,
    secrets: tuple[str, ...] = (),
    retries: int = 1,
) -> tuple[int, dict[str, str], bytes]:
    hdrs = {"Accept-Encoding": "gzip, deflate"}
    if headers:
        hdrs.update(headers)
    ctx = ssl.create_default_context()
    last_err: Exception | None = None

    for attempt in range(max(0, retries) + 1):
        req = urllib.request.Request(url, data=body, headers=hdrs, method=method)
        try:
            with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
                resp_hdrs = {k.lower(): v for k, v in resp.headers.items()}
                data = _decode_body(resp.read(), resp_hdrs.get("content-encoding", ""))
                return resp.status, resp_hdrs, data
        except urllib.error.HTTPError as e:
            resp_hdrs = {k.lower(): v for k, v in (e.headers.items() if e.headers else [])}
            snippet = ""
            try:
                raw_err = _decode_body(e.read(), resp_hdrs.get("content-encoding", ""))
                snippet = raw_err.decode("utf-8", "replace")[:260]
            except Exception:
                pass
            snippet = redact_secrets(snippet, secrets)
            raise SearchError(
                f"HTTP {e.code}: {snippet or e.reason}",
                code=e.code,
                retry_after=parse_retry_after(resp_hdrs),
            ) from e
        except Exception as e:
            last_err = e
            low = str(e).lower()
            if attempt < retries and any(k in low for k in _TRANSIENT_NET_KEYWORDS):
                time.sleep(0.5)
                continue
            raise SearchError(redact_secrets(str(e), secrets)) from e
    raise SearchError(redact_secrets(str(last_err or "HTTP request failed"), secrets))


def parse_mcp_sse_json(raw: str) -> dict[str, Any]:
    text = (raw or "").strip()
    if not text:
        return {}
    if text.startswith("{"):
        return json.loads(text)
    last_obj: dict[str, Any] = {}
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("data:"):
            payload = line[5:].strip()
            if payload and payload != "[DONE]":
                try:
                    obj = json.loads(payload)
                    if isinstance(obj, dict):
                        last_obj = obj
                except json.JSONDecodeError:
                    continue
    return last_obj
