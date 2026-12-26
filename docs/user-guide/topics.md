# 主题与素材（学习路线）

![AI Scientist 示例主题的素材索引页：论文主题页、已归类视频、资料与链接](../assets/screenshots/topics-index-ai-scientist.png){width=820}

把一个研究主题当成一条**学习路线**来维护：主题文件夹里放 `index.md`（人写的目标与顺序）、
`materials/`（本主题自有的文件），其余素材（视频、链接、已有 vault 笔记）只登记引用。
`topics build` 把所有来源汇总成一张素材索引页。

## 先选择主题库

```bash
uv run hydrolitagent topics config show --json
uv run hydrolitagent topics config set-vault "/path/to/Obsidian"
# 首次明确选择本地 outputs 可改用 topics config set-vault --local-outputs
# 清除本机选择用 topics config unset-vault，主题文件仍保留
```

选择库根，程序在下面追加 `topics/`。优先级从高到低如下。

1. 本次命令的 `--vault`，不更新偏好。
2. `HYDROLITAGENT_TOPICS_VAULT`，同名进程变量优于仓库 .env，相对路径从仓库根算起。
3. 当前系统用户的 `~/.config/hydrolitagent/topics.json`，同一用户的不同检出共用。保存绝对路径和是否有 .obsidian 标记，不写入共享索引。
4. 原有 `HYDROLITAGENT_LITERATURE_ROOT`、`HYDROLITAGENT_ROOT` 或自定义的文献根。
5. 随仓库提供的 outputs 和内置兜底均未确认。目录中已有文件也不会自动确认。

首次实际写入会在交互终端询问一次。可按编号选择本地 outputs 或从本机 Obsidian 注册表发现的库，也可输入已有目录。直接回车取消。已配置时显示位置，不重复问。list、show 和预演不保存。配置生效后，若断开挂载、库标记缺失或目录不可写，请先恢复目录或明确重新设置。可用性检查依据本机文件系统，无法证明云端已同步。

脚本和 Agent 使用 `--json`。config show 输出 vault、source、confirmed、available、issue 及未确认时的候选路径，其他命令在 vault_status 中返回状态。无交互终端、--quiet 或 JSON 模式的未确认写入会退出 2，错误码为 `VAULT_SELECTION_REQUIRED`。由调用方询问、保存后重试。既有脚本若沿用仓库兜底，请先明确选择，或每次传 `--vault` 指向现有目录。

设置只影响 topics 系列命令，不迁移文件，也不改动论文、视频和图谱的产物根。跨库迁移先核查重名，复制主题源目录并核对内容，保留原件。在新库运行 `topics build --topic <slug>` 并验证 list 和 show。外部登记位置或引用需单独核对，避免覆盖目标库的注册表和生成目录。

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

# 4. 查主题位置（只读，不写盘；索引未生成也能用）
uv run hydrolitagent topics list
uv run hydrolitagent topics show flood-learn
```

然后在 Obsidian 里打开主题文件夹：`index.md` 是学习路线，`materials/` 里是素材本体，
`index.md` 里有链接跳到自动生成的素材索引。

如果主题要放在另一个 Obsidian vault 里，除 `topics config` 外，给 `topics` 各命令传
`--vault <vault 根>`。注册表、生成页、
视频笔记扫描与只读查询都跟着这个 vault 走；视频笔记也要导入同一个 vault
（`video_notes import ... --vault <vault 根>`）。

## 科研品味训练

在 mylibrary 助手里说「开始一轮 taste 训练」，就能用 AI for Science 论文练习提出可检验的问题或设计关键实验。
仓库内置一节已核对公开全文的正式课和一节演示课。每轮先做一个判断，再看原文证据和小算例，最后做一道迁移题。
新手可以要一个小提示。已经有自己的想法时，可以直接说「我有想法了，先别问我细节」以结束本轮。
如果客户端没有自动加载授课指引，请让助手先打开仓库里的 `skills/research-taste/SKILL.md`。

在仓库根目录也可以用命令查看各阶段的材料。

```bash
uv run hydrolitagent taste start                       # 正式课 case-002
uv run hydrolitagent taste start --case case-001       # 已展示答案的演示课
uv run hydrolitagent taste validate --case case-001    # 检查课包结构
```

Windows 上若命令入口报 `Failed to canonicalize script path`，可用同一个 CLI 的 Python 入口。

```powershell
uv run --no-sync python -c "from hydrolitagent.cli import main; main()" taste start
```

同样可将 `start` 换成 `step`、`validate` 或 `sources` 并带上相应参数。若 uv 报缓存目录写入失败，在 `uv run` 后加 `--no-cache`。

`start` 返回当前材料和 `state`。继续时把 `state` 对象的 JSON 交给
`uv run hydrolitagent taste step --state - --event <事件>` 的标准输入。
首题可以用 `hint`、`answered` 或 `skip`，看完首题解释后用 `next` 进入迁移。
训练需要自然语言反馈时，由助手依据用户的理由和本阶段证据来讲解。
会话状态只在这一轮使用，回答文本留在对话。想复习时请助手生成复习单，下次对话时带回来。
如果已经看过内置题，可以请助手换一道标明「教学假设」或「复习变式」的问题。换一篇论文开正式课需要先核对其公开全文并备课。

备课时可用 `uv run hydrolitagent taste sources --vault <vault 根> --topic cs-conference-papers`
只读查询主题登记的论文候选。候选还需核对公开全文中的原文位置、实验数据和适用边界，才可以做成正式课。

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

视频先走 `video-notes` 生成并**人工确认后**导入 vault：

```bash
uv run --extra video-notes python -m hydrolitagent.literature.video_notes run BV1REx46NEc4
uv run --extra video-notes python -m hydrolitagent.literature.video_notes import BV1REx46NEc4 --into-vault
uv run hydrolitagent topics add flood-learn BV1REx46NEc4
```

导入后的笔记在 `sources/videos/`，`topics build` 才能索引到。详细说明见
[视频笔记](video-notes.md)。
