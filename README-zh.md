# mylibrary — 水文水资源科研工作台

[English](README.md) · **简体中文** · [在线文档](https://iheadwater.github.io/mylibrary/)

mylibrary 帮你把论文收进 Zotero，完成精读与整理，再产出可复用的证据卡、综述、文章和动画课。上游项目 [dailyinfo](https://github.com/iHeadWater/dailyinfo) 负责论文入库前的科研情报采集。

**功能很多，不知道先看哪个？打开 [功能手册](docs/user-guide/features.md)：每个功能都按「做什么 → 怎么做 → 得到什么」写清楚，并附实际运行截图。**

## 快速开始

克隆仓库后，在编码助手里打开 `mylibrary` 文件夹 —— 推荐 Claude Code。所有命令都从仓库根目录运行。

> **Windows + Codex：** 其沙箱可能给工作区目录打 Low 完整性标签，导致写不了仓库外的产物目录（同步盘、GDrive）。先跑 `uv run hydrolitagent paths --check`；详见[环境排障](docs/getting-started/troubleshooting.md)。

```bash
git clone https://github.com/iHeadWater/mylibrary.git
cd mylibrary
uv sync --locked
cp .env.example .env
```

项目使用 Git、Python 3.12–3.14 和 [uv](https://docs.astral.sh/uv/)。`uv sync --locked` 根据 `uv.lock` 将单个 `hydrolitagent` 包的 Python 依赖安装到 `.venv`。按所用功能填写所需凭据。

| 功能 | 额外配置 |
|---|---|
| 通过 Web API 查询或写入 Zotero | Zotero API key 和文库 ID |
| 读取 Zotero 本地 PDF | 保持 Zotero Desktop 运行，并开启本地 API |
| 将 PDF 作为链接附件入库 | 配置 PDF 文件夹及 Zotero 的链接附件根目录 |
| 通过模型 API 生成文献卡 | 默认直连方式使用 `DEEPSEEK_API_KEY`，也可交给当前助手生成，无需单独的密钥 |
| 制作论文动画课 | 安装 Node.js 20+（含 npm）和 FFmpeg（含 FFprobe）。用 `uv sync --locked --extra paper-video` 安装 Python 依赖，再按[视频配置指南](docs/user-guide/paper-video.md)配置 Remotion。 |
| 制作视频笔记 | `uv sync --locked --extra video-notes`，并安装 FFmpeg；云端 ASR/视觉和本地回退见[视频笔记](docs/user-guide/video-notes.md)。 |
| 处理扫描件 / 复杂版面 | `uv sync --locked --extra ocr --extra layout`（可选，基础安装不变）。 |

详细配置见[安装指南](docs/getting-started/installation.md)。

## 功能地图

下面按任务列出入口；每个功能的完整步骤、产物字段和限制见[功能手册](docs/user-guide/features.md)。多数事情可以直接对 agent 说人话，也可以运行表中的命令。

### 论文与知识资产

| 功能 | 怎么开始 | 得到什么 |
|---|---|---|
| [论文下载并入库](docs/user-guide/paper-pipeline.md) | 「把这篇论文下载并加入 Zotero」；或 `uv run python scripts/download_paper.py --doi <DOI> --sync` | Zotero 条目 + `linked_file` PDF；重复运行会补挂或幂等跳过 |
| [检索 Zotero 库](docs/user-guide/mcp-tools.md) | 「我库里最近有哪些关于……的论文？」；先启动 MCP 服务 | 条目、附件、批注和索引全文的检索结果（只读） |
| [文献卡与快读卡](docs/user-guide/cards/index.md) | 「把这篇论文做成卡」；想先快速看看就说「先给这篇做张快读卡」 | 带逐字引文、页锚点和覆盖率校验的卡与不可变版本；快读卡不做证据校验 |
| [主题池](docs/user-guide/cards/unified-theme-pool.md) | 「看看这些论文能聚出哪些主题」；或 `uv run hydrolitagent cards themes-run --json` | 候选主题、定向精读、证据引用和主题版本；正式主题仍需人工确认 |
| [Obsidian 阅读层](docs/user-guide/cards/reading-in-obsidian.md) | 「把这些产物整理成能读的」；或 `uv run hydrolitagent cards index` | `HOME.md`、卡片索引、阅读版卡片和主题阅读页 |

### 内容生产

| 功能 | 怎么开始 | 得到什么 |
|---|---|---|
| [周度文献综述](docs/user-guide/literature.md) | 「做一期本周文献综述：取最近 7 天新入库的论文」 | 每篇 8 段分析卡 + 中文公众号文章；经过独立评估和修订 |
| [公众号周报、配图与草稿](docs/user-guide/literature.md) | 准备初稿后说「按 weekly-report-skill 整理成公众号稿」 | 润色稿、配图和微信公众号草稿（不群发） |
| [论文动画课](docs/user-guide/paper-video.md) | 「把这篇论文做成中文动画课」 | 1080p MP4、SRT、可编辑工程和 claims 出处记录 |
| [B 站投稿](docs/user-guide/literature.md) | 准备好音频后运行 `bilibili_upload` | 带封面的 MP4 和 B 站稿件（多个音频可做多 P） |
| [视频笔记](docs/user-guide/video-notes.md) | 「把这条视频做成中文笔记」 | 转写、章节、正文、配图；人工确认后导入 vault |

### 素材、采集与统计

| 功能 | 怎么开始 | 得到什么 |
|---|---|---|
| [主题素材库](docs/user-guide/topics.md) | 「新建山洪学习路线，把这份讲义加进去」；或 `uv run hydrolitagent topics new/add/search` | 主题目录、素材/引用和可重建的索引目录 |
| [手机私聊收网页](docs/user-guide/mobile-capture.md) | 在授权的 Hermes 私聊里发公开网页，再回复主题编号 | 网页笔记、主题引用和重建的索引 |
| [学者与机构统计](docs/user-guide/scholars/index.md) | `uv run hydrolitagent scholars resolve/stats/batch ...` | 发表统计 CSV/JSON/Markdown 和逐篇复核明细 |
| [科研证据卡与主题综合](docs/user-guide/features.md) | 使用 `hydrology-evidence-cards` / `hydrology-theme-synthesis` 技能 | L0–L3 人读证据卡、Claim 审计、人工筛选后的主题卷宗 |

### 运行维护与实验工具

| 功能 | 怎么开始 | 得到什么 |
|---|---|---|
| [运行与模型自查](docs/user-guide/cards/runtime-maintenance.md) | `paths --check`、`cards doctor`、`cards ai-config` | 产物根、转换器、运行器和模型选择的诊断 |
| [知识图谱（实验性）](docs/development/architecture.md) | `prepare → extract → graph → query` | `graph.json`、交互式 HTML 和查询结果 |
| [论文复现](docs/user-guide/features.md) | 分别进入 `equation_from_data/` 和 `google_floodhub/` | 两个论文示例的数据/代码复现结果 |

付费墙下载（ScienceDirect / Wiley / Nature 等）需要浏览器和机构会话，见[论文 PDF 下载](docs/user-guide/download-pdf.md)。

## 效果展示

按「收进来 → 读进去 → 组织起来 → 产出内容 → 沉淀成资产」这条主线，看看每一步产出什么。

### ① 收进来：下载并入库

DOI / arXiv ID / 标题 → 下载 PDF → 建 Zotero 条目，PDF 以 `linked_file` 挂上去，零云端配额。

![Zotero 条目下的 linked_file 附件](docs/assets/screenshots/zotero-ingest.webp)

[论文入库流水线 →](docs/user-guide/paper-pipeline.md)

### ② 读进去：检索自己的库

12 个 MCP 工具：搜索、浏览收藏、读全文与批注。

![Zotero 收藏里的条目列表](docs/assets/screenshots/zotero-query.webp)

[MCP Server 工具 →](docs/user-guide/mcp-tools.md)

### ③ 组织起来：精读成周报

一批新增文献精读后按主线归组，产出分析卡与公众号草稿。

![每周综述：一批新增文献按主线归组](docs/assets/screenshots/weekly-review.png)

[文献深度处理 →](docs/user-guide/literature.md)

### ④ 产出内容：动画课与 B 站

同一个工作流生成的两期中文动画课，横屏 1080p，含旁白与字幕，合在一个稿件的两个 P 里：

| [![DrLIM 动画课](docs/assets/showcase/drlim.jpg)](https://www.bilibili.com/video/BV1njWu6dEv7?p=1) | [![CPC 动画课](docs/assets/showcase/cpc.jpg)](https://www.bilibili.com/video/BV1njWu6dEv7?p=2) |
|---|---|
| **DrLIM** · Hadsell、Chopra、LeCun，CVPR 2006 —— 用对比损失学习不变量映射 · [在 B 站看 P1 →](https://www.bilibili.com/video/BV1njWu6dEv7?p=1) | **CPC** · van den Oord、Li、Vinyals，DeepMind 2018 —— 在潜空间预测未来，用 InfoNCE 学表示 · [在 B 站看 P2 →](https://www.bilibili.com/video/BV1njWu6dEv7?p=2) |

podcast 音频也能合成视频投稿 B 站：

![B 站播放页：投稿完成后的样子](docs/assets/screenshots/bilibili-page.png)

[论文动画课 →](docs/user-guide/paper-video.md) · [B 站上传 →](docs/user-guide/literature.md)

### ⑤ 沉淀成资产：证据卡 → 主题 → 阅读层

读一篇论文产出一张卡，多张卡再聚成候选主题。下面的图是把产物根当 vault 打开后的 Obsidian 截图（`outputs/cards/`、`outputs/reading/themes/`）：

| [![证据卡：属性、状态与正文](docs/assets/screenshots/card-top.png)](docs/user-guide/cards/reading-in-obsidian.md) | [![候选主题页](docs/assets/screenshots/theme-page.png)](docs/user-guide/cards/unified-theme-pool.md) |
|---|---|
| **证据卡** · 顶部状态按 `validation.json` 写（`PASS` / `FAIL`），不是模型自评；正文按行文顺序展开。`uv run hydrolitagent cards run prepare` | **候选主题** · 多篇卡聚成一个主题，每条判断挂 `EV-` 证据编号，正文可逐条追回卡片与精读页。`uv run hydrolitagent cards themes-run` |

阅读层首页按篇列出全部卡片，一篇一行，点进去就是卡片：

![阅读层首页：一篇卡一行](docs/assets/screenshots/reading-layer-home.png)

[文献卡与主题卡 →](docs/user-guide/cards/index.md) · [在 Obsidian 里读产物 →](docs/user-guide/cards/reading-in-obsidian.md)

### ⑥ 学者与机构统计

按人 / 机构检索 OpenAlex，统计产出、作者位次与研究方向。

![学者统计的终端输出](docs/assets/screenshots/scholars-stats.webp)

[学者与机构论文统计 →](docs/user-guide/scholars/index.md)

### ⑦ 视频笔记

B 站视频或本地音视频 → 转写、校对、切章、写正文、抽帧配图，人工确认后入库。

![视频笔记流水线产出的中文笔记与配图](docs/assets/screenshots/video-notes-pipeline-dsh.webp)

[视频笔记 →](docs/user-guide/video-notes.md)

### ⑧ 主题素材索引

用 `topics new` 建主题、`topics add` 加素材，也可以手写 `topics/<slug>/mapping.toml`；生成器把论文主题页、视频笔记、资料与链接汇总成一页索引。不碰证据链，重跑幂等。

![AI Scientist 示例主题的素材索引页：论文主题、视频、资料与链接](docs/assets/screenshots/topics-index-ai-scientist.png)

[主题素材索引 →](docs/user-guide/topics.md)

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

# 新建主题、加素材、按关键词找主题
uv run hydrolitagent topics new ai-scientist --title "AI Scientist 学习路线"
uv run hydrolitagent topics search "AI Scientist" --json

# 手机私聊网页采集协议（由 Hermes 调用）
uv run hydrolitagent capture --help
```

更多命令见[功能手册](docs/user-guide/features.md)、[快速入门](docs/getting-started/quickstart.md)和[项目架构](docs/development/architecture.md)。项目助手技能位于 [skills/](skills/)。

## 文档与测试

```bash
uv run mkdocs serve
uv run mkdocs build --strict
uv run pytest
```

Zotero 集成测试需要本机 Zotero 正在运行，且库中有符合条件的测试文献。见[测试源码](tests/test_zotero_local_api_integration.py)。

## 贡献与许可证

欢迎通过 PR 提交贡献，请说明改动并确认有权分享所提交的材料。mylibrary 使用 **GNU Affero General Public License v3.0**。见 [LICENSE](LICENSE)。
