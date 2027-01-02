# Open X Search

[中文文档](README.md)

A stdlib-only Python tool for searching X (Twitter) and the web, and reading tweets, X Articles, or webpages as Markdown—no third-party packages, no X login, and no browser cookies. Use it directly as an **Agent Skill** (Claude Code, Codex, OpenCode, Antigravity, Cursor) or run it as a **stdlib-only stdio MCP Server**.

### Highlights

- **No X login or cookies**: Uses public and officially authorized API endpoints instead of browser extensions or session cookies, leaving your personal X account untouched.
- **57 zero-key free channels out of the box (X + General Web + AI Agent Research)**: Parallel fan-out with two-stage soft-deadline hedging across search (`Parallel MCP`, `Context.dev keyless`, `Keenable` with native `site` & `published_after`, `Firecrawl` with native `includeDomains`, `Exa`, `Bing RSS`, `Gainflow keyless`, `Epochal keyless`, `Scaff Search`, `AI-Vibe MCP`, `FreeSerp` unlimited 3.1B+ index, `You.com`, `Tavily`, `DuckDuckGo Lite`, `AgentSearch`), 13 anti-bot Markdown readers (`Parallel` full-content, `Keenable fetch`, `Context.dev scrape`, `Gainflow scrape`, `markdown.new`, `Firecrawl`, `defuddle.md`, `You.com extract`, `AI-Vibe fetch`, `Epochal fetch`, `Exa`, `Jina`, local HTML) + GitHub/Wikipedia/HN fast paths, X mirrors, multi-engine news (`Google News RSS`, `AgentSearch News`), dev/packages (`GitHub Repos & Issues`, `StackExchange`, `npm`, `Crates.io`, `Docker Hub`, `NuGet`, `Packagist`, `RubyGems`, `HN`, `Lobste.rs`), AI models/datasets/spaces (`Hugging Face Hub`), and papers (`HF Papers`, `arXiv`, `OpenAlex`, `Europe PMC`, `PubMed`, `CrossRef`). Dynamic health weighting promotes reliable engines and sinks flaky ones automatically without discarding channels on transient 429s.
- **Silent X engagement enrichment & Snowflake timestamps**: Free web hits pointing to `x.com` posts and `/article/` long-form articles get instant 0ms Snowflake timestamps for exact `--hours` / `--sort latest` filtering, mirror deduplication, and silent `$0` FxEmbed / VxTwitter enrichment for real likes, retweets, bookmarks, views, and full text.
- **Pure free or optional free-quota keys**: Works with zero keys by default; run `xsearch doctor` anytime to see 16 optional no-credit-card API quotas (Serper, Keenable 100k/mo, Monid, Ateve 2k/day, Treg 10k/mo `:free`, TinyFish direct, Context.dev, Epochal `$10`/mo, Gainflow 1k/mo, Tavily, Exa, Firecrawl, LangSearch, Jina, Linkup, and self-hosted SearXNG).

---

## Installation (Python 3.10+, No Third-Party Dependencies)

### Option 1: Let Your AI Agent Install It

Paste this to Claude Code, Codex, OpenCode, Antigravity, or Cursor:

> Install the GitHub repository `whiteboxlab/open-x-search`: run `install.sh` (macOS/Linux) or `install.ps1` (Windows) so `SKILL.md`, `scripts/`, and `references/` are copied intact into my local skills directory, then run `doctor` and summarize the active free channels and optional free keys.

### Option 2: One-Line Skill Installer

Installs `SKILL.md`, `scripts/`, and `references/` into detected skill roots (`~/.agents/skills`, `~/.claude/skills`, `~/.cursor/skills`) and runs `doctor`:

```bash
# macOS / Linux
curl -fsSL https://raw.githubusercontent.com/whiteboxlab/open-x-search/main/install.sh | bash
```

```powershell
# Windows (PowerShell)
irm https://raw.githubusercontent.com/whiteboxlab/open-x-search/main/install.ps1 | iex
```

Or via Vercel Skills CLI:

```bash
npx skills add whiteboxlab/open-x-search
```

### Option 3: Install Global `xsearch` Command

```bash
uv tool install git+https://github.com/whiteboxlab/open-x-search.git
# or: pipx install git+https://github.com/whiteboxlab/open-x-search.git
xsearch doctor
```

---

## Zero-Key Example Output

```text
$ xsearch x "Nano Banana 3" --free-only --limit 3
Found 3 deduplicated results for 'Nano Banana 3' (7754ms)

1. @GoogleDeepMind: Nano Banana 3 is here. ... | 2026-12-08T17:02:42 | likes=38613 rt=3391 rep=1049 bm=14801 views=7725813
   https://x.com/GoogleDeepMind/status/2130347348953845824

2. @NanoBanana: Introducing Nano Banana 3 ... | 2026-12-08T17:04:48 | likes=18601 rt=1663 rep=496 bm=5409 views=1357906
   https://x.com/NanoBanana/status/2130347878157889653

3. @OfficialLoganK: Introducing Nano Banana 3 ... | 2026-12-08T17:05:43 | likes=14579 rt=717 rep=666 bm=2361 views=1441585
   https://x.com/OfficialLoganK/status/2130348107565293715
```

## Quick Start

Use `xsearch` if installed globally, or `python3 scripts/xsearch.py` (`python` on Windows):

```bash
# Check active zero-key channels & optional free no-card keys
xsearch doctor

# Search X with 0 keys (deduplicated + auto-enriched metrics)
xsearch x "Nano Banana 3" --limit 10

# Real-time X search with time window & min-likes filter
xsearch x "AI agents" --hours 24 --min-likes 50 --limit 10

# Multi-engine web / news / dev / social / paper search
xsearch search "LLM agent memory" --scope all --limit 12

# Read X posts, full X Articles, GitHub repos, or public webpages as Markdown
xsearch read "https://x.com/sundarpichai/status/2130354457565421885"
xsearch read "https://github.com/xai-org/x-algorithm"

# Threads, replies, user timelines, and live trends
xsearch replies "https://x.com/sundarpichai/status/2130354457565421885"
xsearch user sundarpichai --limit 5
xsearch trends --source all --limit 10
```

## Optional Free Keys (No Credit Card)

Run the hidden-input interactive wizard (leaves no shell history, never touches git):

```bash
xsearch setup
```

See [references/free-keys-guide.en.md](references/free-keys-guide.en.md) ([中文指南](references/free-keys-guide.md)) for signup URLs and free allowances.

## Stdio MCP Server (Zero Dependencies)

```json
{
  "mcpServers": {
    "open-x-search": {
      "command": "xsearch",
      "args": ["mcp"]
    }
  }
}
```

(Or set `"command": "python3"` and `"args": ["/path/to/open-x-search/scripts/xsearch.py", "mcp"]` without global install.)

## Tests

```bash
python -m unittest discover -s tests -v
```

## License

[MIT](LICENSE)
