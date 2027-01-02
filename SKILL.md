---
name: open-x-search
description: >-
  Zero-login, zero-cookie, multi-engine X (Twitter), general web, and AI
  research meta-search engine plus a universal webpage and X Article reader.
  Works out of the box with 57 zero-key free channels (concurrent fan-out,
  dynamic health ranking, soft deadline hedging, Snowflake tweet timestamp
  decoding, bot-wall reader failover, cross-source deduplication, and silent X
  engagement enrichment) and optionally lets users claim 16 free no-credit-card
  API quotas. Use whenever searching X/Twitter, general web, news, dev/code/packages,
  AI models/datasets/spaces/papers, tracking X accounts or trends, reading tweets/X Articles/
  HN threads/GitHub files/webpages as clean Markdown without touching browser cookies.
---

# Open X Search

Zero-dependency Python (3.10+ stdlib only) search and reading tool for AI agents. Uses public and officially authorized APIs without browser cookies, handling rate-limit retries and channel cooldowns in the background.

## Core Principles for the Agent

1. **Zero noise by default**: Never dump raw HTTP 429/503 errors or internal retry logs at the user unless they explicitly ask for diagnostics (`--verbose` or `doctor`). The script automatically runs channels in parallel, cools down rate-limited endpoints, and recovers them when cooldown expires.
2. **Pure free first, let the user decide on optional free-quota keys**: All 57 Tier 0 zero-key channels work immediately after installation with zero signup. Always answer the user's search/read request first. On first run or when the user asks for higher recall/speed, briefly ask whether they prefer staying 100% zero-key free or want to claim 1–3 optional free no-credit-card API quotas (pointing them to `xsearch doctor` or `references/free-keys-guide.md`).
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

### 2. Multi-Engine Web / News / Dev / Social / Papers / AI Search (`search`)
```bash
# Full web + news + HN + GitHub + StackExchange + Wikipedia fused & deduplicated
python scripts/xsearch.py search "OpenAI release" --scope all --limit 12

# Narrow scope: all | web | news | dev | social | papers | ai
python scripts/xsearch.py search "OpenAI" --cn --scope news --limit 10
python scripts/xsearch.py search "qwen reasoning" --scope ai --limit 8
python scripts/xsearch.py search "multi-agent memory" --scope papers --limit 6
python scripts/xsearch.py search "mcp server python" --scope dev --limit 8
```

### 3. Universal URL Reader (`read`, `thread`, `replies`)
Automatically detects X posts and X Articles (both `/status/<id>` and `/article/<id>`, via `$0` FxEmbed -> VxTwitter -> Syndication), fast-path structured sources (GitHub README & `/blob/` raw source, Wikipedia API full plaintext, Hacker News thread + top comments, arXiv `/pdf/` -> clean text), or general webpages (dynamically ranks 13 keyless readers: `Parallel web_fetch` full Markdown, `Keenable fetch`, `Context.dev scrape`, `Gainflow scrape`, `markdown.new`, `Firecrawl keyless scrape`, `defuddle.md`, `You.com free extract`, `AI-Vibe fetch`, `Epochal fetch`, `Exa web_fetch`, `Jina`, and local HTML parser, plus optional `Keenable` / `Ateve` / `Treg :free` / `Epochal` / `Gainflow` / `TinyFish` / `Context.dev` / `Monid TinyFish fetch` — automatically failing over on Cloudflare/bot-wall challenge pages).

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
# Instant offline status of all 57 Tier-0 free channels + 16 active optional free-quota keys
python scripts/xsearch.py doctor

# Live-probe every channel with latency, item counts, and dynamic effective weights
python scripts/xsearch.py doctor --live

# Save optional free key locally (never stored inside the repo)
python scripts/xsearch.py setup --set MONID_API_KEY=<key>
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
   - **Pure zero-key free mode (already active)**: 57 zero-key free channels covering X search/reading/articles/replies, proxy-resilient general web search (`Parallel MCP`, `Context.dev keyless`, `Keenable` with native `site` & `published_after`, `Firecrawl`, `Exa`, `Bing RSS`, `Gainflow keyless`, `Epochal keyless`, `Scaff Search`, `AI-Vibe MCP`, `FreeSerp`, `You.com`, `Tavily`, `DuckDuckGo Lite`, `AgentSearch`), 13 anti-bot webpage-to-Markdown readers (`Parallel`, `Keenable fetch`, `Context.dev scrape`, `Gainflow scrape`, `markdown.new`, `Firecrawl`, `defuddle.md`, `You.com extract`, `AI-Vibe fetch`, `Epochal fetch`, `Exa`, `Jina`, local HTML) + GitHub/Wikipedia/HN fast paths, multi-engine news (`Google News RSS`, `AgentSearch News`), dev/code/packages (`GitHub Repos & Issues`, `StackExchange`, `npm`, `Crates.io`, `Docker Hub`, `NuGet`, `Packagist`, `RubyGems`, `HN`, `Lobste.rs`), AI models/datasets/spaces (`Hugging Face Hub`), and academic papers (`HF Papers`, `arXiv`, `OpenAlex`, `Europe PMC`, `PubMed`, `CrossRef`).
   - **Optional free no-credit-card quotas (user's choice)**: Read [free-keys-guide.md](references/free-keys-guide.md) (Chinese) or [free-keys-guide.en.md](references/free-keys-guide.en.md) (English) and let the user choose whether to stay 100% zero-key or claim 1–3 free quotas (`KEENABLE_API_KEY`, `ATEVE_API_KEY`, `TREG_API_KEY`, `EPOCHAL_API_KEY`, `GAINFLOW_API_KEY`, `SERPER_API_KEY`, `MONID_API_KEY`, `TINYFISH_API_KEY`, `CONTEXT_DEV_API_KEY`, etc.).
2. Let the user run interactive `xsearch setup` (hidden prompt, leaves no shell history), or set an OS environment variable, or pass `xsearch setup --set KEY=VALUE`.
