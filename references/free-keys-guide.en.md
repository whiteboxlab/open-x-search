# Optional Free API Keys Guide (No Credit Card Required)

Out of the box, **57 zero-key free channels** work immediately after installation. You can stay 100% zero-key free forever, or optionally claim any of the free no-credit-card quotas below for higher Google SERP precision, headless webpage rendering, or dedicated monthly limits.

Every active service listed here offers a free tier with **no credit card required**.

---

## Recommended Optional Free Quotas

| Priority | Service | Env / Config Key | Free Allowance (No Card) | What It Unlocks | Signup URL |
| :---: | :--- | :--- | :--- | :--- | :--- |
| **1** | **Keenable** | `KEENABLE_API_KEY` | **100,000 requests/month recurring** (search & fetch) | Dedicated org limits, sub-second EN/CN `site:x.com` search and full Markdown fetch | `https://app.keenable.ai/signup` |
| **2** | **Serper** | `SERPER_API_KEY` | **2,500 free queries** (starter grant) | Sub-second Google SERP JSON with top `site:x.com` precision | `https://serper.dev/api-key` |
| **3** | **Monid** | `MONID_API_KEY` | **$1.00 bonus** + free tier (**200/day** `sft` social + **500/hr** `tinyfish` search + **1,000/day** `tinyfish` fetch) | Free X search with metrics, Reddit search, fast TinyFish web/X search, and headless Markdown page fetch | `https://app.monid.ai/access/api-keys` |
| **4** | **Ateve** | `ATEVE_API_KEY` | **1,000 searches/day + 1,000 fetches/day recurring** | High-freshness AI search (domain/date filters) and clean Markdown fetch | `https://ateve.ai/keys` |
| **5** | **Treg (`:free`)** | `TREG_API_KEY` | **10,000 calls/month recurring** (~350/day, `:free` enforces $0 billing) | Single key for `$0` X posts search, Google organic SERP & Markdown page extraction | `https://treg.to/app` |
| **6** | **TinyFish (Direct)** | `TINYFISH_API_KEY` | **Permanently free at $0 wallet**: **30 req/min** search + **150 URLs/min** fetch | Direct TinySearch (native domain & date filters) + headless-browser Markdown TinyFetch | `https://agent.tinyfish.ai/` |
| **7** | **Context.dev** | `CONTEXT_DEV_API_KEY` | **1,000 free credits** (up to **10,000** search results or 1,000 scrapes) | Dedicated quota for high-recall EN/CN `site:x.com` search and sub-second Markdown scraping | `https://www.context.dev/dashboard/api-keys` |
| **8** | **Tavily** | `TAVILY_API_KEY` | **1,000 searches/month recurring** | Clean LLM-ready English and Chinese search results without anonymous 429s | `https://app.tavily.com/` |
| **9** | **Exa** | `EXA_API_KEY` | **$10/month recurring** (~2,500 searches/month) | Neural semantic search and highlights without shared-IP limits | `https://dashboard.exa.ai/api-keys` |
| **10** | **Epochal** | `EPOCHAL_API_KEY` | **$10/month recurring** (personal account, no card) | Dedicated limits for EN/CN Markdown web search and live page fetch | `https://console.epochal.com/` |
| **11** | **Gainflow** | `GAINFLOW_API_KEY` | **1,000 credits/month recurring** | Dedicated monthly limits for sub-second EN/CN search and Markdown scraping | `https://gainflow.ai/` |
| **12** | **Firecrawl** | `FIRECRAWL_API_KEY` | **1,000 credits/month** (~500 searches/scrapes) | Search plus Markdown scraping for stricter sites | `https://www.firecrawl.dev/app/api-keys` |
| **13** | **Jina AI** | `JINA_API_KEY` | **10M free tokens** (~1,000 searches/reads) | Authenticated `r.jina.ai` webpage reader and `s.jina.ai` search | `https://jina.ai/api-dashboard/key-manager` |
| **14** | **Linkup** | `LINKUP_API_KEY` | **4,000 free queries** (starter grant) | Cited web research results | `https://app.linkup.so/` |
| **15** | **LangSearch** | `LANGSEARCH_API_KEY` | **Daily resetting** free AI web search allowance | Agent-oriented web & X search with clean summaries | `https://langsearch.com/` |

> **Self-hosted option**: Point `SEARXNG_URL` to your own SearXNG instance (`https://your-searxng.example.com`) for unlimited private metasearch.
>
> **Status note**: `TwitterAPI.io` (`TWITTERAPI_IO_KEY`) permanently discontinued its API effective December 19, 2026 (`HTTP 410`) and is no longer recommended. Services whose free tiers require a credit card (such as Brave Search API and Desearch) are omitted.

---

## How to Save Keys Safely

### Option A: Interactive hidden prompt (recommended — leaves no shell history)

```bash
xsearch setup
# or: python3 scripts/xsearch.py setup
```

Keys are saved locally under your user config directory (`~/.config/open-x-search/config.json` with `0600` permissions on macOS/Linux, or `%APPDATA%\open-x-search\config.json` on Windows) and never touch your git repo.

### Option B: Non-interactive CLI or environment variable

```bash
xsearch setup --set MONID_API_KEY=<YOUR_KEY>
```

Or export as a standard environment variable:

```bash
# macOS / Linux (~/.zshrc or ~/.bashrc)
export MONID_API_KEY="<YOUR_KEY>"
```

```powershell
# Windows PowerShell
[Environment]::SetEnvironmentVariable("MONID_API_KEY", "<YOUR_KEY>", "User")
```

Verify active channels anytime with:

```bash
xsearch doctor --live
```
