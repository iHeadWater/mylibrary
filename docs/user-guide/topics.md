# 主题与素材（学习路线）

![AI Scientist 示例主题的素材索引页：论文主题页、已归类视频、资料与链接](../assets/screenshots/topics-index-ai-scientist.png){width=820}

把一个研究主题当成一条**学习路线**来维护：主题文件夹里放 `index.md`（人写的目标与顺序）、
`materials/`（本主题自有的文件），其余素材（视频、链接、已有 vault 笔记）只登记引用。
`topics build` 把所有来源汇总成一张素材索引页。

## 先选择主题库 {#vault}

先运行 `uv run hydrolitagent topics config show --json`。核对 `vault`、`confirmed` 和 `available`。已确认且可用时直接继续。已确认的目录失效时，先恢复挂载或库标记，程序不会改用其他目录。

首次需要保存长期选择时，指定已有的库根目录。只读查询和预演可以跳过选择。

```bash
uv run hydrolitagent topics config set-vault "/path/to/Obsidian" --json
uv run hydrolitagent topics config show --json
```

明确选用仓库本地输出目录时，把第一条命令换成 `uv run hydrolitagent topics config set-vault --local-outputs --json`。核对第二条命令返回的实际目录，尤其留意环境变量是否覆盖了选择。`topics config unset-vault` 只清除本机偏好。

选择库根，程序在下面追加 `topics/`。优先级从高到低如下。

1. 本次命令的 `--vault`，不更新偏好。
2. `HYDROLITAGENT_TOPICS_VAULT`，同名进程变量优于仓库 .env，相对路径从仓库根算起。
3. 当前系统用户的 `~/.config/hydrolitagent/topics.json`，同一用户的不同检出共用。保存绝对路径和是否有 .obsidian 标记，不写入共享索引。
4. 原有 `HYDROLITAGENT_LITERATURE_ROOT`、`HYDROLITAGENT_ROOT` 或自定义的文献根。
5. 随仓库提供的 outputs 和内置兜底均未确认。目录中已有文件也不会自动确认。

首次实际写入会在交互终端询问一次。可按编号选择本地 outputs 或从本机 Obsidian 注册表发现的库，也可输入已有目录。直接回车取消。已配置时显示位置，不重复问。list、show 和预演不保存。配置生效后，若断开挂载、库标记缺失或目录不可写，请先恢复目录或明确重新设置。可用性检查依据本机文件系统，无法证明云端已同步。

脚本和助手使用 `--json`。`config show` 返回当前目录、来源、可用性和候选路径。无交互终端、`--quiet` 或 JSON 模式下，未确认的写入会以退出码 2 返回 `VAULT_SELECTION_REQUIRED`。先由用户选定目录，保存并核对实际位置后再重试。请勿把未确认的默认位置自动传给 `--vault`。

