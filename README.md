# Open X Search

[English](README.en.md)

基于 Python 标准库的 X（Twitter）与全网多引擎搜索、正文读取工具，不用装第三方依赖，也不用登录 X 账号或读取浏览器 Cookie。既可以作为 **Agent Skill** 给 Claude Code / Codex / Antigravity / OpenCode / Cursor / 豆包调用，也可以一行启动为纯标准库 MCP Server。

### 核心特点

- **不登录 X 账号**：全程走公开与官方授权接口，不读写浏览器 Cookie、也不挂浏览器扩展，不会牵连个人 X 账号。
- **23 个免配置免费通道开箱可用**：搜索时后台并发请求多路引擎，单路遇到 429/503 会自动短暂冷却并在到期后恢复，某一家限流时其余引擎会继续补位。
- **免费搜 X 也能带点赞和浏览数**：对免费搜索引擎捞出的 `x.com` 推文链接，后台自动并发调 `$0` `FxEmbed` 静默补齐正文、X Article 长文标题、点赞、转发、收藏与浏览数，再按跨源 RRF 去重排序。
- **按需配免费 Key**：运行 `doctor` 可查看各通道当前状态，以及哪些免绑卡的免费 Key 可以补充，配好后自动接入。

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

## 通道一览（23 个零配置免费通道 + 8 个免绑卡 Key + 可选 SearXNG）

### 开箱即用（免注册、免 Key）

| 能力 | 内置免费通道 | 说明 |
| :--- | :--- | :--- |
| **X / 全网融合搜索** | Keenable Public JSON、Exa Hosted MCP、Bing RSS、DuckDuckGo Lite、You.com Free MCP、Tavily Keyless、Firecrawl Keyless MCP | 多引擎并发查询 + 限流自动冷却恢复 + 跨源 URL 去重（自动折叠 `x.com` / `twitter.com` / `nitter` / `fxtwitter` 重复链接） |
| **读 X 推文 / 长文 / 评论** | FxEmbed (v1 + thread + conversation)、VxTwitter、X Official Syndication | 免费读单帖全文、完整 **X Article 长文**、串推与评论区，自动给搜索结果补齐赞/藏/浏览数据 |
| **读任意网页转 Markdown** | GitHub Raw README、markdown.new、defuddle.md、Exa `web_fetch_exa`、Jina Reader、本地 HTML 提取器 | 公开新闻、博客、GitHub 仓库与技术文档自动级联提取正文，自带 SSRF 内网地址防护 |
| **热搜与垂类情报** | Trends24 / GetDayTrends（X 全球与多国热搜）、Google News RSS、NewsNow（微博/知乎/V2EX/IT 之家等）、Hacker News 头条、GitHub、arXiv、Wikipedia | 一条命令汇总海外与中文热榜 |

> **阅读边界说明**：公开网页、X 推文、X Article 长文、掘金、GitHub、博客、维基和 arXiv 均可直接提取正文；强登录墙或付费墙站点（如知乎、微信公众号、付费媒体）无法通过无登录 HTTP 直接获取。

### 1 分钟免绑卡升级（可选，配哪个亮哪个）

详细领取链接和额度见 [references/free-keys-guide.md](references/free-keys-guide.md)（[English Guide](references/free-keys-guide.en.md)）：

- **`TWITTERAPI_IO_KEY`**：免绑卡送 10,000 credits（约 666 条），解锁分钟级实时 X 搜索、原生 `min_faves` 高赞过滤和稳定追踪博主时间线（内置 5.2s 免费档限速保护）。
- **`MONID_API_KEY`**：免绑卡送 `$1.00` 余额，免费档提供每天 200 次（X / Reddit / YouTube 字幕 / TikTok）与每小时 500 次 TinyFish 全网搜。
- **`EXA_API_KEY` / `TAVILY_API_KEY` / `FIRECRAWL_API_KEY`**：均免绑卡，每月自动重置免费额度。
- **`SERPER_API_KEY` / `JINA_API_KEY` / `LINKUP_API_KEY`**：均免绑卡送一次性起步额度（2,500–4,000 次）。
- **`SEARXNG_URL`**（可选自建）：指向你的私人 SearXNG 实例地址。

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
