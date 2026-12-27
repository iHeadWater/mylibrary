# 功能手册

从一个你想持续追踪的问题开始。下面按六个使用场景列出 20 项功能。每项都可以单独查阅，想看它们怎样配合使用，先读[使用指南](index.md)。

| 你想做什么 | 功能入口 |
|---|---|
| [建立你的主题知识库](#research) | [主题、学习路线与素材索引](#topics) |
| [积累多源研究资料](#collect) | [论文入库与会议核验](#ingest) · [Zotero 查询](#zotero) · [视频下载与笔记](#video-notes) · [网页笔记与采集](#mobile-capture) |
| [把资料转化为专业知识](#evidence) | [文献卡与快读卡](#cards) · [候选主题池](#themes) · [Obsidian 阅读层](#reading-layer) · [科研证据卡与人工主题综合](#research-workflow) |
| [让 AI 使用你的专业 Context](#services) | [多客户端查询](#library-read) · [共享库归档与计算审批](#library-archive) |
| [基于知识库开展研究与创作](#publish) | [学者与机构统计](#scholars) · [科研判断练习](#research-taste) · [知识图谱（实验性）](#graph) · [周度文献综述](#weekly-review) · [公众号周报与配图](#wechat) · [论文动画课](#paper-video) · [B 站投稿](#bilibili) |
| [部署、共享与运行维护](#tools) | [独立视频服务](#video-service) · [运行与模型自查](#runtime-checks) |

按[安装与配置](../getting-started/installation.md)准备依赖，在仓库根目录执行命令。引号里的示例可以直接发给助手，换成自己的文件名、链接或条目键即可。连接 MCP 时，先按[资料类型和权限](index.md#services)选择服务。

下文的 `$OUT` 指文献产物根，默认是 `outputs/`。用下面的命令核对它。主题库可以[单独设置](topics.md#vault)，服务也有各自的私有任务目录。

```bash
uv run hydrolitagent paths --json
```

<!-- 保留旧版六个分类的数字锚点，兼容已收藏的文档链接。 -->
<a id="_4"></a>

## 建立你的主题知识库 {#research}

先选一个值得长期追踪的问题。把它写进学习路线，再给第一份材料留一个能回去核对的入口。

### 1. 新建并维护主题素材库 {#topics}

**功能**

把一个学习主题维护成一个文件夹：人写的 `index.md` 目标与路线、`mapping.toml`、`refs.toml` 引用和 `materials/` 本地文件。生成器把论文主题页、视频笔记、资料与链接汇总成可重建的索引；支持只读搜索、位置查询和任意 vault 目录。

> 「在当前主题库里搜“山洪 雷达”，列出匹配的主题和目录，先不要新建。」

**步骤**

1. 先核对本机库位置。只读和预演可以直接运行。

    ```bash
    uv run hydrolitagent topics config show --json
    uv run hydrolitagent topics list --json
    ```

    首次写入前，若 `confirmed=false`，按[主题库选择说明](topics.md#vault)选定目录，再运行上面两条命令。确认 `available=true`，并检查同名主题。若指定本次目录，所有命令都加同一个 `--vault "<库根>"`。

2. 找不到现有主题时才新建。用 `show` 找到正文位置，再添加素材。

    ```bash
    uv run hydrolitagent topics new flood-learn --title "山洪学习路线"
    uv run hydrolitagent topics show flood-learn --json
    uv run hydrolitagent topics add flood-learn ./讲义.pdf --sub week1
    uv run hydrolitagent topics add flood-learn https://example.com/tutorial --title "教程"
    uv run hydrolitagent topics search "山洪 雷达" --json
    ```

3. 手动编辑 `index.md` 后，重建并核对结果。

    ```bash
    uv run hydrolitagent topics build --topic flood-learn --json
    uv run hydrolitagent topics show flood-learn --json
    ```

**结果**

- 主题默认在 `<vault>/topics/<slug>/`；里面有 `index.md`、`mapping.toml`、`refs.toml` 和 `materials/`。放在 vault 其他目录的主题会登记在 `topics/_registry.toml`。
- `topics/_generated/<slug>.md` 是素材索引；`_topics.md` / `_topics.json` 是全部主题的位置目录。`topics list` / `show` / `search` 只读，索引不存在时也能从目录和注册表解析。
- 本地文件默认复制进 `materials/`；URL、已有 vault 文件、B 站视频只登记引用。重复添加同一素材是幂等的。主题库的选择、隐私边界和生成文件的保护规则见详细页。

**截图**

![主题创建、添加素材与搜索](../assets/screenshots/features/11-topics-terminal.png){width=820}

![AI Scientist 主题素材索引页](../assets/screenshots/topics-index-ai-scientist.png){width=820}

**详细**

[主题与素材（学习路线）](topics.md)

<a id="_2"></a>

## 积累多源研究资料 {#collect}

从手头的材料开始。论文可以先存入 Zotero，课程和访谈可以做成带时间定位的笔记，网页可以保留原文摘录。已有文件和链接也可以[直接加入主题](#topics)。

### 2. 论文下载、入库与会议核验 {#ingest}

**功能**

把 DOI、arXiv 编号、论文标题、OpenReview 链接、CNKI 中文 DOI 或一个没有标识符的本地 PDF，变成 Zotero 里的一条记录和一份可读的 PDF。功能包括元数据解析、出版商路由、PDF 有效性检查、重复检查和 `linked_file` 附件同步。开放获取论文直接下载；付费墙论文按需启动浏览器完成机构登录或人机验证；CNKI DOI 和 AMS 有单独处理。

> 「先查 DOI 10.5194/nhess-21-559-2021 的题名和期刊，等我核对后再下载并加入 Zotero。」

**步骤**

1. 需要入库时，在 `.env` 配置 Zotero API 和论文目录。以下自检会查询 Zotero 并在论文目录中试写、删除一个临时文件。

    ```bash
    uv run python scripts/download_paper.py --setup-check
    ```

2. 按输入类型运行；不加 `--sync` 时只下载 PDF，加 `--sync` 才写入或更新 Zotero：

    ```bash
    # DOI
    uv run python scripts/download_paper.py --doi "10.5194/nhess-21-559-2021" --sync

    # arXiv
    uv run python scripts/download_paper.py --arxiv 2501.08086 --sync

    # 只有标题：Crossref 检索；有歧义时列出候选并退出，不猜
    uv run python scripts/download_paper.py --title "Global prediction of extreme floods in ungauged watersheds" --sync

    # OpenReview 会议论文：官方 PDF + 会议元数据
    uv run python scripts/download_paper.py --openreview GtXyIhzAqI --sync

    # 知网独家刊，使用已登录的机构会话
    uv run python scripts/download_paper.py --doi "<CNKI DOI>" --cnki --sync
    ```

    只查看 DOI、标题或 OpenReview 的元数据，把 `--sync` 换成 `--resolve-only`。批量下载用 `--batch list.txt`。`--attach`、`--add-from-pdf` 和 `--missing-pdf --fix` 都能直接写库，使用前先看[各输入方式](paper-pipeline.md)。

3. 已入库的会议论文可先按[清单格式](paper-pipeline.md#conference)列出 Zotero 条目键和 OpenReview 链接，再核验题录与 PDF，预演回填。

    ```bash
    uv run python scripts/download_paper.py --verify-conference manifest.csv --check-pdf --json
    uv run python scripts/download_paper.py --sync-conference manifest.csv --dry-run --json
    ```

    核对清单和差异后，去掉第二条的 `--dry-run` 才实际回填。这个脚本只有 `--sync-conference` 和 `--add-from-pdf` 支持预演。

**结果**

- `--sync` 通过 Zotero Web API 写入条目，把 PDF 复制到 `GDRIVE_PAPERS_PATH` 并建立 `linked_file` 附件。同步 Zotero Desktop 后，本机的 `cards paper-input` 才能看到新记录。
- 同一 DOI 缺 PDF 时会补挂，已有相同内容时跳过，附件冲突时需明确决定是否用 `--replace`。
- 会议核验报告中，同时看 `problems`、`warnings` 和 `pdf.status`。题录通过时 PDF 仍可能是旧版。默认回填只改题录，需要重新下载并更新 PDF 时才加 `--refresh-pdf`。

**截图**

![标题解析与 arXiv PDF 下载](../assets/screenshots/features/01-ingest-terminal.png){width=820}

下图使用离线模拟的 OpenReview 和 Zotero 数据。题录通过 1 条，PDF 内容一致 1 份。

![离线样例中的会议题录与 PDF 核验](../assets/screenshots/features/01-conference-terminal.png){width=820}

**详细**

[论文入库流水线](paper-pipeline.md) · [论文 PDF 下载与出版商处理](download-pdf.md) · [Zotero 入库（linked_file）](zotero-sync.md)

### 3. 检索并读取自己的 Zotero 文献库 {#zotero}

**功能**

Zotero MCP Server 暴露 12 个读取工具：关键词搜索、全文搜索、标签搜索、最近添加、条目详情、合集、附件与笔记、PDF 批注、索引全文和附件文件信息。10 个工具走 Zotero Web API，2 个全文/文件工具走 Zotero Desktop Local API。一个条目有多个 PDF 时，全文工具选内容最长的那个。

**步骤**

1. 在 `.env` 配好 `ZOTERO_API_KEY`、`ZOTERO_LIBRARY_ID`；检索和批注走 Web API。要读索引全文或附件文件信息，在本机配置 `ZOTERO_LOCAL_BASE_URL=http://127.0.0.1:23119`，保持 Zotero Desktop 运行并开启“允许其他应用程序与 Zotero 通信”。
2. 启动 MCP Server（保持这个终端运行）：

    ```bash
    uv run python -m hydrolitagent.zotero.server
    ```

    服务使用 streamable HTTP，端口 8002，端点路径为 `/mcp`。在容器中使用时，消费者连接 `http://zotero-mcp:8002/mcp`；本机运行时使用相应的本机地址，例如 `http://127.0.0.1:8002/mcp`。

3. 在你的 MCP 客户端中连接这个地址，然后直接问 agent：

    > 「我库里最近有哪些关于城市洪涝的论文？」
    >
    > 「这篇论文在 Zotero 里有哪些附件和批注？」

    也可以在下游提示词中明确指定 `zotero_search`、`zotero_get_recent`、`zotero_get_fulltext` 等工具名。

**结果**

- 返回结构化的条目、合集、标签、附件、批注和全文内容；这些工具是只读的，不会修改你的 Zotero 库。
- 全文接口会返回 `content`、`indexedPages`/`totalPages`，有多个候选 PDF 时还会给出 `attachmentCandidates`。
- 命令、参数和返回示例都在 [Zotero MCP 工具](mcp-tools.md)；周度文献综述会使用这套工具读库。

**截图**

![Zotero MCP 启动和工具发现，截图环境尚未配置 Web API 凭据](../assets/screenshots/features/02-zotero-mcp-terminal.png){width=820}

**详细**

[Zotero MCP 工具](mcp-tools.md)

### 4. 下载视频与制作中文笔记 {#video-notes}

**功能**

下载 YouTube 或 B 站单集，或将在线单集、带视频轨的本地文件转成中文图文笔记。只下载无需模型密钥。生成笔记时可选[课程、访谈或精读模式](video-notes.md#modes)，导入前先审核。

> 「用周会.mp4 和周会.srt 做图文笔记。先说明哪些内容要发给模型，等我确认再生成，暂不导入。」

**步骤**

1. 安装 FFmpeg 和 FFprobe。YouTube 还需 Node.js 22+ 或 Deno 2.3+。第一条只检查环境，第二条会下载媒体。

    ```bash
    uv run --locked --extra video-notes hydrolitagent video setup --json
    uv run --locked --extra video-notes hydrolitagent video download "https://youtu.be/X4SyCMN4P8Y" --json
    ```

2. 生成笔记需要 DeepSeek。先确认可以把相应内容发给所选模型。`--cloud off` 只关闭百炼转写与视觉，文字和选取的画面仍可能发送给 DeepSeek。按来源任选一条。

    ```bash
    uv run --locked --extra video-notes hydrolitagent video run "https://youtu.be/X4SyCMN4P8Y"
    uv run --locked --extra video-notes hydrolitagent video run BV1REx46NEc4
    uv run --locked --extra video-notes hydrolitagent video run "周会.mp4" --subs "周会.srt"
    ```

3. 检查 `note.md` 和配图，用刚才的来源预演导入。下面以 BV 号为例。多份草稿并存时要指定同一 `--mode`。主题库与文献产物根不同时，先按[主题库选择](topics.md#vault)确认，预演和写入都加同一个 `--vault "<库根>"`。若省略 `--vault`，带 `--topic` 或 `--match-topics` 的预演与导入使用主题库偏好设置；不带主题参数的独立导入仍默认文献产物根。

    ```bash
    uv run --locked --extra video-notes hydrolitagent video import BV1REx46NEc4
    ```

    确认目标无误后，在同一条命令末尾加 `--into-vault`。要直接关联已有主题，预演可加 `--match-topics` 或重复的 `--topic <主题标识>`；确认准确主题列表并单独批准归档后，在 `--into-vault` 时写重复的 `--topic`。带主题写入会立即登记、重建并核对索引，不用再手工 `topics add` 或 `topics build`；不加主题参数时保持原有独立导入。详见[视频笔记的审阅并导入](video-notes.md#import)。

**结果**

- `download` 返回 `media.mp4` 的位置。`run` 在 `$OUT/video-notes/<名字>/` 下保存转写和中间稿。课程笔记直接放在该目录，访谈和精读分别放在 `modes/podcast/` 和 `modes/brief/`。每份草稿含 `note.md`、`note.html` 和 `images/`。
- 导入后，正文在 `sources/videos/`，配图在 `media/videos/`，根目录 `log.md` 记录导入。未指定 `--vault` 时，带 `--topic` 或 `--match-topics` 的预演/导入按[主题库选择](topics.md#vault)的偏好（`HYDROLITAGENT_TOPICS_VAULT`、已保存的主题库或其他已配置主题库）解析目标库；不带主题参数的原有独立导入仍默认使用文献产物根。本机导入带播放器的笔记时，默认会在笔记顶部添加[交互式视频笔记入口](video-notes.md#import)；带 `--topic` 的导入已在同一调用中重建并核对索引。本机 `file:///` 播放器入口只在导入它的机器上有效，共享或跨设备时可用 `--no-html-link` 省略。

**截图**

![视频笔记生成页（本地视频 + SRT）](../assets/screenshots/features/10-video-notes.png){width=820}

**详细**

[视频笔记](video-notes.md) · [独立视频服务](#video-service) · [共享库的视频归档](library-archive.md#worker-jobs)

### 5. 网页笔记与采集 {#mobile-capture}

**功能**

把公开网页的摘录和解读保存为带引用的 Markdown 笔记。网页由你或助手阅读，采集程序核对引文编号、登记主题并生成索引。

> 「用 prepare.json 预演本地网页采集，只列出候选主题，不保留任务或写入笔记。」

**步骤**

1. 检查主题库，按[本地证据示例](mobile-capture.md#evidence)准备 `prepare.json`，每次新请求使用唯一的 `request_id`。
2. 本地预览候选主题。返回 `needs_choice` 时核对标题、来源和摘录，选定主题后再继续。

    ```bash
    uv run hydrolitagent capture doctor --json
    uv run hydrolitagent capture prepare --input prepare.json --json
    ```

3. 把相同的 `request_id` 和选中的主题编号或标识写入 `commit.json`，确认后执行。

    ```bash
    uv run hydrolitagent capture commit --input commit.json --json
    ```

    共享库走[网页归档](mobile-capture.md#shared)，用 `preview_change` 传 `web_note`，另行批准后由原会话提交。

**结果**

- 正文写入 `sources/web/<来源标识>.md`，主题的 `refs.toml` 保存引用。使用 `capture read` 可按 URL 读回。
- 同一来源可以关联多个主题。已有笔记保留人工修订。只有标题时不生成正文。

**截图**

示例用 `--vault ./vault` 指定临时库，从两个候选中选定 `flood`。

![本地网页采集，选定候选后保存到主题](../assets/screenshots/features/12-mobile-capture-terminal.png){width=820}

**详细**

[本地网页采集与网页笔记](mobile-capture.md) · [审批归档与迁移](library-archive.md)

## 把资料转化为专业知识 {#evidence}

先核对单篇论文的证据，再比较多篇论文的结论和适用条件。把有用的主题阅读页关联到自己的学习路线，记录哪些证据改变了你的判断。

### 6. 制作文献卡与快读卡 {#cards}

**功能**

从 Zotero 里的一篇论文（需要可读取的 PDF）生成可追溯的文献卡：Python 先把 PDF 转为带页锚点、完整性 canary 和插图的 Markdown，再由模型或当前 agent 写卡，最后用确定性规则检查逐字引文、页锚点和覆盖率。支持扫描件 OCR 回退、9 类主体卡模板、不可变版本保存，以及不做证据校验的轻量快读卡。

> 「用当前会话读 Zotero 条目 ABCD1234 的 PDF，给我一张带页码和原文引句的证据卡草稿，先不保存正式版。」

**步骤**

1. 确认论文在 Zotero 里已有可读 PDF。先搜索并选定条目：

    ```bash
    uv run hydrolitagent cards paper-input --user-library --query "论文题名或 DOI" --json
    ```

    选定后把 READY 输入记录保存为文件：

    ```bash
    uv run python scripts/paper_input.py --user-library --item-key ABCD1234 --output paper-input.json
    ```

2. 生成主体卡。两条路选一条：

    **交给当前 agent（不需要额外的模型 API key）**

    ```bash
    uv run hydrolitagent cards run prepare --paper-input paper-input.json --run-dir .runtime/card-run --json
    # agent 读运行目录里的 paper.md / request.json / README.md，并按 schema 写 response.json
    uv run hydrolitagent cards run finalize --run-dir .runtime/card-run --paper-input paper-input.json --json
    ```

    **直连模型 API（默认 DeepSeek）**

    ```bash
    uv run hydrolitagent cards evidence-generate --paper-input paper-input.json --ai-provider direct --json
    ```

3. 校验草稿；只有校验通过后，才保存为不可变版本：

    ```bash
    uv run hydrolitagent cards evidence-validate --draft <草稿目录>/draft.json --paper-input paper-input.json --json
    uv run hydrolitagent cards card-save --draft <草稿目录>/draft.json --json
    ```

4. 只想快速了解论文时，也可以直接从 `READY` 输入和简短正文 `quick.md` 制作快读卡，跳过第 2、3 步。

    ```bash
    uv run hydrolitagent cards brief --paper-input paper-input.json --body quick.md --json
    ```

**结果**

- 草稿写到 `outputs/zotero/<文库>-<ID>-<条目Key>/drafts/<版本>/`，里面有 `draft.json` 和人读的 `card.md`。校验记录追加在草稿旁的 `validations/<校验ID>/validation.json`；保存后得到不可变版本。
- `cards run finalize` 成功时，阅读层 `HOME.md` 等自动刷新；`cards index` 也可以随时重建。
- 状态来自确定性校验：`PASS` 只表示已实现的代码规则通过，不证明论文结论正确。扫描件识别页的整张卡会标为 `OCR_ASSISTED`，不会冒充 `VERIFIED`。
- 快读卡写到 `cards/<条目Key>/card_brief.md` 和 `briefs/<条目Key>/brief.json`，并在阅读层单独列出；它没有证据校验状态。
- OCR 和版面分析是可选能力：`uv sync --locked --extra ocr --extra layout`；`cards doctor` 会报告是否可用。

**截图**

![校验通过并保存后的文献卡阅读页](../assets/screenshots/features/03-cards.png){width=820}

**详细**

[文献卡与主题卡](cards/index.md) · [单篇论文输入](cards/paper-input.md) · [主体卡草稿](cards/subject-card-draft.md) · [主体卡校验](cards/subject-card-validation.md) · [两阶段制卡与自查](cards/run-and-doctor.md)

### 7. 生成并维护主题池 {#themes}

**功能**

把多张已经校验的文献卡聚合成长期演化的候选主题：生成新主题、更新已有主题、合并或拆分、按主题做定向精读并回填修订。来源数不够时不硬凑主题；精读覆盖不足时会先退回补证。候选主题不会被自动升级为正式主题。

> 「只读检查主题池，列出已经登记的主题和注册表以外的候选目录，先别合并或归档。」

**步骤**

1. 先有若干可用的已校验文献卡，然后运行主题流程：

    ```bash
    uv run hydrolitagent cards themes-run --json
    ```

    如果不想配置模型 API key，交给当前 agent 分步做：

    ```bash
    uv run hydrolitagent cards run prepare --theme --run-dir .runtime/theme-session --json
    # agent 读 request.json 后写 response.json
    uv run hydrolitagent cards run finalize --theme --run-dir .runtime/theme-session --json
    ```

    重复 `finalize` 直到状态变成 `COMPLETED`；`themes-run` 的 `--dry-run` 可以只预览，`--migrate-only` 只接入已有旧成果、不调用模型。

2. 查看和维护主题池：

    ```bash
    uv run hydrolitagent cards themes-audit --json          # 只读审计
    uv run hydrolitagent cards themes-prune --json          # 默认 dry-run
    uv run hydrolitagent cards themes-prune --apply --json  # 归档孤儿到 themes/orphans/
    uv run hydrolitagent cards themes-merge --canonical TH-... --retire TH-... --reason "..." --json
    ```

**结果**

- 主题总入口是 `outputs/themes/index.md`；主题池注册表、候选版本、变更记录分别在 `themes/` 下；针对主题的精读记录在 `outputs/evidence-packs/.../readings/`。
- 主题流程成功走到候选更新或 `COMPLETED` 时会自动刷新阅读层；`--no-index` 可关闭。
- `themes-run` 只产生候选主题；正式主题需要人工确认，当前没有专门的“候选转正式”命令。候选不足阈值时，未成主题的输入会记入未聚类说明。
- `themes-merge` 只允许证据集相同的主题合并；`themes-prune` 默认只报告，`--apply` 只移动不删除。

**截图**

![主题池只读审计与候选 dry-run 预览](../assets/screenshots/features/04-themes-terminal.png){width=820}

![主题阅读页](../assets/screenshots/theme-page.png){width=820}

**详细**

[统一文献池与主题池](cards/unified-theme-pool.md)

### 8. 生成 Obsidian 阅读层 {#reading-layer}

**功能**

把机器产物重排成一套给人读、能互相跳转的 Markdown：首页 `HOME.md`、卡片索引、阅读版卡片、主题阅读页和快读卡索引。机器原稿不被修改；阅读层可以随时从原稿重建。

> 「用已有文献卡重建 Obsidian 阅读层，告诉我 HOME.md 在哪里、有没有断链。保留原稿。」

**步骤**

1. 日常不需要手动命令：校验通过、保存卡片、单篇 `finalize` 或主题流程完成后，阅读层会自动刷新。第一次用或想强制重建时运行：

    ```bash
    uv run hydrolitagent cards index --json
    ```

2. 打开 Obsidian，选择 **Open folder as vault**，选择**产物根**（默认 `outputs/`），不要选仓库根或 `outputs/zotero/`。从 `HOME.md` 开始。
3. 使用自定义产物根时，生成命令加 `--root <产物根>`。

**结果**

- 默认产物根下会出现 `HOME.md`、`cards/INDEX.md`、`cards/<条目Key>/card.md`、`cards/<条目Key>/card_brief.md` 和 `reading/themes/<主题编号>.md`；主题、来源和卡片之间可以点击跳转。
- 生成器会自检所有相对链接；有断链时退出码为 3 并列出目标。清单文件 `.reading-layer.json` 用来清理已经不存在的旧页。
- 论文卡片里的插图会从转换缓存复制到阅读层；缓存缺失时卡片会给出 `FIGURE_CACHE_MISSING:<条目Key>` 提示。

**截图**

![在隔离输出根重建阅读层](../assets/screenshots/features/05-reading-layer-terminal.png){width=820}

![Obsidian 阅读层首页](../assets/screenshots/reading-layer-home.png){width=820}

**详细**

[在 Obsidian 里读产物](cards/reading-in-obsidian.md)

### 9. 科研证据卡与主题综合 {#research-workflow}

**功能**

需要区分原文事实、作者解释和自己的判断时，可以选用下面两项技能。它们独立于[候选主题池](#themes)，由你筛选证据并决定哪些主题值得深入研究。

- `hydrology-evidence-cards`：把 Zotero 来源做成**人读证据卡**，区分原文事实、作者解释和分析者判断；记录 L0–L3 完成度、数据来源、方法链、验证设计、结论边界和 Claim 审计。机器审计字段默认折叠。覆盖 9 类来源（原创研究、综述、监测统计、工程报告、书章、标准/政策、数据集、软件/模型、决策综合），可按需加载 water-context 和 5 个方法模块；用 R01–R09 和批量跨卡检查做结构校验。
- `hydrology-theme-synthesis`：从小样本、大语料或混合路线发现初步主题；经过**强制人工筛选门**才建立正式主题；再按 Claim 准入、可比证据框架和深度综述门禁生成主题卷宗。支持 3 条发现路线、7 种人工筛选决定、5 因子阅读优先级和 3 类反馈回路（来源复核、语料补充、发现模型修正）。

**步骤**

1. 在 Zotero 里确定要读的文献，告诉助手「用 `hydrology-evidence-cards` 给这篇论文做证据卡，分开标明作者结论和你的判断，先不建立正式主题」。
2. 按 skill 的阅读顺序查参考、建卡、做人工核对，并用对应校验脚本检查结构：
    `new_card.py` 建卡，`validate_card.py`/`validate_batch.py` 做规则校验。

3. 需要主题综合时，使用 `hydrology-theme-synthesis`：先冻结研究问题和运行账，选择发现路线，创建初步主题并记录人工决定，再从证据卡构建既定主题，最后运行主题/运行账校验。机器校验通过不等于科学结论正确。

**结果**

- 证据卡 Markdown 以人读正文为主，附带折叠的校准说明和机器审计块；校验覆盖来源定位、Claim 区分、重复检测等规则。
- 主题工作流产生运行账、初步主题、人工决定记录、既定主题卷宗和对应校验记录；人工筛选是成立正式主题的必要条件。
- 详细规则、模板和脚本在这个仓库的两个 skill 目录中；文档站的[公共模板](cards/templates.md)和[主题模板](cards/主题模板/00_主题模板使用说明.md)也概括了这组资产。

**截图**

![两个科研 workflow skill 的离线自测](../assets/screenshots/features/14-research-workflow-terminal.png){width=820}

**详细**

[公共模板](cards/templates.md) · [统一主题池（机器候选主题）](cards/unified-theme-pool.md) · [hydrology-evidence-cards](https://github.com/iHeadWater/mylibrary/tree/main/skills/hydrology-evidence-cards) · [hydrology-theme-synthesis](https://github.com/iHeadWater/mylibrary/tree/main/skills/hydrology-theme-synthesis)

<a id="_7"></a>

## 让 AI 使用你的专业 Context {#services}

让助手先读学习路线，列出已知判断、待核实的问题和可查的来源。读取正文、申请计算或保存新资料时，按任务选择所需的权限。

共享服务升级见 [v0.2.0 版本说明](../releases/v0.2.0.md)。旧手机直连已退役，真实网关和手机工作流仍待宿主接入。

### 10. 从多个客户端查询同一个主题库 {#library-read}

**功能**

列主题、搜关键词、看素材和学习路线。同一 Windows 用户可复用本机后台进程。需要为不同客户端分别授权时，部署独立的共享服务。

> 「用 Windows 本机的 local 库搜索‘山洪’，读一下匹配主题的学习路线。把我已写下的判断和还没解决的问题分开列出，再列出可核对的材料。请标明哪些材料只看到了标题。」

**步骤**

1. 在 Windows 上核对主题库，确保 `confirmed` 和 `available` 都为 `true`，且库中已有 `topics/`。

    ```powershell
    uv run hydrolitagent topics config show --json
    uv run hydrolitagent topics list --json
    ```

2. 启动并检查本机服务。把 `config` 返回的 `mylibrary` 项合并到受信客户端的 `mcpServers`，刷新工具。

    ```powershell
    uv run python -m scripts.library_windows up
    uv run python -m scripts.library_windows check
    uv run python -m scripts.library_windows config
    ```

3. 让客户端调用 `list_topics`，传 `{"vault":"local"}`。用 `search_topics` 找到主题，再用 `get_topic` 核对资料清单、`get_topic_route` 阅读学习路线。Linux/Docker 用户改走[共享部署](library-service.md#docker)，用 `python3 -m scripts.library_service smoke` 在临时样例库验证。

**结果**

- Windows 本机只提供 `list_topics`、`search_topics`、`get_topic` 和 `get_topic_route`。`check` 会校验工具并查询实际主题总数。
- Docker 共享服务默认只读主题。要看网页或视频笔记，另授 `notes.read`。若 `check` 只返回 `health_only`，说明服务可达，尚未验证库查询。

**截图**

下图的隔离测试库 `demo` 返回 `rain` 和 `river` 两个主题。实际使用时，Windows 本机传 `local`，Docker 样例库传 `sample`。

![隔离样例库的 MCP 只读查询](../assets/screenshots/features/19-library-read-terminal.png){width=820}

**详细**

[Windows 本机只读](library-service.md#windows) · [共享服务与客户端注册](library-service.md#clients) · [通用 MCP 接入与权限](library-mcp.md)

### 11. 预览并批准共享库写入与计算 {#library-archive}

**功能**

把链接、网页笔记或文件归入共享主题，也可申请独立 Worker 处理视频或快读卡。发布服务和权限都要显式开启。旧版部署先按[离线迁移与回退](library-archive.md#migration)核对备份、停机和任务排空情况。

> 「预览把 https://example.org/flood 加入共享库的 river 主题，列出要改的文件，先不要提交。」

**步骤**

1. 在 Docker 宿主用临时样例库演练预览、审批、提交与回查。

    ```sh
    python3 -m scripts.library_service smoke --publish
    ```

2. 真实归档前先通过只读查询，按[部署说明](library-archive.md#publish)启用发布，给指定客户端授予 `archive.write`。先调用 `preview_change` 核对来源、主题和拟写文件。预览较长时调用 `read_preview`，把 `next` 作为下一页的 `offset`。
3. 本人在宿主交互终端或受信网关中独立批准。原会话再凭预览返回的 `job` 和 `confirmation` 调用 `commit_change`。模型无权批准。
4. 如需计算，另启用 Worker 并授予 `worker.execute`。本地视频的原片备份、付费计算、最终归档分别批准。先读完草稿和配图，再决定是否归档。

**结果**

`saved` 后通过 `get_receipt` 回查路径与发布版本。中断时先用 `pending_change` 查未完成的发布。样例演练只验证临时库和模拟客户端，无法证明真实手机端已接通。

**截图**

下图在隔离库 `demo` 中运行，独立批准由测试模拟。原会话提交后，`get_receipt` 返回 `saved` 和发布版本。

![样例库里的归档预览和提交回执](../assets/screenshots/features/20-library-archive-terminal.png){width=820}

**详细**

[共享归档与独立审批](library-archive.md#approval) · [Worker](library-archive.md#worker-jobs) · [迁移与回退](library-archive.md#migration)

## 基于知识库开展研究与创作 {#publish}

可以从作者、研究问题或某篇论文出发，做统计、练习判断或准备对外分享的内容。各工具有自己的输入和产物目录。将值得复用的成果[加回主题](#topics)，方便下次接着用。

### 12. 统计学者与机构发文 {#scholars}

**功能**

按人/机构查询 OpenAlex，确认作者身份后统计某时间窗口内的论文数、第一/通讯作者、年份期刊分布和研究方向。支持单人、批量名单，输出可逐篇复核的 CSV/JSON/Markdown；中文文献可以通过网页检索补充候选和人工确认清单进入统计，但候选不会自动计入。

> 「在 OpenAlex 查张三（Zhang San），先列出同名作者和机构，等我确认身份后再统计 2021 年以来的发文。」

**步骤**

1. 先确认作者身份，同名时只列候选：

    ```bash
    uv run hydrolitagent scholars resolve --name "张三" --name-en "Zhang San" --json
    ```

2. 单人统计或批量名单：

    ```bash
    uv run hydrolitagent scholars stats --name "张三" --name-en "Zhang San" \
      --institute "某研究所" --output-dir outputs/scholars/2026-12-24 --json

    uv run hydrolitagent scholars batch --roster configs/scholars_roster.example.csv \
      --output-dir outputs/scholars/2026-12-24 --json
    ```

    用 `--web-search deepseek|firecrawl` 只产候选；人工确认后，重跑时加 `--supplement <confirmed.csv>` 才计入统计。

**结果**

- 输出目录有 `summary.json`、`summary_audit.csv`、`works.csv`、`works_by_person.md`、`review.md` 和可选的 `form_summary.csv`；每篇论文一行，带作者位次和计数原因。
- 同名、缺失通讯信息、撤稿、查询失败等会进入 `review.md`；默认统计 2021 年以来，预印本与正式版会合并，保留正式版。
- 建议设置 `OPENALEX_API_KEY`；无 key 也能查，但翻页深度和额度受限。时间/类型过滤和统计口径见详细页。

**截图**

![学者与机构发文统计](../assets/screenshots/features/13-scholars-terminal.png){width=820}

**详细**

[学者与机构论文统计](scholars/index.md)

### 13. 用公开论文练习科研判断 {#research-taste}

**功能**

先练习把科学问题写成可检验的判据，或设计一个能区分不同解释的实验，再对照论文证据。内置练习无需连接个人库。

**步骤**

1. 告诉助手「用 research-taste 带我练一题，先等我回答」，也可以自己查看题目。

    ```bash
    uv run hydrolitagent taste start
    ```

2. 默认正式课是 `case-002`。先说明自己的选择和理由，再看原文依据。需要时可以要提示或跳过。演示课另用 `taste start --case case-001`。
3. 看完解释说「继续」，在改变了条件的情境里再判断一次。想下次复习时，请助手给一张复习单。

**结果**

`view` 展示当前阶段的材料，`state` 只用于推进本轮。CLI 不接收你的答案，反馈由助手在对话中给出。备课时可用 `taste sources` 只读查询主题引用的卡片，不读取卡片正文。

**截图**

![正式课 case-002 的背景和第一道判断题](../assets/screenshots/features/18-research-taste-terminal.png){width=820}

**详细**

[科研品味训练](research-taste.md) · [查询备课候选](research-taste.md#sources)

### 14. 建知识图谱（实验性） {#graph}

**功能**

把论文 Markdown 或已有抽取结果做成知识图谱，按关键词查节点、邻居、路径和社区。这项功能仍在实验阶段。

> 「在已有的 outputs/graph/graph.json 里搜索“洪水”，列出匹配节点，不重新抽取。」

**步骤**

1. 将 `papers/your-topic` 换成论文目录。每个项目使用独立的工作目录，避免混用 `graphify-out/` 中的旧抽取结果。

    ```bash
    uv run hydrolitagent prepare papers/your-topic
    ```

2. 生成语义抽取结果。以下命令会把材料发送给 DeepSeek，可能产生模型费用。已有相应抽取文件时可跳过。

    ```bash
    uv run hydrolitagent extract papers/your-topic --backend deepseek
    ```

3. 构图后按关键词查询。

    ```bash
    uv run hydrolitagent graph papers/your-topic --output outputs/graph
    uv run hydrolitagent query outputs/graph/graph.json --search "洪水"
    ```

**结果**

`outputs/graph/` 包含 `graph.json`、可交互的 `graph.html` 和报告。用 `query` 的 `--neighbors`、`--path` 或 `--community` 做进一步查询。`merge --graphs-dir <dir>` 可以合并多个主题图。

**截图**

![1 篇论文抽取的交互式知识图谱（27 节点 / 49 边 / 5 社区）](../assets/screenshots/features/16-graph.png){width=820}

**详细**

[模块架构](../development/architecture.md)

<a id="_3"></a>

### 15. 做周度文献综述 {#weekly-review}

**功能**

按日期范围从 Zotero 取论文，每篇交给独立子 agent 完整精读全文，产出固定 8 段的分析卡；再把卡片按真实主题归类，写成一到多篇中文公众号文章。每篇文章还要经过一个独立的评估 agent，按事实准确性、术语、叙事克制和结构四个维度打分，全部达标才交付。

**步骤**

1. 确保 [Zotero MCP 服务](#zotero)可用，并允许 agent 读取全文（Local API）。
2. 对 agent 说：

    > 「做一期本周文献综述，先列出最近 7 天新入库的论文，等我确认后再精读。」

    也可以指定时间范围或某个 Zotero 合集。agent 会先列出候选论文和日期，请你确认后开始精读。

3. 确认后，agent 逐篇读全文、写分析卡、聚类并起草文章；评估和修订由独立 agent 完成。文章之间有真实共同主题时才合并，否则拆成多篇。

**结果**

- 产物在 `$OUT/weekly-review/<日期>/` 下：`cards/` 是每篇论文的 8 段分析卡，`article/` 是公众号文章；全文过长时会使用 `chunks/`。
- 每篇论文的事实都要能回到分析卡，分析卡要能回到 Zotero/PDF；全文不可用时卡片会明确标注只读摘要，不会把摘要当全文。
- 文章通过独立评估与修订循环后才算交付；评估维度全部至少 7 分，最多 3 轮修订。

**截图**

![每周文献综述](../assets/screenshots/weekly-review.png){width=820}

**详细**

[文献深度处理](literature.md)，以及仓库内的 `skills/weekly-review/`。

### 16. 整理公众号周报、配图并推送草稿 {#wechat}

**功能**

把已有的周报初稿整理成公众号成稿，补充缺失信息、生成或抽取配图，并推送到微信公众号草稿箱。推送只写草稿，不会自动群发。`weekly-report-skill` 负责成稿，`wechat.polish` 负责润色（只适合周报格式），`wechat.figure` 负责配图，`wechat.push` 负责推草稿。

**步骤**

1. 准备 `draft.md`，对助手说「按 weekly-report-skill 把 draft.md 整理成公众号稿，先给我看正文和配图建议，不上传」。
2. 生成配图并确认图片来源：

    ```bash
    uv run python -m hydrolitagent.literature.wechat.figure article.md
    ```

    默认优先从论文 PDF 抽取核心图，失败时用 CogView 生成示意图；结果目录里会有 `figures.json`。`weekly-report-skill` 还能根据整期导读生成封面并上传为公众号永久素材。

3. 先做干跑检查排版和图片注入，再写入草稿箱：

    ```bash
    uv run python -m hydrolitagent.literature.wechat.push article.md --dry-run
    uv run python -m hydrolitagent.literature.wechat.push article.md --figures figures/figures.json --thumb <media_id>
    ```

    润色命令是 `wechat.polish`；它默认会覆盖输入文件，想保留原稿请复制一份或加 `-o`。

**结果**

- `wechat.push` 在公众号后台写入一篇草稿；不会群发。需要 `WECHAT_APPID`、`WECHAT_APPSECRET`、封面素材 ID，以及后台配置的服务器 IP 白名单。
- 配图目录里生成图片和 `figures.json`；`wechat.push --dry-run` 只打印转换后的 HTML，适合先用真实文章检查排版。
- 提醒：`wechat.polish` 使用的是周报专用提示词，不要拿它去润色其他类型的文章。

**截图**

![wechat.push --dry-run 生成的公众号 HTML](../assets/screenshots/features/07-wechat-article.png){width=820}

![wechat.figure 从 Zotero PDF 抽取的配图](../assets/screenshots/features/07-wechat-figure.webp){width=820}

**详细**

[文献深度处理](literature.md)

### 17. 制作论文动画课 {#paper-video}

**功能**

把一篇 Zotero 论文或本地 PDF 做成中文讲解视频：理解论文、提取论文原图、写讲解稿、制作动画场景、用 Edge 中文语音配音、生成字幕，最后渲染横屏 1080p MP4。产物里保留可编辑的 Remotion 工程和每条主要说法的出处记录。

**步骤**

1. 首次安装 Python 可选依赖和视频工具（需要系统里有 Git、Node.js 20+、FFmpeg/FFprobe）：

    ```bash
    uv sync --locked --extra paper-video
    uv run --locked --extra paper-video python scripts/paper_video.py setup
    ```

2. 对助手说「把 paper.pdf 做成中文动画课，先给我看分镜和原图出处，确认后再配音渲染」。也可以使用准备好的单篇输入。

    ```bash
    # 先准备运行目录（二选一）
    uv run --locked --extra paper-video python scripts/paper_video.py prepare --paper-input paper-input.json
    uv run --locked --extra paper-video python scripts/paper_video.py prepare --pdf paper.pdf

    # agent 在打印出的运行目录里完成 claims、scenes 和渲染；最后收口
    uv run --locked --extra paper-video python scripts/paper_video.py finish <运行目录>
    ```

**结果**

- 每次运行在 `outputs/paper2video/<PDF 指纹前缀>/<运行编号>/` 下；`out/` 有 MP4 和 SRT，`notes/claims.md` 记录主要说法的出处，`src/`、`public/`、`scenes.json` 是可编辑工程。
- `finish` 会复用已生成的配音、按实测时长渲染，并做技术检查。中断后可指定原运行目录继续；修改已完成视频时建议另开运行保留原版。
- 默认配音使用免费 Edge 中文语音，需要网络；云盘 PDF 不可读时，先在 Zotero 中打开附件或直接提供本地 PDF。

**截图**

![paper_video setup 与 prepare](../assets/screenshots/features/08-paper-video-terminal.png){width=820}

![论文动画课成片](../assets/showcase/drlim.jpg){width=820}

**详细**

[论文动画课](paper-video.md)

### 18. 把音频投稿到 B 站 {#bilibili}

**功能**

把现成的音频（可一次给多个文件，对应 B 站稿件的多个 P）自动生成封面、用 ffmpeg 合成 1080p MP4，再通过 `biliup` 上传。适合把每周播客或讲解音频投稿到 B 站。

> 「用 podcast.mp3 预演一期《水文 AI 周报》，给我看封面和本地 MP4，不上传 B 站。」

**步骤**

1. 安装 `ffmpeg` 和 `biliup`，确认两者在终端里可用；在**真实终端**里登录一次 B 站：

    ```bash
    biliup -u ~/.bilibili/cookies.json login
    ```

2. 先干跑，确认封面和视频：

    ```bash
    uv run python -m hydrolitagent.literature.bilibili_upload podcast.mp3 \
      --title "水文AI周报" --tags "AI,水文" --dry-run
    ```

3. 确认无误后去掉 `--dry-run` 上传。多个音频文件放在同一条命令里就是多 P 稿件。

**结果**

- 本地生成封面、MP4 和按日期命名的归档目录；上传成功后在 B 站产生稿件，审核通过后才公开。
- 产物在 `$OUT/bilibili-upload/`：`<名字>.mp4`、可选的封面文件，以及按日期命名的当次归档目录（MP4、封面和 `description.md`）。
- 自动封面使用带中文字形的字体；视频固定为 1080p、`yuv420p`，不是只把音频改个后缀。

**截图**

![B 站投稿 dry-run：生成封面与 MP4](../assets/screenshots/features/09-bilibili-terminal.png){width=820}

![自动生成的 B 站封面](../assets/screenshots/features/09-bilibili-cover.png){width=820}

**详细**

[文献深度处理](literature.md)

<a id="_5"></a>

## 部署、共享与运行维护 {#tools}

本地使用可以直接[检查运行环境](#runtime-checks)。多人或多客户端使用时，按需部署[共享主题库](library-service.md#docker)、[设置访问权限](library-mcp.md)或[迁移旧部署](library-archive.md#migration)。独立视频服务也可以单独运行。

<a id="_6"></a>

### 19. 用独立视频服务取回文稿和图片 {#video-service}

**功能**

让一个或多个客户端通过 MCP 或 HTTP 处理 YouTube、B 站单集。无需绑定主题库。只在本机下载或处理本地文件时，直接用[视频命令](#video-notes)。

> 「用独立视频服务检查下载环境，再查 BV1REx46NEc4 的标题和时长。先不下载，也不申请计算。」

**步骤**

1. 先在宿主机检查依赖。把第二条命令配置为受信客户端的 stdio 启动命令。需要独立身份时按[HTTP 接入说明](video-service.md#http)分配凭据。

    ```bash
    uv run --locked --extra video-notes hydrolitagent video setup --json
    uv run --locked --extra video-notes hydrolitagent video mcp
    ```

2. 连接后调用 `check_video_environment`。只取媒体用 `download_video`，完整笔记用 `submit_video_job`。两者都传 `url` 和本次的 `request_id`。
3. 收到 `needs_consent` 时先核对来源、处理时长上限和可能产生的模型费用。本人在服务宿主的交互终端[独立批准](video-service.md#consent)后，由原客户端调用 `authorize_video_job`。完整任务需要 DeepSeek 和百炼，不会改用本地转写。
4. 用 `get_video_job` 查进度。到 `ready` 后用 `read_video_preview` 读完各页，再用 `read_video_image` 从第 1 张开始查看配图。

**结果**

下载任务将媒体保留在服务主机上。图文任务生成 `note.md`、`note.html` 和 `images/`，客户端可以读文稿和图片。服务不会自动导入知识库。

**截图**

![独立视频服务的本机检查与工具发现](../assets/screenshots/features/17-video-service-terminal.png){width=820}

**详细**

[独立视频服务](video-service.md) · [本机导入笔记](video-notes.md#import) · [共享库的独立 Worker](library-archive.md#worker-jobs)

### 20. 运行与模型自查 {#runtime-checks}

**功能**

遇到无法写入、模型未配置或转换失败时，先检查路径、转换器和运行器。以下本机检查不调用模型。需要检查 Zotero 凭据时，再单独做联网自检。

> 「检查文献产物目录能否写入、制卡转换器是否可用，列出需要处理的项，不调用模型。」

**步骤**

1. 检查产物目录和写入权限。

    ```bash
    uv run hydrolitagent paths
    uv run hydrolitagent paths --check
    ```

2. 制卡遇到问题时，检查转换器、运行器、存储和当前模型。

    ```bash
    uv run hydrolitagent cards doctor --json
    uv run hydrolitagent cards ai-config --json
    ```

3. 视频下载遇到问题时，离线检查下载依赖。

    ```bash
    uv run --locked --extra video-notes hydrolitagent video setup --json
    ```

4. 准备入库时再运行 `uv run python scripts/download_paper.py --setup-check`。它会请求 Zotero Web API，并在配置的论文目录试写、删除一个文件。

**结果**

- `paths --check` 在产物根不可写时退出 3 并给出原因；`cards doctor` 报告每项能力为 `pass`/`warn`/`fail`/`skip`，有 `fail` 时退出 3；`cards ai-config` 只报告配置，不调用模型。
- 出问题时按[环境排障](../getting-started/troubleshooting.md)和[运行维护](cards/runtime-maintenance.md)处理。模型选择、产物根配置在 [前提与配置](../getting-started/installation.md)。

**截图**

![路径可写性与能力自查](../assets/screenshots/features/15-runtime-checks-terminal.png){width=820}

**详细**

[运行维护](cards/runtime-maintenance.md) · [环境排障](../getting-started/troubleshooting.md)
