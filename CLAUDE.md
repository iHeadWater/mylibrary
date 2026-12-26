# Hydro AI Papers (mylibrary)

Literature knowledge base for AI-driven hydrology and water resources research.

## 定位 (Role)

mylibrary 把论文入库、精读、证据卡、主题综合、周报和视频处理串起来。论文从 `scripts/download_paper.py` 入库，文献记录以 Zotero 为准。主题素材、视频服务和内置科研训练可以单独使用。任务入口见[使用指南](docs/user-guide/index.md)和[功能手册](docs/user-guide/features.md)。

## Zotero 接入方式 (IMPORTANT)

容器内的文献检索通过 `hydrolitagent/zotero/server.py` 提供的只读 MCP 服务（Streamable HTTP，端口 8002，路径 `/mcp`）。已有下游依赖，**不要改动它的技术架构**。本机脚本可以直连 Zotero Web API，`hydrolitagent cards` 通过 Zotero Desktop Local API 读取本地文库。详见 [ADR-0002](docs/adr/0002-zotero-two-clients-boundary.md)。

工具分两类(见 `server.py` 头部注释):
- **元数据类**(pyzotero Web API,api.zotero.org):`zotero_search`、`zotero_get_item`、`zotero_get_recent`、`zotero_get_collection_items`、`zotero_get_collections`、`zotero_get_tags`、`zotero_search_by_tag`、`zotero_fulltext_search`、`zotero_get_attachments`、`zotero_get_annotations`
- **PDF 原文类**(Zotero Desktop **Local API**,`http://host.docker.internal:23119`):`zotero_get_fulltext`、`zotero_get_file_info`。**需要 Zotero Desktop 运行且勾选 "Allow other applications to communicate with Zotero"**。Zotero PDF 存在 Google Drive,只能本地访问——Local API 就是从 GDrive 同步存储取文件的方式。

> ⚠️ 注意:本仓库工具名与 dailyinfo 的 Zotero 插件 MCP 不同(`zotero_get_fulltext` 而非 `zotero_get_item_fulltext`)。weekly-review skill 已适配本仓库工具名,勿混用。

## Agent Skills

深度文献处理 skill 从 dailyinfo 迁入,已适配本仓库 Zotero 工具名:

| Skill | 功能 | Zotero 工具 |
|-------|------|-------------|
| `weekly-review` | 每周文献综述:精读全文→8段分析卡→主题聚类→公众号文章 | 读库全套 |
| [`paper-video`](skills/paper-video/SKILL.md) | 单篇 Zotero 论文或 PDF → 中文动画课 | `cards paper-input` |
| [`mylibrary-video`](skills/mylibrary-video/SKILL.md) | 本机视频下载、独立视频 MCP 与 HTTP 任务 | 无 |
| [`research-taste`](skills/research-taste/SKILL.md) | 用公开论文练习提出可检验的问题与选择关键实验 | 无 |
| `weekly-report-skill` | 周报初稿 → 公众号周报 MD | 无 |
| `figure-skill-v2` | 从 Zotero PDF 提图/配图/封面 | 读附件 |
| `bilibili-upload` | podcast 音频 → MP4 → B 站上传 | 无 |
| `download-pdf` | 论文 PDF 下载(机构访问) | 无 |
| `zotero-query` | 文献库查询 | 读库 |
| `literature-cards` | 文献卡与主题卡平台 CLI 入口:自己的 Zotero 文献 → 文献卡 → 主题卡。默认 PDF 转 Markdown 路径支持 Windows、macOS 和 Linux | 直连 Local API |
| `hydrology-evidence-cards` | 科研工作流:Zotero 源论文 → 人读证据卡(含机器审计字段,默认折叠) | 读库 |
| `hydrology-theme-synthesis` | 科研工作流:文献 → 初步主题 → **人工筛选门** → 正式主题 → Claim 准入 → 深度主题卷宗 | 读库 |

> `ai-news-weekly-polish` 留在 dailyinfo(它是 dailyinfo pipeline 产物)。`paper-to-zotero`/`run-paper-to-zotero` 属入库端,保留在本仓库作采集入口。

## 分析卡 Schema (cards/)

