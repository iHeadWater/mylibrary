# 文献卡与主题卡

把**你自己 Zotero 里的**一篇论文变成一张可校验的**文献卡**，再把若干文献卡组织成持续演化的**主题卡**。

产出的是**长期可追溯**的知识资产（不同于公众号文章、播客这类当期内容）。
模型负责读论文、写内容；**代码负责身份核对、门禁、校验与安全写入**。

## 怎么用

**配一次**（见[前提与配置](../../getting-started/installation.md)），之后直接跟 agent 说人话就行：

> 「把《某某》这篇做成卡」 · 「这几篇都做一下」 · 「看看能聚出哪些主题」

agent 走的是这条链路：

```text
你的 Zotero 论文 → 输入记录 → 主体卡草稿 → 代码校验 → 若干卡 → 候选主题
                   paper-input   evidence-generate  evidence-validate  themes-run
```

也可以在仓库根目录运行命令。先把 `ABCD1234` 换成自己的 Zotero 父条目键，并保存输入文件。

```bash
uv run python scripts/paper_input.py --user-library --item-key ABCD1234 --output paper-input.json
```

检查 `paper-input.json` 中的 `status`。只有 `READY` 才继续。下面列出常用命令，请按需选择。`direct` 会调用模型，草稿路径要替换为上一步的实际输出。

```bash
uv run hydrolitagent cards evidence-generate --paper-input paper-input.json --ai-provider direct --json
uv run hydrolitagent cards evidence-validate --draft <草稿目录>/draft.json --paper-input paper-input.json --json
uv run hydrolitagent cards themes-run --json
uv run hydrolitagent cards themes-audit --json        # 只读：注册主题 vs 注册表外孤儿候选
uv run hydrolitagent cards themes-prune --json        # dry-run：只列出会被归档的孤儿
uv run hydrolitagent cards themes-prune --apply --json  # 归档孤儿到 themes/orphans/，只移动不删除
uv run hydrolitagent cards themes-merge --canonical TH-... --retire TH-... --reason "..." --json
uv run hydrolitagent cards ai-config --json          # 看模型选择与产物落点，不调模型
uv run hydrolitagent cards index --json              # 手动生成可读的阅读层（HOME / 卡片索引 / 主题阅读页）

# 任意能读文件、写 JSON 的 agent 也能制卡：先准备，再由 agent 写答案，最后收口
uv run hydrolitagent cards run prepare --paper-input paper-input.json --run-dir <运行目录> --json
uv run hydrolitagent cards run finalize --run-dir <运行目录> --paper-input paper-input.json --json

# 主题流程也一样分步：发现 → 每篇精读 → 回填 → 提交（不需要 key，不调用模型）
uv run hydrolitagent cards run prepare --theme --run-dir <运行目录> --json
uv run hydrolitagent cards run finalize --theme --run-dir <运行目录> --json

# 只读自查转换器、运行器与存储；不调模型、不读你的 PDF
uv run hydrolitagent cards doctor --json
```

完整清单：`uv run hydrolitagent cards --help`（当前 14 个子命令；`run` 含 `prepare` / `finalize` 两个阶段）。

**轻量快读卡**（非证据卡，适合快速过目、先了解行情）：

```bash
uv run hydrolitagent cards brief --paper-input paper-input.json --body quick.md --json
```

`--body` 是当前 agent 写的短正文（如 `## 一句话`、`## 行情坐标`），不要自带 H1/题录；题录与 YAML 属性由代码从 `paper-input` 读取并生成。产物是
`briefs/<条目Key>/brief.json` 与 `cards/<条目Key>/card_brief.md`，与证据卡 `card.md` 同目录并存。快读卡不做页码引用和证据校验，也不写 `PASS`；详见[在 Obsidian 里读产物](reading-in-obsidian.md)。

