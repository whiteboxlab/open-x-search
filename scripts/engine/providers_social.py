"""Cross-platform hot lists & vertical intelligence (Google News, NewsNow, HN, GitHub, arXiv, Wikipedia, Monid free social)."""

from __future__ import annotations

import json
import re
import urllib.parse
import xml.etree.ElementTree as ET
from typing import Any

from .http_client import UA_BROWSER, UA_PY, http_request, sanitize_text
from .models import SearchError, SearchItem
from .providers_web import monid_run

NEWSNOW_SOURCES = ("weibo", "zhihu", "v2ex", "ithome", "douyin", "bilibili", "36kr")


def _clean_registry_query(query: str) -> str:
    """Strip Boolean OR/AND operators and search prefixes for package registries that only match literal keywords."""
    raw = re.sub(r"\b[a-z_]+:\S+", " ", (query or "").strip(), flags=re.I)
    # Take the primary clause before any Boolean OR so "mcp OR search API" doesn't match packages containing "or"
    clause = re.split(r"\s+\bOR\b\s+", raw)[0]
    clause = re.sub(r"\bAND\b", " ", clause)
    clause = re.sub(r"[\"'()]", " ", clause)
    words = [w for w in clause.split() if w]
    return " ".join(words[:5]) if words else (query or "").strip()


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


def search_hn(query: str, *, limit: int = 8, sort_by_date: bool = False, req_fn=http_request, timeout: float = 10.0) -> list[SearchItem]:
    """Search Hacker News stories via Algolia (relevance-ranked by default to avoid 1-point spam)."""
    endpoint = "search_by_date" if sort_by_date else "search"
    url = f"https://hn.algolia.com/api/v1/{endpoint}?query={urllib.parse.quote(query)}&tags=story&hitsPerPage={max(1, min(limit, 30))}"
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


def search_github_issues(query: str, *, limit: int = 8, req_fn=http_request, timeout: float = 12.0) -> list[SearchItem]:
    """Search public GitHub issues & discussions for troubleshooting and ecosystem tools ($0)."""
    url = f"https://api.github.com/search/issues?q={urllib.parse.quote(query)}&sort=reactions&per_page={max(1, min(limit, 20))}"
    _, _, raw = req_fn(url, headers={"User-Agent": "open-x-search/1.1", "Accept": "application/vnd.github+json"}, timeout=timeout)
    data = json.loads(raw.decode("utf-8", "replace"))
    out: list[SearchItem] = []
    for it in (data.get("items") or [])[:limit]:
        if not isinstance(it, dict) or not it.get("html_url"):
            continue
        state = it.get("state") or ""
        cmts = it.get("comments", 0)
        body = sanitize_text((it.get("body") or "").replace("\r", " ").replace("\n", " "))[:240]
        out.append(
            SearchItem(
                title=sanitize_text(it.get("title") or ""),
                url=str(it["html_url"]),
                snippet=f"GitHub issue ({state}, comments={cmts}) {body}".strip(),
                source="github_issues",
                sources=["github_issues"],
                published=str(it.get("updated_at") or it.get("created_at") or ""),
                kind="dev",
            )
        )
    return out


def search_npm(query: str, *, limit: int = 6, req_fn=http_request, timeout: float = 10.0) -> list[SearchItem]:
    """Search npm public registry packages ($0 zero-key JSON)."""
    q = _clean_registry_query(query)
    url = f"https://registry.npmjs.org/-/v1/search?text={urllib.parse.quote(q)}&size={max(1, min(limit, 20))}"
    _, _, raw = req_fn(url, headers={"User-Agent": UA_PY, "Accept": "application/json"}, timeout=timeout)
    data = json.loads(raw.decode("utf-8", "replace"))
    out: list[SearchItem] = []
    for obj in (data.get("objects") or [])[:limit]:
        pkg = (obj or {}).get("package") or {}
        name = sanitize_text(pkg.get("name") or "")
        links = pkg.get("links") or {}
        link = str(links.get("npm") or links.get("homepage") or (f"https://www.npmjs.com/package/{name}" if name else ""))
        if not link:
            continue
        ver = pkg.get("version") or ""
        desc = sanitize_text(pkg.get("description") or "")
        out.append(
            SearchItem(
                title=f"npm: {name}@{ver}".strip("@"),
                url=link,
                snippet=desc[:320],
                source="npm",
                sources=["npm"],
                published=str(pkg.get("date") or ""),
                kind="dev",
            )
        )
    return out


