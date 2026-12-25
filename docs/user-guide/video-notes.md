# 视频笔记（YouTube / B 站 / 本地音视频）

![视频笔记流水线产出的中文笔记与配图](../assets/screenshots/video-notes-pipeline-dsh.webp){width=820}

把一条 YouTube、B 站视频或本地音视频文件做成**中文笔记 + 精确配图**，导入 Obsidian vault 后可被
[主题素材索引](topics.md)汇总。流水线：下载/探测 → 转写 → 校对分段 → 切章 → 写正文 →
抽帧配图 → 排版。

## 选择视频处理方式

**本机 CLI（保留）**：在个人电脑或受管终端按本页后续章节直接生成并人工确认入库；生成不等于入库，适合本地批量或离线工作流。

**共享服务 Worker（未发布候选，真实网关接入尚未完成）**：视频下载、转写、抽帧、画面理解和模型调用只在独立 Worker 容器运行，模型凭据只给 Worker。客户端通过通用 MCP 工具提交申请、看稿并请求归档，不自行下载、解析或处理媒体：

1. `check_worker` 检查心跳与视频配置；`online` 且 `video_configured=true` 不代表平台可达或已开通付费权限。
2. 在线单条视频用 `submit_job` 传 `url`；本地视频先经 `/v1/files` 流式上传并**单独批准** `preserve_file` 备份原片，再用 `submit_job` 传 `preserved`；快读卡传 READY `paper_input` 题录与正文 `brief`。本地文件与飞书附件不再从手机 Profile/缓存直接读取。
3. `needs_consent` 时核对来源、节点、数据范围与费用风险；主人在独立渠道批准后，原会话用 `authorize_job` 执行。失败后的重试需新的独立批准，避免重复计费。
4. `get_job` 查询状态；`ready` 后用 `read_preview` 分页读完整文稿（`next` 为下一次 `offset`），`read_image` 按从 1 开始的序号读取经哈希校验的配图。Worker 不返回本地路径。
5. `preview_change` 传 `job`、目标 `topic`/`new_topic` 与 `note`（摘要、关系、局限）；已有完整笔记追加另一主题时用原 `url` 或本地 `video_id`，复用正文、逐字稿和图片。最后单独批准 `commit_change` 后由原会话提交；`cleanup_pending` 时用 `release_job` 解除 Worker 保留。
6. 服务未启用、Worker 离线、平台失败或配置不可用时停止并报告，不回退本地处理或旧手机直连入口。

部署、独立审批、迁移与回退见[共享归档、Worker 与迁移切换](library-archive.md)；通用 MCP 契约与技能见[通用 MCP 接入](library-mcp.md)和 `integrations/mcp/skills/mylibrary-video/SKILL.md`。切换后手机工作流需等 MyOpenClaw 等宿主项目单独接入受信网关，本仓库不提供旧手机直连或热升级路径。

## 只下载，或启动独立服务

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
uv run --locked --extra video-notes python -m hydrolitagent.literature.video_notes fetch "https://youtu.be/abcdefghijk"
uv run --locked --extra video-notes python -m hydrolitagent.literature.video_notes fetch "https://youtu.be/abcdefghijk" --title "视频标题" --subs "字幕.vtt"
```

`fetch` 不下载音视频、不转写、不生成笔记。支持单个视频，字幕按时间排序校验，最长两小时。若平台拒绝访问或没有可用字幕，可提供同片 SRT/VTT 和标题，也可在归档预览中选择只保存链接。确认归档前可以同时预览新主题。完整图文模式可在获得媒体后进行语音转写。

共享服务 Worker 也会复用同一套图文笔记和快读卡生成程序；是否允许云端转写/画面理解由 Worker 配置与独立计算批准决定。下文的完整 `run` 流程在**本机 PC** 上执行，会下载媒体并处理画面。将 `run` 和 `import` 示例中的 BV 号替换成同一条 YouTube 链接即可。导入时会检查该视频是否已有其他文件名的笔记，避免重复建档。

## 前提

```bash
uv run --locked --extra video-notes python -m hydrolitagent.literature.video_notes setup
```

检查项：`yt-dlp`（下载）、`faster-whisper`（转写）、`ffmpeg`（抽帧）、`DEEPSEEK_API_KEY`
（校对/切章/写正文/看图）。首次转写会下载 small 模型（约 500MB）到 `models/`。

`video-notes` 是可选 extra，不装也能用仓库其它功能。

## 生成

```bash
# B 站
uv run --extra video-notes python -m hydrolitagent.literature.video_notes run BV1REx46NEc4

# 本地文件（带视频轨）
uv run --extra video-notes python -m hydrolitagent.literature.video_notes run ~/周会.mp4
```

常用参数：`--title`（本地文件标题）、`--subs`（用现成字幕代替转写）、`--no-subs`、
`--work-dir`、`--clean-media`、`--quiet`、`--cloud`。

### 云端优先，本地回退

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
| `auto`（默认） | 配置齐全且端点可用就用云端；调用失败自动回退本地 faster-whisper + DeepSeek |
| `on` | 必须云端；缺配置或端点不可用直接报错 |
| `off` | 完全本地，不访问云端 |

回退是**整段**的：云端 ASR 任一分块最终失败，就整段改用本地，不会把两家文本拼在一起；
视觉首次失败后本进程内不再尝试云端。云端限制：单次音频 ≤5 分钟 / ≤10 MB base64，
23 分钟视频会自动切 5 块。音频与帧会发送到所配置的私有端点；介意时用 `--cloud off`。

产物在 `<产物根>/video-notes/<名字>/`：`note.md`、`note.html`、`images/`、`transcript.json`、
`polished.json`、`outline.json`、`bodies.json`、`meta.json` 等。

## 入库（人工门）

**生成不等于入库。** 先看 `note.md`，确认后再：

```bash
uv run --extra video-notes python -m hydrolitagent.literature.video_notes import BV1REx46NEc4 --into-vault
```

不加 `--into-vault` 只预演。导入写入：

- `<产物根>/sources/videos/<名字>.md`
- `<产物根>/media/videos/<名字>/`（配图）
- 追加根目录 `log.md`（同一条不重复记录）

`--force` 覆盖同名笔记；`--vault` 指定其他 vault 根。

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

`themes` 是人工提示，主题归属以 `topics/<slug>/mapping.toml` 为准。

## 迁移旧命名

早期产物用 BV 号命名目录。改成「标题（BV号）」：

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
