# 功能手册：做什么、怎么做、得到什么

这页把 mylibrary 的当前功能按 **功能 → 步骤 → 结果** 集中讲清楚，并附上运行截图和进一步阅读的入口。第一次使用，请先完成[前提与配置](../getting-started/installation.md)。所有命令都从仓库根执行；默认产物根是 `outputs/`，实际位置可以用下面的命令查看：

```bash
uv run hydrolitagent paths --json
```

多数功能也可以直接用自然语言交给编码助手；下面同时给出可以直接复制的命令，方便自己运行、复现和排错。

| 类别 | 功能 |
|---|---|
| 论文与知识资产 | [论文下载并入库](#ingest) · [Zotero 查询](#zotero) · [文献卡与快读卡](#cards) · [主题池](#themes) · [Obsidian 阅读层](#reading-layer) |
| 内容生产 | [周度文献综述](#weekly-review) · [公众号周报与配图](#wechat) · [论文动画课](#paper-video) · [B 站投稿](#bilibili) · [视频笔记](#video-notes) |
| 素材、采集与统计 | [主题素材库](#topics) · [手机私聊收网页](#mobile-capture) · [学者统计](#scholars) · [科研证据卡与主题综合](#research-workflow) |
| 运行维护与实验工具 | [运行与模型自查](#runtime-checks) · [知识图谱](#graph) · [论文复现](#repro) |

!!! note "截图说明"
    以下配图来自 2026-12-24 的本机运行或仓库已有示例；为便于阅读，终端输出中的长路径和长 JSON 有删节。写库、推送和投稿等动作需要在你的环境中配置凭据后执行。

## 论文、文献卡与主题

### 1. 论文下载并入库 {#ingest}

**功能**

把 DOI、arXiv 编号、论文标题、OpenReview 链接、CNKI 中文 DOI 或一个没有标识符的本地 PDF，变成 Zotero 里的一条记录和一份可读的 PDF。功能包括元数据解析、出版商路由、PDF 有效性检查、重复检查和 `linked_file` 附件同步。开放获取论文直接下载；付费墙论文按需启动浏览器完成机构登录或人机验证；CNKI DOI 和 AMS 有单独处理。

**步骤**

1. 在 `.env` 中配置 Zotero API 和论文目录，首次使用先自检：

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
   uv run python scripts/download_paper.py --openreview <forum-url-or-id> --sync

   # 知网独家刊，使用已登录的机构会话
   uv run python scripts/download_paper.py --doi "<CNKI DOI>" --cnki --sync
   ```

3. 其他常用入口：

   - 第一次先看清要做什么：加 `--dry-run`；只查元数据：加 `--resolve-only`。
   - 本地已有 PDF：`--attach <file.pdf> --doi <doi>` 挂到已有条目；没有标识符的本地 PDF 用 `--add-from-pdf <file.pdf>`，必要时用 `--pdf-title`、`--pdf-authors` 等补字段。
   - 批量入库：`--batch <list.txt> --sync`。
   - 检查缺 PDF 的条目：`--missing-pdf`；对有 DOI 的条目补下载：`--missing-pdf --fix`。
   - 已有条目批量回填 OpenReview 会议字段：`--sync-conference <manifest.csv>`。

**结果**

- 下载的 PDF 落在下载目录，`--sync` 时复制到 `GDRIVE_PAPERS_PATH`；Zotero 里建立/更新父条目，并以 `linked_file` 指向这份 PDF。
- 期刊元数据来自 Crossref/arXiv/Semantic Scholar，会议元数据来自 OpenReview 和 `configs/conference_profiles.toml`；不是只在 Zotero 里放一个空壳。
- 重复运行同一 DOI 时，已有条目缺 PDF 会补挂，已有相同内容会幂等跳过；附件内容不同会报冲突，只有 `--replace` 才覆盖。
- `--json` 输出机器可读结果，`--dry-run` 只预览。`--sync` 走 Zotero Web API，Zotero Desktop 需要同步一次，之后 `cards paper-input` 才能在本机看到新条目。

**截图**

![本次运行：标题解析与 arXiv PDF 下载](../assets/screenshots/features/01-ingest-terminal.png){width=820}

**详细**

[论文入库流水线](paper-pipeline.md) · [论文 PDF 下载与出版商处理](download-pdf.md) · [Zotero 入库（linked_file）](zotero-sync.md)

### 2. 检索并读取自己的 Zotero 文献库 {#zotero}

**功能**

Zotero MCP Server 暴露 12 个读取工具：关键词搜索、全文搜索、标签搜索、最近添加、条目详情、合集、附件与笔记、PDF 批注、索引全文和附件文件信息。10 个工具走 Zotero Web API，2 个全文/文件工具走 Zotero Desktop Local API。一个条目有多个 PDF 时，全文工具选内容最长的那个。

**步骤**

1. 在 `.env` 配好 `ZOTERO_API_KEY`、`ZOTERO_LIBRARY_ID`；要读全文和批注，保持 Zotero Desktop 正在运行，并开启“允许其他应用程序与 Zotero 通信”。
2. 启动 MCP Server（保持这个终端运行）：

   ```bash
   uv run python -m hydrolitagent.zotero.server
   ```

   服务使用 streamable HTTP，端口 8002，端点路径为 `/mcp`。在容器中使用时，消费者连接 `http://zotero-mcp:8002/mcp`；本机运行时使用相应的本机地址，例如 `http://127.0.0.1:8002/mcp`。
3. 在你的 MCP 客户端中连接这个地址，然后直接问 agent：

   > 「我库里最近有哪些关于城市洪涝的论文？」  
   > 「这篇论文在 Zotero 里有哪些附件和批注？」

   也可以在下游提示词中明确指定 `zotero_search`、`zotero_get_recent`、`zotero_get_fulltext` 等工具名。

**结果**

- 返回结构化的条目、合集、标签、附件、批注和全文内容；这些工具是只读的，不会修改你的 Zotero 库。
- 全文接口会返回 `content`、`indexedPages`/`totalPages`，有多个候选 PDF 时还会给出 `attachmentCandidates`。
- 命令、参数和返回示例都在 [MCP Server 工具](mcp-tools.md)；周度文献综述会使用这套工具读库。

**截图**

![本次运行：Zotero MCP Server 启动与 tools/list（Local API）](../assets/screenshots/features/02-zotero-mcp-terminal.png){width=820}

**详细**

[MCP Server 工具](mcp-tools.md)

### 3. 制作文献卡与快读卡 {#cards}

**功能**

从 Zotero 里的一篇论文（需要可读取的 PDF）生成可追溯的文献卡：Python 先把 PDF 转为带页锚点、完整性 canary 和插图的 Markdown，再由模型或当前 agent 写卡，最后用确定性规则检查逐字引文、页锚点和覆盖率。支持扫描件 OCR 回退、9 类主体卡模板、不可变版本保存，以及不做证据校验的轻量快读卡。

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

4. 如果只需要先了解论文行情，用轻量快读卡（不会写 `PASS`，也不是证据卡）：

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

![本次运行：校验通过并保存后的文献卡阅读页](../assets/screenshots/features/03-cards.png){width=820}

**详细**

[文献卡与主题卡](cards/index.md) · [单篇论文输入](cards/paper-input.md) · [主体卡草稿](cards/subject-card-draft.md) · [主体卡校验](cards/subject-card-validation.md) · [两阶段制卡与自查](cards/run-and-doctor.md)

### 4. 生成并维护主题池 {#themes}

**功能**

把多张已经校验的文献卡聚合成长期演化的候选主题：生成新主题、更新已有主题、合并或拆分、按主题做定向精读并回填修订。来源数不够时不硬凑主题；精读覆盖不足时会先退回补证。候选主题不会被自动升级为正式主题。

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

![本次运行：主题池只读审计与候选 dry-run 预览](../assets/screenshots/features/04-themes-terminal.png){width=820}

![已有示例：主题阅读页](../assets/screenshots/theme-page.png){width=820}

**详细**

[统一文献池与主题池](cards/unified-theme-pool.md)

### 5. 生成 Obsidian 阅读层 {#reading-layer}

**功能**

把机器产物重排成一套给人读、能互相跳转的 Markdown：首页 `HOME.md`、卡片索引、阅读版卡片、主题阅读页和快读卡索引。机器原稿不被修改；阅读层可以随时从原稿重建。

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

![本次运行：在隔离输出根重建阅读层](../assets/screenshots/features/05-reading-layer-terminal.png){width=820}

![已有示例：Obsidian 阅读层首页](../assets/screenshots/reading-layer-home.png){width=820}

**详细**

[在 Obsidian 里读产物](cards/reading-in-obsidian.md)

## 内容生产与发布

### 6. 做周度文献综述 {#weekly-review}

**功能**

按日期范围从 Zotero 取论文，每篇交给独立子 agent 完整精读全文，产出固定 8 段的分析卡；再把卡片按真实主题归类，写成一到多篇中文公众号文章。每篇文章还要经过一个独立的评估 agent，按事实准确性、术语、叙事克制和结构四个维度打分，全部达标才交付。

**步骤**

1. 确保上面的 Zotero MCP Server 可用，并允许 agent 读取全文（Local API）。
2. 对 agent 说：

   > 「做一期本周文献综述：取最近 7 天新入库的论文。」

   也可以指定时间范围或某个 Zotero 合集。agent 会先列出候选论文和日期，请你确认后开始精读。
3. 确认后，agent 逐篇读全文、写分析卡、聚类并起草文章；评估和修订由独立 agent 完成。文章之间有真实共同主题时才合并，否则拆成多篇。

**结果**

- 产物在 `$OUT/weekly-review/<日期>/` 下：`cards/` 是每篇论文的 8 段分析卡，`article/` 是公众号文章；全文过长时会使用 `chunks/`。
- 每篇论文的事实都要能回到分析卡，分析卡要能回到 Zotero/PDF；全文不可用时卡片会明确标注只读摘要，不会把摘要当全文。
- 文章通过独立评估与修订循环后才算交付；评估维度全部至少 7 分，最多 3 轮修订。

**截图**

![已有示例：每周文献综述](../assets/screenshots/weekly-review.png){width=820}

**详细**

[文献深度处理](literature.md)，以及仓库内的 `skills/weekly-review/`。

### 7. 整理公众号周报、配图并推送草稿 {#wechat}

**功能**

把已有的周报初稿整理成公众号成稿，补充缺失信息、生成或抽取配图，并推送到微信公众号草稿箱。推送只写草稿，不会自动群发。`weekly-report-skill` 负责成稿，`wechat.polish` 负责润色（只适合周报格式），`wechat.figure` 负责配图，`wechat.push` 负责推草稿。

**步骤**

1. 准备 `draft.md`，对 agent 说「把这份周报初稿按 weekly-report-skill 整理成公众号稿」。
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

![本次运行：wechat.push --dry-run 生成的公众号 HTML](../assets/screenshots/features/07-wechat-article.png){width=820}

![本次运行：wechat.figure 从 Zotero PDF 抽取的配图](../assets/screenshots/features/07-wechat-figure.webp){width=820}

**详细**

[文献深度处理](literature.md)

### 8. 制作论文动画课 {#paper-video}

**功能**

把一篇 Zotero 论文或本地 PDF 做成中文讲解视频：理解论文、提取论文原图、写讲解稿、制作动画场景、用 Edge 中文语音配音、生成字幕，最后渲染横屏 1080p MP4。产物里保留可编辑的 Remotion 工程和每条主要说法的出处记录。

**步骤**

1. 首次安装 Python 可选依赖和视频工具（需要系统里有 Git、Node.js 20+、FFmpeg/FFprobe）：

   ```bash
   uv sync --locked --extra paper-video
   uv run --locked --extra paper-video python scripts/paper_video.py setup
   ```

2. 对 agent 说「把 Zotero 里的《论文题名》做成中文动画课」，或使用准备好的单篇输入：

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

![本次运行：paper_video setup 与 prepare](../assets/screenshots/features/08-paper-video-terminal.png){width=820}

![已有示例：论文动画课成片](../assets/showcase/drlim.jpg){width=820}

**详细**

[论文动画课](paper-video.md)

### 9. 把音频投稿到 B 站 {#bilibili}

**功能**

把现成的音频（可一次给多个文件，对应 B 站稿件的多个 P）自动生成封面、用 ffmpeg 合成 1080p MP4，再通过 `biliup` 上传。适合把每周播客或讲解音频投稿到 B 站。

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

![本次运行：B 站投稿链路 dry-run](../assets/screenshots/features/09-bilibili-terminal.png){width=820}

![本次运行：dry-run 自动生成的封面](../assets/screenshots/features/09-bilibili-cover.png){width=820}

**详细**

[文献深度处理](literature.md)

### 10. 把视频做成中文笔记 {#video-notes}

**功能**

B 站视频或本地音视频 → 转写 → 校对分段 → 切章 → 写正文 → 抽帧配图 → 排版，得到中文笔记。支持云端 ASR/视觉优先、失败回退本地 faster-whisper + DeepSeek；生成结果不会自动入库，需要人工确认后导入 vault。

**步骤**

1. 安装可选依赖并检查：

   ```bash
   uv run --locked --extra video-notes python -m hydrolitagent.literature.video_notes setup
   ```

2. 生成笔记：

   ```bash
   # B 站 BV 号
   uv run --extra video-notes python -m hydrolitagent.literature.video_notes run BV1REx46NEc4

   # 本地视频；--cloud auto/on/off 控制是否优先使用云端 ASR/视觉
   uv run --extra video-notes python -m hydrolitagent.literature.video_notes run ~/周会.mp4 --cloud auto
   ```

3. 人工查看 `note.md` 后，再导入 vault：

   ```bash
   uv run --extra video-notes python -m hydrolitagent.literature.video_notes import BV1REx46NEc4 --into-vault
   ```

   不加 `--into-vault` 只预演。旧版按 BV 号命名的目录可以用 `video_notes migrate` 迁移，默认也是预演。

**结果**

- 生成目录在 `$OUT/video-notes/<名字>/`：`note.md`、`note.html`、`images/`、`transcript.json`、`polished.json`、`outline.json`、`bodies.json`、`meta.json` 等。
- 导入后写入 vault 的 `sources/videos/<名字>.md` 和 `media/videos/<名字>/`，并向 `log.md` 追加一条记录；同一篇不会重复记录。
- 纯音频文件暂不支持（配图依赖视频轨）；付费/登录/地区限制由 `yt-dlp` 处理；生成内容入库前必须人工过一遍。默认模型、云端策略和超时限制见详细页。

**截图**

![本次运行：视频笔记生成页（本地视频 + SRT）](../assets/screenshots/features/10-video-notes.png){width=820}

**详细**

[视频笔记](video-notes.md)

## 主题素材、采集与统计

### 11. 新建并维护主题素材库 {#topics}

**功能**

把一个学习主题维护成一个文件夹：人写的 `index.md` 目标与路线、`mapping.toml`、`refs.toml` 引用和 `materials/` 本地文件。生成器把论文主题页、视频笔记、资料与链接汇总成可重建的索引；支持只读搜索、位置查询和任意 vault 目录。

**步骤**

1. 首次先选主题库位置（之后也可以按命令传入 `--vault`）：

   ```bash
   uv run hydrolitagent topics config show --json
   uv run hydrolitagent topics config set-vault "/path/to/Obsidian"
   ```

   首次实际写入时，交互终端会询问一次；agent/JSON 模式不会猜，未确认时会退出 2 并返回 `VAULT_SELECTION_REQUIRED`。

2. 新建主题、加素材和搜索：

   ```bash
   uv run hydrolitagent topics new flood-learn --title "山洪学习路线"
   uv run hydrolitagent topics add flood-learn ./讲义.pdf --sub week1
   uv run hydrolitagent topics add flood-learn https://example.com/tutorial --title "教程"
   uv run hydrolitagent topics search "山洪 雷达" --json
   ```

3. 重建索引并查看位置：

   ```bash
   uv run hydrolitagent topics build --json
   uv run hydrolitagent topics list --json
   uv run hydrolitagent topics show flood-learn
   ```

**结果**

- 主题默认在 `<vault>/topics/<slug>/`；里面有 `index.md`、`mapping.toml`、`refs.toml` 和 `materials/`。放在 vault 其他目录的主题会登记在 `topics/_registry.toml`。
- `topics/_generated/<slug>.md` 是素材索引；`_topics.md` / `_topics.json` 是全部主题的位置目录。`topics list` / `show` / `search` 只读，索引不存在时也能从目录和注册表解析。
- 本地文件默认复制进 `materials/`；URL、已有 vault 文件、B 站视频只登记引用。重复添加同一素材是幂等的。主题库的选择、隐私边界和生成文件的保护规则见详细页。

**截图**

![本次运行：主题创建、添加素材与搜索](../assets/screenshots/features/11-topics-terminal.png){width=820}

![已有示例：AI Scientist 主题素材索引页](../assets/screenshots/topics-index-ai-scientist.png){width=820}

**详细**

[主题与素材（学习路线）](topics.md)

### 12. 用手机私聊收网页 {#mobile-capture}

**功能**

在授权的 Hermes 私聊里发一篇公开网页，先在手机上读中文摘要、候选主题和选择编号，再确认归档；之后还能在同一私聊里读回全文笔记。阅读网页和生成摘要由 Hermes 的 Agent 完成，mylibrary 的 `capture` 协议负责校验引用、保存 Markdown、登记主题引用并重建索引。首轮使用独立测试库，不触碰 Zotero 或 Google Drive。

**步骤**

1. 先按 [手机私聊收网页](mobile-capture.md) 在 Mac mini/本机启动带 `docker/compose.hermes-capture.yml` 的 Hermes 服务，并确认使用的是授权私聊和独立测试库；里面有离线测试和真实手机验收清单。
2. 在私聊中发一条公开网页，并说「把这篇网页整理到知识库」。Hermes 会返回摘要、阅读范围、来源、候选主题和编号。
3. 回复编号（或先回复“只看”“取消”）；确认后 Hermes 会调用 `capture prepare` / `capture commit` 完成归档，之后可以发「看全文笔记」找回原文。
4. 本地/集成调用使用 `uv run hydrolitagent capture <prepare|commit|cancel|read|doctor|sync> --json`，默认从标准输入读取一个 UTF-8 JSON 对象，也可用 `--input <file>`；在 Hermes 内加 `--hermes`。

**结果**

- 网页笔记写到 `<vault>/sources/web/<来源标识>.md`；主题引用写入 `refs.toml`，并更新主题锚点为同一个来源的多主题共用。生成页和主题索引会重建。
- 同一网页重发（包括去跟踪参数后的等价 URL）会找回已有笔记并保留人工修订；无法确定是哪篇时会要求澄清，不会猜。
- 可选把一份阅读副本用 rclone 发到你配置的私有 Drive 目录并回读校验；默认关闭，不创建公开分享链接、不双向同步。说明和错误码见详细页。

**截图**

![本次运行：手机私聊收网页的本地协议 prepare → commit](../assets/screenshots/features/12-mobile-capture-terminal.png){width=820}

**详细**

[手机私聊收网页](mobile-capture.md)

### 13. 统计学者与机构发文 {#scholars}

**功能**

按人/机构查询 OpenAlex，确认作者身份后统计某时间窗口内的论文数、第一/通讯作者、年份期刊分布和研究方向。支持单人、批量名单，输出可逐篇复核的 CSV/JSON/Markdown；中文文献可以通过网页检索补充候选和人工确认清单进入统计，但候选不会自动计入。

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

![本次运行：学者与机构发文统计](../assets/screenshots/features/13-scholars-terminal.png){width=820}

**详细**

[学者与机构论文统计](scholars/index.md)

### 14. 科研证据卡与主题综合 {#research-workflow}

**功能**

这是一套面向科研判断的 Agent skill 工作流，和上面的“文献卡/候选主题”并列但目标不同：

- `hydrology-evidence-cards`：把 Zotero 来源做成**人读证据卡**，区分原文事实、作者解释和分析者判断；记录 L0–L3 完成度、数据来源、方法链、验证设计、结论边界和 Claim 审计。机器审计字段默认折叠。覆盖 9 类来源（原创研究、综述、监测统计、工程报告、书章、标准/政策、数据集、软件/模型、决策综合），可按需加载 water-context 和 5 个方法模块；用 R01–R09 和批量跨卡检查做结构校验。
- `hydrology-theme-synthesis`：从小样本、大语料或混合路线发现初步主题；经过**强制人工筛选门**才建立正式主题；再按 Claim 准入、可比证据框架和深度综述门禁生成主题卷宗。支持 3 条发现路线、7 种人工筛选决定、5 因子阅读优先级和 3 类反馈回路（来源复核、语料补充、发现模型修正）。

**步骤**

1. 在 Zotero 里确定要读的文献，告诉 agent：「用 `hydrology-evidence-cards` 给这篇论文做证据卡」。
2. 按 skill 的阅读顺序查参考、建卡、做人工核对，并用对应校验脚本检查结构：
   `new_card.py` 建卡，`validate_card.py`/`validate_batch.py` 做规则校验。
3. 需要主题综合时，使用 `hydrology-theme-synthesis`：先冻结研究问题和运行账，选择发现路线，创建初步主题并记录人工决定，再从证据卡构建既定主题，最后运行主题/运行账校验。机器校验通过不等于科学结论正确。

**结果**

- 证据卡 Markdown 以人读正文为主，附带折叠的校准说明和机器审计块；校验覆盖来源定位、Claim 区分、重复检测等规则。
- 主题工作流产生运行账、初步主题、人工决定记录、既定主题卷宗和对应校验记录；人工筛选是成立正式主题的必要条件。
- 详细规则、模板和脚本在这个仓库的两个 skill 目录中；文档站的[公共模板](cards/templates.md)和[主题模板](cards/主题模板/00_主题模板使用说明.md)也概括了这组资产。

**截图**

![本次运行：两个科研 workflow skill 的离线自测](../assets/screenshots/features/14-research-workflow-terminal.png){width=820}

**详细**

[公共模板](cards/templates.md) · [统一主题池（机器候选主题）](cards/unified-theme-pool.md) · [hydrology-evidence-cards](https://github.com/iHeadWater/mylibrary/tree/main/skills/hydrology-evidence-cards) · [hydrology-theme-synthesis](https://github.com/iHeadWater/mylibrary/tree/main/skills/hydrology-theme-synthesis)

## 运行维护与实验工具

### 15. 运行与模型自查 {#runtime-checks}

**功能**

不调用模型、不读取你的论文，也不修改库，只检查路径、产物根、转换器、运行器和模型选择。遇到写不进去、模型没有配置、转换失败时，先跑这些命令。

**步骤**

```bash
# 产物路径、可写性（Windows 沙箱）
uv run hydrolitagent paths
uv run hydrolitagent paths --check

# 文献卡平台的转换器、运行器、存储与可选 OCR/版面后端
uv run hydrolitagent cards doctor --json

# 当前模型、运行器和产物根
uv run hydrolitagent cards ai-config --json

# 论文入库链路（.env / Zotero API / GDrive）
uv run python scripts/download_paper.py --setup-check

# 视频笔记依赖
uv run --extra video-notes python -m hydrolitagent.literature.video_notes setup
```

**结果**

- `paths --check` 在产物根不可写时退出 3 并给出原因；`cards doctor` 报告每项能力为 `pass`/`warn`/`fail`/`skip`，有 `fail` 时退出 3；`cards ai-config` 只报告配置，不调用模型。
- 出问题时按[环境排障](../getting-started/troubleshooting.md)和[运行维护](cards/runtime-maintenance.md)处理。模型选择、产物根配置在 [前提与配置](../getting-started/installation.md)。

**截图**

![本次运行：路径可写性与能力自查](../assets/screenshots/features/15-runtime-checks-terminal.png){width=820}

**详细**

[运行维护](cards/runtime-maintenance.md) · [环境排障](../getting-started/troubleshooting.md)

### 16. 建知识图谱（实验性） {#graph}

**功能**

把一组论文 Markdown 或已有抽取结果做成带社区检测的知识图谱，支持多个 LLM 后端、增量更新、多个主题图合并，以及关键词、邻居、最短路径、社区查询。产出 `graph.json`、交互式 `graph.html` 和报告。开发文档把它列为尚在整理的知识图谱能力，不是当前面向用户的主线承诺。

**步骤**

```bash
uv run hydrolitagent prepare papers/your-topic
uv run hydrolitagent extract papers/your-topic --backend deepseek
uv run hydrolitagent graph papers/your-topic --output outputs/graph
uv run hydrolitagent query outputs/graph/graph.json --search "洪水"
```

其他入口：`graph --update` 只处理新增或变化的文件；`merge --graphs-dir <dir>` 合并多个主题图；`query` 支持 `--neighbors`、`--path`、`--community`。各命令的当前参数以 `--help` 为准。

**结果**

- 输出目录里有图谱 JSON、可交互 HTML 和报告；查询命令从这些文件中读取节点、边和社区。
- 维护成本和技术债见[模块架构](../development/architecture.md)；新用户先走论文、文献卡和主题主线，不要从知识图谱开始。

**截图**

![本次运行：1 篇论文抽取的交互式知识图谱（27 节点 / 49 边 / 5 社区）](../assets/screenshots/features/16-graph.png){width=820}

**详细**

[模块架构](../development/architecture.md)

### 17. 运行论文复现 {#repro}

**功能**

仓库保留了两个论文复现目录，用来复现论文中的数据和结果，不属于日常文献流水线。

**步骤**

- `equation_from_data/`：数据驱动发现地质科学控制方程示例，按目录内 `readme.md` 运行；它说明当前代码仍有需要修的已知问题。
- `google_floodhub/`：Google FloodHub 论文的流域数据展示。先安装额外依赖，再按 readme 放置数据：

  ```bash
  uv pip install pandas hydrodataset hydrodatasource
  uv run python google_floodhub/paper_data.py
  ```

  数据默认从 `<repo>/datasets` 读取，结果写到 `<repo>/results`，可用 `HYDRO_DATASET_DIR` / `HYDRO_RESULT_DIR` 覆盖。

**结果**

- 复现代码在各自目录下输出数据/结果；这两份代码不属于 `hydrolitagent` 包的核心依赖，失败时先看各自 readme 和依赖。

**截图**

![本次运行：equation_from_data 当前在已知问题处失败](../assets/screenshots/features/17-repro-terminal.png){width=820}
