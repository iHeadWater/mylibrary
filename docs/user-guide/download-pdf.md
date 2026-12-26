# 论文 PDF 下载（机构访问）

通过机构访问（任何有订阅的机构 SSO）自动下载学术论文。

> **依赖**：`scripts/download_paper.py` 是**独立 CLI**，直接用 Playwright 驱动本机 Chrome，
> 不依赖 Claude Code。只有"方式二（agent + MCP 浏览器）"才需要 Claude Code 的 Playwright 插件。

## 流程概览

```text
uv run python scripts/download_paper.py --doi <DOI> [--sync]
  → 脚本用本机 Chrome（默认无头；ScienceDirect / sciengine / AMS / --cnki 直接有头）
  → 解析 DOI → 按出版商路由
  → 处理验证/机构登录(需要时由人点一次；付费墙方案等最长 300 秒)
  → 触发 PDF 下载
  → 校验 PDF 大小与头部（只有 2 页 preview 不算全文）
  → [--sync] 拷贝到 GDrive 并写入 Zotero
```

（方式二由 Claude Code 打开 Chromium 手动操作，见下文。）

## 先搞清楚这条命令在做什么

一句话：**给它一篇论文的编号，它把 PDF 下载下来；加 `--sync` 还会顺手写进你的 Zotero。**

具体点说：

- **大多数时候不会弹浏览器。** 开放获取的论文直接用 `curl` 拉，一秒内结束。
- **只有付费墙的论文**才需要启动 Chrome，让你点一次人机验证、或登录学校的统一身份认证。
- **下载完会校验**：文件大小对不对、开头是不是 `%PDF-`。所以不会出现“以为下成功了，
  打开其实是一个报错网页”的情况。
- **加 `--sync` 会多做两件事**：把 PDF 拷进你的 Google Drive 论文目录；在 Zotero 里
  建一条记录，指向那个文件。

### 需要准备什么

| 东西 | 干什么用 | 没有会怎样 |
|---|---|---|
| 一个 DOI | 论文编号，形如 `10.5194/nhess-21-559-2021` | 也可以改用 `--arxiv <id>` 或 `--title "<标题>"` |
| Zotero 密钥 + 用户 ID | 写进 Zotero 用 | 不加 `--sync` 就不需要 |
| GDrive 论文目录路径 | PDF 存哪儿 | 同上，不加 `--sync` 不需要 |
| Playwright Chromium | 只有付费墙论文才用 | 只下开放获取论文的话，可以先跳过 |

不确定缺什么，先跑一次自检（它只检查，不下载任何东西）：

```bash
uv run python scripts/download_paper.py --setup-check
```

输出长这样，三行 `[ok]` 就说明齐了：

```text
── Zotero/GDrive setup check ──
  [ok]   env keys present
  [ok]   GDrive papers dir writable: /Users/<you>/phd/papers
  [ok]   Zotero Web API credentials valid
```

### 一次大概要多久

| 情况 | 耗时 |
|---|---|
| 开放获取（arXiv、Copernicus 等） | 1–3 秒 |
| 付费墙，不需要人操作 | 10–20 秒 |
| 付费墙，要你点验证或登录 | 30–60 秒，取决于你点多快；有头流程的验证等待上限为 **300 秒**（`HEADED_CHALLENGE_TIMEOUT_S`） |
| 再加 `--sync` | 多 3–10 秒（PDF 要拷进 Google Drive） |

认证失败不会自动反复重试：遇到 WAF 拦截页、无权限购买页会立即停止本次尝试并提示原因（见下文各出版商一节与「失败模式」）。

### 文件最后在哪

| 位置 | 什么时候有 |
|---|---|
| `<仓库>/.playwright-mcp/<doi>.pdf` | 每次下载都有 |
| `GDRIVE_PAPERS_PATH` 指向的目录 | 加了 `--sync` 才有，Zotero 记录指向的是这一份 |

## 一次性设置

> 下面四步不是每一步都要做。**只走方式一（自主脚本）**的话，跳过第 1 步——那是给方式二
> （让 agent 开浏览器）用的插件配置。第 2、3、4 步才是所有人都要做的。

### 1. 启用 Playwright 插件

在 `~/.claude/settings.json`:

```json
"enabledPlugins": {
  "playwright@claude-plugins-official": true
}
```

提供 `mcp__plugin_playwright_playwright__*` MCP 工具（独立 Chromium）。

### 2. 安装 Chromium

```bash
uv run playwright install chromium
```

### 3. 安装项目依赖

通用安装见[前提与配置](../getting-started/installation.md)。`pyzotero` 与 `playwright`
都已是核心依赖，**无需额外安装**；但浏览器二进制不在 uv 管理范围内，仍需上面的
`uv run playwright install chromium`（每台机器一次）。

### 4. 配置环境

在 `.env`:

```env
# Zotero 同步必需
ZOTERO_API_KEY=<key>          # https://www.zotero.org/settings/keys
ZOTERO_LIBRARY_ID=<id>        # 数字型用户 ID
GDRIVE_PAPERS_PATH=<path>     # 本地 GDrive 路径(ZotMoov 目标)
```

## 用法

**方式一：自主脚本模式（首选，无需交互）**

```bash
uv run python scripts/download_paper.py --setup-check          # 新机器自检一次
uv run python scripts/download_paper.py --doi 10.1029/2026GL125188 --sync
uv run python scripts/download_paper.py --arxiv 2608.18495 --sync
uv run python scripts/download_paper.py --doi <doi> --resolve-only   # 仅查元数据
```

只有标题时用 `--title`：Crossref 检索后解析成 DOI。

- 完全同名（忽略大小写与标点）→ 直接采用；同名同时存在预印本与正刊时**取正刊**；
- 否则按"你给的词被覆盖多少"打分，唯一明显胜出才采用；分数并列时优先唯一的期刊论文；
- 仍无法唯一确定 → **列出候选并返回退出码 2**，用 `--doi` 指定。绝不猜。

`--sync` 走 `zotero_sync` → `paper_to_zotero.build_item()`：arXiv 记录为 `preprint`（摘要/日期/`archiveID`）。
同 DOI 重跑会**补挂**到既有条目（不再只是跳过）；已挂同内容则幂等跳过。

