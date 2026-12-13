# Open X Search

[中文文档](README.md)

A stdlib-only Python tool for searching X (Twitter) and the web, and reading tweets, X Articles, or webpages as Markdown—no third-party packages, no X login, and no browser cookies. Use it directly as an **Agent Skill** (Claude Code, Codex, OpenCode, Antigravity, Cursor) or run it as a **stdlib-only stdio MCP Server**.

### Highlights

- **No X login or cookies**: Uses public and officially authorized API endpoints instead of browser extensions or session cookies, leaving your personal X account untouched.
- **23 zero-key free channels out of the box**: Parallel fan-out across independent search, reader, and trend engines. Endpoints returning HTTP 429/503 enter a short cooldown and automatically rejoin once it expires.
- **Silent X engagement enrichment**: Free web hits pointing to `x.com` posts are automatically deduplicated across mirror domains (`x.com`, `twitter.com`, `nitter`, `fxtwitter`) and enriched with real likes, retweets, bookmarks, views, and full text via `$0` FxEmbed.
- **Optional free API keys**: Run `doctor` to see active zero-key channels plus 8 optional no-credit-card API keys (TwitterAPI.io, Monid, Exa, Tavily, Serper, Firecrawl, Jina, Linkup) and optional self-hosted SearXNG.

---

## Quick Start (Python 3.10+, No `pip install`)

```bash
git clone https://github.com/whiteboxlab/open-x-search.git
cd open-x-search

# Check active zero-key channels & optional free no-card keys
python scripts/xsearch.py doctor

# Search X with 0 keys (deduplicated + auto-enriched metrics)
python scripts/xsearch.py x "Nano Banana 3" --limit 10

# Real-time X search with time window & min-likes filter
python scripts/xsearch.py x "AI agents" --hours 24 --min-likes 50 --limit 10

# Multi-engine web / news / dev / social / paper search
python scripts/xsearch.py search "LLM agent memory" --scope all --limit 12

# Read X posts, full X Articles, or public webpages as Markdown
python scripts/xsearch.py read "https://x.com/sundarpichai/status/2130354457565421885"
python scripts/xsearch.py read "https://example.com/blog-post"

# Threads, replies, user timelines, and live trends
python scripts/xsearch.py replies "https://x.com/sundarpichai/status/2130354457565421885"
python scripts/xsearch.py user sundarpichai --limit 5
python scripts/xsearch.py trends --source all --limit 10
```

## Optional 1-Minute Free Keys (No Credit Card)

Save any free key into your local user config (never written to the repo, never printed in plaintext):

```bash
python scripts/xsearch.py setup --set TWITTERAPI_IO_KEY=<YOUR_KEY>
python scripts/xsearch.py setup --set MONID_API_KEY=<YOUR_KEY>
```

See [references/free-keys-guide.md](references/free-keys-guide.md) (in Chinese, includes direct signup links) for signup URLs and free allowances.

## Stdio MCP Server (Zero Dependencies)

```json
{
  "mcpServers": {
    "open-x-search": {
      "command": "python",
      "args": ["/path/to/open-x-search/scripts/xsearch.py", "mcp"]
    }
  }
}
```

## Tests

```bash
python -m unittest discover -s tests -v
```

## License

[MIT](LICENSE)
