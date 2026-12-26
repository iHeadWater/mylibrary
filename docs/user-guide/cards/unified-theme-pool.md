# 统一文献池与主题池

**一个研究问题 = 一个长期主题。** 文献增加时已有主题持续演化，而不是每批新文献各生成一套。

候选主题可以**自动**补充、修正、合并、拆分；**正式主题不自动覆盖**；人**不**逐卡、逐次审批。

![本次运行：主题池只读审计与候选 dry-run 预览](../../assets/screenshots/features/04-themes-terminal.png){width=820}

![主题阅读页示例](../../assets/screenshots/theme-page.png){width=820}

## 怎么用

跟 agent 说「看看能聚出哪些主题」或「主题池现在什么样」。自己敲的话：

```bash
uv run hydrolitagent cards themes-run --json                 # 生成 / 更新候选主题
uv run hydrolitagent cards themes-run --dry-run --json       # 只预览：不扫 Zotero、不写文件、不调模型
uv run hydrolitagent cards themes-run --migrate-only --json  # 只把已有旧成果接进统一池
```

**阅读入口是 `themes/index.md`** —— 当前候选、历史主题与版本都在那里。进入某个主题后，
日常主要看精读回填的 `revised.md`，不必从文件夹猜最新版。

### 在会话里分步跑（`in_session`，不需要 key）

`themes-run --ai-provider direct` 一次跑完三步；`in_session` 不能由平台调用，所以同样的三步
被写成文件，由当前 agent 逐步回答。**整个过程不调用模型。**

```text
<运行目录>/
  state.json          当前步骤、步骤清单、已完成步骤、变更计划
  request.json        本步的可序列化请求（材料都在里面；精读步另给 paper.md / figures/）
  output.schema.json  本步必须遵守的 JSON Schema
  README.md           给 agent 的最短说明
  response.json       agent 写入的答案；收口通过后归档到 responses/<步骤>.json
```

```bash
uv run hydrolitagent cards run prepare --theme --run-dir <运行目录> --json
# agent 读 request.json（必要时还有 paper.md），写 <运行目录>/response.json
uv run hydrolitagent cards run finalize --theme --run-dir <运行目录> --json
```

三种步骤，顺序固定：

| 步骤 | agent 读什么 | 必须产出 |
|---|---|---|
| `theme_discovery` | `request.json` 的输入材料：来源粗卡、既有主题、可复用精读 | `problem_clusters_markdown` + `actions` |
| `focused_reading` | 本目录的 `paper.md` 与 `figures/` | 逐字引文 + `reading_receipt`（回显 `markdown_sha256` 与全部 canary） |
| `theme_refinement` | `request.json` 的精读结果 | `revised_markdown` |

`finalize` 通过后返回 `status: NEXT_STEP_READY` 并把下一步的 `request.json` 写进**同一个目录**；
全部完成时提交主题池，返回 `status: COMPLETED` 与候选清单。校验失败返回 `status: FAILED`，
**保留 `response.json`、不推进**。每步都带 `step` / `step_index` / `remaining_steps` / `next_action`。

**自动刷新阅读层**：只有走到 `COMPLETED`（主题池已提交）时，`finalize --theme` 才会重建
`HOME.md` / `cards/` / `reading/themes/`，避免每推进一步都全量扫一遍产物根；中间步骤
（`NEXT_STEP_READY`）不生成阅读层。`themes-run` 成功返回 `CANDIDATES_REFINED` 或 `NO_CANDIDATES`
时也会刷新，包括 `--migrate-only`。`--dry-run` 不刷新。结果 JSON 的 `reading_layer` 字段与
单篇路径相同，失败只降级为 `ok:false`、不会让命令失败。加 `--no-index` 可跳过。

细节：重复 `finalize` 同一份答案不会重复提交；重跑 `prepare` 会接着**当前未完成**的步骤；
`response.json` 收口后归档到 `responses/`，下一步要重新写一份。`themes-run --ai-provider in_session`
等价于只跑一次 `prepare`：输出 `AWAITING_SESSION_OUTPUT` 并提示用 `run prepare|finalize` 继续。

## 产物长什么样

```text
outputs/
  zotero/<文库>-<ID>-<条目Key>/drafts/   单篇主体卡草稿与校验记录
  themes/                               主题池（paths.themes_dir）
    index.md                            给人看的总入口：当前候选、历史主题与版本链接
    _registry.json                      稳定编号、当前版本、历史版本、合并/拆分关系
    candidates/TH-编号/versions/CHANGE-编号/
      initial.md / revised.md           初版与精读回填结果
      plan.json / manifest.json         变更类型、理由、父主题与来源引用
    changes/CHANGE-编号/                 一次处理的输入、规划与提交记录
  evidence-packs/…/readings/            独立保存的精读结果（主题只引用，不复制）
  HOME.md                               阅读层入口（cards index 生成，可重建）
  cards/                                阅读版卡片与索引（生成物）
  reading/themes/                       主题阅读页（生成物，来源链接按当前布局重算）
```

三棵产物树统一落在产物根 `outputs/` 下（`configs/paths.toml` 的 `[literature] root`）。
临时输入与运行目录（`paper-input.json`、`cards run` 的 `--run-dir`）放在 `.runtime/`，不属于产物。

