# 在 Obsidian 里读产物

产物根（默认 `outputs/`）里除了机器原稿，还有一层**给人读的生成物**。用 Obsidian 把产物根
当 vault 打开，从 `HOME.md` 出发就能点到当前文献卡、来源、图、相关主题与定向精读。

```bash
uv run hydrolitagent cards index          # 首次打开或手动重建时生成/更新阅读层
uv run hydrolitagent cards index --json   # 机器可读报告（含断链自检）
```

**日常不用手动跑**：`evidence-validate` 校验通过（`PASS`）、`card-save` 保存成功、
`cards run finalize` 成功（主题流程要走到 `COMPLETED`）与 `themes-run` 成功之后，平台会
自动刷新同一层阅读物；`--no-index` 可关掉。手动跑 `cards index` 的场合是：
第一次把产物根当 vault 打开、清理过产物、或想强制重建。阅读层永远可以从机器原稿重建。

## 打开步骤（照做即可）

1. 首次打开时先在仓库根跑一次 `uv run hydrolitagent cards index`（之后由
   evidence-validate / card-save / finalize / themes-run 自动维护；也可以随时手动重建）。
2. 打开 Obsidian → **Open folder as vault**（打开文件夹作为仓库）。
3. 选择**产物根**本身 —— 默认是仓库下的 `outputs/`，**不是**仓库根，也不要点进 `outputs/zotero/`。
4. 在文件列表最外层打开 `HOME.md`；需要的话在设置里把它设为起始页。
5. 点任一张卡片，底部有「来源 / 相关主题 / 定向精读 / 图」。

## 生成物长什么样

```text
<产物根>/
  HOME.md                              阅读入口：怎么读、卡片列表、主题列表
  cards/INDEX.md                       证据卡一行一条（只列当前选中的草稿）+ 快读卡清单
  cards/<条目Key>/card.md              阅读版卡片（YAML 头 + 状态 + 正文 + 来源/主题/精读/图）
  cards/<条目Key>/card_brief.md        快读卡（YAML 头 + 非证据卡说明 + 正文 + 来源）；轻量、不校验
  cards/<条目Key>/figures/*.png        从转换缓存复制的论文插图
  briefs/<条目Key>/brief.json          快读卡机器记录（paper-input 题录快照 + 正文字节 +
                                       哈希）；不参与证据卡哈希链
  reading/themes/<主题编号>.md          当前主题版本的阅读页（来源链接已按新布局重算）
  .reading-layer.json                  生成清单：本层写过哪些文件（用于清理旧页）
  zotero/ themes/ evidence-packs/      机器原稿：**不改**
```

`cards index` **只写**上面标为阅读层的路径。`zotero/`、`themes/`、`evidence-packs/` 和
`themes/_registry.json` 属于哈希链，生成器只读不写；主题页里历史版本的「粗卡」链接保持原样。

重建时只删除清单里记录过、这次不再生成的文件（已删除的草稿、已退休的主题）。你在 `cards/`
或 `reading/` 下自己放的笔记不在清单里，不会被删。

## 现在的卡片长什么样

下面几张图是把产物根当 vault 打开后的 Obsidian 截图（阅读视图；左侧边栏已收起），产物是 `cards/82K3JP4F`、`cards/E7ZTFJZJ` 与主题 `TH-877103b1db3d0e741b1577ae`。

**卡片顶部**：属性、按 `validation.json` 写的真实状态（`PASS` / `REJECTED`）、标题与正文开头。

![卡片顶部](../../assets/screenshots/card-top.png){width=760}

**图在正文里**：正文提到「（图 1）」时，图片出现在**那一段后面**（列表项内自动缩进），图注紧随其下；页尾不再堆图。

![图内联在首次提及处](../../assets/screenshots/card-inline-figure.png){width=760}

**主题阅读页**：`reading/themes/<主题编号>.md`，来源链接按当前布局重新计算。

![主题阅读页](../../assets/screenshots/theme-page.png){width=760}

**阅读层首页**：`HOME.md` 一篇卡一行，点进去就是卡片；全部卡片另见 `cards/INDEX.md`（每篇只列当前选中的一份草稿，并写明选择依据）。

![阅读层首页](../../assets/screenshots/reading-layer-home.png){width=760}

**关系图谱**：Obsidian 自带的关系图谱，画的就是这一层生成的链接 —— 蓝点是文献卡，绿点是定向精读页，橙点是主题页（`reading/themes/`），深灰点是主题候选版本与综述这类附属页；`HOME`、`INDEX` 是度数最高的两个枢纽。

![阅读层的关系图谱：卡片、主题与精读页的链接网络](../../assets/screenshots/obsidian-graph.png){width=760}