脚本按 DOI 前缀自动路由到对应出版商流程，内置 **stealth Chrome 启动器**
（真实 Chrome 内核 + 剥离自动化标记）。首次使用需 `uv run playwright install chromium`。

**默认无头优先**：第一次尝试不弹窗，脚本以 headless 模式静默运行。
**无头只要失败，就会用可见窗口重试一次**——不要求先看到验证（ScienceDirect 在无头下会直接
`ERR_ABORTED`，却根本不弹验证）。

**直接有头的四类**（`HEADED_ONLY_PREFIXES` + `--cnki`，不做无头尝试，一上来就开可见窗口）：

| 前缀 / 模式 | 原因 |
|---|---|
| `10.1016`（ScienceDirect） | 无头必 `ERR_ABORTED`，且必须人点验证 |
| `10.3724`（sciengine / 部分中文刊） | 无头直接 403 |
| `10.1175`（AMS） | 前置 AWS WAF 图片点选验证，无头尝试只是多一轮请求、加重 WAF 评分；且 AMS 优先用干净的 stealth profile（`STEALTH_FIRST_PREFIXES`，见下文 AMS 一节） |
| `--cnki` | 知网登录态会话必须有窗口（校内 IP 自动登录时验证会自行通过） |

对于**没有专用 flow** 的前缀，进入通用流程前还有一次验证检查：15 秒内
（`HEADLESS_CHALLENGE_GRACE_S`）没能通过就提前升级。有专用 flow 的前缀
（`10.1016`/`10.1029`/`10.1002`/`10.1175`/`10.1038`/`10.2139`）不做入口预导航——
第二次 `goto` 会打断它们的重定向链（ScienceDirect 会报 `ERR_ABORTED`），改由各流程自己处理验证。
已解析出刊社落点的中文期刊 DOI 同样跳过入口预导航：`doi.org` 对它们不可用，落点由通用 flow
直接打开（见下文「中文期刊（CNKI DOI）」）。

流程中途若再次弹出验证，会继续等你通过，不会直接判定失败：

```
⚠ 请在浏览器中完成人机验证（点几次都行）。完成后无需回到终端，程序会自动继续。
```

你**只需点验证**：出现几次就点几次，点完不用回终端，脚本会自动续上下载。

其他出版社如果无头失败（但没有弹出验证），脚本同样会用可见窗口重试一次，只是不会要求你点验证。

**但有些失败不要重试**：遇到 CloudFront/WAF 硬拦截页（`403 ERROR / Request blocked`）、
明确的「需购买/无权限」页、或只给 `/previewpdf/` 2 页样张时，脚本会立即停止本次尝试并提示原因；
继续重试只会把 WAF 评分推高（详见「失败模式」）。

**方式二：agent + Playwright MCP 浏览器**（脚本无法覆盖的出版商或需人工登录时）

```
/download-pdf 10.1038/s41586-026-10704-3
```

agent 打开 Chromium 窗口。你只需在以下情况交互：
- **Cloudflare 挑战**出现（Wiley/AGU）——在浏览器里点击复选框
- **机构登录**需要——在浏览器里完成机构 SSO 登录

## 实际运行效果

下面是真实终端输出，不是示意。

**开放获取（Copernicus），带 `--sync` 入库**

```text
$ uv run python scripts/download_paper.py --doi 10.5194/nhess-21-559-2021 --sync
Simulating historical flood events at the continental scale: observational valid
  Natural Hazards and Earth System Sciences | 10.5194
  Copernicus curl: https://nhess.copernicus.org/articles/21/559/2021/nhess-21-559-2021.pdf
SAVED: .playwright-mcp/10.5194.nhess-21-559-2021.pdf (16155441 bytes)
   DOI index: 1 changed, 0 deleted
OK — Zotero item created
  Key:        SH6PVR6X
  Title:      Simulating historical flood events at the continental scale: observational
              validation of a large-scale hydrodynamic model
  DOI:        10.5194/nhess-21-559-2021
  Attachment: linked_file → attachments:nhess-21-559-2021.pdf
  PDF copied: /Users/<you>/phd/papers/nhess-21-559-2021.pdf
```

**arXiv 预印本，只下载不入库**

```text
$ uv run python scripts/download_paper.py --arxiv 2110.10833
arXiv curl: https://arxiv.org/pdf/2110.10833
SAVED: .playwright-mcp/arXiv.2110.10833.pdf (532233 bytes)
```

这两条都**没有打开浏览器窗口**：开放获取走 `curl`，只有付费墙才拉起 Playwright。
`SAVED` 后面的字节数是校验过 PDF 头部之后的结果，不是 HTTP 响应的 Content-Length。

下载完直接打开，就是正常的论文正文（17 页），不是“下到一半的报错页”：

![下载得到的 PDF 在预览里打开：标题页、作者单位、摘要都在](../assets/screenshots/downloaded-pdf.png){width=720}

加了 `--sync` 之后，这篇论文在 Zotero 里长这样——标题、七位作者、期刊、卷期页码都是自动
从 Crossref 取的，PDF 挂成链接附件：

![Zotero 里自动建好的条目：标题、作者、期刊卷期页码齐全](../assets/screenshots/zotero-item.png){width=360}

### `--sync` 之后还要等 Desktop 同步

`--sync` 通过 **Zotero Web API** 建条目，而 `hydrolitagent cards paper-input` 读的是
**Zotero Desktop 的 Local API**。Desktop 没同步完，卡片流程就看不到这篇：

```text
$ curl -s http://127.0.0.1:23119/api/users/0/items/SH6PVR6X
HTTP 404                              ← Desktop 还没同步
```

在 Zotero 里点一次同步（或等它自己同步），同一个 key 就变成 200：

```text
HTTP 200
标题: Simulating historical flood events at the continental scale: observati…
```

之后 `paper-input` 才会返回 `READY / PDF_READY`。这不是 bug，但不知道就会以为入库失败了。

## 支持的出版商