def search_crates(query: str, *, limit: int = 6, req_fn=http_request, timeout: float = 10.0) -> list[SearchItem]:
    """Search Rust crates.io public registry ($0 zero-key JSON)."""
    q = _clean_registry_query(query)
    url = f"https://crates.io/api/v1/crates?q={urllib.parse.quote(q)}&per_page={max(1, min(limit, 20))}"
    _, _, raw = req_fn(url, headers={"User-Agent": "open-x-search/1.1 (https://github.com/whiteboxlab/open-x-search)", "Accept": "application/json"}, timeout=timeout)
    data = json.loads(raw.decode("utf-8", "replace"))
    out: list[SearchItem] = []
    for c in (data.get("crates") or [])[:limit]:
        if not isinstance(c, dict) or not c.get("name"):
            continue
        name = sanitize_text(c["name"])
        ver = c.get("max_stable_version") or c.get("newest_version") or ""
        dl = c.get("downloads", 0)
        desc = sanitize_text(c.get("description") or "")
        out.append(
            SearchItem(
                title=f"crate: {name} v{ver} ({dl} downloads)".strip(),
                url=f"https://crates.io/crates/{name}",
                snippet=desc[:320],
                source="crates",
                sources=["crates"],
                published=str(c.get("updated_at") or ""),
                kind="dev",
            )
        )
    return out


def search_crossref(query: str, *, limit: int = 6, req_fn=http_request, timeout: float = 15.0) -> list[SearchItem]:
    """CrossRef official scholarly works API ($0 zero-key DOI & citation index)."""
    url = f"https://api.crossref.org/works?query={urllib.parse.quote(query)}&rows={max(1, min(limit, 20))}"
    _, _, raw = req_fn(
        url,
        headers={"User-Agent": "open-x-search/1.2 (+https://github.com/whiteboxlab/open-x-search)", "Accept": "application/json"},
        timeout=timeout,
    )
    data = json.loads(raw.decode("utf-8", "replace"))
    items = ((data.get("message") or {}).get("items")) or []
    out: list[SearchItem] = []
    for w in items[:limit]:
        if not isinstance(w, dict):
            continue
        titles = w.get("title") or []
        title = sanitize_text(titles[0] if isinstance(titles, list) and titles else str(titles or "")).strip()
        doi = str(w.get("DOI") or "").strip()
        link = str(w.get("URL") or (f"https://doi.org/{doi}" if doi else "")).strip()
        if not link:
            continue
        cites = w.get("is-referenced-by-count")
        pub_obj = w.get("published") or w.get("created") or {}
        dparts = pub_obj.get("date-parts") if isinstance(pub_obj, dict) else None
        first_part = dparts[0] if isinstance(dparts, list) and dparts and isinstance(dparts[0], list) and dparts[0] else []
        year = str(first_part[0]) if first_part else ""
        snip = f"CrossRef ({year}, cited_by={cites}, DOI={doi})" if cites is not None else f"CrossRef ({year}, DOI={doi})"
        out.append(
            SearchItem(
                title=title or link,
                url=link,
                snippet=snip,
                source="crossref",
                sources=["crossref"],
                published=year,
                kind="paper",
            )
        )
    return out


