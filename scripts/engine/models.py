"""Core data models for Open X Search."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


class SearchError(RuntimeError):
    """Domain error carrying a safe, redacted message."""

    def __init__(self, message: str, *, code: int | None = None, retry_after: float | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.retry_after = retry_after


@dataclass
class SearchItem:
    title: str
    url: str
    snippet: str = ""
    source: str = ""
    sources: list[str] = field(default_factory=list)
    canonical_url: str = ""
    published: str = ""
    kind: str = "web"  # "x" | "web" | "news" | "social" | "paper" | "repo"
    score: float = 0.0
    # X-specific enriched fields (populated natively by X APIs or silently via FxEmbed)
    tweet_id: str = ""
    author: str = ""
    author_name: str = ""
    likes: int | None = None
    retweets: int | None = None
    replies: int | None = None
    bookmarks: int | None = None
    views: int | None = None
    is_article: bool = False
    media_urls: list[str] = field(default_factory=list)
    extra: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        # Keep JSON clean by dropping empty optional metadata
        if not d["extra"]:
            d.pop("extra", None)
        if not d["media_urls"]:
            d.pop("media_urls", None)
        if d["kind"] != "x":
            for k in ("tweet_id", "author", "author_name", "likes", "retweets", "replies", "bookmarks", "views", "is_article"):
                if d.get(k) in (None, "", False):
                    d.pop(k, None)
        return d


@dataclass
class ReadDocument:
    url: str
    title: str
    content: str
    source: str
    kind: str = "web"  # "x" | "x_article" | "web"
    author: str = ""
    author_name: str = ""
    created_at: str = ""
    metrics: dict[str, Any] = field(default_factory=dict)
    media_urls: list[str] = field(default_factory=list)
    quote: dict[str, Any] | None = None
    truncated: bool = False

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        if not d["quote"]:
            d.pop("quote", None)
        if not d["media_urls"]:
            d.pop("media_urls", None)
        if not d["metrics"]:
            d.pop("metrics", None)
        return d


@dataclass
class ProviderSpec:
    id: str
    name: str
    tier: int  # 0 = zero-key out-of-the-box, 1 = free no-card API key
    capabilities: tuple[str, ...]  # e.g. ("x_search", "web_search", "x_read", "web_read", "x_user", "trends", "social")
    env_key: str = ""
    signup_url: str = ""
    free_quota: str = ""
    highlight: str = ""
    weight: float = 1.0
    status: str = "active"  # "active" | "degraded" | "discontinued"
    notes: str = ""
