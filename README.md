# Open X Search

[English](README.en.md)

基于 Python 标准库的 X（Twitter）与全网多引擎搜索、正文读取工具，不用装第三方依赖，也不用登录 X 账号或读取浏览器 Cookie。既可以作为 **Agent Skill** 给 Claude Code / Codex / Antigravity / OpenCode / Cursor / 豆包调用，也可以一行启动为纯标准库 MCP Server。

### 核心特点

- **不登录 X 账号**：全程走公开与官方授权接口，不读写浏览器 Cookie、也不挂浏览器扩展，不会牵连个人 X 账号。
- **57 个免配置免费通道开箱可用（覆盖 X + 通用全网 + AI Agent 检索）**：搜索时后台并发请求多路引擎并带双档软截止防慢源拖尾；按真实成功率与延迟动态调整权重和排序（抗代理稳源自动排前，波动或 429 渠道短暂冷却并自动靠后兜底，不轻删渠道）。
- **免费搜 X 带点赞、浏览与精确时间窗**：对免费引擎捞出的 `x.com` 推文和 `/article/` 长文自动用 Snowflake ID 零耗时解码精确发布时间，先按 `--hours` 预筛再并发调 `$0` `FxEmbed` / `VxTwitter` 补齐正文、X Article 长文标题、点赞、转发、收藏与浏览数，跨源去重排序。
- **纯免费与免绑卡免费额度自由选**：不配任何 Key 就能全功能跑通；想进一步拉高 Google 索引精准度、免费真浏览器渲染抓取或避开共享 IP 限流，跑一次 `xsearch doctor` 就能看到 16 个可选免绑卡免费 Key，按需自选配置。

---

## 安装方式（任选其一，只需 Python 3.10+）

### 方式 1：一句话让你的 AI 自动安装（最省事）

把下面这段直接复制发给 Claude Code、Codex、OpenCode、Antigravity、Cursor 或豆包即可：

> 请帮我安装 GitHub 仓库 `whiteboxlab/open-x-search`：克隆仓库后运行里面的 `install.ps1`（Windows）或 `install.sh`（macOS/Linux），把 `SKILL.md`、`scripts/` 和 `references/` 完整安装到我本机的 Skills 目录，然后运行一次 `doctor` 告诉我当前开箱可用的免费通道和推荐领取的免费 Key。

### 方式 2：一行脚本安装 Skill（自动识别本机 AI 工具目录）

会自动把 `SKILL.md`、`scripts/` 和 `references/` 完整安装到本机已有的 `~/.agents/skills`、`~/.claude/skills`、`~/.cursor/skills` 目录，并自动运行一次 `doctor`：

```powershell
# Windows (PowerShell)
irm https://raw.githubusercontent.com/whiteboxlab/open-x-search/main/install.ps1 | iex
```

```bash
# macOS / Linux
curl -fsSL https://raw.githubusercontent.com/whiteboxlab/open-x-search/main/install.sh | bash
```

也可以通过 Vercel Skills CLI 直接安装：

```bash
npx skills add whiteboxlab/open-x-search
```

### 方式 3：安装全局短命令 `xsearch`（跨平台统一命令）

不想每次敲 `python3 /path/to/scripts/xsearch.py`，可以直接装出全局 `xsearch` 命令（零第三方依赖）：

```bash
uv tool install git+https://github.com/whiteboxlab/open-x-search.git
# 或者：pipx install git+https://github.com/whiteboxlab/open-x-search.git
xsearch doctor
```

---

## 零 Key 实测效果示例

不配任何 API Key，直接搜 X 会自动并发去重并补齐赞、转发、收藏与浏览数：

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

---

## 通道一览（57 个免配置免费通道 + 16 个可选免绑卡 Key）

### 开箱即用（免注册、免 Key）

| 能力 | 内置免费通道（按抗代理稳定性排序） | 说明 |
| :--- | :--- | :--- |
| **X / 通用全网融合搜索** | Parallel Hosted MCP、Context.dev Keyless、Keenable Public JSON（原生 `site` 与 `published_after` 精准搜 X）、Firecrawl Keyless MCP（原生 `includeDomains` 精准搜 X）、Exa Hosted MCP、Bing RSS、Gainflow Keyless、Epochal Keyless、Scaff Search JSON、AI-Vibe Public MCP、FreeSerp（31 亿网页不限日额）、You.com Free MCP、Tavily Keyless、DuckDuckGo Lite、AgentSearch | 多引擎并发查询 + 软截止防拖尾 + 关键词相关性加权 + 动态权重重排 + 跨源 URL 去重（自动折叠 `x.com` / `twitter.com` / `/article/` / `nitter` / `fxtwitter` 及 `?lang=` 重复链接） |
| **读 X 推文 / 长文 / 评论** | FxEmbed (v1 + thread + conversation)、VxTwitter、Nitter RSS Pool、X Official Syndication | 免费读单帖全文、完整 **X Article 长文**（兼容 `/status/` 与 `/article/` 链接）、串推与评论区，自动给搜索结果补齐赞/藏/浏览数据 |
| **通用网页与专属快读** | GitHub README & `/blob/` 源码直读（带 REST API 兜底）、Wikipedia 全文 API、Hacker News 讨论树 API、arXiv `/pdf/` 自动转正文、Parallel `web_fetch` 全文模式、Keenable Public Fetch、Context.dev Keyless Scrape、Gainflow Keyless Scrape、markdown.new、Firecrawl Keyless Scrape、defuddle.md、You.com Free Extract、AI-Vibe Public Fetch、Epochal Keyless Fetch、Exa `web_fetch_exa`、Jina Reader、本地 HTML 提取器 | 13 路免 Key 阅读器动态健康级联提取正文，内置 Cloudflare / 验证码盾页面识别自动切源，自带 SSRF 内网防护 |
| **开发、AI 与学术情报** | GitHub Repos & Issues、StackExchange、npm、Crates.io、Docker Hub、NuGet、Packagist、RubyGems、Hugging Face（Models / Datasets / Spaces / Papers）、arXiv、OpenAlex、Europe PMC、PubMed、CrossRef、Hacker News、Lobste.rs、Wikipedia | 支持 `--scope dev` / `ai` / `papers` 垂直聚合与 arXiv/HF 跨源论文去重 |
| **新闻与全球热榜** | Google News RSS + AgentSearch News MCP + 多源中文/英文新闻融合、Trends24 / GetDayTrends（X 多国热搜）、NewsNow（微博/知乎/V2EX/IT 之家等） | 支持 `--cn` 中文强偏置，一条命令汇总海外与中文热榜 |