def search_hf_models(query: str, *, limit: int = 8, req_fn=http_request, timeout: float = 10.0) -> list[SearchItem]:
    """Hugging Face Hub official model search API ($0 zero-key, sorted by downloads)."""
    url = (
        f"https://huggingface.co/api/models?search={urllib.parse.quote(query)}"
        f"&sort=downloads&direction=-1&limit={max(1, min(limit, 20))}"
    )
    _, _, raw = req_fn(url, headers={"User-Agent": UA_PY, "Accept": "application/json"}, timeout=timeout)
    rows = json.loads(raw.decode("utf-8", "replace"))
    if not isinstance(rows, list):
        return []
    out: list[SearchItem] = []
    for m in rows[:limit]:
        if not isinstance(m, dict) or not m.get("id"):
            continue
        mid = str(m["id"])
        dl = m.get("downloads", 0)
        likes = m.get("likes", 0)
        pipe = m.get("pipeline_tag") or ""
        tags = ",".join((m.get("tags") or [])[:5])
        out.append(
            SearchItem(
                title=f"HF Model: {mid} ({pipe})".strip(),
                url=f"https://huggingface.co/{mid}",
                snippet=f"downloads={dl}, likes={likes} [{tags}]",
                source="hf_models",
                sources=["hf_models"],
                published=str(m.get("createdAt") or m.get("lastModified") or ""),
                kind="repo",
            )
        )
    return out


def search_hf_datasets(query: str, *, limit: int = 6, req_fn=http_request, timeout: float = 10.0) -> list[SearchItem]:
    """Hugging Face Hub official dataset search API ($0 zero-key, sorted by downloads)."""
    url = (
        f"https://huggingface.co/api/datasets?search={urllib.parse.quote(query)}"
        f"&sort=downloads&direction=-1&limit={max(1, min(limit, 20))}"
    )
    _, _, raw = req_fn(url, headers={"User-Agent": UA_PY, "Accept": "application/json"}, timeout=timeout)
    rows = json.loads(raw.decode("utf-8", "replace"))
    if not isinstance(rows, list):
        return []
    out: list[SearchItem] = []
    for ds in rows[:limit]:
        if not isinstance(ds, dict) or not ds.get("id"):
            continue
        did = str(ds["id"])
        dl = ds.get("downloads", 0)
        likes = ds.get("likes", 0)
        desc = sanitize_text((ds.get("description") or "").replace("\n", " "))[:240]
        out.append(
            SearchItem(
                title=f"HF Dataset: {did}",
                url=f"https://huggingface.co/datasets/{did}",
                snippet=f"downloads={dl}, likes={likes} {desc}".strip(),
                source="hf_datasets",
                sources=["hf_datasets"],
                published=str(ds.get("createdAt") or ds.get("lastModified") or ""),
                kind="repo",
            )
        )
    return out


def search_pubmed(query: str, *, limit: int = 6, req_fn=http_request, timeout: float = 12.0) -> list[SearchItem]:
    """NIH PubMed official E-utilities search + summary API ($0 zero-key biomedical/science literature)."""
    s_url = (
        f"https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi"
        f"?db=pubmed&term={urllib.parse.quote(query)}&retmode=json&retmax={max(1, min(limit, 15))}"
    )
    _, _, s_raw = req_fn(s_url, headers={"User-Agent": UA_PY, "Accept": "application/json"}, timeout=timeout)
    s_data = json.loads(s_raw.decode("utf-8", "replace"))
    ids = ((s_data.get("esearchresult") or {}).get("idlist")) or []
    if not ids:
        return []
    sum_url = (
        f"https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esummary.fcgi"
        f"?db=pubmed&id={','.join(str(i) for i in ids[:limit])}&retmode=json"
    )
    _, _, sum_raw = req_fn(sum_url, headers={"User-Agent": UA_PY, "Accept": "application/json"}, timeout=timeout)
    sum_data = json.loads(sum_raw.decode("utf-8", "replace")).get("result") or {}
    out: list[SearchItem] = []
    for pmid in ids[:limit]:
        rec = sum_data.get(str(pmid))
        if not isinstance(rec, dict):
            continue
        title = sanitize_text(rec.get("title") or "").strip()
        journal = sanitize_text(rec.get("fulljournalname") or rec.get("source") or "")
        pubdate = sanitize_text(rec.get("pubdate") or "")
        out.append(
            SearchItem(
                title=title or f"PubMed {pmid}",
                url=f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/",
                snippet=f"PubMed PMID={pmid} | {journal} ({pubdate})".strip(),
                source="pubmed",
                sources=["pubmed"],
                published=pubdate,
                kind="paper",
            )
        )
    return out


