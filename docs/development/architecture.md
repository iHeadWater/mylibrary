# 模块架构

本页讲**代码怎么组织**：包与目录、模块职责、数据流。它覆盖「收进来 → 读进去 → 组织起来 →
产出内容 → 沉淀成资产」整条线 —— 那条线的**使用者视图**见[用户指南总览](../user-guide/index.md)。
本节先给整体结构，随后展开 `hydrolitagent` 的模块。

> **开发边界**：`graph/` 与 `query/` 保留为尚未完成的知识图谱技术负债；
> 与文献卡、主题卡的关系尚未厘清。下文涉及它们的是代码结构记录，
> 不代表当前对用户承诺的可用能力，也不作为用户上手步骤。

## 整体结构（节选）

```text
hydrolitagent/
├── zotero/                  # Zotero 集成（MCP Server + 入库）
│   ├── __init__.py
│   ├── server.py            # MCP Server（12 个工具,端口 8002）
│   ├── paper_to_zotero.py   # DOI → Zotero 条目
│   └── zot_link_gdrive.py   # Google Drive → linked_file 附件
├── literature/              # 文献深度处理（从 dailyinfo 迁入）
│   ├── download_pdf.py      # 论文下载与同步入口
│   ├── conference_papers.py # OpenReview 会议元数据、附件与清单核验
│   ├── video_notes/         # 单集识别、下载、转写、配图和本机导入
│   ├── _paths.py            # 路径助手
│   ├── bilibili_upload.py   # B 站发布
│   └── wechat/              # 公众号（figure/polish/push）
├── topics/                  # 主题库选择、查询、素材登记和生成页
├── capture/                 # 本地网页证据、候选主题和归档
├── taste/                   # 内置公开课、练习状态与只读备课候选
├── video_service/           # 独立视频 CLI、MCP、HTTP、任务队列与人工批准
├── library_service/         # 共享库 MCP、客户端权限与发布服务
├── archive/                 # 归档计划、附件和发布状态
├── storage/                 # 本地和 Drive 存储
├── worker/                  # 共享库的独立计算节点
├── graph/                   # graphify 知识图谱
├── query/                   # 图查询
└── scholars/                # 按人/机构统计论文产出、位次与研究方向

hydrolitagent/cards/         # 文献卡与主题卡（⑤ 沉淀成资产；默认 PDF→Markdown，跨平台）
├── cli.py                   # 14 个子命令的注册与分发（含 run 的两阶段与 doctor）
├── paper_input.py           # 单篇 Zotero 论文输入（个人/群组库）
├── application/card_draft.py # 单篇主体卡草稿生成
├── card_validation.py       # 主体卡确定性代码校验门禁
├── pdf_gate.py              # PDF 全文门禁（体积 / 可抽取字符 / SHA-256）
├── theme_pool.py            # 主题池：哈希链注册表 + 合并/拆分血缘
├── publication.py           # 原子写入与崩溃可恢复的多文件提交
└── assets/                  # 只读资产：templates / prompts / schemas / examples / config

scripts/
├── download_paper.py        # 论文下载、入库与会议论文核验
├── library_windows.py       # Windows 本机只读服务
├── library_service.py       # 共享部署、客户端和离线迁移
├── worker_service.py        # 隔离 Worker 的宿主管理
└── chunk_fulltext.py        # 大文档切块（weekly-review 辅助）

skills/
├── zotero-query/            # 文献查询 Skill
├── paper-to-zotero/         # 论文入库 Skill（详细版）
├── run-paper-to-zotero/     # 论文入库 Skill（简化版）
├── weekly-review/           # 每周文献综述（从 dailyinfo 迁入）
├── paper-video/             # 单篇论文动画课
├── mylibrary-video/         # 本机与独立视频服务使用指引
├── research-taste/          # 公开课的分阶段授课和复习
├── weekly-report-skill/     # 公众号周报（迁入）
├── figure-skill-v2/         # 配图/封面（迁入）
├── bilibili-upload/         # B 站发布（迁入）
├── download-pdf/            # 机构访问下载 PDF
└── literature-cards/        # 文献卡与主题卡的 skill 入口

outputs/
└── weekly-review/{date}/    # 精读产物（cards/article）

papers/                      # 按主题组织的文献库（知识库核心资产）
tests/                       # pytest（含迁入的 test_literature_*）
```

## 数据流

```text
论文标识或本地 PDF → scripts/download_paper.py → Zotero Web API 与 linked_file
                                                     ↓ Desktop 同步
Zotero Desktop Local API → cards paper-input → 主体卡草稿 → 校验 → 候选主题与阅读层
                                                                    ↓
本地网页摘录 → capture ───────────────────────────────────────→ 主题素材库
本机视频 → video run → 人工审阅 → video import → topics add ────┘
```

文献卡从本机 Desktop 取输入，阅读产物保存在文献产物根。主题素材库可另行选址，存放人写的路线、材料和引用。`taste start` 与 `taste step` 使用包内公开课，只有 `taste sources` 按主题库配置查询已登记的卡片引用。