| 出版商 | 访问方式 | 下载模式 |
|--------|---------|---------|
| **Nature** | OA：直接 | 点击 "Download PDF" → Chrome 原生下载 |
| **Nature** | 机构 | WAYF → 机构 SSO → 点击 "Download PDF" |
| **Wiley** | 任意 | `pdfdirect?download=true` URL 触发原生下载 |
| **AGU** | 任意 | 同 Wiley（`agupubs.onlinelibrary.wiley.com`） |
| **AMS** | 机构/IP | `/doi/<doi>` 跳文章页（期刊代码与 DOI 前缀不同，如 `jhm`→`hydr`）→ 页面 PDF 候选 → `context.request`；`/previewpdf/` 仅 2 页样张不算全文，无权限或 WAF 拦截立即停 |
| **Elsevier (ScienceDirect)** | SSO 自动识别 | 导航 → "View PDF" → 新标签页(可能经安全校验)→ 同源 `<a download>` 锚点 → 原生下载 |
| **Copernicus (ESSD 等)** | 开放获取 | 直链 `curl -L` 下载(静态 PDF 锚点无效) |
| **science.org** | 开放获取 | curl 两步法优先；被 Cloudflare 拦截时回退浏览器（无头优先） |
| **SSRN** | 免费下载 | 浏览器访问摘要页 → 无头优先，必要时弹窗过一次验证 → 点击下载 |
| **其他（未列出的前缀）** | 视出版社 | 通用 flow：读 `citation_pdf_url` / PDF 锚点 → 导航触发下载 |
| **中文期刊（CNKI DOI）** | 站点公开 PDF 或 CNKI 登录会话 | Crossref 无记录 → `chndoi.org` 解析页 + 刊社 `citation_*` → 打开刊社文章页取 PDF；定位不到时用 `--landing-url` / `--pdf-url`；知网独家刊用 `--cnki` 走已登录会话 |

## 工作原理

### Nature / Springer

Nature 文章用简单模式：

```
Article: https://www.nature.com/articles/s41586-026-10704-3
PDF:     https://www.nature.com/articles/s41586-026-10704-3.pdf
```

- **OA 论文**：文章页上的 "Download PDF" 链接触发 Chrome 原生下载
- **机构论文**：浏览器重定向到 `wayf.springernature.com`（WAYF）。agent 在 WAYF 里选择你所属的机构，用户完成该机构的 SSO 登录。WAYF/SSO cookie 在浏览器配置中跨 Claude Code 重启持久化

### Wiley / AGU

Wiley 使用 Cloudflare Turnstile 反爬保护。用户手动通过挑战后，agent 使用 `pdfdirect` 端点：

```
https://onlinelibrary.wiley.com/doi/pdfdirect/<DOI>?download=true
https://agupubs.onlinelibrary.wiley.com/doi/pdfdirect/<DOI>?download=true
```

这直接触发 Chrome 原生下载——无 PDF 查看器、无 base64 编码。Cloudflare cookie 在会话内持久化，后续 Wiley/AGU 论文跳过挑战。

### ScienceDirect

点 "View PDF" 后新标签页**可能**先到 security-verification 页（`pdf.sciencedirectassets.com/craft/capi/cfts/init?...`，几秒自动跳转），也可能直跳签名 `main.pdf` URL。签名 URL 是**一次性**的（`X-Amz-Expires=300`，约 5 分钟过期）——**不要对其重新 `page.goto`**（会消耗并跳回文章页）。在该 PDF 标签页用同源 `<a download>` 锚点触发 Chrome 原生下载。首次访问文章页可能遇 "Are you a robot?" captcha——暂停让用户手动完成。

### Copernicus / 开放获取直链 PDF

预印本/文章页暴露纯 `.pdf` 直链（无 `pdfft`/`pdfdirect`）。这类**静态 PDF 按 inline 提供，锚点下载不触发**（无 "Downloading..." 事件）。直接用 `curl -L` 拉取：

```bash
curl -sL -A "Mozilla/5.0" -o paper.pdf "https://essd.copernicus.org/preprints/<msid>/<msid>.pdf"
```

Copernicus 偶有慢速/超时——curl 中断用 `wget -c` 续传，或 Python urllib 配 120s 超时。

### Stealth Chrome 脚本模式（scripts/download_paper.py）

裸 Playwright Chromium 带 `navigator.webdriver=true` 和 `--enable-automation` 开关，Cloudflare 靠指纹识别后**每次导航都重新弹验证**（即使人工通过也没用——这不是 IP 封禁）。脚本模式改用：

- `channel="chrome"`（本机真实 Chrome）+ `ignore_default_args=["--enable-automation"]`
- `--disable-blink-features=AutomationControlled` + init-script 掩蔽 `webdriver`
- persistent profile（临时目录下），验证 cookie 跨次运行复用

效果：AMS "Human Verification" 多数情况下自动通过；ScienceDirect 直接有头启动，
不存在"无头→有头"的升级。

### AMS

stealth 指纹过掉验证页后，用 `page.context.request.get(downloadpdf_url)`（带文章页 Referer，cookie 自动共享）直接取 PDF 字节。**不要**用 `expect_download` + `save_as`——下载触发后页面立即关闭，save 会竞速失败（TargetClosedError）。

入口与候选顺序：

- **入口是 `/doi/<doi>`**，让 AMS 自己跳到文章页：URL 路径里的期刊代码**不是** DOI 前缀
  （DOI 的 `jhm` 在路径里是 `hydr`，`aes`→`aies` 等同理），手工拼 `/view/journals/<DOI前缀>/…`
  会 404。跳转后等页面真正落到 `/view/journals/` 再解析卷期、页面 PDF 链接；
- 候选顺序：**页面上的 `downloadpdf` 链接 → 页面提供的其它 PDF 候选（`citation_pdf_url`、
  `rel=alternate`、`*.pdf`、Download PDF 链接）→ 已发表卷期路径（有 vol/issue 时）→ `aop` 路径
  （`/aop/<id>.pdf` 等变体）**；
- aop（录用未编排）论文没有卷期：旧版本会直接报 `cannot determine downloadpdf URL` 放弃，现在按上述
  `aop` 变体兜底；
