# Hydro AI Papers

**围绕文献的一条线** —— 从收到用，一路都在这个仓库里：

| ① 收进来 | ② 读进去 | ③ 组织起来 | ④ 产出内容 | ⑤ 沉淀成资产 |
|---|---|---|---|---|
| 下载 PDF · 建 Zotero 条目 | 检索 · 精读 · 分析卡 | 主题分类 | 公众号 · 论文动画课 · B 站 | 证据卡 · 主题池 |

入口是 **Zotero 文献库**。进入 Zotero **之前**的情报采集由上游兄弟仓库 **dailyinfo** 负责 —— 本仓库从那里接手。

## 怎么用

**打开本项目文件夹，用一个编码 agent 让它替你干活。**

「本项目文件夹」就是你 `git clone` 下来的 `mylibrary` 目录。在**这个目录里**开一个编码 agent ——
**推荐 Claude Code**；其它编码助手也能用 —— 然后**说人话**：

> **Windows + Codex：** 其沙箱可能给工作区目录打 Low 完整性标签，导致写不了仓库外的产物目录。
> 先跑 `uv run hydrolitagent paths --check`，详见[环境排障](getting-started/troubleshooting.md)。

> 「把 10.1038/s41586-024-07145-1 下载并入库」 · 「把《某某》这篇做成卡」 · 「看看能聚出哪些主题」

**⚠️ 一定要在 `mylibrary` 目录里操作。** 所有命令与产物路径都以它为基准；在别处（比如用户主目录）
运行会找不到依赖，产物也会落到错误的位置。新开终端先回到这里：

```bash
cd /path/to/mylibrary
```

## 开工前先配好这些

