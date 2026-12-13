# Optional Free API Keys Guide (No Credit Card Required)

Out of the box, **23 zero-key free channels** work immediately after installation. If you want minute-level real-time X search, native `min_faves` filtering, stable user timelines, or higher rate limits on shared IPs, you can add any of the free keys below.

Every service listed here offers a free tier with **no credit card required**.

---

## Recommended Priority Order

| Priority | Service | Env / Config Key | Free Allowance (No Card) | What It Unlocks | Signup URL |
| :---: | :--- | :--- | :--- | :--- | :--- |
| **1** | **TwitterAPI.io** | `TWITTERAPI_IO_KEY` | **10,000 credits** via Google sign-in (~666 tweets, 31 days; auto-throttled to 5.2s) | Minute-level real-time X search, native `min_faves` filter, and reliable user timelines | `https://twitterapi.io/dashboard` |
| **2** | **Monid** | `MONID_API_KEY` | **$1.00 bonus** + free tier (**200/day** `sft` social + **500/hr** `tinyfish` web) | Free X search with metrics, Reddit search, YouTube transcripts, TikTok, and TinyFish web search | `https://app.monid.ai/access/api-keys` |
| **3** | **Exa** | `EXA_API_KEY` | **$10/month recurring** (~2,500 searches/month) | Neural semantic search and highlights without shared-IP limits | `https://dashboard.exa.ai/api-keys` |
| **4** | **Tavily** | `TAVILY_API_KEY` | **1,000 searches/month recurring** | Clean LLM-ready English and Chinese search results without anonymous 429s | `https://app.tavily.com/` |
| **5** | **Serper** | `SERPER_API_KEY` | **2,500 free queries** (starter grant) | Sub-second Google SERP JSON with high `site:x.com` precision | `https://serper.dev/api-key` |
| **6** | **Firecrawl** | `FIRECRAWL_API_KEY` | **1,000 credits/month** (~500 searches/scrapes) | Search plus Markdown scraping for stricter sites | `https://www.firecrawl.dev/app/api-keys` |
| **7** | **Jina AI** | `JINA_API_KEY` | **10M free tokens** (~1,000 searches/reads) | Authenticated `r.jina.ai` webpage reader and `s.jina.ai` search | `https://jina.ai/api-dashboard/key-manager` |
| **8** | **Linkup** | `LINKUP_API_KEY` | **4,000 free queries** (starter grant) | Cited web research results | `https://app.linkup.so/` |

> **Self-hosted option**: Point `SEARXNG_URL` to your own SearXNG instance (`https://your-searxng.example.com`) for unlimited private metasearch.
>
> **Note**: Services whose free tiers currently require a credit card (such as Brave Search API and Desearch) are omitted from this table.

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
xsearch setup --set TWITTERAPI_IO_KEY=<YOUR_KEY>
```

Or export as a standard environment variable:

```bash
# macOS / Linux (~/.zshrc or ~/.bashrc)
export TWITTERAPI_IO_KEY="<YOUR_KEY>"
```

```powershell
# Windows PowerShell
[Environment]::SetEnvironmentVariable("TWITTERAPI_IO_KEY", "<YOUR_KEY>", "User")
```

Verify active channels anytime with:

```bash
xsearch doctor
```
