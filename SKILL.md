---
name: open-x-search
description: >-
  Zero-login, zero-cookie, multi-engine X (Twitter) and web meta-search engine
  plus a webpage and X Article reader. Works out of the box with 23 zero-key
  free channels (concurrent fan-out, automatic cooldown recovery, cross-source
  deduplication, and silent X engagement enrichment) and optionally supports
  free no-credit-card API keys. Use whenever searching X/Twitter, tracking X
  accounts or trends, reading tweets/X Articles/comments, fetching clean
  Markdown from any webpage, or gathering deduplicated web/news/tech/CN
  hotlist intelligence without touching the user's browser account.
---

# Open X Search

Zero-dependency Python (3.10+ stdlib only) search and reading tool for AI agents. Uses public and officially authorized APIs without browser cookies, handling rate-limit retries and channel cooldowns in the background.

## Core Principles for the Agent

1. **Zero noise by default**: Never dump raw HTTP 429/503 errors or internal retry logs at the user unless they explicitly ask for diagnostics (`--verbose` or `doctor`). The script automatically runs channels in parallel, cools down rate-limited endpoints, and recovers them when cooldown expires.
2. **Work first, suggest upgrades gently**: All 23 Tier 0 zero-key channels work immediately after installation. Always answer the user's search/read request first. Only if this is the user's first run, or they ask for minute-level recent X posts (`--hours 24 --min-likes 50`) without `TWITTERAPI_IO_KEY` configured, add a short one-line note pointing them to `doctor` or `references/free-keys-guide.md` to unlock free no-card upgrade keys.
3. **Always prefer `--json` when chaining analysis**: Parse structured JSON cleanly, cite original X/web URLs, and never invent engagement numbers.
4. **Never expose secrets**: Keys are stored via `setup --set KEY=VALUE` in user config (or environment variables) and are automatically masked in output and errors.

## Script Entrypoint

1. Prefer the installed short command `xsearch` if it is on `PATH` (installed via `uv tool install` / `pipx` / `pip`).
2. Otherwise locate `scripts/xsearch.py` relative to this skill directory and invoke it with `python3` (macOS/Linux), `python` (Windows), or `uv run --no-project python`. On Windows, set `PYTHONUTF8=1` when the host shell does not default to UTF-8.

## Command Routing Guide

### 1. Search X / Twitter (`x`)
Fans out across active X & web engines, deduplicates mirror URLs (`x.com`, `twitter.com`, `nitter`, `fxtwitter`) into canonical tweet IDs, ranks via weighted RRF, and silently enriches free-search hits with real likes/retweets/bookmarks/views/full text via `$0` FxEmbed.

```bash
# Works with 0 keys (auto-enriches likes/views/text)
python scripts/xsearch.py x "Nano Banana 3" --limit 10

# Recent Chinese viral X posts (best with free TWITTERAPI_IO_KEY)
python scripts/xsearch.py x "AI" --cn --hours 24 --min-likes 50 --limit 10

# Force zero-key channels only (avoids spending API trial credits)
python scripts/xsearch.py x "Claude Code" --free-only --limit 10
```

### 2. Multi-Engine Web / News / Dev / Social / Papers Search (`search`)
```bash
# Full web + news + HN + GitHub + Wikipedia fused & deduplicated
python scripts/xsearch.py search "OpenAI release" --scope all --limit 12

# Narrow scope: web | news | dev | social | papers
python scripts/xsearch.py search "AI agent tutorials" --cn --scope news --limit 10
python scripts/xsearch.py search "multi-agent memory" --scope papers --limit 6
```

### 3. Universal URL Reader (`read`, `thread`, `replies`)
Automatically detects whether the URL is an X post/X Article (uses `$0` FxEmbed -> VxTwitter -> Syndication cascade) or a general webpage (cascades `markdown.new` -> `defuddle.md` -> `Exa web_fetch` -> `Jina` -> local HTML parser).

```bash
python scripts/xsearch.py read "https://x.com/user/status/1234567890123456789"
python scripts/xsearch.py read "https://example.com/some-article" --max-chars 16000
python scripts/xsearch.py thread "https://x.com/user/status/1234567890123456789"
python scripts/xsearch.py replies "https://x.com/user/status/1234567890123456789" --count 20
```

### 4. Monitor an X Account (`user`)
Fetches profile stats (`$0` FxEmbed v1) and latest posts via the healthiest available route (`TwitterAPI.io` -> `Nitter RSS` pool -> free web index + FxEmbed enrichment).

```bash
python scripts/xsearch.py user sundarpichai --limit 8
python scripts/xsearch.py user sundarpichai --free-only --limit 5
```

### 5. Live Trends & Hotlists (`trends`)
```bash
python scripts/xsearch.py trends --source x --region global --limit 15
python scripts/xsearch.py trends --source cn --platform weibo --limit 15
python scripts/xsearch.py trends --source tech --limit 10
python scripts/xsearch.py trends --source all --limit 8
```

### 6. Inspect Channels & Guide Free Key Setup (`doctor`, `setup`, `balance`)
Run `doctor` when the user asks what search engines are enabled, why a filter returned few results, or how to upgrade for free without a credit card.

```bash
# Instant offline status of all 23 Tier-0 free channels + 8 optional free keys (+ SearXNG)
python scripts/xsearch.py doctor

# Live-probe every channel with latency
python scripts/xsearch.py doctor --live

# Save optional free key locally (never stored inside the repo)
python scripts/xsearch.py setup --set TWITTERAPI_IO_KEY=<key>

# Check remaining TwitterAPI.io free/recharge credits ($0)
python scripts/xsearch.py balance
```

### 7. Optional Stdio MCP Server Mode (`mcp`)
If the user wants MCP tool registration in Claude Desktop, Cursor, OpenCode, or Windsurf (zero `npm` or `pip` install needed):

```json
{
  "mcpServers": {
    "open-x-search": {
      "command": "python",
      "args": ["<path-to-skill>/scripts/xsearch.py", "mcp"]
    }
  }
}
```

## Progressive Onboarding Checklist (First-Time Users)

When a user installs this skill for the first time or asks how to get the best search quality:

1. Run `xsearch doctor` (or `python scripts/xsearch.py doctor`) and summarize in plain language:
   - **Already active out of the box**: 23 zero-key free channels covering X reading/articles/replies, multi-engine web + `site:x.com` search, webpage-to-Markdown reading, X trends, Chinese hotlists, Hacker News, GitHub, arXiv, and Wikipedia.
   - **Recommended 1-minute free upgrades (no credit card required)**: Read [free-keys-guide.md](references/free-keys-guide.md) (Chinese) or [free-keys-guide.en.md](references/free-keys-guide.en.md) (English) and recommend only the 1-3 keys matching the user's goal (start with `TWITTERAPI_IO_KEY` for real-time X + `MONID_API_KEY` for 200/day free social & 500/hr TinyFish + `TAVILY_API_KEY` or `EXA_API_KEY` for recurring monthly web credits).
2. Let the user run interactive `xsearch setup` (hidden prompt, leaves no shell history), or set an OS environment variable, or pass `xsearch setup --set KEY=VALUE`.