精读产物统一为 **8 段分析卡**,存 `outputs/weekly-review/{YYYY-MM-DD}/cards/{slug}.md`。模板:

```markdown
# {论文标题}
- **作者**: {creators}
- **年份**: {year}
- **期刊**: {venue}
- **DOI**: {doi}
- **Zotero Key**: `{key}`

## 研究问题  ## 核心方法  ## 实验设计  ## 关键发现
## 局限性  ## 与领域的关系  ## 精读理由  ## 标签
```

**跨周积累规则**:
- 卡片 → `outputs/weekly-review/{date}/cards/`
- 主题分类 → 与 `papers/` 的 10 个主题目录对照(flood-inundation、streamflow-prediction 等)
- 每次精读的 `dateAdded` 范围记录在 `文献总览.md`
- 卡片必须带 Zotero Key,以便与 Zotero 库和知识图谱(graphify)关联

## Commands

### Knowledge Graph
- Build knowledge graph: `uv run hydrolitagent graph <papers_dir>`
- Merge topic graphs: `uv run hydrolitagent merge --graphs-dir <dir> [--output <dir>]`
- Query a graph: `uv run hydrolitagent query <graph.json> --search "<keyword>"`

### Zotero
- Start MCP Server: `uv run python -m hydrolitagent.zotero.server` (port 8002, 12 tools)
- **下载+入库 canonical（裸 host / 本仓库直跑）**:`uv run python scripts/download_paper.py --arxiv <id> --sync` / `--doi <doi> --sync` / `--title "<标题>" --sync`(无 DOI 时自动检索;歧义则列候选并退出码 2);新机器先 `uv run python scripts/download_paper.py --setup-check`
  - 建条目统一由 `paper_to_zotero.build_item()` 生成（arXiv → preprint + 摘要 + `archiveID`）;同 DOI 重跑会**补挂**到既有条目（条目在、缺 PDF 的常见情形），已挂同内容才幂等跳过
  - arXiv 与 OA DOI 走 curl 无需 playwright;付费墙（SD/Wiley/Nature）需浏览器 + 机构会话
  - **中文期刊（CNKI 注册 DOI，如 `10.14042`）**:Crossref/DataCite 都没有记录,自动走 `chndoi.org` + 刊社页面 `citation_*`;若解析页只给 CNKI 链接(该站证书不匹配 + 418),下载会**秒级失败**并提示补 `--landing-url <刊社文章页>`(或 `--pdf-url`);知网独家刊加 `--cnki` 走已登录机构会话(校内 IP 自动登录即可)。`--cnki` 读 `#pdfDown` 的 href(带一次性令牌的 `bar.cnki.net` 直链)用同源 cookie 取 PDF——知网把文件交给新窗口,等 download 事件会稳定超时。`--sync` 另有 `--replace` / `--skip-existing` 透传
  - **`--title` 不猜**:中文题名在 Crossref 里没有对应记录,归一化后的空键曾把一篇 2013《水利学报》配到 1995《物理学报》;现在空键/零重合候选一律拒绝并列出候选,提示改用 `--doi`
  - **没有 DOI/arXiv 号的 PDF**:`--add-from-pdf <file.pdf>` + `[--pdf-title/--pdf-authors/--pdf-date/--pdf-item-type/--pdf-venue/--pdf-abstract/--pdf-institution/--pdf-report-number/--pdf-tags/--pdf-filename/--pdf-source-url]`,按题名去重、拷进 GDrive、建 `linked_file`;**读不出题名就报错,不存占位标题**;同名条目是 blogPost 等非论文时加 `--pdf-allow-duplicate` 强制新建
  - **OpenReview 会议论文**用 `--openreview <forum-id> --sync`。已有条目先用 `--verify-conference manifest.csv --check-pdf --json` 核验，再用 `--sync-conference manifest.csv --dry-run --json` 预演。回填默认保留附件，只有明确需要更新 PDF 时再加 `--refresh-pdf`。见[会议论文核验](docs/user-guide/paper-pipeline.md)。
  - `scripts/download_paper.py` 的 `--dry-run` 仅适用于 `--add-from-pdf` 或 `--sync-conference`。单查 DOI、标题或 OpenReview 题录用 `--resolve-only`。
  - **补全缺口**:`--missing-pdf [--since YYYY-MM-DD] [--verify] [--fix]` 扫描最近入库条目里没有可读 PDF 的（`--fix` 会对有 DOI 的条目跑下载）;条目 `extra` 里含 `PDF: 不可用` 时 `--fix` 自动跳过（普通扫描仍列出，删掉该行即可重试）;`--attach <pdf> --doi <doi>` 直接挂本地 PDF;`--batch <list.txt>` 每行一个 DOI/裸 arXiv 号/OpenReview URL/标题（arXiv 不要写成 `10.48550/arXiv.*`）
  - 退出码：`0` 成功 · `1` 下载/元数据失败 · `2` 标题歧义 · `3` PDF 已保存但 Zotero 同步失败