def search_dockerhub(query: str, *, limit: int = 5, req_fn=http_request, timeout: float = 10.0) -> list[SearchItem]:
    """Docker Hub official public repository search API ($0 zero-key)."""
    q = _clean_registry_query(query)
    url = f"https://hub.docker.com/v2/search/repositories/?query={urllib.parse.quote(q)}&page_size={max(1, min(limit, 15))}"
    _, _, raw = req_fn(url, headers={"User-Agent": UA_PY, "Accept": "application/json"}, timeout=timeout)
    data = json.loads(raw.decode("utf-8", "replace"))
    out: list[SearchItem] = []
    for r in (data.get("results") or [])[:limit]:
        if not isinstance(r, dict):
            continue
        name = sanitize_text(r.get("repo_name") or "")
        if not name:
            continue
        stars = r.get("star_count", 0)
        pulls = r.get("pull_count", 0)
        desc = sanitize_text(r.get("short_description") or "")
        link = f"https://hub.docker.com/_/{name}" if "/" not in name else f"https://hub.docker.com/r/{name}"
        out.append(
            SearchItem(
                title=f"Docker: {name} (★{stars}, pulls={pulls})",
                url=link,
                snippet=desc[:300],
                source="dockerhub",
                sources=["dockerhub"],
                kind="dev",
            )
        )
    return out


def search_github(query: str, *, limit: int = 8, sort: str = "", req_fn=http_request, timeout: float = 12.0) -> list[SearchItem]:
    """Search GitHub repositories (defaults to best-match relevance so unrelated mega-repos don't hijack rank #1)."""
    sort_part = f"&sort={urllib.parse.quote(sort)}" if sort else ""
    url = f"https://api.github.com/search/repositories?q={urllib.parse.quote(query)}{sort_part}&per_page={max(1, min(limit, 20))}"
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


def search_hf_papers(query: str, *, limit: int = 8, req_fn=http_request, timeout: float = 12.0) -> list[SearchItem]:
    """Hugging Face Papers search API ($0 zero-key AI/ML papers with community upvotes)."""
    url = f"https://huggingface.co/api/papers/search?q={urllib.parse.quote(query)}&limit={max(1, min(limit, 20))}"
    _, _, raw = req_fn(url, headers={"User-Agent": UA_PY, "Accept": "application/json"}, timeout=timeout)
    rows = json.loads(raw.decode("utf-8", "replace"))
    if not isinstance(rows, list):
        return []
    out: list[SearchItem] = []
    for row in rows[:limit]:
        if not isinstance(row, dict):
            continue
        paper = row.get("paper") or {}
        pid = str(paper.get("id") or "")
        title = sanitize_text(row.get("title") or paper.get("title") or "").strip()
        summary = sanitize_text(row.get("summary") or paper.get("summary") or "").strip()
        upvotes = paper.get("upvotes")
        link = f"https://huggingface.co/papers/{pid}" if pid else ""
        if not link:
            continue
        prefix = f"[HF upvotes={upvotes}] " if upvotes is not None else ""
        out.append(
            SearchItem(
                title=title or pid,
                url=link,
                snippet=(prefix + summary)[:380],
                source="hf_papers",
                sources=["hf_papers"],
                published=str(row.get("publishedAt") or paper.get("publishedAt") or ""),
                kind="paper",
            )
        )
    return out


def fetch_hf_daily_papers(*, limit: int = 10, req_fn=http_request, timeout: float = 12.0) -> list[SearchItem]:
    """Hugging Face Daily Papers trending AI research feed ($0 zero-key)."""
    url = f"https://huggingface.co/api/daily_papers?limit={max(1, min(limit, 25))}"
    _, _, raw = req_fn(url, headers={"User-Agent": UA_PY, "Accept": "application/json"}, timeout=timeout)
    rows = json.loads(raw.decode("utf-8", "replace"))
    if not isinstance(rows, list):
        return []
    out: list[SearchItem] = []
    for row in rows[:limit]:
        if not isinstance(row, dict):
            continue
        paper = row.get("paper") or {}
        pid = str(paper.get("id") or "")
        if not pid:
            continue
        title = sanitize_text(row.get("title") or paper.get("title") or pid).strip()
        summary = sanitize_text(row.get("summary") or paper.get("summary") or "").strip()
        upvotes = paper.get("upvotes")
        prefix = f"[HF daily upvotes={upvotes}] " if upvotes is not None else ""
        out.append(
            SearchItem(
                title=title,
                url=f"https://huggingface.co/papers/{pid}",
                snippet=(prefix + summary)[:360],
                source="hf_papers",
                sources=["hf_papers"],
                published=str(row.get("publishedAt") or paper.get("publishedAt") or ""),
                kind="paper",
            )
        )
    return out


