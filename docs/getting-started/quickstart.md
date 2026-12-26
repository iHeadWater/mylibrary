# 5 分钟上手

## 先跑通一条命令

按[安装与配置](installation.md)装好依赖，在克隆的 `mylibrary` 目录中运行：

```bash
uv run hydrolitagent taste start
```

看到 `state.case_id` 为 `case-002`，以及 `view` 中的背景和题目，就可以开始练习。这里无需 Zotero、模型密钥或个人主题库。

![内置公开课的第一道题](../assets/screenshots/features/18-research-taste-terminal.png){width=820}

> 可以对打开了仓库的助手说「按 research-taste 带我做这道题，先别给答案」。回答后再对照证据，详见[科研品味训练](../user-guide/research-taste.md)。

## 接下来想做什么

| 你手头有 | 推荐入口 |
|---|---|
| DOI、标题、PDF 或 OpenReview 链接 | 继续看下方入库示例，已有条目可先[核验会议论文](../user-guide/paper-pipeline.md#conference) |
| 自己的 Zotero 库 | [检索文献](#find) · [精读成卡](#cards) |
| YouTube、B 站链接或本地视频 | [下载与制作笔记](../user-guide/video-notes.md) |
| 已有的 Obsidian 主题库 | [定位主题](../user-guide/topics.md#vault) · [Windows 本机只读查询](../user-guide/library-service.md#windows) |
| 想让几个客户端共用资料 | [按资料类型选择 MCP 服务](../user-guide/index.md#services) |

下面的场景可以单独使用。先在[安装与配置](installation.md)中查看对应一行，再在仓库根目录运行命令或直接告诉助手你的目标。

## 场景 1：找文献 {#find}

**你可以这么说**：

> 「我库里有哪些关于城市洪涝的论文？」

先接入 [Zotero MCP](../user-guide/mcp-tools.md)。助手可以按题名、全文或标签检索。要读取本地索引全文，请运行 Zotero Desktop 并允许其他应用通信。

## 场景 2：把论文加进 Zotero（只建条目）

**你可以这么说**：

> 「把 10.1038/s41586-024-07145-1 加进我的 Zotero」

配置 Zotero Web API 凭据后，先用第一条命令预演。核对题录后运行第二条命令，只建条目，不下载 PDF。

```bash
uv run python -m hydrolitagent.zotero.paper_to_zotero --dry-run --metadata-only "10.1038/s41586-024-07145-1"
uv run python -m hydrolitagent.zotero.paper_to_zotero --metadata-only "10.1038/s41586-024-07145-1"
```

## 场景 3：下载 PDF 并入库

**你可以这么说**：

> 「把 10.1038/s41586-024-07145-1 下载并入库」

先按[安装与配置](installation.md)设置论文目录。第一条命令查询 Zotero Web API 并测试目录可写性。第二条命令下载 PDF 并入库，遇到机构登录时按浏览器提示操作。

```bash
uv run python scripts/download_paper.py --setup-check
uv run python scripts/download_paper.py --doi "10.1038/s41586-024-07145-1" --sync
```

同一 DOI 已有条目但缺 PDF 时会补挂，已有相同内容时跳过。要在本机制卡，先等待 Zotero Desktop 同步。更多输入见[论文入库流水线](../user-guide/paper-pipeline.md)。

## 场景 4：给已有条目补一个 GDrive 里的 PDF

**你可以这么说**：

> 「这条 Zotero 记录缺 PDF，文件在 GDrive 里，帮我挂上」

```bash
uv run python -m hydrolitagent.zotero.zot_link_gdrive <ZOTERO_KEY> <filename>
```

## 场景 5：精读成分析卡与公众号文章

**你可以这么说**：

> 「把这批论文精读成分析卡」 · 「出一期公众号综述」

精读由 `skills/weekly-review/` 驱动：每篇论文一个子代理读全文 → 8 段分析卡 → 主题聚类 →
公众号文章，产物落在 `outputs/weekly-review/{日期}/`。

想单独讲清一篇论文时，可以说「把这篇论文做成中文动画课」。见[论文动画课](../user-guide/paper-video.md)。

## 场景 6：把论文做成文献卡与主题卡 {#cards}

**你可以这么说**：

> 「把《某某》这篇做成卡」 · 「看看能聚出哪些主题」

一条链路：文献卡 → 代码校验 → 候选主题。默认路径是 PDF→Markdown（Python + PyMuPDF），
macOS / Linux / Windows 行为一致，**不需要 Poppler**。前置见[前提与配置](installation.md)。
详见[文献卡与主题卡](../user-guide/cards/index.md)。

## 场景 7：把产物当一本书读（Obsidian）

**你可以这么说**：

> 「把这些产物整理成能读的，我要用 Obsidian 打开」

```bash
uv run hydrolitagent cards index
```

它会在产物根（默认 `outputs/`）生成 `HOME.md`、`cards/INDEX.md`、阅读版卡片与
`reading/themes/`，并自检相对链接。然后在 Obsidian 里 **Open folder as vault** 选 `outputs/`，
从 `HOME.md` 开始。机器原稿不动，详见[在 Obsidian 里读产物](../user-guide/cards/reading-in-obsidian.md)。

## 下一步

- [前提与配置](installation.md) — 通用前提 + 按能力看额外要什么 + 凭据放哪
- [功能手册](../user-guide/features.md) — 所有功能的步骤、产物和示例
- [论文入库流水线](../user-guide/paper-pipeline.md) — 下载与入库的完整流程和故障排查
- [Zotero MCP](../user-guide/mcp-tools.md) · [独立视频服务](../user-guide/video-service.md) · [共享库的通用 MCP](../user-guide/library-mcp.md)
- [文献深度处理](../user-guide/literature.md) — 精读和公众号
- [文献卡与主题卡](../user-guide/cards/index.md) — 自己 Zotero 的论文 → 文献卡 → 主题卡（跨平台，PDF→Markdown）
- [在 Obsidian 里读产物](../user-guide/cards/reading-in-obsidian.md) — 从 `HOME.md` 开始的阅读层
- [Zotero 配置参考](../user-guide/config.md) — 环境变量与配置文件
