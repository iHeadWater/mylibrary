# 视频笔记（B 站 / 本地音视频）

![视频笔记流水线产出的中文笔记与配图](../assets/screenshots/video-notes-pipeline-dsh.webp){width=820}

把一条 B 站视频或本地音视频文件做成**中文笔记 + 精确配图**，导入 Obsidian vault 后可被
[主题素材索引](topics.md)汇总。流水线：下载/探测 → 转写 → 校对分段 → 切章 → 写正文 →
抽帧配图 → 排版。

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
`--work-dir`、`--clean-media`、`--quiet`。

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