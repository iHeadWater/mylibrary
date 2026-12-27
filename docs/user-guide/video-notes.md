# 视频下载与笔记（YouTube / B 站 / 本地视频）

![视频笔记流水线产出的中文笔记与配图](../assets/screenshots/video-notes-pipeline-dsh.webp){width=820}

用 YouTube 或 B 站单集链接下载视频、提取字幕，或生成**中文笔记与配图**。本地文件需要视频轨。生成笔记后，先看正文和配图，再决定是否导入 Obsidian 和[关联主题](topics.md)。

## 选择视频处理方式

| 我想做什么 | 入口 | 结果与确认 |
|---|---|---|
| 只取字幕或下载一份视频 | 本机 `video fetch` / `video download` | 得到带时间点的字幕或媒体文件，无需模型密钥 |
| 整理一条在线或本地视频 | 本机 `video run` | 直接调用模型生成草稿，审阅后再执行 `video import` |
| 让不同客户端提交单集链接、查看文稿和配图 | [独立视频服务](video-service.md) | `submit_video_job` 先申请，批准并授权运行后才计算，服务不写库 |
| 让共享库处理视频并归档 | [共享库 Worker](library-archive.md#worker-jobs) | `submit_job` 申请计算，草稿审核后另行批准归档 |

下面的命令都在本机运行。共享库、独立视频服务与本机 CLI 各自管理任务，请使用对应入口检查进度和结果。

## 只下载视频 {#download}

安装 FFmpeg（含 ffprobe）。YouTube 还需要 PATH 中有 Node.js 22+ 或 Deno 2.3+。仓库锁定的 `video-notes` 依赖包含 yt-dlp 及匹配的 EJS 组件。下面两条命令无需模型密钥或知识库，第一条仅检查本机，第二条实际下载媒体。

```sh
uv run --locked --extra video-notes hydrolitagent video setup --json
uv run --locked --extra video-notes hydrolitagent video download "https://youtu.be/X4SyCMN4P8Y" --json
```

`download` 默认最高 720p，支持 `--max-height` 和 `--work-dir`。返回 `media.mp4` 的位置和经 ffprobe 核实的元数据。之后用原链接执行 `video run` 复用缓存。如果指定过工作目录，两条命令都传入相同的 `--work-dir`。运行完整笔记前确认可向已配置的模型发送相应数据。导入是单独操作。

需要给 AI 调用或容器化运行时，参见[独立视频服务](video-service.md)。

## YouTube 链接和字幕

本机 CLI 和共享服务 Worker 将同一条视频的短链、watch 链接与 Shorts 识别为同一个 `youtube-<视频 ID>`。下面本机 `fetch` 命令只取公开元数据和带时间点的字幕，返回 JSON。把示例链接替换成真实地址。

```bash
uv run --locked --extra video-notes hydrolitagent video fetch "https://youtu.be/abcdefghijk"
uv run --locked --extra video-notes hydrolitagent video fetch "https://youtu.be/abcdefghijk" --title "视频标题" --subs "字幕.vtt"
```

`fetch` 不下载音视频、不转写、不生成笔记。支持单个视频，字幕按时间排序校验，最长两小时。若平台拒绝访问或没有可用字幕，可提供同片 SRT/VTT 和标题，也可在归档预览中选择只保存链接。确认归档前可以同时预览新主题。完整图文模式可在获得媒体后进行语音转写。

## 选择笔记模式 {#modes}

每次默认只生成一份课程讲义。可设置长期默认模式，也可以在同一条命令里选择多种模式。多选会增加写作和读图费用，兼容的媒体、转写和校对结果共用一次。

| 模式 | 适用内容 | 抽帧及成稿 |
|---|---|---|
| `lecture` | 课程、报告和操作演示 | 每 4 秒取候选帧，按段落挑选图表、公式或界面。逐节写讲义，末尾附全文整理。 |
| `podcast` | 对话、人物访谈和长演讲 | 每 30 秒取候选帧，按话题细分，每节首段后放一张代表图。优先选相关画面，其次选本节内的人物镜头，必要时补帧。末尾附全文整理。 |
| `brief` | 按话题快速阅读 | 只在重点片段选取至多 5 张候选图。长片提炼数千字，20 分钟起提供合计 10～15 分钟的连续精听，短片相应缩短。 |

抽帧间隔决定哪些画面进入筛选，成稿中的图片间隔随内容变化。本机打开 `note.html` 可根据章节回看，精读版还可一次播放全部精选片段。保留原片和相对目录结构。缺少本机原片时，在线笔记的时间链接仍可跳转到原平台。

访谈校对稿较长时，先按原片章节划分，每次在至多 16 个讲解段、约 6000 字内规划话题，并核对标题所依据的短语是否在本节。已通过的窗口保存为 `outline.window.*.json`。无法可靠切分时从本地原稿提取标题，建议在入库前对照原片抽查专名、金额和发言人。

```sh
uv run hydrolitagent video config show --json
uv run hydrolitagent video config set-default-mode podcast
uv run --locked --extra video-notes hydrolitagent video run BV1REx46NEc4 --mode podcast --mode brief
```

优先级从高到低为本次 `--mode`、环境变量 `VIDEO_NOTES_DEFAULT_MODE`、用户偏好、`lecture`。本机偏好保存在 `~/.config/hydrolitagent/video.json`。服务端读取部署环境变量，未设置时用 `lecture`，不会继承操作员的个人偏好。重复指定的模式只生成一次。2 小时以上的视频请使用本机 `video run`，视频服务和共享 Worker 仍限 2 小时。

## 生成图文笔记 {#generate}

运行前在 `.env` 设置 `DEEPSEEK_API_KEY` 和下方百炼配置，必要时指定 `DEEPSEEK_BASE_URL`。文字整理需要 DeepSeek。使用本地转写时，首次运行会下载 faster-whisper 的 small 模型。已有字幕可用 `--subs` 跳过转写。

!!! warning "先确认材料可以交给模型"
    `video run` 可能向所配置的模型发送音频、转写文本或画面，并产生费用。`--cloud off` 只关闭百炼转写与视觉。未获准发送材料时，停在下载或提取字幕这一步。

```bash
# B 站，也可把 BV 号换成 YouTube 单集链接
uv run --locked --extra video-notes hydrolitagent video run BV1REx46NEc4

# 本地视频与同一场会议的字幕
uv run --locked --extra video-notes hydrolitagent video run "周会.mp4" --subs "周会.srt"
```

![本地视频配合字幕生成的笔记](../assets/screenshots/features/10-video-notes.png){width=820}

常用参数：`--title`（本地文件标题）、`--subs`（用现成字幕代替转写）、`--no-subs`、
`--work-dir`、`--clean-media`、`--quiet`、`--cloud`。

### 转写和画面理解用哪个模型 {#models}

客户端按视频、笔记模式和材料范围确认费用即可。模型由运行环境选择，管理员可用下列变量覆盖。

- **转写**默认使用百炼 `fun-asr-flash`。课程版按 300 秒切块、每批校对 12 句。包含访谈或精读时按 240 秒切块、每批校对 60 句。
- **画面理解**默认使用 `qwen3-vl-plus` 分析候选帧，**校对、切章和写作**默认使用 `deepseek-flash`。

```bash
# .env
DASHSCOPE_BASE_URL=https://<host>/compatible-mode/v1
DASHSCOPE_API_KEY=sk-...
# 若原生 ASR 接口与 OpenAI 兼容接口不同源，显式给根地址
# DASHSCOPE_API_HOST=https://<host>
# 可选的模型和偏好
# DASHSCOPE_ASR_MODEL=fun-asr-flash-2026-06-15
# DASHSCOPE_VISION_MODEL=qwen3-vl-plus
# VIDEO_NOTES_TEXT_MODEL=deepseek-flash
# VIDEO_NOTES_DEFAULT_MODE=lecture
# VIDEO_NOTES_CLOUD=auto
```

| `--cloud` | 行为 |
|---|---|
| `auto`（默认） | 使用配置的云端转写和视觉服务，缺少配置或端点不可用时停止 |
| `on` | 明确要求云端处理，启动前检查端点 |
| `off` | 跳过百炼，使用已有字幕或本地转写。文本和选取的画面仍可能发送给 DeepSeek |

模型请求在重试后仍失败时，程序保留断点并停止。检查失败步骤和费用后，沿用同一来源、工作目录与模式重新运行。已完成的音频块、校对批次、正文章节和图注可复用。服务重试需要新的批准。不会自动转给其他模型或服务商。

产物根下的 `video-notes/<名字>/` 含媒体、`meta.json`、`transcript.json` 和 `polished.json`。课程版保留原目录，访谈与精读分别放在该目录下的 `modes/podcast/` 和 `modes/brief/`。每份草稿都有 `note.md`、`note.html`、`images/`、`outline.json`、`bodies.json` 和 `run.json`。运行报告记录模式、模型、耗时、调用和用量。每次启动的计数独立保存在工作目录的 `attempts/`，暂停后可核对阶段和已用调用量，强制退出时只能看到最近的记录。实际计费以供应商账单为准。

如果要重新转写已下载的在线视频，在独立工作目录里只放经过核对的 `meta.json` 和 `media.mp4`，然后使用原始链接与新的 `--work-dir`。不要把旧版 `transcript.json` 复制过去。

## 审阅并导入 {#import}

多份草稿同时存在时，预演和写入都要加同一个模式参数，例如 `--mode podcast`。每次只导入一份。先查看 `note.md` 和配图，再用生成时的链接、BV 号或本地视频路径预演。自定义过 `--work-dir` 时沿用同一目录。带主题参数的预演/导入省略 `--vault` 时按[主题库选择](topics.md#vault)的偏好解析目标库；不带主题参数的原有独立导入仍默认文献产物根。如果主题库另有位置，建议下面所有命令都显式加同一个 `--vault "<库根>"`。

### 关联已有主题再导入 {#import-topics}

使用主题库前先按[主题库选择](topics.md#vault)核对库根；预演可直接用 `--vault` 临时核对，实际写入要求已确认且可用的主题库，否则返回 `VAULT_SELECTION_REQUIRED`。

```bash
uv run hydrolitagent topics config show --json
```

不加 `--into-vault` 只预演，不写笔记、引用或索引。`--match-topics` 列出全部匹配的已有主题供挑选；也可以用 `--topic` 只预演指定的已有主题，`--topic` 可重复：

```bash
uv run --locked --extra video-notes hydrolitagent video import BV1REx46NEc4 --vault "<库根>" --match-topics --json
uv run --locked --extra video-notes hydrolitagent video import BV1REx46NEc4 --vault "<库根>" --topic flood-learn --json
```

成功 JSON 含 `operation="video_import"`、`ok=true`、`matched_topics`（所有匹配的已有主题标识，已排序）、`selected_topics`（本次选择，去重并排序）、`dry_run`、`note` 和 `exit_code=0`。`note` 是当前机器上的绝对路径，不要粘贴到共享文档或聊天。`--match-topics` 与 `--topic` 不能同时使用；`--match-topics` 在本版本只用于候选发现预演，带 `--into-vault` 写入时会被 `MATCH_TOPICS_REQUIRES_EXPLICIT_SELECTION` 拒绝，实际写入要写用户确认过的重复 `--topic`。显式 `--topic` 可选择尚无该视频链接的已有主题，也包括登记在 `topics/_registry.toml` 的任意位置主题；未知主题返回 `TOPIC_NOT_FOUND`。先展示全部候选，取得用户确认和单独的归档批准后，再写入：

```bash
uv run --locked --extra video-notes hydrolitagent video import BV1REx46NEc4 --vault "<库根>" --topic flood-learn --topic <另一主题> --into-vault --json
```

带主题的 `--into-vault` 在一次调用里写入或复用笔记、登记所选主题的视频引用、重建并核对索引；写入成功 JSON 还会返回 `vault` 与按主题列出的 `verification`（核对登记的视频并集和生成页视频行），`vault` 同样是当前机器的绝对路径。写入后可用 `topics show <slug> --json` 或生成页复核，不需要再手工 `topics add` 或 `topics build`。完全相同的带主题命令重复执行会复用同一笔记，不再重复追加日志或引用。目标已手改、无效、生成页被手改，或同一视频 ID 已有冲突笔记时在写入前拒绝（`ok=false`、`exit_code=2`）；写入阶段中途失败返回 `ok=false`、`partial=true`、`recoverable=true`、`failed` 与 `remaining_topics`，不会报告成功，可修复后重跑恢复。保留 `--no-html-link` 省略本机播放器链接。只更新已有笔记播放器时用下面的 `--link-only`；完全省略主题参数时仍按原有独立导入执行，不自动关联主题或重建索引。

合并条目、`--as-link` 与旧条目不做追溯迁移的说明见[主题素材说明](topics.md#video-states)。

### 从 Obsidian 打开播放器 {#link-only}

本机导入含交互播放器的草稿时，笔记正文顶部会有 **▶ 打开交互式视频笔记**。重建关联主题后，素材索引的「视频」条目旁也会显示同一入口。点击视频标题仍打开 Markdown。桌面播放器链接采用本机 `file:///` 地址，内含本机目录名，只在导入它的机器和用户上可打开；同步到其他设备时它只是普通文本，不保证能打开。请保留原来的 HTML、图片和视频目录，跨设备访问可继续使用原片链接。不要在聊天、文档或提交中粘贴实际个人路径。

如果库中已有笔记，只想给它加上同一视频的新播放器，使用 `--link-only`。它只更新来源 ID 唯一匹配的已有笔记顶部入口，保留原正文、配图、导入日志以及原有引用和主题归属，不改视频状态；不能与 `--topic` 或 `--match-topics` 同时使用，也不代替主题导入。先预演，再写入并重建关联主题。以下示例中的目录和主题请换成实际位置。

```sh
uv run --locked --extra video-notes hydrolitagent video import BV1REx46NEc4 --work-dir "<草稿目录>" --link-only
uv run --locked --extra video-notes hydrolitagent video import BV1REx46NEc4 --work-dir "<草稿目录>" --link-only --into-vault
uv run hydrolitagent topics build --topic <主题标识>
```

该操作只更新来源 ID 唯一匹配的已有笔记，保留原正文、配图和导入日志。若播放器移动过，用新位置重复操作即可。共享库或跨设备场景可用 `--no-html-link` 省略本机播放入口。独立 Worker 不会把其临时工作目录写进笔记。

### 导入整份笔记（不关联主题）

```bash
uv run --locked --extra video-notes hydrolitagent video import BV1REx46NEc4
```

确认目标路径和图片数量后再写入。

```bash
uv run --locked --extra video-notes hydrolitagent video import BV1REx46NEc4 --into-vault
```

省略全部主题参数时保持原有独立导入行为，不自动登记主题或重建索引；加 `--json` 时返回 `operation="video_import"`、`ok`、`dry_run`、`exit_code`，其中 `matched_topics` 和 `selected_topics` 为空，失败时另有 `error="IMPORT_FAILED"` 与 `message`。可在需要时再用 `topics add` 关联，或按上面的带 `--topic` 流程重新预演和写入。导入后可在 `<库根>/sources/videos/<名字>.md` 找到正文，在 `<库根>/media/videos/<名字>/` 找到配图。根目录 `log.md` 记录本次导入。同名笔记默认不会覆盖，确定要替换时才用 `--force`。

## 笔记 frontmatter

```yaml
title: 山洪泥沙耦合机理
author: 讲者
source: 视频笔记 - B站
url: https://www.bilibili.com/video/BV1REx46NEc4/
source_id: "video:BV1REx46NEc4"
source_type: video
note_mode: lecture
platform: bilibili
duration_s: 5321
transcript: transcript.json
themes: []
saved: 2026-12-01 10:00:00
tags:
  - 视频笔记
```

`source_id` / `source_type` / `platform` / `duration_s` / `transcript` / `themes` 是主题索引
读取的字段。明确的 `source_id` 优先，文件名里的其他视频号不会把笔记配到别的视频；只有缺少这些字段的旧笔记才回退到文件名里的 BV 号或文件名本身。

`themes` 是人工提示。按[主题与素材](topics.md)登记视频引用，或在该主题的 `mapping.toml` 中指定视频。

## 迁移旧命名

早期产物用 BV 号命名目录。要改成「标题（BV号）」，请使用下方模块入口。`hydrolitagent video` 没有 `migrate` 子命令。

```bash
uv run --extra video-notes python -m hydrolitagent.literature.video_notes migrate          # 预演
uv run --extra video-notes python -m hydrolitagent.literature.video_notes migrate --apply  # 执行
```

同时迁移草稿目录、vault 笔记与图片目录、`log.md` 双链；任一目标已存在就整条跳过。

## 限制

- **纯音频文件暂不支持**：没有视频轨的文件会直接报错（配图排版依赖画面）。
- 付费/登录内容、地区限制由 `yt-dlp` 决定，失败时先看它的报错。
- 模型输出始终是机器生成，入库前必须人工过一遍。
- 共享服务 Worker 的资源限额、任务盘和迁移边界见[共享归档、Worker 与迁移切换](library-archive.md#worker-deployment)。