def search_openalex(query: str, *, limit: int = 8, req_fn=http_request, timeout: float = 12.0) -> list[SearchItem]:
    """OpenAlex official public scholarly search API ($0 zero-key, includes citation counts)."""
    url = f"https://api.openalex.org/works?search={urllib.parse.quote(query)}&per-page={max(1, min(limit, 20))}"
    _, _, raw = req_fn(url, headers={"User-Agent": "open-x-search/1.1", "Accept": "application/json"}, timeout=timeout)
    data = json.loads(raw.decode("utf-8", "replace"))
    out: list[SearchItem] = []
    for w in (data.get("results") or [])[:limit]:
        if not isinstance(w, dict):
            continue
        title = sanitize_text(w.get("display_name") or w.get("title") or "").strip()
        ploc = w.get("primary_location") or {}
        link = str(ploc.get("landing_page_url") or w.get("doi") or w.get("id") or "").strip()
        if not link:
            continue
        cites = w.get("cited_by_count")
        year = w.get("publication_year") or ""
        snip = f"OpenAlex ({year}, cited_by={cites})" if cites is not None else f"OpenAlex ({year})"
        out.append(
            SearchItem(
                title=title or link,
                url=link,
                snippet=snip,
                source="openalex",
                sources=["openalex"],
                published=str(w.get("publication_date") or year or ""),
                kind="paper",
            )
        )
    return out


def search_stackexchange(query: str, *, site: str = "stackoverflow", limit: int = 8, req_fn=http_request, timeout: float = 10.0) -> list[SearchItem]:
    """Stack Exchange official public Q&A search API ($0 zero-key)."""
    url = (
        f"https://api.stackexchange.com/2.3/search/advanced?order=desc&sort=relevance"
        f"&q={urllib.parse.quote(query)}&site={urllib.parse.quote(site)}&pagesize={max(1, min(limit, 20))}"
    )
    _, _, raw = req_fn(url, headers={"User-Agent": UA_PY, "Accept": "application/json"}, timeout=timeout)
    data = json.loads(raw.decode("utf-8", "replace"))
    out: list[SearchItem] = []
    for it in (data.get("items") or [])[:limit]:
        if not isinstance(it, dict) or not it.get("link"):
            continue
        tags = ",".join((it.get("tags") or [])[:5])
        score = it.get("score", 0)
        ans = it.get("answer_count", 0)
        answered = "answered" if it.get("is_answered") else "open"
        out.append(
            SearchItem(
                title=sanitize_text(it.get("title") or ""),
                url=str(it["link"]),
                snippet=f"SO score={score}, answers={ans} ({answered}) [{tags}]",
                source="stackexchange",
                sources=["stackexchange"],
                kind="dev",
            )
        )
    return out


def fetch_lobsters_hot(*, limit: int = 10, req_fn=http_request, timeout: float = 10.0) -> list[SearchItem]:
    """Lobste.rs hottest engineering & systems discussions ($0 zero-key JSON)."""
    _, _, raw = req_fn("https://lobste.rs/hottest.json", headers={"User-Agent": UA_PY, "Accept": "application/json"}, timeout=timeout)
    rows = json.loads(raw.decode("utf-8", "replace"))
    if not isinstance(rows, list):
        return []
    out: list[SearchItem] = []
    for r in rows[:limit]:
        if not isinstance(r, dict):
            continue
        link = str(r.get("url") or r.get("comments_url") or "").strip()
        if not link:
            continue
        tags = ",".join((r.get("tags") or [])[:4])
        out.append(
            SearchItem(
                title=sanitize_text(r.get("title") or ""),
                url=link,
                snippet=f"Lobsters score={r.get('score', 0)}, comments={r.get('comment_count', 0)} [{tags}] | {r.get('comments_url', '')}",
                source="lobsters",
                sources=["lobsters"],
                published=str(r.get("created_at") or ""),
                kind="social",
            )
        )
    return out