本地网页采集、[Windows 本机主题查询](library-service.md#windows)和[备课候选查询](research-taste.md#sources)也会用这份主题库配置。更改选择不会搬动文件，也不改变论文、视频和图谱的产物根。跨库迁移先核查重名，复制主题源目录并核对内容，保留原件。在新库运行 `topics build --topic <slug>` 并验证 list 和 show。外部登记位置或引用需单独核对，避免覆盖目标库的注册表和生成目录。

## 快速开始

先用 `uv run hydrolitagent topics list --json` 查重。下面以新建 `flood-learn` 为例。已存在就跳过 `new`，从 `show` 确认位置。

```bash
uv run hydrolitagent topics new flood-learn --title "山洪学习路线"
uv run hydrolitagent topics show flood-learn --json
uv run hydrolitagent topics add flood-learn https://example.com/tutorial --title 教程
```

默认在 `topics/flood-learn/` 创建。要放到其他位置，在创建时给 `new` 加 `--path "学习/山洪"`，程序会登记相对路径。按手头的材料选择下面的命令。

```bash
uv run hydrolitagent topics add flood-learn ./讲义.pdf
uv run hydrolitagent topics add flood-learn ./周1.pdf --sub week1
uv run hydrolitagent topics add flood-learn sources/notes/清单.md --link
```

在 `show` 返回的目录打开 `index.md`，写下学习目标和阅读顺序。`new`、`add`、`remove` 默认自动重建当前主题。手动编辑正文后，重建并检查生成页。

```bash
uv run hydrolitagent topics build --topic flood-learn --json
uv run hydrolitagent topics show flood-learn --json
```

本次临时使用其他库时，给 `config show`、`list` 和后续每条命令都加同一个 `--vault "<库根>"`。视频笔记也要[导入同一个库](video-notes.md#import)。

## 科研品味训练

用 `uv run hydrolitagent taste start` 打开正式课，想看演示则加 `--case case-001`。内置练习不访问主题库。备课时可用 `taste sources` 只读查询主题已登记的卡片引用，不读取卡片正文。步骤和复习方法见[科研品味训练](research-taste.md)。

## 素材怎么放

规则只有一条：**有稳定身份或已有落点的素材只存引用；只有本地自有文件落盘。**

| 素材 | 命令 | 落在哪 |
|---|---|---|
| 本地自有文件（pdf/ppt/图片/自己写的笔记） | `add <文件>` | 复制到 `materials/`（`--sub` 建子目录；`--dest` 指定其他目录） |
| 已在 vault 里的文件 | `add <路径> --link` | 不搬，写 `refs.toml` |
| 网页 / DOI / 数据集页 | `add <url>` | 写 `refs.toml` |
| YouTube 单条视频 | `add <YouTube 链接>` | 已入库时按视频 ID 引用，未入库时只记录可点击的短链。导入完整笔记后再次添加可升级原样保留的占位链接。 |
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
    _generated/
      <slug>.md               # 单主题素材索引（可删可重建）
      _topics.md              # 全部主题的位置目录（自动生成，人读）
      _topics.json            # 全部主题的位置清单（自动生成，机器读）
      .topics-layer.json      # 生成清单（记录本工具写过的文件与哈希）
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

## 找主题与位置记录

位置有两层：**事实源**是 vault 里的主题目录（默认 `topics/<slug>/`；放在 vault 其他
目录的主题登记在 `topics/_registry.toml`），**完整索引**是 `topics/_generated/_topics.md`
与 `_topics.json`。索引是派生记录，可随时重建；删了 `_generated/` 也不会丢位置。

```bash
uv run hydrolitagent topics list             # 人读：首行 VAULT 绝对路径；行内 slug / 相对位置 / 标题
uv run hydrolitagent topics list --json      # 机读：含当前机器解析出的绝对路径
uv run hydrolitagent topics show flood-learn # 目录、入口、映射、引用、素材、生成页
uv run hydrolitagent topics show flood-learn --json
```

### 按关键词找主题

`topics search` 用主题标题、slug、子题标题、`index.md` 的路线标题和 `refs.toml` 的素材标题做确定性匹配，返回候选、命中字段和匹配依据；它不生成或修改任何文件，也不依赖已生成的位置索引：

```bash
uv run hydrolitagent topics search "山洪 预警"
uv run hydrolitagent topics search "CUDA" --json --limit 5
```

默认最多返回 3 条，`--limit` 可设为 1–50；可以用 `--vault` 只在本次查询中指定另一个主题库。网页笔记预览也会用这个查询给候选主题。

**第一次什么时候落盘？** 位置索引由 `topics build` 写入：对已有 vault 实现后跑一次
`topics build` 会一次性补建全部现有主题；日常 `topics new` / `add` / `remove` 默认会
顺带 build，所以新建或改动主题时自动更新。之后每次 build 幂等，内容没变报
`unchanged`，`--topic` 只筛生成页、清单仍覆盖全部主题。

`search` / `list` / `show` 是只读查询，**不会**创建或修改任何文件；索引尚未生成时它们仍从目录 +
注册表实时解析，并提示运行 `topics build`（JSON 的 `catalog_exists` 为 `false`）。
`topics build --dry-run` 只计算不写盘。

`build --topic <slug>` 只渲染选中的生成页，但清单仍覆盖全部主题；尚未生成的生成页在
`_topics.md` 里显示「素材索引：尚未生成」，下次全量 `build` 补齐链接。

手工移动主题目录后：移回 `topics/<slug>/`，或把新位置写进 `topics/_registry.toml`；
`topics list` 会对失效的登记路径报 `REGISTRY_PATH_MISSING`。

## 存储与隐私

- **存在哪：** 清单只写进 `<vault>/topics/_generated/_topics.json` 与 `_topics.md`，
  原子写入并登记在 `.topics-layer.json`；随 vault 同步、备份、拷贝。不建数据库，也不在
  本机另存一份缓存。
- **存什么：** 只存 `slug`、标题、vault 相对路径、是否登记位置，以及 `mapping` /
  `index` / `generated` 的相对路径。**不存**绝对路径、盘符、用户名、主机名、时间戳、
  素材内容或视频 URL。
- **不进仓库：** 仓库根的 `.gitignore` 已忽略 `/topics/`（默认产物根 `outputs/`、`papers/`、
  个人 `.env` 也本来就被忽略）；测试与文档只用临时目录和占位符，不写任何人的真实路径。
- **隐私边界 = vault 边界：** 索引只含 vault 里本来就有的主题名与位置；能读 vault 的人
  本来就能扫描出同样信息。共享 vault 的协作者能看到索引（与主题正文同级）；需要完全
  私密就用不共享的 vault。候选发现只查本机注册表和目录标记，不联网、不上报，也不内置遥测。
- **权限与加密：** 访问控制沿用 Google Drive / OneDrive 与操作系统对 vault 的权限；工具
  不额外改权限、不加密索引。要防云盘或协作者读取，请使用加密 vault 或系统全盘加密。
- **共享清单不存绝对路径：** 人类 `topics list` 首行会打印 `VAULT` 绝对路径；
  `topics list --json` / `show` 输出里的 `vault`、`path` 也是当前机器解析出的绝对路径，
  方便本机调用，不会写回共享索引；分享终端输出前请留意。
- **每个人各自一套：** vault 根按上面的选择顺序决定；每个 vault 自带注册表与清单。同一个 vault
  多人/多机使用时清单字节一致（只存相对路径），不同 vault 互不串。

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

生成页头部还会链接到全量主题目录 `_topics.md`；`_topics.md` 再链回每个主题的 `index.md`
与生成页，方便在 Obsidian 里互相跳转。`_topics.md` / `_topics.json` 同样**不要手改**，
手改会按 `dirty` 报出、退出码 2。

## 边界

- 生成器只写 `topics/_generated/`；`new/add/remove` 只写主题目录与注册表，不碰
  `themes/`、`reading/`、`cards/`。
- 位置索引是派生记录，不引入数据库；`list` / `show` 只读，不写盘、不自动补建。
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

先生成[视频笔记](video-notes.md)，查看 `note.md` 并预演导入。若主题库和文献产物根不同，两次 `video import` 都要加同一个 `--vault "<库根>"`。

```bash
uv run --locked --extra video-notes hydrolitagent video run BV1REx46NEc4
uv run --locked --extra video-notes hydrolitagent video import BV1REx46NEc4
```

确认目标与内容无误，再写入 `sources/videos/` 并登记到已存在的主题。

```bash
uv run --locked --extra video-notes hydrolitagent video import BV1REx46NEc4 --into-vault
uv run hydrolitagent topics add flood-learn BV1REx46NEc4
uv run hydrolitagent topics show flood-learn --json
```

若要从多台设备访问同一份主题库，见[共享主题查询](library-service.md)和[审批归档与迁移](library-archive.md)。