**阅读层自动刷新**：`evidence-validate` 校验通过（`PASS`）、`card-save` 保存成功、
`run finalize` 成功、主题流程走到 `COMPLETED`、以及 `themes-run` 成功
（`CANDIDATES_REFINED` / `NO_CANDIDATES`，含 `--migrate-only`）之后，平台会自动重建
`HOME.md` / `cards/` / `reading/themes/`；`--dry-run` 不刷新。默认刷新，不想刷新就加
`--no-index`；手动重建仍然用 `cards index`。结果 JSON 的 `reading_layer` 字段报出写入/未变
文件数、删除的旧页（`deleted`）、链接自检条数与错误；刷新失败只降级为 `ok:false`，不会让命令失败。
扫描到损坏的草稿或注册表时**不覆盖已有 HOME**，而是返回 `READING_LAYER_SCAN_DEGRADED`。

## 自查（不需要你的论文，也不需要模型）

仓库带一份合成示例，装完就能验证入口通了：

```bash
uv run python scripts/paper_validate.py \
  --draft hydrolitagent/cards/assets/examples/subject-card-validation/draft.json \
  --paper-input hydrolitagent/cards/assets/examples/subject-card-validation/paper-input.json \
  --report-dir outputs/validation-demo
```

返回 `status: PASS` 就说明入口可用。它只验证**代码**，**不代表**真实论文能生成。

## 前提与产物

**前提**：Zotero 里该论文**已附好可读的 PDF**；一个执行者可用 —— `direct`（直连 API，读 `DEEPSEEK_API_KEY`），
或会话内 agent（`in_session`，用 `cards run`，不需要 key）。默认路径是 **PDF→Markdown**（Python + PyMuPDF），
**不需要 Poppler**，macOS / Linux / Windows 行为一致。主题流程的 `in_session` 版本是
`cards run prepare|finalize --theme`（`themes-run --ai-provider in_session` 等价于先跑一次 `prepare`）。

**产物**：单篇草稿、主题池与精读记录都写在**产物根**（默认仓库 `outputs/`）下：
`outputs/zotero/`、`outputs/themes/`、`outputs/evidence-packs/`。
查主题从 `outputs/themes/index.md` 进 —— 那是给人看的总入口。

**在 Obsidian 里读**：跑一次 `cards index` 会生成一层阅读物 —— `outputs/HOME.md`、
`outputs/cards/INDEX.md`、阅读版卡片与 `outputs/reading/themes/`。把**产物根**当 vault 打开，
从 `HOME.md` 开始即可。机器原稿不动，细节见[在 Obsidian 里读产物](reading-in-obsidian.md)。

![阅读版卡片：属性、真实状态、正文与内嵌图](../../assets/screenshots/card-inline-figure.png){width=720}

## 边界

- **通过校验只表示确定性规则通过，不证明科研内容正确。**
- 正式主题必须**人工确认**；`themes-run` 只产出候选，不自动晋级。
- 平台**不下载** PDF；缺 PDF 先走[入库那条线](../paper-pipeline.md)。
- 程序**不会**自动提交或推送 Git —— **本地保存不等于已完成远端备份**。

## 相关

| 想看什么 | 去哪 |
|---|---|
| 开工前的公共前提与凭据 | [前提与配置](../../getting-started/installation.md) |
| 单篇：输入 / 草稿 / 校验 | [单篇论文输入](paper-input.md) · [主体卡草稿](subject-card-draft.md) · [主体卡校验](subject-card-validation.md) |
| 任意 agent 两阶段制卡 / 能力自查 | [两阶段制卡与自查](run-and-doctor.md) |
| 主题池 | [统一主题池](unified-theme-pool.md) |
| 在 Obsidian 里读产物（HOME / 卡片索引 / 主题阅读页） | [在 Obsidian 里读产物](reading-in-obsidian.md) |
| 模板 | [公共模板](templates.md) |
| 运行维护 | [运行维护](runtime-maintenance.md) |
| 技术实现（开发者向） | [项目级设计](../../development/platform/project-design.md) · [技术架构](../../development/platform/architecture.md) |
