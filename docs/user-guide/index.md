# 使用指南

mylibrary 把科研工作里反复发生的动作串成一条线：**收论文 → 读成证据 → 组织成主题 → 产出内容 → 沉淀为资产**。按你现在想完成的目标选入口；需要逐条命令时，查[功能手册](features.md)。

第一次使用，先看[5 分钟上手](../getting-started/quickstart.md)；需要准备环境，看[安装与配置](../getting-started/installation.md)。

## 收论文 {#collect}

从 DOI、arXiv、标题、OpenReview 或本地 PDF 开始。mylibrary 解析元数据、检查 PDF、处理重复，把条目和 PDF 挂进 Zotero，同时让库里的内容可被检索。

![Zotero 条目下的 linked_file 附件](../assets/screenshots/zotero-ingest.webp){width=820}

- [论文入库流水线](paper-pipeline.md)：缺 PDF 补挂、批量入库和故障排查
- [PDF 下载与出版商处理](download-pdf.md)：开放获取、付费墙、CNKI
- [Zotero 入库（linked_file）](zotero-sync.md)
- [检索自己的 Zotero 库（MCP Server）](mcp-tools.md)

## 读成证据 {#evidence}

把一篇论文转为带页锚点的 Markdown，再生成可追溯的证据卡。每张卡都有逐字引文、页码和覆盖率校验；只需要快速浏览时，也可以先做一张快读卡。

![证据卡正文中的内嵌图](../assets/screenshots/card-inline-figure.png){width=820}

- [文献卡与主题卡](cards/index.md)
- [单篇论文输入](cards/paper-input.md) · [主体卡草稿](cards/subject-card-draft.md) · [校验门禁](cards/subject-card-validation.md)
- [两阶段制卡与自查](cards/run-and-doctor.md)

## 组织成主题 {#themes}

一张卡只代表一篇论文；多张卡可以聚成一个长期演化的主题。候选主题自动维护证据引用与版本，结果在 Obsidian 里按主题、卡片和索引互相跳转。

![候选主题阅读页](../assets/screenshots/theme-page.png){width=820}

- [统一文献池与主题池](cards/unified-theme-pool.md)
- [在 Obsidian 里读产物](cards/reading-in-obsidian.md)
- [公共模板](cards/templates.md) · [运行维护](cards/runtime-maintenance.md)

## 写成内容 {#publish}

从主题池或单篇文献出发，生成不同形态的内容：周度文献综述、公众号文章与配图、单篇论文的中文动画课，以及音频投稿视频。

![每周文献综述](../assets/screenshots/weekly-review.png){width=820}

![两期论文动画课](../assets/showcase/drlim.jpg){width=820}

- [文献深度处理](literature.md)：周报、公众号与 B 站
- [论文动画课](paper-video.md)：1080p、旁白、字幕、可编辑工程

## 把视频变成笔记 {#video}

B 站视频或本地音视频经转写、校对、切章、正文和抽帧配图，生成可导入 vault 的中文笔记；导入前有人工确认。

- [视频笔记](video-notes.md)

## 积累研究资料 {#research}

主题素材库、网页笔记与本地采集、共享 MCP 服务、OpenAlex 学者统计，以及按证据等级写卡的科研工作流技能。

![AI Scientist 主题素材索引](../assets/screenshots/topics-index-ai-scientist.png){width=520}

- [主题与素材（学习路线）](topics.md)
- [共享主题查询与通用 MCP 接入](library-service.md) · [通用 MCP 接入与权限](library-mcp.md) · [共享归档与迁移](library-archive.md)
- [本地网页采集与网页笔记](mobile-capture.md)
- [学者与机构论文统计](scholars/index.md)
- [科研证据卡与主题综合](features.md#research-workflow)

## 维护与实验 {#tools}

运行自查、卡片模板、知识图谱和论文复现属于参考与实验工具。

- [运行维护](cards/runtime-maintenance.md)
- [知识图谱](features.md#graph)
- [论文复现](features.md#repro)
- [完整功能手册](features.md)