**裸尖括号会被转义**：正文里的 `<CLASS>`、`<METHOD>` 这类模型写的占位符，在阅读层
写成 `&lt;CLASS&gt;`。原因是 Obsidian 的 **Live Preview** 会把未知的未闭合 HTML 标签
当成 HTML 块的开头，从此整段不再按 Markdown 渲染；阅读视图（Reading view）更宽容，
所以同一个文件看起来「忽有忽无」。转义只发生在生成的阅读层，机器原稿保持原文。代码块、
公式、行内代码和链接目标里的尖括号不受影响。

## 阅读层是生成物

- 可以随时删掉 `HOME.md`、`cards/`、`reading/` 重新生成；不要手工编辑，下一次生成会覆盖。
- 生成是**幂等**的：内容没变就不重写，报告里的 `unchanged` 会列出来。
- 生成器写完会**自检所有相对链接**；有断链时退出码为 `3` 并在报告里列出文件与目标。
- 链接是**标准 Markdown 相对链接**，不是 `[[双向链接]]`。Obsidian 能跟随，其他 Markdown
  阅读器也能跟随。

## 卡片状态怎么读

卡片顶部状态行与 YAML 头都取自该草稿**最新一份** `validation.json`：

| 显示 | 含义 |
|---|---|
| `PASS` | 确定性规则通过；**不证明**科学内容正确 |
| `FAIL` | 最近一次校验未通过；错误在机器原稿的 `validation.json` 里 |
| `未校验` | 还没有校验记录 |

`production_eligible` 与 `scientific_correctness_verified` 原样保留，不要把它们读成「已发表」。
同一论文存在多份草稿时，阅读层优先选**最新一份 `PASS` 且 `reading_verified=true`** 的草稿；
没有这样的草稿才退回最新创建的一份。`cards/INDEX.md` 的「选择依据」列写明用了哪条规则。

## 外部产物根

产物根由 `configs/paths.toml` 的 `[literature] root` 决定，可用环境变量
`HYDROLITAGENT_ROOT`（graph 与文献产物共用）或 `HYDROLITAGENT_LITERATURE_ROOT`
（只改文献产物）覆盖。指向仓库之外时配置里要显式写 `external = true`。
阅读层跟着产物根走：

```bash
uv run hydrolitagent cards index --root /path/to/outputs
```

插图来自转换缓存（默认仓库根 `.runtime/papers/`）。缓存放在别处时用 `--runtime-dir` 指过去；
缓存缺失不会中断生成，卡片页会写明 `FIGURE_CACHE_MISSING:<条目Key>`。

## 不要编辑正在写入的文件

- 不要在生成器运行期间编辑 `cards/`、`reading/` 或 `HOME.md`：下一次生成会按磁盘状态重写。
- 产物根在同步盘（OneDrive / Google Drive / 坚果云）上时，等同步完成再打开 Obsidian；
  同步冲突副本（`{文件名}-{主机名}.md`）会被当成普通文件读进来。
- 机器原稿不要手改。手改会被主题池判为冲突并**保留现场、不覆盖**；要改就重跑对应命令。

## 边界

- 旧目录 `survey-ai-scientist/`、`_archive/` 与其他 vault 杂项**不在**阅读层里。
- 历史 `reading.md` 若在修复前写成，可能仍含字面转义换行；写入路径已修，但那些文件属于
  哈希链，**不就地改写**（改写会让主题池一致性检查失败）。
- 阅读层不做检索、不做科学判断；它只是把已有产物组织成可点的路径。

## 轻量快读卡（`card_brief.md`）

快速过一批论文、先了解行情时，用 `cards brief` 而不是证据卡流程：

- 题录只从 `paper-input`（Zotero 条目 / PDF 附件 / DOI / URL）读一次，正文由当前 agent 写在
  `--body` 的 Markdown 里；流程不调用模型、不生成 `machine_fields`、不做页码引文校验。
- 生成 `cards/<条目Key>/card_brief.md`，与证据卡 `card.md` 同目录并存；读者打开后看到的是同一类
  Obsidian YAML 属性 + 正文 + `## 来源`，但开头明确标注「快读卡 · 非证据卡 · 未做证据校验」。
  没有 `PASS` / `validated_at` / `reading_verified` 等证据状态。
- 机器记录在 `briefs/<条目Key>/brief.json`；`cards index` 会把它渲染进 `cards/INDEX.md` 与
  `HOME.md` 的「快读卡」区，并像其他阅读层页面一样检查链接。快读卡被删除后，旧页由 manifest 清理。
- `cards brief --link 标签=URL` 可补 arXiv / OpenReview / 代码链接；题录里显示为对应属性与来源行。
  `--force` 才能覆盖同一论文已有的不同快读卡。

## 相关

[文献卡与主题卡](index.md) · [统一主题池](unified-theme-pool.md) · [运行维护](runtime-maintenance.md)
