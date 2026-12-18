# Hydro AI Papers

**围绕文献的一条线** —— 从收到用，一路都在这个仓库里：

| ① 收进来 | ② 读进去 | ③ 组织起来 | ④ 产出内容 | ⑤ 沉淀成资产 |
|---|---|---|---|---|
| 下载 PDF · 建 Zotero 条目 | 检索 · 精读 · 分析卡 | 主题分类 | 公众号 · 论文动画课 · B 站 | 证据卡 · 主题池 |

mylibrary 帮你把论文收进 Zotero，完成精读与整理，再产出可复用的证据卡、综述、文章和动画课。
入口是 **Zotero 文献库**；进入 Zotero **之前**的情报采集由上游兄弟仓库
[dailyinfo](https://github.com/iHeadWater/dailyinfo) 负责 —— 本仓库从那里接手。

## 快速开始

克隆仓库后，在编码助手里打开 `mylibrary` 文件夹 —— 推荐 Claude Code。所有命令都从仓库根目录运行。

> **Windows + Codex：** 其沙箱可能给工作区目录打 Low 完整性标签，导致写不了仓库外的产物目录
> （同步盘、GDrive）。先跑 `uv run hydrolitagent paths --check`；详见[环境排障](getting-started/troubleshooting.md)。

```bash
git clone https://github.com/iHeadWater/mylibrary.git
cd mylibrary
uv sync --locked
cp .env.example .env
```

项目使用 Git、Python 3.12–3.14 和 [uv](https://docs.astral.sh/uv/)。`uv sync --locked` 根据
`uv.lock` 将单个 `hydrolitagent` 包的 Python 依赖安装到 `.venv`。按所用功能填写所需凭据。

| 功能 | 额外配置 |
|---|---|
| 通过 Web API 查询或写入 Zotero | Zotero API key 和文库 ID |
| 读取 Zotero 本地 PDF | 保持 Zotero Desktop 运行，并开启本地 API |
| 将 PDF 作为链接附件入库 | 配置 PDF 文件夹及 Zotero 的链接附件根目录 |
| 通过模型 API 生成文献卡 | 默认直连方式使用 `DEEPSEEK_API_KEY`，也可交给当前助手生成，无需单独的密钥 |
| 制作论文动画课 | 安装 Node.js 20+（含 npm）和 FFmpeg（含 FFprobe）。用 `uv sync --locked --extra paper-video` 安装 Python 依赖，再按[视频配置指南](user-guide/paper-video.md)配置 Remotion。 |

详细配置见**[前提与配置](getting-started/installation.md)** —— **配一次就够**，各功能页只写
「本页额外需要什么」。

**⚠️ 一定要在 `mylibrary` 目录里操作。** 所有命令与产物路径都以它为基准；在别处运行会找不到
依赖，产物也会落到错误的位置。新开终端先 `cd /path/to/mylibrary`。

## 可以让助手做什么

| 你可以这样说 | 交付结果 | 指南 |
|---|---|---|
| 把这篇论文下载并入库 | 解析 DOI、arXiv ID 或标题，建立带链接 PDF 附件的 Zotero 条目 | [论文入库](user-guide/paper-pipeline.md) |
| 在我的 Zotero 库里找论文 | 搜索和读取文献条目、附件与批注 | [Zotero MCP 工具](user-guide/mcp-tools.md) |
| 把这篇论文做成证据卡 | 读取 PDF，生成带出处的文献卡 | [文献卡与主题卡](user-guide/cards/index.md) |
| 看看这些论文有哪些共同主题 | 从文献卡生成候选主题，整理结果供复核 | [主题池](user-guide/cards/unified-theme-pool.md) |
| 做一期公众号文献周报 | 精读全文、按主题归类并起草文章 | [文献深度处理](user-guide/literature.md) |
| 把这篇论文做成中文动画课 | 生成有声视频、字幕和可编辑工程 | [论文动画课](user-guide/paper-video.md) |
| 统计这位学者或这个机构的发文 | 用 OpenAlex 确认身份并汇总发表记录 | [论文统计](user-guide/scholars/index.md) |
| 把这条视频做成中文笔记 | B 站 BV 号或本地音视频 → 转写、切章、配图 → 人工确认后入库 | [视频笔记](user-guide/video-notes.md) |
| 把论文、视频和资料汇总到一个主题 | 人工写主题映射 → 生成跨媒介素材索引 | [主题素材索引](user-guide/topics.md) |
| 把产物读成一本书 / 用 Obsidian 打开 | 生成 `HOME.md`、卡片索引、阅读版卡片与主题阅读页，并自检链接 | [在 Obsidian 里读产物](user-guide/cards/reading-in-obsidian.md) |
| 当前用哪个模型 / 产物放哪 | 报模型选择与产物落点，不调模型 | [运行维护](user-guide/cards/runtime-maintenance.md) |

也可以直接跑论文复现（`equation_from_data/`、`google_floodhub/`）。付费墙（SD / Wiley / Nature 等）
的下载需要浏览器 + 机构会话，见[论文 PDF 下载](user-guide/download-pdf.md)。

> **你不需要读那些详情页** —— 只在想自己动手或排错时才去。

## 效果展示

按上面那条主线，看看每一步产出什么。

### ① 收进来：下载并入库

DOI / arXiv ID / 标题 → 下载 PDF → 建 Zotero 条目，PDF 以 `linked_file` 挂上去，零云端配额。

![Zotero 条目下的 linked_file 附件](assets/screenshots/zotero-ingest.webp){width=820}

[论文入库流水线 →](user-guide/paper-pipeline.md)

### ② 读进去：检索自己的库

12 个 MCP 工具：搜索、浏览收藏、读全文与批注。

![Zotero 收藏里的条目列表](assets/screenshots/zotero-query.webp){width=820}

[MCP Server 工具 →](user-guide/mcp-tools.md)

### ③ 组织起来：精读成周报

一批新增文献精读后按主线归组，产出分析卡与公众号草稿。

![每周综述：一批新增文献按主线归组](assets/screenshots/weekly-review.png){width=820}

[文献深度处理 →](user-guide/literature.md)

### ④ 产出内容：动画课与 B 站

同一个工作流生成的两期中文动画课，横屏 1080p，含旁白与字幕：

| [![DrLIM 动画课](assets/showcase/drlim.jpg)](https://www.bilibili.com/video/BV1njWu6dEv7?p=1) | [![CPC 动画课](assets/showcase/cpc.jpg)](https://www.bilibili.com/video/BV1njWu6dEv7?p=2) |
|---|---|
| **DrLIM** · Hadsell、Chopra、LeCun，CVPR 2006 · [B 站 P1 →](https://www.bilibili.com/video/BV1njWu6dEv7?p=1) | **CPC** · van den Oord、Li、Vinyals，DeepMind 2018 · [B 站 P2 →](https://www.bilibili.com/video/BV1njWu6dEv7?p=2) |

podcast 音频也能合成视频投稿 B 站：

![B 站播放页：投稿完成后的样子](assets/screenshots/bilibili-page.png){width=820}

[论文动画课 →](user-guide/paper-video.md) · [B 站上传 →](user-guide/literature.md)

### ⑤ 沉淀成资产：证据卡 → 主题 → 阅读层

读一篇论文产出一张卡，多张卡再聚成候选主题。下面是把产物根当 vault 打开后的 Obsidian 截图：

| [![证据卡：属性、状态与正文](assets/screenshots/card-top.png)](user-guide/cards/reading-in-obsidian.md) | [![候选主题页](assets/screenshots/theme-page.png)](user-guide/cards/unified-theme-pool.md) |
|---|---|
| **证据卡** · 顶部状态按 `validation.json` 写（`PASS` / `REJECTED`），不是模型自评 | **候选主题** · 多篇卡聚成一个主题，每条判断挂 `EV-` 证据编号，可逐条追回卡片 |

阅读层首页按篇列出全部卡片，一篇一行，点进去就是卡片：

![阅读层首页：一篇卡一行](assets/screenshots/reading-layer-home.png){width=820}

[文献卡与主题卡 →](user-guide/cards/index.md) · [在 Obsidian 里读产物 →](user-guide/cards/reading-in-obsidian.md)

### ⑥ 学者与机构统计

按人 / 机构检索 OpenAlex，统计产出、作者位次与研究方向。

![学者统计的终端输出](assets/screenshots/scholars-stats.webp){width=820}

[学者与机构论文统计 →](user-guide/scholars/index.md)

### ⑦ 视频笔记

B 站视频或本地音视频 → 转写、校对、切章、写正文、抽帧配图，人工确认后入库。

![视频笔记流水线产出的中文笔记与配图](assets/screenshots/video-notes-pipeline-dsh.webp){width=820}

[视频笔记 →](user-guide/video-notes.md)

### ⑧ 主题素材索引

人工写 `topics/<slug>/mapping.toml`，生成器把论文主题页、视频笔记、资料与链接汇总成一页索引；
不碰证据链，重跑幂等。

![AI Scientist 示例主题的素材索引页：论文主题、视频、资料与链接](assets/screenshots/topics-index-ai-scientist.png){width=820}

[主题素材索引 →](user-guide/topics.md)

## 命令行示例

```bash
# 启动 Zotero MCP 服务，端口 8002
uv run python -m hydrolitagent.zotero.server

# 下载 PDF 并同步到 Zotero
uv run python scripts/download_paper.py --doi "10.1016/j.jhydrol.2023.130249" --sync

# 定位 Zotero 论文并查看制卡配置
uv run hydrolitagent cards paper-input --user-library --item-key ABCD1234 --json
uv run hydrolitagent cards ai-config --json

# 构建阅读索引或查询学者发文
uv run hydrolitagent cards index --json
uv run hydrolitagent scholars resolve --name "Zhang San" --json

# 产物落点与可写性自查
uv run hydrolitagent paths --check
```

更多命令见[5 分钟上手](getting-started/quickstart.md)、[文献深度处理](user-guide/literature.md)
和[模块架构](development/architecture.md)。项目助手技能位于 `skills/`。

## 文档导航

- **[前提与配置](getting-started/installation.md)** — **先看这个**：公共前提与凭据
- [5 分钟上手](getting-started/quickstart.md) — 查询文献、添加论文、启动服务
- [环境排障](getting-started/troubleshooting.md) — 产物写不进去、命令像卡死时先看这里
- [用户指南总览](user-guide/index.md) — 各条能力线分别看哪些页
- [文献卡与主题卡](user-guide/cards/index.md) — 从自己 Zotero 的论文生成文献卡与主题卡
- [在 Obsidian 里读产物](user-guide/cards/reading-in-obsidian.md) — 把产物根当 vault 打开
- [视频笔记](user-guide/video-notes.md) · [主题素材索引](user-guide/topics.md) — 多媒体素材进知识库
- [MCP Server 工具](user-guide/mcp-tools.md) — 12 个 MCP 工具完整参考
- [论文入库流水线](user-guide/paper-pipeline.md) — DOI 到 Zotero 的完整流程
- [论文 PDF 下载（机构访问）](user-guide/download-pdf.md) · [Zotero 入库（linked_file）](user-guide/zotero-sync.md)
- [文献深度处理](user-guide/literature.md) — 精读、主题与公众号
- [Zotero 配置参考](user-guide/config.md) — 配置文件与环境变量逐字段
- [模块架构](development/architecture.md) — 代码结构、数据流与目录地图
- [贡献指南](development/contributing.md) — 如何运行测试与添加新工具
- [版本说明](releases/index.md) — 全部版本与当前发布状态
- [决策记录](adr/0001-zotero-linked-file-sync.md) — 为什么用 linked_file；
  [ADR-0002](adr/0002-zotero-two-clients-boundary.md) — 为什么保留两套 Zotero 客户端；
  [ADR-0007](adr/0007-external-product-root-vs-windows-sandbox.md) — 外部产物根与 Windows 沙箱