- AMS 路径**区分大小写**（文章页用 `JHM-D-25-0219.1`），DOI 不区分，所以原样/全大写/全小写都试；
- 探测到 404 就跳过该候选，不再为它白等一次下载超时；
- 返回 200 但正文是 `Get Access` / `purchase` / `subscribe` 之类页面时，**判定为无权限并立即停止**，
  不再逐个候选空跑；
- AMS 前置的是 **AWS WAF 图片点选验证**（标题可能被本地化成「我们需要确认您是人类」），
  `challenge_pending` 现已识别这类标题；等候时间与其他有头流程一致（`HEADED_CHALLENGE_TIMEOUT_S`，
  300 秒），超时会明确报「人机验证未通过」而不是继续去抓验证页。

所以 AMS 失败时先看日志是哪一类：

| 日志 | 含义 | 怎么办 |
|---|---|---|
| `AMS: 404 ...` | 该候选 URL 不存在（多为期刊代码猜错或路径改版） | 现版本先走 `/doi/<doi>` 让站点自己跳到文章页，404 只作兜底 |
| 无访问权限（购买/登录页） | 订阅不含该刊 | 换来源；重试无意义 |
| `AMS: 无全文权限（页面只提供 2 页 preview，需购买；不挂预览件）` | 站点只给 `/previewpdf/` 的 2 页样张，全文要购买 | 条目只留元数据；若已在 `extra` 写 `PDF: 不可用` 则 `--missing-pdf --fix` 会跳过；**不要**把预览件当论文 PDF 挂上，也不要重试 |
| 人机验证未通过 | 300 秒内没人点图片 | 重跑一次，在弹出窗口里点选 |
| `⛔ CloudFront 拦截页（403 Request blocked）` | **不是权限问题**：站点按机器人评分把本会话拒了 | 停手，等几分钟到十几分钟再试一次；本版本 AMS 已自动优先 stealth profile（见下） |

最后这条值得单独说：AMS 在 CloudFront + AWS WAF 后面，连续自动化请求会被判成机器人并整体
封掉一段时间——此时连验证页都打不开，只会返回 `403 ERROR / Request blocked`。旧版本会把这种
页面当成普通失败，继续遍历其余候选、再跑一遍无头/有头流程，**每轮 15~25 个请求**，等于一边被
封一边加重。现在 `waf_blocked()` / `page_blocked()` 一旦识别到拦截页就立即结束本次尝试并提示等待。
配套地，AMS 已列入"直接有头"（`HEADED_ONLY_PREFIXES`），不再白跑一轮无头。

**被标记的是 profile，不只是 IP**：实测 MCP profile 连续拿到 403 时，stealth profile 仍能正常
过验证并打开文章页——WAF 记住了该浏览器 profile 的指纹/cookie。所以 `10.1175` 列入
`STEALTH_FIRST_PREFIXES`，AMS 优先用干净的 stealth profile。（换 profile 只解决「被封」，
不解决「无权限」：无订阅时站点仍只给 2 页 preview，见上表。）

**排查顺序**：先看是 404、无权限页还是拦截页；拦截页就等，别的重试只会延长封锁。

另外两点：

- **`/previewpdf/` 不是全文**：AMS 对无订阅的读者给 2 页样张。旧版会直接把它当论文 PDF
  挂到 Zotero（2 页、8 MB 也能通过 `%PDF-` 校验），下游精读会读到残篇。现在预览地址单独归类，
  只在没有全文候选时作为「无权限」信号：抛 `_NoAccess` 并提示需购买。
- **已判断无权限的条目前不会再被 `--missing-pdf --fix` 重试**：代码不会自动写这个标记，需要你在
  条目的 `extra` 里手工加一行 `PDF: 不可用（原因）`。普通的 `--missing-pdf` / `--verify` 扫描仍会
  列出它（所以你看得到这个缺口），但 `--missing-pdf --fix` 会自动跳过并提示；删掉该行即可重新尝试。
  这是为了不再对已拒绝的出版商反复发请求——重复请求会把会话直接推进 CloudFront 的硬封锁。

### science.org

开放获取，但站点现已接入 Cloudflare：curl 两步法**经常直接拿到挑战页而不是 PDF**，
此时脚本自动回退到浏览器。curl 仍是最快路径，优先保留：

```bash
# 第一步：访文章页设 cookie
curl -sL -A "Mozilla/5.0" -c cookies.txt -b cookies.txt -o /dev/null "https://www.science.org/doi/<DOI>"
# 第二步：带 cookie 拉 PDF
curl -sL -A "Mozilla/5.0" -c cookies.txt -b cookies.txt -o paper.pdf "https://www.science.org/doi/pdf/<DOI>?download=true"
rm cookies.txt
```

curl 失败后脚本走 `generic_flow`（2026-10-18 用 `10.1126/sciadv.aeb1692` 实测通过）：

1. 真实 Chrome 打开文章页，Cloudflare 约 2 秒自动放行；
2. **页内 `fetch()` / `context.request` 取不到字节**（仍 403），不要走这条路；
3. 让**页面导航**到 `/doi/pdf/<DOI>?download=true`，Playwright 会以
   `Error: Download is starting` 的形式报告下载开始，用 `expect_download()` 包住即可保存。

### 点按钮才出 PDF 的站点（sciengine / 10.3724）

水利学报等中文期刊落在 **sciengine.com**，和国外出版社机制不同：

- 它是单页应用，纯 HTTP 请求任何路径都只返回一份 3 KB 空壳；
- 无头浏览器直接 403，所以 `10.3724` 归入**有头专属**；
- PDF 由页面上的「预览PDF」触发，经两级 302 跳转后由浏览器在新标签页加载一次
  `application/pdf`，实测约 30 秒才出现。

因此对这类站点**不去猜 URL**，而是：等页面渲染出 PDF 控件 → 点击 → 在浏览器上下文层面
监听 `application/pdf` 响应。**注意不能直接读响应体**——浏览器内联预览 PDF 时，
Playwright 取不到该响应的 body（异常还被静默吞掉，会表现成"一直没响应"）。所以流程是：
先记录响应 URL（如 `files.sciengine.com/pdfs/...`），再用带 cookie 的浏览器上下文回取，
回取时限 3 分钟。SPA 站点等响应的宽限是 **5 分钟**（其他站点 120 秒），一出现就立即处理；
45 秒没反应会再点一次；等待期间每 15 秒打印一行进度。