- Add paper by DOI (仅元数据):`uv run python -m hydrolitagent.zotero.paper_to_zotero --metadata-only "<DOI>"`
- Link GDrive PDF（挂到**已有**条目）: `uv run python -m hydrolitagent.zotero.zot_link_gdrive <ZOTERO_KEY> <filename>`

> 凭据:裸 host 用 `.env` 的 `ZOTERO_API_KEY/ZOTERO_LIBRARY_ID/GDRIVE_PAPERS_PATH`(`paper_to_zotero` 与 `zot_link_gdrive` 都在无 TOML 时回退读它);容器/旧环境用 `~/.config/zot/config.toml`(或 `ZOTERO_CONFIG_PATH`)。`skills/paper-to-zotero` 的「双模式」节与 `scripts/download_paper.py --setup-check` 会解释所需一次性设置。

### Literature CLI (hydrolitagent/literature — 从 dailyinfo 迁入)
在仓库根目录运行对应的模块或 CLI 命令。
- B 站上传:`uv run python -m hydrolitagent.literature.bilibili_upload <audio> --title "..." --tags "..." [--dry-run]`
- 论文动画课首次配置和更新：`uv run --locked --extra paper-video python scripts/paper_video.py setup`。生成时按 [paper-video](skills/paper-video/SKILL.md) 执行。
- 公众号发布:`uv run python -m hydrolitagent.literature.wechat.push <md_file> [--thumb <media_id>]`
- 公众号润色:`uv run python -m hydrolitagent.literature.wechat.polish <md_file>`
- 配图/封面:`uv run python -m hydrolitagent.literature.wechat.figure <md_file>` (需 ZHIPUAI_API_KEY)
- [本机视频下载与笔记](docs/user-guide/video-notes.md)用 `uv run --locked --extra video-notes hydrolitagent video setup --json` 离线检查。`video fetch` 取字幕，`video download` 取媒体，`video run` 处理 YouTube、B 站单集或带视频轨的本地文件。生成前确认可发送材料且允许模型费用，`--cloud off` 仍会调用 DeepSeek。审阅后 `video import` 预演，确认目标再加 `--into-vault`。
- [独立视频服务](docs/user-guide/video-service.md)用 `video mcp` 或 `video serve`，接收单集链接。`submit_video_job` 经本人单独批准后，由原客户端 `authorize_video_job`，服务不写知识库。共享库用另一组 `submit_job`、`authorize_job` 和归档工具，见下方共享库说明。
- [科研品味训练](docs/user-guide/research-taste.md)用 `uv run hydrolitagent taste start` 打开内置正式课，演示课另加 `--case case-001`。`start` 和 `step` 不访问个人库。仅备课时用 `taste sources` 查询主题库已登记的卡片引用，不读取卡片正文。
- 主题目录选择遵循 [AGENTS.md](AGENTS.md)。先跑 `uv run hydrolitagent topics config show --json`，未确认时仅在首次写入前询问并保存。已确认则显示实际位置，失效时停止。当次 `--vault` 不改变偏好。
- 主题素材索引:`uv run hydrolitagent topics build --json [--dry-run] [--topic <slug>] [--vault <root>]`。读 `mapping.toml` + `refs.toml` + `materials/`，只写 `topics/_generated/`（含全量位置清单 `_topics.md` / `_topics.json`）；不碰 `themes/`、`reading/`、`cards/`。
- 找主题位置（只读，不写盘）:先跑 `uv run hydrolitagent topics list --json` 或 `topics show <slug> --json`；位置索引随私有 vault 存储（相对路径），不写死个人路径、不提交到仓库。索引由 `topics build` 首次落盘；`new/add/remove` 默认自动 build。详见 `docs/user-guide/topics.md`。
- 主题新建/加素材/移出:`topics new <slug> --title "<标题>" [--path "<vault 内目录>"]`、`topics add <slug> <文件|URL|BV号|笔记名> [--sub <子题>] [--dest <目录>] [--link|--move]`、`topics remove <slug> <目标>`。本地文件默认复制进主题 `materials/`；URL/已有路径/BV 写 `refs.toml`；`--path` 的主题登记在 `topics/_registry.toml`。