> **阅读边界说明**：公开网页、X 推文、X Article 长文、GitHub 仓库与源码、维基、HN 讨论树、博客和论文均可直接提取正文；强登录墙或付费墙站点（如知乎、微信公众号、付费媒体）无法通过无登录 HTTP 直接获取。

### 1 分钟免绑卡免费额度（可选，按需自选）

详细领取链接和额度见 [references/free-keys-guide.md](references/free-keys-guide.md)（[English Guide](references/free-keys-guide.en.md)）：

- **`SERPER_API_KEY`**：免绑卡送 2,500 次原生 Google JSON，`<0.5s` 返回真实 Google 索引，`site:x.com` 准确度极高。
- **`KEENABLE_API_KEY`**：免绑卡**每月重置 100,000 次**免费请求（搜索与正文抓取通用，用完不自动扣费），解锁独立限额与亚秒级中英文搜 X。
- **`ATEVE_API_KEY`**：免绑卡**每天重置 1,000 次搜索 + 1,000 次抓取**，支持原生域名过滤与日期范围。
- **`TREG_API_KEY`**：免绑卡**每月重置 10,000 次**（约每日 350 次），引擎强制带 `:free` 后缀安全调用 X 推文搜索、Google 自然搜索与网页正文提取，超限报错不扣余额。
- **`MONID_API_KEY`**：免绑卡送 `$1.00` 余额，免费档提供每天 200 次（X / Reddit / YouTube 字幕 / TikTok）、每小时 500 次 TinyFish 全网与 X 搜索，以及每天 1,000 个 URL 的 TinyFish 真浏览器转 Markdown 阅读。
- **`TINYFISH_API_KEY`**：免绑卡直连 TinyFish 官方 Search + Fetch，`$0.00` 余额永久免费（每分钟 30 次搜索 + 每分钟 150 个 URL 真浏览器转 Markdown，原生支持域名与日期过滤）。
- **`CONTEXT_DEV_API_KEY`**：免绑卡送 1,000 credits（最多 10,000 条中英文全网/X 搜索或 1,000 页高速 Markdown 抓取），摆脱匿名共享 IP 每日额度。
- **`TAVILY_API_KEY` / `EXA_API_KEY` / `EPOCHAL_API_KEY` / `GAINFLOW_API_KEY` / `FIRECRAWL_API_KEY` / `LANGSEARCH_API_KEY`**：均免绑卡，按日或按月自动重置免费额度。
- **`JINA_API_KEY` / `LINKUP_API_KEY`**：均免绑卡送一次性起步额度（1,000–4,000 次）。
- **`SEARXNG_URL`**（可选自建）：指向你的私人 SearXNG 实例地址。
- 注：`TwitterAPI.io` 已于 2026-12-19 官方永久停服（`HTTP 410`），引擎已自动隔离跳过不再推荐。

---

## 常用命令速查

如果装了全局命令可直接用 `xsearch`，未装全局命令时用 `python scripts/xsearch.py`（macOS/Linux 用 `python3`）：

```bash
# 1. 搜 X（零 Key 可直接跑，自动去重并补齐赞/藏/浏览数）
xsearch x "Nano Banana 3" --limit 10

# 2. 搜近 48 小时高赞中文推文（自动时间窗 + 中文过滤）
xsearch x "AI" --cn --hours 48 --min-likes 50 --limit 10

# 3. 仅使用零 Key 通道（不消耗任何 API 额度）
xsearch x "Claude Code" --free-only --limit 10

# 4. 全网融合去重搜索（scope 可选: all | web | news | dev | social | papers）
xsearch search "Nano Banana 3 实测 教程" --cn --scope all --limit 10

# 5. 读取正文：支持 X 推文、X Article 长文、GitHub 仓库和普通网页
xsearch read "https://x.com/sundarpichai/status/2130354457565421885"
xsearch read "https://github.com/xai-org/x-algorithm"
xsearch replies "https://x.com/sundarpichai/status/2130354457565421885" --count 20

# 6. 查看博主资料与最新发帖
xsearch user sundarpichai --limit 5

# 7. 查看 X 热搜、国内热榜与 HN 头条
xsearch trends --source all --limit 10

# 8. 查看通道状态 / 交互式无痕录入免费 Key（隐藏输入，不留命令行历史）
xsearch doctor
xsearch doctor --live
xsearch setup
```

---

## 接入 MCP Server（零安装依赖）

不想记命令，也可以直接挂成标准 stdio MCP Server（暴露 `x_search`、`web_search`、`read_url`、`x_replies`、`x_user`、`get_trends`、`search_doctor` 7 个工具）：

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

（若未装全局 `xsearch`，将 `"command"` 改为 `"python3"` / `"python"`，`"args"` 改为 `["/path/to/open-x-search/scripts/xsearch.py", "mcp"]`。）

## 运行测试

```bash
python -m unittest discover -s tests -v
```

## License

[MIT](LICENSE)