| 你要做的 | 先得有 |
|---|---|
| **所有**能力 | Git · Python 3.12–3.14 · [uv](https://docs.astral.sh/uv/) · `git clone` + `uv sync --all-packages` |
| 读 / 写 Zotero 库 | Zotero **API key**（放 `.env`） |
| **文献卡与主题卡** | Zotero 桌面版开着，并在设置里**允许其他应用通信** · `DEEPSEEK_API_KEY`（直连 API；也可用 `cards run` 交给当前 agent，不需要 key）。PDF 由 Python 转成 Markdown，**不需要 Poppler** |
| 论文入库 | 论文 PDF 所在的 GDrive 目录 + Zotero 里对应的「**链接附件根目录**」设置 |

逐条说明与凭据清单见 **[前提与配置](getting-started/installation.md)** —— **配一次就够**。
各功能页只写「本页额外需要什么」，不再重复。

## 能让 agent 做什么

配好之后，多数事**直接说人话**就行：

| 你对 agent 说 | 会发生什么 | 详情 |
|---|---|---|
| 「把这篇论文**下载并入库**」 | DOI / arXiv / 标题 → 下载 PDF → 建 Zotero 条目 + `linked_file` 附件 | [论文入库流水线](user-guide/paper-pipeline.md) |
| 「去我的库里找找 X 相关的文献」 | 搜 / 读 Zotero 库（含全文、附件与批注） | [MCP Server 工具](user-guide/mcp-tools.md) |
| 「把这批论文精读成分析卡 / 出一期公众号综述」 | 每周综述：精读全文 → 分析卡 → 主题聚类 → 文章 | [文献深度处理](user-guide/literature.md) |
| 「把《某某》这篇做成卡」 | 从你的 Zotero 找到它 → 读 PDF → 出主体卡草稿 → 代码校验 | [文献卡与主题卡](user-guide/cards/index.md) |
| 「这几篇都做一下」 | 同一条链路逐篇跑，一篇失败不拖累其余 | [单篇论文输入](user-guide/cards/paper-input.md) |
| 「看看能聚出哪些主题」 | 由已有的文献卡生成候选主题、必要时定向精读并回填 | [统一主题池](user-guide/cards/unified-theme-pool.md) |
| 「主题池现在什么样」 | 报当前候选与历史版本 | [统一主题池](user-guide/cards/unified-theme-pool.md) |
| 「当前用哪个模型 / 产物放哪」 | 报模型选择与产物落点，不调模型 | [运行维护](user-guide/cards/runtime-maintenance.md) |
| 「把产物读成一本书 / 用 Obsidian 打开」 | 生成 `outputs/HOME.md`、卡片索引、阅读版卡片与主题阅读页，并自检链接 | [在 Obsidian 里读产物](user-guide/cards/reading-in-obsidian.md) |

> 前三行是**入库与当期内容**线；其余是**文献卡与主题卡**线（底层是 `uv run hydrolitagent cards …`
> 的 8 条子命令）。无论哪条 —— **你不需要读那些详情页**，只在想自己动手或排错时才去。
>
> 付费墙（SD / Wiley / Nature 等）的下载需要浏览器 + 机构会话，见[论文 PDF 下载](user-guide/download-pdf.md)。

## 能力一览

| 能力 | 说明 | 入口 |
|------|------|------|
| Zotero 文献查询 | 12 个工具的 MCP Server：搜索、浏览、读取全文/附件/批注 | [MCP Server 工具](user-guide/mcp-tools.md) |
| 论文入库流水线 | DOI / arXiv ID / 标题 → 下载 PDF → Zotero 条目 + linked_file 附件 | [论文入库流水线](user-guide/paper-pipeline.md) |
| 论文 PDF 下载 | 独立 CLI，用 Playwright 驱动本机 Chrome（不依赖 Claude Code） | [论文 PDF 下载](user-guide/download-pdf.md) |
| Zotero 入库（linked_file） | 已下载 PDF 同步进 Zotero，零云端配额 | [Zotero 入库](user-guide/zotero-sync.md) |
| 论文动画课 | 单篇 Zotero 论文或 PDF → 中文动画课 | [配置与用法](user-guide/paper-video.md) |
| 文献深度处理 | Literature CLI：每周综述、公众号发布/润色/配图、B 站上传 | [文献深度处理](user-guide/literature.md) |
| **文献卡与主题卡** | 自己的 Zotero 论文 → 文献卡 → 候选主题（跨平台，PDF→Markdown，不需要 Poppler） | [文献卡与主题卡](user-guide/cards/index.md) |
| **产物阅读层** | `cards index`：产物根 → Obsidian vault（HOME、卡片索引、主题阅读页，链接自检） | [在 Obsidian 里读产物](user-guide/cards/reading-in-obsidian.md) |
| 论文复现 | 复现 AI 驱动水文学关键论文 | `equation_from_data/`、`google_floodhub/` |

## 产出的样子

读一篇论文产出一张卡，多张卡再聚成候选主题 —— 下面的图是把产物根当 vault 打开后的 Obsidian 截图（`outputs/cards/`、`outputs/reading/themes/`）。

| [![证据卡：属性、状态与正文](assets/screenshots/card-top.png)](user-guide/cards/reading-in-obsidian.md) | [![候选主题页](assets/screenshots/theme-page.png)](user-guide/cards/unified-theme-pool.md) |
|---|---|
| **证据卡** —— 顶部状态按 `validation.json` 写，正文连续成段，图内联在首次提及处 | **候选主题** —— 多篇卡聚成一个主题，每条判断挂 `EV-` 证据编号 |

阅读层首页按篇列出全部卡片，一篇一行，点进去就是卡片：

![阅读层首页：一篇卡一行](assets/screenshots/reading-layer-home.png)

## 项目结构

包与目录的完整地图、代码分三支、Zotero 的几种读法见[模块架构](development/architecture.md)。

## 文档导航

- **[前提与配置](getting-started/installation.md)** — **先看这个**：公共前提与凭据
- [5 分钟上手](getting-started/quickstart.md) — 查询文献、添加论文、启动服务
- [用户指南总览](user-guide/index.md) — 两条能力线各自看哪些页
- [文献卡与主题卡](user-guide/cards/index.md) — 从自己 Zotero 的论文生成文献卡与主题卡（跨平台，PDF→Markdown）
- [在 Obsidian 里读产物](user-guide/cards/reading-in-obsidian.md) — 把产物根当 vault 打开，从 `HOME.md` 开始
- [MCP Server 工具](user-guide/mcp-tools.md) — 12 个 MCP 工具完整参考
- [论文入库流水线](user-guide/paper-pipeline.md) — DOI 到 Zotero 的完整流程
- [论文 PDF 下载（机构访问）](user-guide/download-pdf.md) · [Zotero 入库（linked_file）](user-guide/zotero-sync.md) · [论文动画课](user-guide/paper-video.md)
- [文献深度处理](user-guide/literature.md) — 精读、主题与公众号
- [Zotero 配置参考](user-guide/config.md) — 配置文件与环境变量逐字段
- [模块架构](development/architecture.md) — 代码结构与数据流
- [贡献指南](development/contributing.md) — 如何运行测试与添加新工具
- [决策记录](adr/0001-zotero-linked-file-sync.md) — 为什么用 linked_file；[ADR-0002](adr/0002-zotero-two-clients-boundary.md) — 为什么保留两套 Zotero 客户端