def search_hf_spaces(query: str, *, limit: int = 6, req_fn=http_request, timeout: float = 10.0) -> list[SearchItem]:
    """Hugging Face Hub official Spaces search API ($0 zero-key, ranked by likes)."""
    url = (
        f"https://huggingface.co/api/spaces?search={urllib.parse.quote(query)}"
        f"&sort=likes&direction=-1&limit={max(1, min(limit, 20))}"
    )
    _, _, raw = req_fn(url, headers={"User-Agent": UA_PY, "Accept": "application/json"}, timeout=timeout)
    rows = json.loads(raw.decode("utf-8", "replace"))
    if not isinstance(rows, list):
        return []
    out: list[SearchItem] = []
    for sp in rows[:limit]:
        if not isinstance(sp, dict) or not sp.get("id"):
            continue
        sid = str(sp["id"])
        likes = sp.get("likes", 0)
        sdk = sanitize_text(sp.get("sdk") or "")
        tags = ",".join((sp.get("tags") or [])[:5])
        sdk_tag = f" ({sdk})" if sdk else ""
        out.append(
            SearchItem(
                title=f"HF Space: {sid}{sdk_tag}",
                url=f"https://huggingface.co/spaces/{sid}",
                snippet=f"likes={likes} [{tags}]" if tags else f"likes={likes}",
                source="hf_spaces",
                sources=["hf_spaces"],
                published=str(sp.get("createdAt") or sp.get("lastModified") or ""),
                kind="repo",
            )
        )
    return out


def search_europepmc(query: str, *, limit: int = 6, req_fn=http_request, timeout: float = 15.0) -> list[SearchItem]:
    """EMBL-EBI Europe PMC official open-access literature REST API ($0 zero-key)."""
    url = (
        f"https://www.ebi.ac.uk/europepmc/webservices/rest/search"
        f"?query={urllib.parse.quote(query)}&format=json&pageSize={max(1, min(limit, 20))}"
    )
    _, _, raw = req_fn(
        url,
        headers={"User-Agent": "open-x-search/1.2 (+https://github.com/whiteboxlab/open-x-search)", "Accept": "application/json"},
        timeout=timeout,
    )
    data = json.loads(raw.decode("utf-8", "replace"))
    rows = ((data.get("resultList") or {}).get("result")) or []
    out: list[SearchItem] = []
    for w in rows[:limit]:
        if not isinstance(w, dict):
            continue
        title = sanitize_text(w.get("title") or "").strip()
        doi = str(w.get("doi") or "").strip()
        pmcid = str(w.get("pmcid") or "").strip()
        pmid = str(w.get("pmid") or "").strip()
        src = str(w.get("source") or "").strip()
        wid = str(w.get("id") or "").strip()
        if pmcid:
            link = f"https://europepmc.org/article/PMC/{pmcid}"
        elif src and wid:
            link = f"https://europepmc.org/article/{src}/{wid}"
        elif doi:
            link = f"https://doi.org/{doi}"
        else:
            continue
        year = str(w.get("pubYear") or "")
        cites = w.get("citedByCount")
        journal = sanitize_text(w.get("journalTitle") or src)
        authors = sanitize_text(w.get("authorString") or "")[:120]
        meta = f"EuropePMC ({year}, cited_by={cites})" if cites is not None else f"EuropePMC ({year})"
        if doi:
            meta += f", DOI={doi}"
        if pmid:
            meta += f", PMID={pmid}"
        snip = f"{meta} | {journal} — {authors}".strip(" —|")
        out.append(
            SearchItem(
                title=title or link,
                url=link,
                snippet=snip[:360],
                source="europepmc",
                sources=["europepmc"],
                published=str(w.get("firstPublicationDate") or year or ""),
                kind="paper",
            )
        )
    return out