### 未写专用 flow 的出版社

以前遇到未知 DOI 前缀会直接 `SystemExit("no scripted flow yet")`，现在改走通用 flow，
按顺序尝试三步：

1. **响应捕获**：找页面上自带的 PDF 控件并点击，监听 `application/pdf` 响应
   （页面没有这类控件时立即跳过，零成本）；
2. **候选 URL**：`citation_pdf_url` / PDF 锚点 / DOI 布局，先试直接取字节，再试「导航即下载」；
3. **锚点兜底**：注入同源 `<a download>`。

遇到验证同样是无头优先、失败弹窗、点完自动继续。

### 中文期刊（CNKI DOI）

CNKI 系中文期刊的 DOI（如 `10.14042`；这类前缀有几十个，不按前缀硬编码）**不在 Crossref /
DataCite 注册**，`https://doi.org/<doi>` 会落到证书域名不匹配的 `link.cnki.net`，浏览器直接拒绝加载。
脚本因此按「解析页 → 刊社文章页」的路径走：

1. `crossref_meta` 404 → `hydrolitagent/literature/chinese_doi.py` 请求
   `https://www.chndoi.org/Resolution/Handler?doi=<urlencoded>`，取题名、作者、出版机构、注册时间
   （**只**用题名/作者入库：出版机构是 CNKI 注册方、注册时间是登记日期，二者都不写入 Zotero）；
2. 依次打开解析页给出的境内/境外链接，读刊社页面的 `citation_*` meta
   （刊名、ISSN、卷期页、`citation_pdf_url`、摘要）；
3. `generic_flow` 的落点改为**刊社文章页**（不是 `doi.org`）；`citation_pdf_url` 作为第一个候选，
   先走共享 cookie 的 `context.request` 取字节，再用页面导航/锚点兜底。

`--resolve-only` 会打印解析结果，中文路径多一个 `"source": "chndoi"`：

```bash
uv run python scripts/download_paper.py --doi 10.14042/j.cnki.32.1309.2026.06.001 --resolve-only
```

解析页若只给出 CNKI 链接（CNKI 系 DOI 的常见情况），`--resolve-only` 仍能打印题名/作者，
但**下载会秒级失败并给出提示**，不会对着不可达的 CNKI 主机空跑两轮浏览器：

```text
FAILED: this DOI only resolves to CNKI, which serves a mismatched TLS certificate
        and rejects scripted access.
  Pass the journal's own article page instead: --landing-url / --pdf-url
```

这时补上刊社文章页即可（页面上的 `citation_pdf_url` 会被自动选用）：

```bash
uv run python scripts/download_paper.py --doi 10.14042/j.cnki.32.1309.2026.06.001 \
    --landing-url http://skxjz.nhri.cn/cn/article/doi/10.14042/j.cnki.32.1309.2026.06.001 --sync
```

同一条命令重跑是幂等的：PDF 已挂且内容一致时 `zotero_sync` 报
`already attached (identical content)`，不会新建重复条目。

当解析结果里**没有任何可打开的页面**（未注册 DOI、解析页不可达、站点改版导致链接丢失），
同样**不会退化成乱猜**：脚本报错并提示手工指定。

```bash
uv run python scripts/download_paper.py --doi <中文DOI> \
    --landing-url https://<刊社文章页> --sync
# 只有 PDF 直链时：
uv run python scripts/download_paper.py --doi <中文DOI> --pdf-url https://<xxx.pdf> --sync
```

- 页面编码依次回退：`Content-Type` → `<meta charset>` → UTF-8 → `gb18030`，老刊的 GBK 页可读；
- 滑块/验证页（标题含 `安全验证`、`拖动滑块`）按挑战页处理，沿用无头→有头的升级逻辑；
- 自动路径下 Zotero 条目为 `journalArticle`、`language=zh`（题名含中文时 `paper_to_zotero`
  写 `zh`；`--add-from-pdf` 的 CJK 题名写 `zh-CN`），中文作者写成 `family=全名, given=""`，
  卷期页与中文刊名取自刊社页面。
- **手工兜底同样带着元数据入库**：`download_paper` 把已解析的记录直接传给进程内的
  `zotero_sync`（单独跑 CLI 时仍可用环境变量 `MYLIBRARY_SOURCE_META`），所以 `--landing-url`
  解析出的刊名/卷/期/页不会丢。早期版本会重解析一次，导致这条路径只挂上 PDF、卷期页缺失，已修。

`--sync` 的两个条目冲突开关也可直接透传（此前只能手工跑 `zotero_sync`）：
`--replace`（同名附件内容不同时覆盖）与 `--skip-existing`（DOI 已存在则整篇跳过）。

#### `--cnki`：走已登录的知网会话

校内 IP（或已登录的机构账号）下，`--cnki` 用浏览器读取文章页 `#pdfDown` 的下载直链并取 PDF
（点按钮只是拿不到直链时的兜底）：

```bash
uv run python scripts/download_paper.py --doi 10.13243/j.cnki.slxb.2013.01.012 --cnki --sync
```

实现上**不是**等「download 事件」——知网把文件交给新窗口，Playwright 永远等不到那个事件
（历史版本由此稳定超时 120 秒）。正确做法是读 `#pdfDown` 的 `href`：它本身就是带一次性
令牌的 `bar.cnki.net/bar/download/order` 直链，用同源 cookie 的 `context.request` 取一次，
网关会 302 到 `docdown.cnki.net` 并返回 PDF 字节。令牌是页面水合后才签发的，所以先等页面
稳定、读不到 PDF 时重读 href 再试（最多 3 次），全部失败才回落到旧的点击路径。

失败时脚本会用 `cnki_hosts_hint()` 对比系统解析与 AliDNS，若下载网关被解析到错误节点就打印
可粘贴的 hosts 行——这种故障的表现是「页面正常、点下去没反应」。

