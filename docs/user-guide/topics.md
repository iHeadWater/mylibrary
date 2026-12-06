# 主题与素材（学习路线）

![自动生成的主题素材索引页：论文主题页链接、已归类与未归类视频](../assets/screenshots/topics-index.png){width=820}

把一个研究主题当成一条**学习路线**来维护：主题文件夹里放 `index.md`（人写的目标与顺序）、
`materials/`（本主题自有的文件），其余素材（视频、链接、已有 vault 笔记）只登记引用。
`topics build` 把所有来源汇总成一张素材索引页。

## 快速开始

```bash
# 1. 新建主题（默认 topics/<slug>/）
uv run hydrolitagent topics new flood-learn --title "山洪学习路线"

# 放到 vault 里其他目录（会登记到 topics/_registry.toml）
uv run hydrolitagent topics new flood-learn --title "山洪学习路线" --path "学习/山洪"

# 2. 加素材
uv run hydrolitagent topics add flood-learn ./讲义.pdf            # 复制进 materials/
uv run hydrolitagent topics add flood-learn ./周1.pdf --sub week1 # 放进 materials/week1/
uv run hydrolitagent topics add flood-learn https://example.com/tutorial --title 教程
uv run hydrolitagent topics add flood-learn BV1REx46NEc4          # 需先生成视频笔记
uv run hydrolitagent topics add flood-learn sources/notes/清单.md --link

# 3. 重建索引（new/add/remove 默认会重建当前主题）
uv run hydrolitagent topics build --json
```

然后在 Obsidian 里打开主题文件夹：`index.md` 是学习路线，`materials/` 里是素材本体，
`index.md` 里有链接跳到自动生成的素材索引。

## 素材怎么放

规则只有一条：**有稳定身份或已有落点的素材只存引用；只有本地自有文件落盘。**

| 素材 | 命令 | 落在哪 |
|---|---|---|
| 本地自有文件（pdf/ppt/图片/自己写的笔记） | `add <文件>` | 复制到 `materials/`（`--sub` 建子目录；`--dest` 指定其他目录） |
| 已在 vault 里的文件 | `add <路径> --link` | 不搬，写 `refs.toml` |
| 网页 / DOI / 数据集页 | `add <url>` | 写 `refs.toml` |
| B 站视频 / 本地视频笔记 | `add <BV号或笔记名>` | 写 `refs.toml`；笔记本身仍在 `sources/videos/` |
| 论文 | `mapping.toml` 的 `themes`；单篇用卡片页路径 `--link` | 不复制 |
| 本地视频原始文件 | 先 `video-notes run/import`，再 `add <笔记名>` | 原始 mp4 不留在主题里 |

- `--move`：移动而不是复制（不支持符号链接）；`--link`：不搬文件、只登记（源必须在 vault 内）。
- `--dest`：相对主题目录（也可写 vault 内的绝对路径）；落在 `materials/` 树内按位置索引，
  树外会自动写引用。`--dest` / `--link` / `--move` 只对本地文件有效。
- 重复 `add` 同一素材是幂等的，返回 `unchanged`。

## 目录契约

```text
<产物根>/
  topics/
    _registry.toml            # 只登记不在 topics/<slug>/ 的主题
    _generated/<slug>.md      # 自动索引（可删可重建）
    flood-learn/              # 默认位置，无需登记
      index.md                # 人写：目标、路线、阅读顺序
      mapping.toml            # 人写：论文主题页 / 视频 / 子题
      refs.toml               # topics add 维护：链接与 vault 内路径
      materials/              # 本主题自有文件；一级子目录 = 分组
  学习/山洪/                   # 任意位置，由注册表登记
    index.md  mapping.toml  refs.toml  materials/
```

`mapping.toml` 保持原样（`topic` / `title` / `themes` / `videos` / `subtopics`）。新增两类输入：

- `refs.toml`：`topics add` 维护，可手改，下次写入会规范化。

  ```toml
  [[ref]]
  kind = "file"        # file | link | video
  value = "sources/notes/reading-list.md"
  title = ""           # 可选显示名
  sub = ""             # 可选，对应 mapping.toml 的子题 slug
  ```

- `materials/`：按位置自动索引，不需要写清单。隐藏文件、符号链接和 Windows junction
  会被跳过。

`_registry.toml` 由 `topics new --path` 维护；它被重写时会规范化格式（注释不保留）。
`refs.toml` 里的 `file` 路径必须是 vault 相对路径，不能包含 `..`。

## 移出素材

```bash
uv run hydrolitagent topics remove flood-learn 讲义.pdf
```

- `materials/` 里的文件会移到 `<产物根>/.trash/<slug>/`，可以从 Obsidian 回收站找回。
- `refs.toml` 里的条目直接删除；同名文件/引用歧义时会报错。
- `--dry-run` 只打印计划，不改任何文件。

## 生成页

`topics/_generated/<slug>.md` 包含：论文主题页、视频、资料（`materials/` 按一级子目录分组，
再加 `refs.toml` 的 file 引用）、链接、未归类视频与报告。生成页**不要手改**，下一次构建会按
哈希判断并提示。

## 边界

- 生成器只写 `topics/_generated/`；`new/add/remove` 只写主题目录与注册表，不碰
  `themes/`、`reading/`、`cards/`。
- `mapping.toml` 仍是论文主题页与视频归属的唯一事实源；`refs.toml` 只存引用。
- 视频只做资料入口：不抽取 claim、不参与主题结论、不进入证据链。
- `mapping.toml` 里 `videos` 的三种写法（BV 号、笔记名、本地视频目录名）继续有效。

## 退出码

| 码 | 含义 |
|---|---|
| 0 | 成功（允许有「未归类视频」「缺失引用」这类提示） |
| 2 | 配置/参数错误（mapping、注册表、refs 非法，主题已存在，越界路径）或生成文件被手改 |
| 3 | 生成成功但有断链（引用的 TH 页面尚未生成，先跑 `cards index`） |

## 与视频笔记的关系

视频先走 `video-notes` 生成并**人工确认后**导入 vault：

```bash
uv run --extra video-notes python -m hydrolitagent.literature.video_notes run BV1REx46NEc4
uv run --extra video-notes python -m hydrolitagent.literature.video_notes import BV1REx46NEc4 --into-vault
uv run hydrolitagent topics add flood-learn BV1REx46NEc4
```

导入后的笔记在 `sources/videos/`，`topics build` 才能索引到。详细说明见
[视频笔记](video-notes.md)。
