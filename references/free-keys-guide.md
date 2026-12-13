# 1 分钟免绑卡免费 Key 升级指南（No-Credit-Card Free Keys）

安装本 Skill 后，内置的 **23 个零配置免费通道**已经开箱即用。如果需要分钟级实时 X 搜索、按点赞数筛选高赞推文、稳定追踪博主时间线，或避开匿名接口的共享 IP 限流，可以按需挑下面几个免费通道配一把 Key。

全部核实过：**下面列出的渠道均不需要绑定信用卡或充值**。

---

## 推荐升级顺序（按实用度排序）

| 优先级 | 渠道 | 环境变量名 | 免费额度（免绑卡） | 补齐什么能力 | 领取入口 |
| :---: | :--- | :--- | :--- | :--- | :--- |
| **1** | **TwitterAPI.io** | `TWITTERAPI_IO_KEY` | Google 一键登录送 **10,000 credits**（约 666 条推文，31 天有效；内置 5.2 秒自动限速防 429） | 解锁 **X 分钟级实时搜索**、原生 `min_faves` 高赞过滤、稳定拉任意博主时间线 | `https://twitterapi.io/dashboard` |
| **2** | **Monid** | `MONID_API_KEY` | Google 登录送 **`$1.00` 余额**，免费档提供 **`sft` 每日 200 次** + **`tinyfish` 每小时 500 次** | 每天 200 次免费搜 X（带点赞/浏览）、Reddit、YouTube 字幕、TikTok + 500 次/小时免费搜全网 | `https://app.monid.ai/access/api-keys` |
| **3** | **Exa** | `EXA_API_KEY` | **每月自动重置 `$10`**（约 2,500 次搜索） | 摆脱匿名 MCP 的共享 IP 限制，长期免费语义搜索 + 网页亮点摘要 | `https://dashboard.exa.ai/api-keys` |
| **4** | **Tavily** | `TAVILY_API_KEY` | **每月自动重置 1,000 次** | 避开匿名接口的 429 限流，中英文检索结果干净，适合直接给模型总结 | `https://app.tavily.com/` |
| **5** | **Serper** | `SERPER_API_KEY` | 一次性送 **2,500 次**原生 Google JSON | `<0.5s` 返回真实 Google 索引，`site:x.com` 检索准确度高 | `https://serper.dev/api-key` |
| **6** | **Firecrawl** | `FIRECRAWL_API_KEY` | **每月 1,000 credits**（约 500 次搜索/抓取） | 反爬较强的网页转 Markdown 与搜索补强 | `https://www.firecrawl.dev/app/api-keys` |
| **7** | **Jina AI** | `JINA_API_KEY` | 送 **1,000 万 tokens**（约 1,000 次搜索/读正文） | 解锁认证版 `r.jina.ai` 网页正文提取和 `s.jina.ai` 全网搜索 | `https://jina.ai/api-dashboard/key-manager` |
| **8** | **Linkup** | `LINKUP_API_KEY` | 送 **4,000 次**免费查询 | 带引用的深度网页检索补强 | `https://app.linkup.so/` |

> **可选自建**：如果你自己跑了私人 `SearXNG` 实例，也可以设置 `SEARXNG_URL=https://your-searxng.example.com`。
>
> **说明**：`Brave Search API`、`Desearch` 等免费档目前均需绑定信用卡，因此未列入上表。

---

## 怎么配置（两种安全方式，任选其一）

### 方式 A：一行命令写入本机配置（不进 Git 仓库）

```bash
python scripts/xsearch.py setup --set TWITTERAPI_IO_KEY=你的Key
python scripts/xsearch.py setup --set MONID_API_KEY=你的Key
```

配置会自动保存在你本机的用户目录（Windows 为 `%APPDATA%\open-x-search\config.json`，macOS/Linux 为 `~/.config/open-x-search/config.json` 并设 `0600` 权限），终端不会回显明文。

### 方式 B：写进系统环境变量（更适合不想让 Key 经过聊天框）

Windows PowerShell：
```powershell
[Environment]::SetEnvironmentVariable("TWITTERAPI_IO_KEY", "你的Key", "User")
```

macOS / Linux（写入 `~/.zshrc` 或 `~/.bashrc`）：
```bash
export TWITTERAPI_IO_KEY="你的Key"
```

配完跑一次体检，就能看到对应通道亮起 `[ON ]`：
```bash
python scripts/xsearch.py doctor
```
