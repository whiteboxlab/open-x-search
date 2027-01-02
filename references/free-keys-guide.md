# 1 分钟免绑卡免费 Key 升级指南（No-Credit-Card Free Keys）

安装本 Skill 后，内置的 **57 个免配置免费通道**已经开箱即用，不配任何 Key 也能正常搜 X、搜全网、读 X Article 与网页正文。如果你想进一步提升 Google 索引精准度、增加 `$0` 真浏览器网页抓取或避开共享 IP 限流，可以按需自选下面免绑卡的免费额度。

全部核实过：**下面列出的活跃渠道均不需要绑定信用卡或充值**。

---

## 推荐按需领取顺序（纯自选）

| 优先级 | 渠道 | 环境变量名 | 免费额度（免绑卡） | 补齐什么能力 | 领取入口 |
| :---: | :--- | :--- | :--- | :--- | :--- |
| **1** | **Keenable** | `KEENABLE_API_KEY` | **每月自动重置 100,000 次**（搜索与正文抓取共用） | 独立限额摆脱匿名池，`<1s` 中英文 `site:x.com` 精准搜索与高速 Markdown 正文抓取 | `https://app.keenable.ai/signup` |
| **2** | **Serper** | `SERPER_API_KEY` | 一次性送 **2,500 次**原生 Google JSON | `<0.5s` 返回真实 Google 索引，`site:x.com` 检索准确度最高 | `https://serper.dev/api-key` |
| **3** | **Monid** | `MONID_API_KEY` | Google 登录送 **`$1.00` 余额**，免费档提供 **`sft` 每日 200 次** + **`tinyfish` 每小时 500 次搜索 + 每日 1,000 页抓取** | 每天 200 次免费搜 X（带点赞/浏览）、Reddit、YouTube 字幕 + 每小时 500 次高速全网/X 搜 + 每日 1,000 页真浏览器转 Markdown | `https://app.monid.ai/access/api-keys` |
| **4** | **Ateve** | `ATEVE_API_KEY` | **每日自动重置 1,000 次搜索 + 1,000 次抓取** | 高时效全网/X 搜索（原生域名与日期范围过滤）+ 干净 Markdown 网页正文抓取 | `https://ateve.ai/keys` |
| **5** | **Treg（`:free`）** | `TREG_API_KEY` | **每月自动重置 10,000 次**（约每日 350 次，强制 `:free` 防扣费） | 一把 Key 安全调 `$0` X 推文搜索、Google 自然搜索与网页正文提取 | `https://treg.to/app` |
| **6** | **TinyFish（直连）** | `TINYFISH_API_KEY` | **`$0.00` 余额永久免费**：每分钟 **30 次搜索** + 每分钟 **150 个 URL 抓取** | 直连 TinySearch（原生域名与日期过滤）+ 真浏览器渲染转 Markdown（TinyFetch） | `https://agent.tinyfish.ai/` |
| **7** | **Context.dev** | `CONTEXT_DEV_API_KEY` | 一次性送 **1,000 credits**（最多 **10,000 条**搜索结果或 1,000 页抓取） | 解除匿名共享 IP 日限额，中英文 `site:x.com` 命中极高 + 亚秒级 Markdown 抓取 | `https://www.context.dev/dashboard/api-keys` |
| **8** | **Tavily** | `TAVILY_API_KEY` | **每月自动重置 1,000 次** | 避开匿名接口的 429 限流，中英文检索结果干净，适合直接给模型总结 | `https://app.tavily.com/` |
| **9** | **Exa** | `EXA_API_KEY` | **每月自动重置 `$10`**（约 2,500 次搜索） | 摆脱匿名 MCP 的共享 IP 限制，长期免费语义搜索 + 网页亮点摘要 | `https://dashboard.exa.ai/api-keys` |
| **10** | **Epochal** | `EPOCHAL_API_KEY` | **每月自动重置 `$10`**（个人账号免绑卡） | 升级现有 Epochal 全网搜索与结构化正文抓取，摆脱共享 IP 日限额 | `https://console.epochal.com/` |
| **11** | **Gainflow** | `GAINFLOW_API_KEY` | **每月自动重置 1,000 credits** | 升级 Gainflow 亚秒级中英文全网搜索与 Markdown 抓取 | `https://gainflow.ai/` |
| **12** | **Firecrawl** | `FIRECRAWL_API_KEY` | **每月 1,000 credits**（约 500 次搜索/抓取） | 反爬较强的网页转 Markdown 与搜索补强 | `https://www.firecrawl.dev/app/api-keys` |
| **13** | **Jina AI** | `JINA_API_KEY` | 送 **1,000 万 tokens**（约 1,000 次搜索/读正文） | 解锁认证版 `r.jina.ai` 网页正文提取和 `s.jina.ai` 全网搜索 | `https://jina.ai/api-dashboard/key-manager` |
| **14** | **Linkup** | `LINKUP_API_KEY` | 送 **4,000 次**免费查询 | 带引用的深度网页检索补强 | `https://app.linkup.so/` |
| **15** | **LangSearch** | `LANGSEARCH_API_KEY` | **每日重置**免费 AI 搜索额度 | 面向 Agent 优化的全球/中文网页与 X 摘要搜索 | `https://langsearch.com/` |

> **可选自建**：如果你自己跑了私人 `SearXNG` 实例，也可以设置 `SEARXNG_URL=https://your-searxng.example.com`。
>
> **状态变更记录**：`TwitterAPI.io`（`TWITTERAPI_IO_KEY`）已于 2026-12-19 官方宣布永久停服（返回 `HTTP 410`），已移出推荐表；`Brave Search API`、`Desearch` 等免费档目前需绑定信用卡，未列入上表。

---

## 怎么配置（两种安全方式，任选其一）

### 方式 A：交互式隐藏输入（推荐，不留终端历史、不进 Git）

```bash
xsearch setup
# 或：python scripts/xsearch.py setup
```

也可以一行命令写入本机用户目录（Windows 在 `%APPDATA%\open-x-search\config.json`，macOS/Linux 在 `~/.config/open-x-search/config.json` 并设 `0600` 权限）：

```bash
xsearch setup --set SERPER_API_KEY=你的Key
xsearch setup --set MONID_API_KEY=你的Key
```

### 方式 B：写进系统环境变量（Key 不经过聊天框）

Windows PowerShell：
```powershell
[Environment]::SetEnvironmentVariable("MONID_API_KEY", "你的Key", "User")
```

macOS / Linux（写入 `~/.zshrc` 或 `~/.bashrc`）：
```bash
export MONID_API_KEY="你的Key"
```

配完跑一次体检，就能看到对应通道亮起 `[ON ]`：
```bash
xsearch doctor --live
```