### 文献卡与主题卡 (hydrolitagent cards)

从 Zotero 选定论文，生成主体卡草稿并校验。多张卡可以形成候选主题。默认的 PDF 转 Markdown 路径跨平台，命令从仓库根目录执行。

- 保存单篇输入，核对 `status=READY` 后再制卡。`uv run python scripts/paper_input.py --user-library --item-key ABCD1234 --output paper-input.json`
- 生成主体卡草稿:`uv run hydrolitagent cards evidence-generate --paper-input paper-input.json --ai-provider direct --json`
- 离线校验主体卡:`uv run hydrolitagent cards evidence-validate --draft <草稿目录>/draft.json --paper-input paper-input.json --json`
- 生成候选主题:`uv run hydrolitagent cards themes-run --json`(`--dry-run` 只读预览)
- 只读自查模型与产物根:`uv run hydrolitagent cards ai-config --json`

主题池维护 3 条(注册表是唯一事实源,`candidates/` 里可能有未提交的孤儿):

- 只读审计:`uv run hydrolitagent cards themes-audit --json`
- 归档孤儿:`uv run hydrolitagent cards themes-prune --json`(默认 dry-run;`--apply` 只移动不删除)
- 退役同证据重复主题:`uv run hydrolitagent cards themes-merge --canonical TH-... --retire TH-... --reason "..." --json`

全部 14 个子命令:`uv run hydrolitagent cards --help`。

不要直接读写平台的状态文件与主题池注册表(`themes/_registry.json`),也不要手工编辑生成的文献卡/主题文件——平台原子写入并校验哈希,手改会被判为漂移。完整说明在 `docs/user-guide/cards/`,实现细节在 `docs/development/platform/`。

### 学者与机构论文统计 (hydrolitagent scholars)

按人/机构检索 OpenAlex，统计论文产出、作者位次、第一/通讯与年份/期刊分布；结果可导出为表格，也可用于对照 `papers/` 主题库或 graphify 图谱的研究方向。口径：2021 年起；第一作者**或**通讯作者任一计入；同名不猜。

- 确认身份：`uv run hydrolitagent scholars resolve --name "张三" --name-en "Zhang San" --json`
- 单人统计：`uv run hydrolitagent scholars stats --name "张三" --name-en "Zhang San" --institute "研究所" --output-dir outputs/scholars/YYYY-MM-DD --json`
- 批量名单：`uv run hydrolitagent scholars batch --roster configs/scholars_roster.example.csv --output-dir outputs/scholars/YYYY-MM-DD --json`
- 中文补充：`--web-search deepseek`（复用 `DEEPSEEK_API_KEY`）或 `firecrawl` 只产候选；人工确认后 `--supplement confirmed.csv` 才计入。
- 配置：`configs/scholars.toml`；名单示例：`configs/scholars_roster.example.csv`；文档：`docs/user-guide/scholars/`。