**不知道中文 DOI 时不要用 `--title` 猜。** Crossref 没有 CNKI 记录，标题检索会把中文题名
配到毫不相干的英文/旧文献（实测把一篇 2013 年《水利学报》论文配到了 1995 年《物理学报》）。
现在标题匹配遇到「归一化后为空」的查询或零重合候选会**拒绝**并列出候选，提示改用 `--doi`。
确认 CNKI DOI 的办法是按刊期逐条比对 chndoi 解析页的题名，或直接看知网条目页底部的 DOI。

### 没有 DOI / arXiv 号的 PDF（实验室报告、公司 PDF）

有些来源只发一份 PDF：实验室技术报告（`AGL-TR-*`）、OpenAI 报告、alphaXiv 独家预印本。
它们没有标识符可解析，`--add-from-pdf` 直接从 PDF 本身取题名，其余字段由你显式给出：

```bash
uv run python scripts/download_paper.py --add-from-pdf report.pdf \
    --pdf-title "GPT-6 as a Universal Foundation Model for Protein Biology" \
    --pdf-authors "Masatoshi Uehara;Edward Zhou" --pdf-date 2026-11-24 \
    --pdf-item-type report --pdf-institution "OpenAI" \
    --pdf-source-url https://cdn.openai.com/pdf/....pdf
```

| 参数 | 作用 |
|---|---|
| `--pdf-title` | 题名；省略则读 PDF 的 `/Title`，再退到首页首行 |
| `--pdf-authors` | 分号分隔，按**单字段姓名**存储（中文/联合署名不会被拆错） |
| `--pdf-item-type` | `report`（默认）/ `preprint` / `journalArticle` / … |
| `--pdf-date` / `--pdf-venue` / `--pdf-abstract` | 日期、来源（repository/journal/publisher）、摘要 |
| `--pdf-institution` / `--pdf-report-number` | 报告类条目的机构与编号 |
| `--pdf-tags` | 分号分隔标签 |
| `--pdf-filename` / `--pdf-source-url` | GDrive 文件名、条目上记录的来源 URL |
| `--pdf-allow-duplicate` | 同名条目已存在时仍新建。用于库里已有同名 `blogPost`（从项目页存下来的）而真正要存的是论文本身 |
| `--dry-run` | 只解析，不写 Zotero、不拷文件 |

行为约定：PDF 拷进 `GDRIVE_PAPERS_PATH` 并建 `linked_file` 附件（与 DOI 条目一致，Zotero
只存指针）；按**题名全等**去重，重跑报 `already in Zotero as <KEY>`；题名含中日韩字符时
自动写 `language=zh-CN`；文件名由题名生成，纯中文题名退化为 `paper-<hash>.pdf` 以保证
跨系统可用。读不出题名时报错要求 `--pdf-title`，不会存占位标题。

若同名条目是别的东西（例如项目页存下来的 `blogPost`），默认去重会命中它而不会建论文条目；
这时加 `--pdf-allow-duplicate` 新建正确类型的条目。

### OpenReview 会议论文（NeurIPS / ICML / ICLR 等） {#openreview}

有 OpenReview 的已录用会议论文可直接从官方 note 取题名、作者、摘要、venue 和 PDF，
按 profile 入库；不要让 arXiv 预印本路径把它落成 `preprint`：

```bash
# 下载官方 PDF 并同步 Zotero
uv run python scripts/download_paper.py --openreview GtXyIhzAqI --sync

# 已有条目只读核验、预演回填
uv run python scripts/download_paper.py --verify-conference manifest.csv --check-pdf --json
uv run python scripts/download_paper.py --sync-conference manifest.csv --dry-run --json
```

