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

## 生成图文笔记 {#generate}

运行前在 `.env` 设置 `DEEPSEEK_API_KEY`，必要时指定 `DEEPSEEK_BASE_URL`。文字整理需要 DeepSeek。使用本地转写时，首次运行会下载 faster-whisper 的 small 模型。已有字幕可用 `--subs` 跳过转写。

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

配置了私有 MaaS / DashScope 兼容端点时，`run` 会优先用云端：

- **ASR**：`fun-asr-flash`，带句级/字级时间戳；音频按 5 分钟切块、base64 发送。
- **画面理解**：`qwen3-vl-plus`，逐帧/批量描述；文本阶段（校对/切章/正文）仍走 DeepSeek。

```bash
# .env
DASHSCOPE_BASE_URL=https://<host>/compatible-mode/v1
DASHSCOPE_API_KEY=sk-...
# 若原生 ASR 接口与 OpenAI 兼容接口不同源，显式给根地址
# DASHSCOPE_API_HOST=https://<host>
# 可选覆盖模型
# DASHSCOPE_ASR_MODEL=fun-asr-flash-2026-06-15
# DASHSCOPE_VISION_MODEL=qwen3-vl-plus
# 默认的云端策略（auto / on / off），可被 --cloud 覆盖
# VIDEO_NOTES_CLOUD=auto
```

`--cloud` 三档：

| 值 | 行为 |
|---|---|
| `auto`（默认） | 百炼端点可用时优先用它转写和读图，否则用本地 faster-whisper 转写、DeepSeek 读图 |
| `on` | 启动时要求百炼配置和端点可用。开始处理后仍有下述回退行为 |
| `off` | 跳过百炼，使用已有字幕或本地转写。文本和选取的画面仍可能发送给 DeepSeek |

本机模式下，百炼转写按 5 分钟分块，任一块最终失败会把整段音频改用本地转写。百炼视觉调用首次失败后，本进程改用 DeepSeek 读图。独立视频服务有[单独的模型要求](video-service.md)，不会自动切换到本地转写。

产物在 `<产物根>/video-notes/<名字>/`：`note.md`、`note.html`、`images/`、`transcript.json`、
`polished.json`、`outline.json`、`bodies.json`、`meta.json` 等。

## 审阅并导入 {#import}

先查看 `note.md` 和配图，再用生成时的链接、BV 号或本地视频路径预演。自定义过 `--work-dir` 时沿用同一目录。默认导入文献产物根。如果[主题库](topics.md#vault)另有位置，下面两条命令都加同一个 `--vault "<库根>"`。

```bash
uv run --locked --extra video-notes hydrolitagent video import BV1REx46NEc4
```

确认目标路径和图片数量后再写入。

```bash
uv run --locked --extra video-notes hydrolitagent video import BV1REx46NEc4 --into-vault
```

导入后可在 `<库根>/sources/videos/<名字>.md` 找到正文，在 `<库根>/media/videos/<名字>/` 找到配图。根目录 `log.md` 记录本次导入。同名笔记默认不会覆盖，确定要替换时才用 `--force`。

## 笔记 frontmatter

```yaml
title: 山洪泥沙耦合机理
author: 讲者
source: 视频笔记 - B站
url: https://www.bilibili.com/video/BV1REx46NEc4/
source_id: "video:BV1REx46NEc4"
source_type: video
platform: bilibili
duration_s: 5321
transcript: transcript.json
themes: []
saved: 2026-12-01 10:00:00
tags:
  - 视频笔记
```

`source_id` / `source_type` / `platform` / `duration_s` / `transcript` / `themes` 是主题索引
读取的字段。旧笔记没有这些字段也能被索引：解析器会回退到文件名里的 BV 号或文件名本身。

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