### Shared library MCP service
- [Windows 本机只读服务](docs/user-guide/library-service.md)只提供四个主题查询工具。`uv run python -m scripts.library_windows check` 会核对 TLS、工具和实际主题数量。部署共享服务时另用 `python3 -m scripts.library_service`。
- 通用接入契约、示例、配置占位和技能：`integrations/mcp/`（`README.md`、`gateway-contract.md`、`permissions.md`、`skills/`、`examples/`）。
- 用户手册：[通用 MCP 接入与权限](docs/user-guide/library-mcp.md)、[共享主题查询](docs/user-guide/library-service.md)、[共享归档、Worker 与迁移](docs/user-guide/library-archive.md)、[本地网页采集](docs/user-guide/mobile-capture.md)。
- 默认只读；四个权限 `topics.read`/`notes.read`/`archive.write`/`worker.execute`。发布与 Worker 必须显式启用，批准只来自宿主本地终端 `approve` 或可信网关 `POST /v1/approvals`（不是模型工具）；附件只走 `POST /v1/files`。配置迁移/回退见归档手册。
- 本地 CLI `uv run hydrolitagent capture ... --json` 保留；旧手机直连、独立安装器、热升级和 `--hermes` 路径已退役。切换后手机工作流需等 MyOpenClaw 等宿主单独接入。共享库升级见 [v0.2.0 版本说明](docs/releases/v0.2.0.md)。

### Docs
- Serve docs: `uv run mkdocs serve`
- Build docs: `uv run mkdocs build --strict`

### General
- Run tests: `uv run pytest`
- Install CLI: `uv sync --locked`
- 产物路径与可写性自查:`uv run hydrolitagent paths [--json] [--check]`。`--check` 真实探测产物根能不能写,不可写退出 3 并给出原因与修复命令。**写 GDrive 报 `PermissionError 13` 或命令像卡死时先跑它** —— 常见根因是 Windows 沙箱给工作区打了 Low 完整性标签,详见 `docs/getting-started/troubleshooting.md`。

## Project Structure

```
hydrolitagent/       # Knowledge graph toolkit + shared library/worker services
├── cli.py           # CLI entry point (argparse subcommands)
├── _config.py       # Shared TOML loader + 精读产物根解析(resolve_literature_root)
├── library_service/ # 通用 MCP、认证/注册表、审批、发布/上传/迁移与 Windows 只读入口
├── archive/         # 查询、创建、笔记、附件、发布状态与网页/视频内容
├── storage/         # 共享只读/可写 Drive 与本地存储、路径/目录清单校验
├── worker/          # 独立 Worker 契约、节点/运行器/管线、客户端与投递
├── video_service/   # 独立视频 CLI、MCP、HTTP 和本机任务队列
├── taste/           # 公开课包、分阶段练习与只读备课候选
├── graph/           # Knowledge graph construction + merging
│   ├── build.py     # Single-topic graph build pipeline
│   └── merge.py     # Multi-topic merge + D3.js HTML viz
├── query/           # Graph query interface
└── zotero/          # Zotero integration
    ├── server.py     # 12 read-only Zotero tools (MCPServer, port 8002)
    ├── paper_to_zotero.py # DOI → Zotero (Crossref/arXiv/S2 metadata)
    └── zot_link_gdrive.py # Google Drive → linked_file attachment

configs/             # 配置:graph_prompts.toml · paths.toml(精读产物根的默认值)
scripts/             # download_paper.py、paper_video.py、共享服务和 Worker 的宿主入口
skills/              # Zotero、文献卡、视频、科研练习与内容生产的助手指引
outputs/             # 精读产物(默认落点,可配置):weekly-review/{date}/{cards,article}
papers/              # 按主题组织的文献库(10 主题, 约 4000 篇);知识库核心资产
docs/                # Documentation site (mkdocs-material; library/MCP/capture/video/migration guides)
integrations/mcp/    # Generic MCP contract, permissions, gateway upload/approval docs, example scripts and skills
hydrolitagent/cards/ # 文献卡与主题卡(消费侧:自己的 Zotero → 文献卡 → 主题卡)
                     #   代码(5 条核心命令) · assets/ 只读资产(模板 / prompt / schema / 示例 / 配置);生成产物落仓库根自建
hydrolitagent/topics/ # 主题素材索引:人工 topics/<slug>/mapping.toml → 生成 topics/_generated/
tests/               # pytest (test_zotero_server.py, test_paper_to_zotero.py)

definitions.py       # Shared definitions/constants
```

## Setup

```bash
uv sync --locked
uv run hydrolitagent paths --check
uv run hydrolitagent taste start
```

按[安装与配置](docs/getting-started/installation.md)为具体任务准备 `.env`、Zotero 和可选依赖。保留已有的本机配置。