清单样例、报告解读和正式执行顺序见[会议论文核验与回填](paper-pipeline.md#conference)。

- manifest 是 CSV，必需列 `zotero_key`，以及 `openreview_url` / `official_url` 至少一个；
  也兼容 `Zotero Key` / `OpenReview Forum` 表头。`--sync-conference` 默认只改父条目的会议元数据，
  不删附件、不改 notes，重复运行幂等（已最新时输出 `unchanged`）；`--dry-run` 只报告差异。
  可选列 `title`、`authors_count`、`official_url`、`presentation`：有官方页链接时只从该页
  定位 OpenReview forum，题录仍取自官方 note；题名或完整作者数不匹配就拒绝写入。
  `presentation` 可为 TMLR 论文另记 `presented: ICLR 2026 Journal Track Poster`。
- OpenReview 的 API 前有 Turnstile；脚本会启动可见 Chrome 窗口验证，通过后整批复用同一个
  context。遇到 429 自动退避重试；超过重试次数会退出，不会静默写半批。
- 会议正式字段来自 `configs/conference_profiles.toml`（按 `venueid` 前缀匹配）：会议条目
  填 `proceedingsTitle`、`conferenceName`、`publisher`、`date`（以及可选的 `eventPlace`、
  `libraryCatalog`）；`item_type = "journalArticle"` 的 profile（如 TMLR）填
  `publicationTitle`、`ISSN`。官方非空题名、完整作者表、摘要会纠正旧值；tags、collections、
  笔记、附件和本地 extra 保留。没有 profile 的会议退到 BibTeX 的 `booktitle`/`year`。
- 批量匹配用一次 Zotero 父条目快照（key → forum → 归一化题名），不依赖写入后可能滞后的
  标题搜索；多个候选报歧义，不自动合并或删除。
- PDF 会报告 `current` / `stale` / `missing` / `unreadable` / `ambiguous` / `unchecked`。
  普通同步保留不同 SHA 的旧 PDF；显式 `--refresh-pdf` 才重新下载，并在唯一旧附件的原文件名、
  原附件 key 上原子替换。多个候选或不可读的附件不会被猜着覆盖。
- `--verify-conference <manifest.csv> [--check-pdf] [--json]` 只读比较 Zotero 与官方 note
  （类型、题名、完整作者、摘要、venue、托管 extra、重复项与附件）。`--check-pdf` 会下载当前
  官方 PDF 比 SHA；旧版是警告，字段/身份问题才判失败。注意普通 `--sync-conference` 默认不碰附件。
- `--batch` 的清单每行也识别 OpenReview URL 或 `openreview:<id>`，可以和 DOI / arXiv 行混排。

### SSRN

SSRN 预印本免费下载。Cloudflare 挑战在 MCP 浏览器 profile 下自动通过。访问摘要页
`https://papers.ssrn.com/sol3/papers.cfm?abstract_id=<id>`，等待验证通过后点击
下载按钮即可。

### 反模式（DO NOT USE）

| 模式 | 为什么坏 |
|------|---------|
| `browser_evaluate` + `fetch()` + `readAsDataURL()` | Base64 超 MCP 传输限制 → 崩溃 |
| `browser_run_code` + `require('fs')` | MCP 运行时未定义 `require` |
| `mcp__plugin_ecc_playwright__*` | 需要 Chrome 扩展桥，非独立 |
| `python -m hydrolitagent.literature.zotero_sync` | 用 `uv run python`——conda Python 缺依赖 |
| 裸 Playwright Chromium 反复被 Cloudflare 拦 | `navigator.webdriver` 指纹暴露；用 stealth 启动器（`channel="chrome"` + 去 automation 标记） |
| `context.request` 拉 ScienceDirect 签名 PDF | assets CDN 对非浏览器 TLS 指纹返回 403（AMS 可用，SD 不可用） |
| main.pdf URL 一出现就注入锚点 | 二次重定向会摧毁执行上下文——先等 URL 稳定 |
| 浏览器上下文长时间运行后崩溃 | 约 8 次导航后 stealth temp profile 不稳定；用 MCP profile（脚本默认优先；例外：`10.1175` AMS 优先 stealth，见 AMS 一节） |
| science.org 浏览器报 `ERR_TOO_MANY_REDIRECTS` | 旧版无头浏览器被 bot 检测拦下；curl 两步法优先，失败时脚本回退到**真实 Chrome**（导航到 `/doi/pdf/` 触发下载），已实测可用 |

## 命令参考

```bash
# 一条命令：解析 → 按出版商路由 → 下载 → 验证（--sync 加入库）
uv run python scripts/download_paper.py --doi <doi> [--sync] [--out DIR]
uv run python scripts/download_paper.py --arxiv <id> [--sync]
uv run python scripts/download_paper.py --doi <doi> --resolve-only   # 仅查元数据

# 中文期刊（CNKI DOI）解析不到刊社站点时手工指定
uv run python scripts/download_paper.py --doi <doi> --landing-url <文章页> [--sync]
uv run python scripts/download_paper.py --doi <doi> --pdf-url <PDF 直链> [--sync]

# 知网独家刊、已登录机构会话（校内 IP 自动登录即可）
uv run python scripts/download_paper.py --doi <CNKI doi> --cnki --sync

# 没有 DOI / arXiv 号的 PDF：从文件本身取题名，其余字段手给
uv run python scripts/download_paper.py --add-from-pdf <file.pdf> \
    [--pdf-title T] [--pdf-authors "A;B"] [--pdf-date D] [--pdf-item-type report] \
    [--pdf-venue V] [--pdf-institution I] [--pdf-report-number N] \
    [--pdf-tags "a;b"] [--pdf-filename F] [--pdf-source-url U] \
    [--pdf-allow-duplicate] [--dry-run]

# OpenReview 会议论文：官方 PDF + 会议元数据（新论文 / 已有条目回填）
uv run python scripts/download_paper.py --openreview <forum-url-or-id> --sync
uv run python scripts/download_paper.py --openreview <forum-url-or-id> --sync --refresh-pdf
uv run python scripts/download_paper.py --sync-conference <manifest.csv> [--dry-run] [--json]
uv run python scripts/download_paper.py --sync-conference <manifest.csv> --refresh-pdf
uv run python scripts/download_paper.py --verify-conference <manifest.csv> --check-pdf --json

# 补全缺口：扫描最近入库但没有可读 PDF 的条目；--fix 会对有 DOI 的条目重跑下载
uv run python scripts/download_paper.py --missing-pdf [--since YYYY-MM-DD] [--limit N] [--json] [--verify]
uv run python scripts/download_paper.py --missing-pdf --fix [--cnki]

# 本地已有 PDF，只挂到已有条目（不下载）；用于手工补上缺的 PDF
uv run python scripts/download_paper.py --attach <file.pdf> --doi <doi> [--replace]

# 批量清单：每行一个 DOI / arXiv id / OpenReview URL / 标题（裸 arXiv 号，不要写 10.48550/arXiv.*）
uv run python scripts/download_paper.py --batch <list.txt> --sync

# --sync 的条目冲突开关（透传给 zotero_sync）
uv run python scripts/download_paper.py --doi <doi> --sync --replace         # 覆盖同名但内容不同的附件
uv run python scripts/download_paper.py --doi <doi> --sync --skip-existing   # DOI 已存在则整篇跳过

# 只有标题、没有 DOI 时：Crossref 检索后解析成 DOI
uv run python scripts/download_paper.py --title "<标题>" [--sync]

# 解析和分类输入
uv run python -m hydrolitagent.literature.download_pdf doi <doi>
uv run python -m hydrolitagent.literature.download_pdf classify <input>
uv run python -m hydrolitagent.literature.download_pdf detect <url>

# 计算输出路径
uv run python -m hydrolitagent.literature.download_pdf output-path <doi>

# 解码 base64（遗留，仅小 PDF）
uv run python -m hydrolitagent.literature.download_pdf decode <input> <output>

# 验证 PDF
uv run python -m hydrolitagent.literature.download_pdf verify <pdf>
```

## 失败模式

| 症状 | 原因 | 修复 |
|------|------|------|
| 页面标题 "请稍候…" / 403 | Cloudflare Turnstile 拦截 | 无头阶段 15 秒内过不去会自动弹窗；在弹出的窗口里点一次验证即可，程序会自行续跑 |
| "Access through your institution" | 未登录 / 会话过期 | 走 WAYF → 机构 SSO 流程 |
| "Buy or subscribe" / 无 PDF 链接 | 期刊不在 DUT 订阅中 | 跳过——从其他来源下载 |
| 大 PDF 时 MCP 崩溃 | base64 编码溢出 | 用 Chrome 原生下载，不用 evaluate |
| `ModuleNotFoundError: pyzotero` | 用错 Python（`python` vs `uv run python`） | 始终用 `uv run python` |
| Copernicus 锚点下载无文件 | 静态 PDF inline 提供，锚点不触发下载 | `curl -L` 直连 |
| Zotero 同步失败 | 凭据/网络/GDrive 拷贝问题 | 脚本打印 `PDF saved at ...; Zotero sync failed` 并返回退出码 3；单独重跑 `python -m hydrolitagent.literature.zotero_sync <pdf> <doi>` |
| 浏览器流程崩溃 | 流程内部异常 | 退出码 1，只打印一行 `FAILED: browser flow crashed (...)`，不再吐 traceback |
| ScienceDirect 签名 URL 重导航后跳回文章页 | 签名 URL 一次性 | 回文章页重点 "View PDF" 获取新 URL |
| `--cnki` 报「下载失败 Timeout」 | 知网把文件交给新窗口，等不到 download 事件；或页面上的下载令牌已过期 | 现版本改为读 `#pdfDown` 的 href 直取（重试 3 次），仍失败说明会话未登录——先在浏览器登录学校账号再重跑 |
| `--cnki` 报「安全验证未通过」 | 知网滑块未过 | 在弹出窗口里拖一次滑块，程序会自行续跑 |
| `--title` 把中文题名配到了无关文献 | Crossref 没有 CNKI 记录，且旧归一化把非拉丁字符抹成空串 | 现版本拒绝空键/零重合的匹配并列出候选；改用 `--doi`（CNKI DOI 可用 chndoi 解析页核对） |
| `--add-from-pdf` 报「could not read a title」 | PDF 无 `/Title`、首页也取不到文本（纯扫描件） | 补 `--pdf-title`（扫描件没有文本层，题名只能手给） |
| `--add-from-pdf` 报 `already in Zotero as <KEY>`，但那个条目是 `blogPost` 之类不是论文 | 标题去重命中了项目页/博客存档的同名条目 | 加 `--pdf-allow-duplicate` 新建论文条目（旧条目按需清理） |
| AMS 日志 `只有 2 页 preview，需购买` / 附件只有 2 页 | 无订阅时只拿到 `/previewpdf/` 样张，不是全文 | 条目保持元数据；在 `extra` 写 `PDF: 不可用（原因）`，以后 `--missing-pdf --fix` 会自动跳过；不要反复重试 |
| `--missing-pdf --fix` 报 `SKIP ... PDF marked unavailable` | 条目的 `extra` 里有 `PDF: 不可用` 行 | 这是有意的跳过：确认要重试时删掉该行即可；普通 `--missing-pdf` 扫描仍会列出该条 |
| `⛔ WAF/CDN 拦截（HTTP 403）` / 页面是 `403 ERROR Request blocked` | 站点（AMS 等 CloudFront+WAF 站点）按机器人评分封了本会话，不是没权限 | 停手等几分钟到十几分钟；连续重跑只会延长封锁。现版本识别到拦截页会立即结束本次尝试；AMS 还会自动优先 stealth profile（`STEALTH_FIRST_PREFIXES`） |
| 同一篇反复失败、日志里 403 与验证页交替出现 | 连续自动化请求把 WAF 评分推高（profile 会被标记） | 一次可见尝试即可；失败就等，不要在同一分钟内重试 |
| `拒绝不安全地址：拒绝非公网地址：<域名> -> 198.18.0.x` | 本机代理开了 fake-IP 模式，所有域名都被解析到基准测试网段（RFC 2544 / RFC 5180） | 升级到识别 `198.18.0.0/15` 与 `2001:2::/48` 的版本——全部解析结果都落在该网段时放行，混入真实私网地址仍然拒绝；或临时关掉 fake-IP |
| `ITEM_NOT_FOUND`（条目刚建好） | `--sync` 写的是 Web API，Desktop 尚未同步 | 在 Zotero 里点一次同步，见上文「`--sync` 之后还要等 Desktop 同步」 |
| `PermissionError 13` 写 GDrive 失败（`--sync` 退出码 3，文字里 `code 4`），或命令长时间无输出像卡死 | 进程被降为 Low 完整性（Windows 沙箱给工作区打了标签），写不了仓库外目录 | 跑 `uv run hydrolitagent paths --check`，按[环境排障](../getting-started/troubleshooting.md)修复 |

## 常见问题

**我只知道标题，没有 DOI 怎么办？**

用 `--title "<完整标题>"`，它会去 Crossref 查。查不到唯一结果时**不会乱猜**，而是列出
候选并返回退出码 2，你挑一个用 `--doi` 指定就行。

**下完了，但 Zotero 里搜不到？**

两种可能，按顺序排查：

1. 加 `--sync` 之后，Zotero **还在同步**。等几十秒到几分钟。`--sync` 的输出里有一行
   `Key: XXXX`，拿它在 Zotero 搜索框里搜，能搜到就是同步好了。
2. Zotero 根本没在跑，或者 `ZOTERO_LIBRARY_ID` 指向的不是你以为的那个库。

**同一个 DOI 跑第二次会不会搞出重复条目？**

不会。默认行为是“补挂”：条目已存在就往上面补附件；内容完全一样就跳过。要强制替换用
`--replace`，要整篇跳过用 `--skip-existing`。

**只想下载 PDF，怎样避免写入 Zotero？**

对 DOI、arXiv、标题、OpenReview 或批量下载，去掉 `--sync`。只需查题录时，DOI、标题或 OpenReview 可用 `--resolve-only`。

**哪些命令会直接写库？**

`--attach`、`--add-from-pdf`、`--sync-conference` 以及 `--missing-pdf --fix` 无需 `--sync` 就可写库。`--dry-run` 仅适用于 `--add-from-pdf` 和 `--sync-conference`。已有会议论文可用 `--verify-conference` 只读核验。

**下载失败，日志里有“拒绝不安全地址”？**

见上面失败模式表里 fake-IP 那一行——是本机代理的 DNS 把域名解析到了保留网段，
不是论文地址真的有问题。

## 相关

- [Zotero 入库（linked_file）](zotero-sync.md)
- [论文入库流水线](paper-pipeline.md)
- [ADR-0001：linked_file 设计](../adr/0001-zotero-linked-file-sync.md)
- [配置参考](config.md)