单篇制卡和主题池的处理步骤见[平台架构](platform/architecture.md)与[平台流程](platform/flows.md)。本机直连与 Zotero MCP 的分工见 [ADR-0002](../adr/0002-zotero-two-clients-boundary.md)。

## 各服务的职责 {#services}

| 服务 | 接入 | 实现与数据范围 |
|---|---|---|
| [Zotero MCP](../user-guide/mcp-tools.md) | Streamable HTTP，端口 8002 | `zotero/server.py` 从 Web API 读取题录和批注，从 Desktop Local API 读取索引全文与附件文件信息 |
| [独立视频服务](../user-guide/video-service.md) | stdio 或 HTTP，默认端口 8767 | `video_service/` 维护自己的任务、确认和媒体工作目录。生成图文后由客户端读稿，服务不写库 |
| [Windows 本机查询](../user-guide/library-service.md#windows) | HTTPS 回环，端口 8766，支持 stdio 转接 | `scripts/library_windows.py` 管理当前用户的只读实例，仅查询主题 |
| [共享库 MCP](../user-guide/library-mcp.md) | HTTPS，`--pc` 可映射到回环端口 8766 | `library_service/` 校验权限和任务归属。发布容器独占写入，独立 Worker 处理已批准的计算 |

独立视频服务与共享库 Worker 都复用 `literature/video_notes/`，但有各自的队列、身份和确认流程。共享服务的契约和客户端示例在 `integrations/mcp/`。部署与切换范围见[未发布候选变更](../releases/unreleased.md)。

## `zotero/server.py` — Zotero MCP

- **框架**：`MCPServer`（mcp 2.x，`mcp.server`；mcp 2.0.0 起 `mcp.server.fastmcp` 已不存在）
- **传输**：streamable HTTP，端口 8002(端点路径 `/mcp`)
- **Web API 客户端**：pyzotero.Zotero（从环境变量初始化）
- **Local API 客户端**：httpx.AsyncClient
- **帮助器**：`_format_item()` 提取关键字段为统一格式，`_make_error()` 构建错误 JSON

### 工具装饰器模式

```python
@mcp.tool()
async def zotero_search(query: str, limit: int = 10) -> str:
    """Search the Zotero library by keyword."""
    # 实现
```

每个工具：
- 是 async 函数
- 返回 JSON 字符串
- 包含完整的 docstring（参数说明 + 返回值描述）
- 在客户端未初始化时返回错误 JSON（不抛异常）

## `paper_to_zotero.py` — 论文题录

当前下载和入库入口是 `scripts/download_paper.py`。通用题录由 `paper_to_zotero.py` 构建。OpenReview 另走 `literature/conference_papers.py`，按 `configs/conference_profiles.toml` 生成会议或期刊字段，可用[只读清单核验](../user-guide/paper-pipeline.md#conference)复查。

- **输入**：paper-fetch JSON 文件或 DOI（metadata-only 模式）
- **元数据源**：Crossref API → arXiv API → Semantic Scholar → paper-fetch（优先级递减）
- **输出**：stdout JSON（`zotero_key`, `attachment_key`, `title`, `doi`）
- **关键函数**：`build_item(doi, pf_meta)` — 构建 Zotero 条目字典

### 元数据增强流程

```text
DOI → Crossref? ──Yes──→ 构建 item_data
         │
         No (或 arXiv preprint)
         │
         ▼
    arXiv ID? ──Yes──→ arXiv API → published DOI?
         │                │
         │                ├─ Yes → 重新查 Crossref → 升级元数据
         │                └─ No  → 使用 arXiv 预印本元数据
         │
         No
         │
         ▼
    paper-fetch 元数据（最终备选）
```

## `zot_link_gdrive.py` — Google Drive 链接

- 创建 `linked_file` 附件，指向 Google Drive 中的 PDF
- 使用 `attachments:` scheme（跨平台路径）
- 读取 `ZOTERO_CONFIG_PATH` 获取 API 凭据

## Skill 层

助手按仓库 `skills/<名称>/SKILL.md` 选择命令和输入。共享库的通用客户端指引放在 `integrations/mcp/skills/`，和独立视频服务的 `skills/mylibrary-video/` 分开维护。

| 工作流 | 入口 |
|---|---|
| 查询 Zotero | `zotero-query` 调用只读 Zotero MCP |
| 论文入库 | `download-pdf`、`paper-to-zotero` 根据输入选择下载或同步命令 |
| 科研品味训练 | `research-taste` 依据 `taste` 返回的阶段材料引导对话 |
| 独立视频任务 | `mylibrary-video` 使用本机 CLI、独立视频 MCP 或 HTTP |

## 论文处理的三类工作流

| 线 | 做什么 | 代码 / 数据 | 用户入口 |
|---|---|---|---|
| **工具链** | 入库与消费：DOI/arXiv/标题 → PDF → Zotero 条目；读库、精读、知识图谱、公众号/论文动画课/B 站 | `hydrolitagent/`、`scripts/`、`skills/` | [MCP Server 工具](../user-guide/mcp-tools.md) |
| **文献卡与主题卡** | 从自己 Zotero 的一篇论文 → 主体卡草稿 → 代码校验 → 若干文献卡 → 候选主题（默认 PDF→Markdown，跨平台，不需要 Poppler） | `hydrolitagent/cards/`、`skills/literature-cards/` | [文献卡与主题卡](../user-guide/cards/index.md) |
| **证据卡与主题综合** | 来源 → 证据卡 → 初步主题 → **人工筛选门** → 既定主题 → Claim 准入 → 万字综合 | `skills/hydrology-evidence-cards/`、`skills/hydrology-theme-synthesis/`、[模板资产](../user-guide/cards/templates.md) | [模板资产](../user-guide/cards/templates.md) |

> **后两支别混用**：**文献卡与主题卡**追求「给定一篇论文，稳定产出可校验的卡片与候选主题」，
> 不做科研裁决、不需人逐条签字；**证据卡与主题综合**追求「每条科学表述都回链可核对的原文，正式主题必须由人签字」。

## Zotero 有四种读法，用途不同

| 读法 | 位置 | 目标 | 用途 |
|---|---|---|---|
| Zotero MCP | `hydrolitagent/zotero/server.py` | Web API 和 Desktop Local API | 供 MCP 客户端检索及读取 |
| 本机脚本 | `hydrolitagent/literature/`、`hydrolitagent/zotero/` | pyzotero 访问 Web API，按需连接 Desktop | 论文查重、题录与附件同步 |
| 文献卡客户端 | `hydrolitagent/cards/zotero.py` | Desktop Local API 的个人库或群组库 | 单篇取材与 PDF 校验 |
| 只读阅读器 | `skills/hydrology-evidence-cards/scripts/zotero_reader.py` | 个人库 `/api/users/0/` | 科研证据卡取材 |

本机 Zotero Desktop 通常监听 `127.0.0.1:23119`。Zotero MCP 的本地 API 基址首选 `ZOTERO_LOCAL_BASE_URL`，兼容旧名 `ZOTERO_LOCAL_API_URL`，默认从容器访问 `host.docker.internal:23119`。
为什么不统一见 [ADR-0002](../adr/0002-zotero-two-clients-boundary.md)。

## 仓库目录地图

| 位置 | 存什么 |
|---|---|
| `hydrolitagent/` | Python 包：Zotero MCP Server、下载/入库、文献处理、知识图谱 |
| `hydrolitagent/cards/` | 文献卡与主题卡：代码 `*.py` 与只读资产 `assets/`（模板 / 提示词 / schema / 示例 / 默认配置）；运行产物落**产物根** `outputs/`（`paths.literature_root`，不入 Git），阅读层由 `cards index` 生成 |
| `hydrolitagent/scholars/` | 学者与机构论文统计：按人/机构检索 OpenAlex，统计产出、作者位次与研究方向，输出 CSV/JSON/Markdown |
| `hydrolitagent/taste/` | 科研品味训练：只读候选查询、公开课包、结构校验、分阶段会话 |
| `skills/` | 工具链、文献卡与主题卡、水利科研及科研品味训练的 Agent 工作流 |
| `docs/` | 文档站源码（mkdocs） |
| `scripts/`、`configs/`、`docker/` | 入口脚本、提示词与路径配置、MCP Server 镜像 |
| `tests/` | pytest 测试 |
| `证据卡/`、`主题/`、`运行记录/`、`文献链接/` | 科研产物（**路径可配**，默认在此，不入 Git） |

## 知识图谱

`graphify` 把目录转成带社区检测的知识图谱，产出三样东西：交互式 `graph.html`、GraphRAG 用的 `graph.json`、以及 `GRAPH_REPORT.md`。
`graphify update <path>` 对**代码**走 AST 抽取，不需要模型；**论文/卡片**这类语料要先做一次语义抽取 —— 可以调模型，也可以由当前 agent 在 session 里按 `.claude/skills/graphify/references/extraction-spec.md` 的规范读原文写抽取 JSON，再交给 `graphify cluster-only` 聚类出图（这条路上没有外部模型调用）。

下图是**文献概念图谱**：把 `outputs/cards/` 里 16 张证据卡抽成 55 个节点（论文 16、概念 35、主题 4）、114 条边，聚成 11 个社区 —— 城市级联、泥沙输运、溃决与堤防、灾害链网络、语料抽取、知识图谱与 RAG 等；社区名按内容命名，右侧是各社区的成员数。

![文献概念图谱：16 张卡抽出的 55 个概念与 11 个社区](../assets/screenshots/literature-graph.webp){width=820}

同一套工具对代码也能出图（节点变成文件/类/函数，2,518 节点 / 5,795 边 / 165 社区）；那张图看的是模块边界，不是文献关系。文献之间的关系也可以用 Obsidian 自带的关系图谱看：打开产物根按 `Ctrl+G`，见[在 Obsidian 里读产物](../user-guide/cards/reading-in-obsidian.md)。