> **怎么看产出**：机器产物（`themes/` 下的版本文件）不保证互链。日常不用手动跑索引：
> `cards run finalize`（单篇或主题走到 `COMPLETED`）与 `themes-run` 成功后会自动刷新阅读层；
> 首次打开 vault、或想手动重建时才跑 `uv run hydrolitagent cards index`，它会在产物根
> （默认 `outputs/`）生成 `HOME.md`、`cards/INDEX.md`、阅读版卡片与 `reading/themes/`。
> 主题阅读页的「粗卡 / 定向精读」链接由生成器按**当前布局**重算（历史版本里的旧链接保持原样）。
> 用 **Obsidian** 把**产物根**当 vault 打开，从 `HOME.md` 开始即可；链接是标准 Markdown
> 相对链接，不是 `[[双向链接]]`。细节见[在 Obsidian 里读产物](reading-in-obsidian.md)。
>
> 另一件**尚未实现**的事：让平台受控地搜索 / 写入你的 Obsidian（Vault 接入选型见
> [项目级设计](../../development/platform/project-design.md)）。两件事别混。

## 审计与清理

`candidates/` 目录里可能出现**没走完提交**的孤儿版本（运行中断、并发写入或旧批次遗留）。
**注册表才是事实源**：`themes/index.md` 与 `_registry.json` 里没有的主题，不是当前主题。

```bash
uv run hydrolitagent cards themes-audit --json              # 只读：注册主题 vs 孤儿目录，附证据集重复组
uv run hydrolitagent cards themes-prune --json              # dry-run：只列出会被归档的孤儿
uv run hydrolitagent cards themes-prune --apply --json      # 移到 themes/orphans/<CHANGE>/，只移动不删除
uv run hydrolitagent cards themes-merge --canonical TH-... --retire TH-... --reason "..." --json
```

- `themes-audit` 按注册表 `current` / `history` 引用的**版本目录**判断孤儿，不按主题编号前缀猜。
- `themes-prune` 默认不移动；`--apply` 只归档孤儿，写 `manifest.json` 可追溯，不删任何文件。
- `themes-merge` 只处理注册表内的主题，且要求待退役主题与 canonical 的**证据集完全相同**；
  通过 `theme_pool.commit()` 原子提交，幂等重跑返回 `NO_CHANGE_NEEDED`。

## 边界

- **正式主题不能被自动改写**：候选必须**由人确认**才能转正式；`themes-run` 只产出候选，**不自动晋级**。
  专用确认入口**尚未实现** —— 现在没有把候选转正式的命令，别去找它、也别手改注册表来「模拟确认」。
- **不要手改**索引或注册表 —— 手改会被判为冲突，程序**保留现场而不覆盖**。
- 目录里出现半成品**不代表**它已成为当前主题。
- **精读适用时复用**：换批次**不构成**重读同一篇论文的理由。
- 定向精读读的是 Python 转换的 `paper.md`，不是 PDF；运行器由配置与注册表决定，
  不绑定某一个 CLI。模型必须回显 Markdown 摘要和全部 canary，并给出可核对的逐字引文。
- **覆盖率不足的精读会先退回补证**：`theme_pipeline.max_repairs`（默认 3 次）内，程序把缺的
  页与现状交回同一模型补充；仍然不足才拒绝，**门槛不会因此降低**，也绝不降级成主题证据。
  调用没有返回可用结果（截断、断线）另算 2 次重试，不占这个额度。
- **篇数不够的候选不硬凑**：候选不足 `theme_pipeline.min_sources_per_theme`（默认 3 篇）就不建主题，
  也不判整轮失败 —— 它被记进本次变更目录的 `unclustered.md`（「未构成主题」），其余主题照常推进。
  两篇文献只构成一次对比，不是综合；一个主题的论证至少要有三条独立证据。
- **主题必须是一个能回答的问题，不是一个领域**：候选正文的前 400 字要用一句问句写明它要回答什么；
  主题名不超过 30 字、不用冒号堆副标题。只能拼出"某个领域的几种做法"时，不建主题，
  写进问题簇说明。
- **主题页是可读的文章，不是检查表**：开头先给"读者入口"三步——用日常语言说清现象（不许出现
  `RF`/`SF`/`级联`/`口径` 这类词）、给一个带数字的具体例子、一句话结论加一句话最大不确定；
  术语第一次出现时解释一句；然后按争论分节，引用一段最多 3 处；
  「与初版相比的修订」「原文/推理/不确定性归属」这些审计内容落在同目录的 `revised.audit.md`，
  阅读页在文末给链接。正文出现 `evidence_id`、`EV-` 编号之类的字样会被程序判为不合格并退回重写。
- 精读通过只证明**输出与 Markdown 接地**，不证明科学正确。
- 主题只**引用**证据包，不复制论文或粗卡。
- **同一篇有多份已验证草稿时按时间取胜**：重新生成一张卡会在 `drafts/` 下留下新目录，
  旧的仍然有效。主题收集按「最近校验通过」选一份，并在报告里记
  `DUPLICATE_SOURCE_SUPERSEDED`（`kept` / `dropped`）；两份草稿校验时间相同则仍报
  `THEME_DUPLICATE_SOURCE` 停跑，那种情况确实无法判断。想彻底清掉旧草稿，把它移出
  `drafts/` 即可（例如移到同级的 `superseded-drafts/`），扫描不会读到。
- 输入指纹变化只说明「有新输入」，**不限制**跨批次关联。
- 当前面向**小样本**文献库；**大规模上下文的检索/压缩尚未实现**。

## 相关

[公共模板](templates.md) · [运行维护](runtime-maintenance.md)