def search_nuget(query: str, *, limit: int = 5, req_fn=http_request, timeout: float = 10.0) -> list[SearchItem]:
    """NuGet official public Azure Search JSON API ($0 zero-key .NET/C# packages)."""
    q = _clean_registry_query(query)
    url = f"https://azuresearch-usnc.nuget.org/query?q={urllib.parse.quote(q)}&take={max(1, min(limit, 15))}"
    _, _, raw = req_fn(
        url,
        headers={"User-Agent": "open-x-search/1.2 (+https://github.com/whiteboxlab/open-x-search)", "Accept": "application/json"},
        timeout=timeout,
    )
    data = json.loads(raw.decode("utf-8", "replace"))
    rows = data.get("data") or []
    out: list[SearchItem] = []
    for pkg in rows[:limit]:
        if not isinstance(pkg, dict) or not pkg.get("id"):
            continue
        pid = sanitize_text(pkg["id"]).strip()
        ver = sanitize_text(pkg.get("version") or "").strip()
        dl = pkg.get("totalDownloads")
        desc = sanitize_text(pkg.get("description") or pkg.get("summary") or "").strip()
        title = f"NuGet: {pid} v{ver} ({dl} downloads)" if (ver and dl is not None) else f"NuGet: {pid} {ver}".strip()
        out.append(
            SearchItem(
                title=title,
                url=f"https://www.nuget.org/packages/{urllib.parse.quote(pid)}",
                snippet=desc[:320],
                source="nuget",
                sources=["nuget"],
                kind="dev",
            )
        )
    return out


def search_packagist(query: str, *, limit: int = 5, req_fn=http_request, timeout: float = 10.0) -> list[SearchItem]:
    """Packagist official PHP/Composer package search API ($0 zero-key JSON)."""
    q = _clean_registry_query(query)
    url = f"https://packagist.org/search.json?q={urllib.parse.quote(q)}&per_page={max(1, min(limit, 15))}"
    _, _, raw = req_fn(
        url,
        headers={"User-Agent": "open-x-search/1.4 (+https://github.com/whiteboxlab/open-x-search)", "Accept": "application/json"},
        timeout=timeout,
    )
    data = json.loads(raw.decode("utf-8", "replace"))
    out: list[SearchItem] = []
    for pkg in (data.get("results") or [])[:limit]:
        if not isinstance(pkg, dict) or not pkg.get("name"):
            continue
        name = sanitize_text(pkg["name"]).strip()
        link = str(pkg.get("url") or f"https://packagist.org/packages/{name}")
        dl = pkg.get("downloads", 0)
        fav = pkg.get("favers", 0)
        desc = sanitize_text(pkg.get("description") or "").strip()
        out.append(
            SearchItem(
                title=f"Packagist: {name} (downloads={dl}, ★{fav})",
                url=link,
                snippet=desc[:320],
                source="packagist",
                sources=["packagist"],
                kind="dev",
            )
        )
    return out


def search_rubygems(query: str, *, limit: int = 5, req_fn=http_request, timeout: float = 10.0) -> list[SearchItem]:
    """RubyGems official public JSON package search API ($0 zero-key)."""
    q = _clean_registry_query(query)
    url = f"https://rubygems.org/api/v1/search.json?query={urllib.parse.quote(q)}"
    _, _, raw = req_fn(
        url,
        headers={"User-Agent": "open-x-search/1.4 (+https://github.com/whiteboxlab/open-x-search)", "Accept": "application/json"},
        timeout=timeout,
    )
    rows = json.loads(raw.decode("utf-8", "replace"))
    if not isinstance(rows, list):
        return []
    out: list[SearchItem] = []
    for gem in rows[:limit]:
        if not isinstance(gem, dict) or not gem.get("name"):
            continue
        name = sanitize_text(gem["name"]).strip()
        ver = sanitize_text(gem.get("version") or "").strip()
        dl = gem.get("downloads", 0)
        link = str(gem.get("project_uri") or f"https://rubygems.org/gems/{urllib.parse.quote(name)}")
        desc = sanitize_text(gem.get("info") or "").strip()
        out.append(
            SearchItem(
                title=f"RubyGem: {name} v{ver} ({dl} downloads)".strip(),
                url=link,
                snippet=desc[:320],
                source="rubygems",
                sources=["rubygems"],
                kind="dev",
            )
        )
    return out
