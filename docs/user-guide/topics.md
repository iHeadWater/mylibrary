# 主题素材索引（论文 + 视频）

![自动生成的主题素材索引页：论文主题页链接、已归类与未归类视频](../assets/screenshots/topics-index.png){width=820}

把一个研究主题下的**论文证据**与**视频笔记**汇总到同一个入口。主题是人工层，生成器只写
`topics/_generated/`，不碰主题池、阅读层与证据链。

## 三层关系

| 层 | 位置 | 谁来维护 | 身份 |
|---|---|---|---|
| 论文证据层（主题池） | `themes/candidates/TH-*/`、`_registry.json` | 机器生成 + 哈希链 | `TH-<hash>` |
| 论文阅读层 | `reading/themes/TH-*.md` | `cards index` 生成、可重建 | 同上 |
| 主题入口层 | `topics/<slug>/` | **人** | `TOPIC-<slug>` |

主题入口引用论文主题页，方向是单向的：`topics/` → `TH-`。一个主题可挂多个 TH，
一个 TH 也可被多个主题引用；TH 不知道外层有哪些主题引用它。

## 快速开始

```text
<产物根>/topics/flood-soil-sand/
  index.md          # 手写主题页（唯一入口）
  mapping.toml      # 主题 ↔ 论文主题页 / 视频
```

`mapping.toml`：

```toml
topic = "flood-soil-sand"          # 必须等于目录名
title = "山洪—水土沙"
themes = ["TH-877103b1db3d0e741b1577ae"]

# 视频引用键（三种写法都接受）：
#   1. B 站 BV 号
#   2. 视频笔记文件名（不含 .md）
#   3. 本地视频的目录名（日期 + 标题）
videos = ["BV1REx46NEc4", "2025-03-14 泥沙讲座"]

# 可选：把视频挂到子题；子题页由人维护，索引里只分组
[subtopics.sediment-transport]
title = "泥沙输移"
videos = ["BV1xxxxxxxxx"]
```

然后：

```bash
uv run hydrolitagent topics build --json
uv run hydrolitagent topics build --dry-run --json   # 只计算，不写文件
uv run hydrolitagent topics build --topic flood-soil-sand --json
```

生成结果在 `topics/_generated/flood-soil-sand.md`，包含：论文主题页、已归类视频、
未归类视频、缺失引用与冲突报告。生成的页面**不要手改**，下一次构建会按哈希判断并提示。

## 边界

- 生成器只写 `topics/_generated/`，只删自己写过的文件；手改过的生成文件保留现场并报 `dirty`。
- 不写 `themes/`、`reading/`、`cards/`、`_registry.json`。
- 视频只做资料入口：不抽取 claim、不参与主题结论、不进入证据链。
- `mapping.toml` 是主题归属的唯一事实源；视频 frontmatter 的 `themes` 只是提示，冲突会报告。

## 退出码

| 码 | 含义 |
|---|---|
| 0 | 成功（允许有「未归类视频」这类提示） |
| 2 | 配置错误（mapping 缺失/非法、`--topic` 不存在）或生成文件被手改 |
| 3 | 生成成功但有断链（引用的 TH 页面尚未生成，先跑 `cards index`） |

## 与视频笔记的关系

视频先走 `video-notes` 生成并**人工确认后**导入 vault：

```bash
uv run --extra video-notes python -m hydrolitagent.literature.video_notes run BV1REx46NEc4
uv run --extra video-notes python -m hydrolitagent.literature.video_notes import BV1REx46NEc4 --into-vault
```

导入后的笔记在 `sources/videos/`，`topics build` 才能索引到。详细说明见
[视频笔记](video-notes.md)。