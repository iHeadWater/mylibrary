# 使用指南

mylibrary 把科研工作里反复发生的动作串成一条线：**收论文 → 读成证据 → 组织成主题 → 产出内容 → 沉淀为资产**。按你现在想完成的目标选入口；需要逐条命令时，查[功能手册](features.md)。

第一次使用，先看[5 分钟上手](../getting-started/quickstart.md)和[安装与配置](../getting-started/installation.md)。手边还没有论文库，也可以从[一道研究判断题](research-taste.md)开始。

## 收论文 {#collect}

从 DOI、arXiv、标题、OpenReview 或本地 PDF 开始。mylibrary 解析元数据、检查 PDF、处理重复，把条目和 PDF 挂进 Zotero，同时让库里的内容可被检索。

![Zotero 条目下的 linked_file 附件](../assets/screenshots/zotero-ingest.webp){width=820}

- [论文入库流水线](paper-pipeline.md) · [核验 OpenReview 会议论文与 PDF](paper-pipeline.md#conference)
- [PDF 下载与出版商处理](download-pdf.md)：开放获取、付费墙、CNKI
- [Zotero 入库（linked_file）](zotero-sync.md)
- [检索自己的 Zotero 库（Zotero MCP）](mcp-tools.md)

## 读成证据 {#evidence}

把一篇论文转为带页锚点的 Markdown，再生成可追溯的证据卡。证据卡会校验逐字引文、页码和覆盖率。只需快速浏览时，可以先做一张不含这些校验的快读卡。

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

![论文动画课成片示例](../assets/showcase/drlim.jpg){width=820}

- [文献深度处理](literature.md)：周报、公众号与 B 站
- [论文动画课](paper-video.md)：1080p、旁白、字幕、可编辑工程

## 把视频变成笔记 {#video}

可以只下载 YouTube 或 B 站单集，也可以把单集或本地视频转成带图笔记。先读正文、核对配图，再决定是否导入资料库。

![本地视频配合字幕生成的图文笔记](../assets/screenshots/features/10-video-notes.png){width=820}

- [本机下载、整理和导入](video-notes.md)
- [独立视频服务](video-service.md)可让多个客户端取回草稿和配图，服务本身不写入知识库
- [共享库 Worker](library-archive.md#worker-jobs)支持申请计算、审稿和归档，计算与归档分别批准

## 积累研究资料 {#research}

围绕一个问题收集论文、讲义、网页和视频，自己安排阅读顺序。想练习如何挑选关键实验时，可以用内置公开案例做一轮判断练习。

![AI Scientist 主题素材索引](../assets/screenshots/topics-index-ai-scientist.png){width=520}

- [主题与素材（学习路线）](topics.md)
- [本地网页采集与网页笔记](mobile-capture.md)
- [学者与机构论文统计](scholars/index.md)
- [科研证据卡与主题综合](features.md#research-workflow)
- [科研品味训练](research-taste.md) — 先独立判断，再看论文证据和迁移题

## 让多个客户端共用资料 {#services}

| 目标 | 使用哪项服务 | 可以做什么 |
|---|---|---|
| 在不同助手里查 Zotero | [Zotero MCP](mcp-tools.md) | 查论文、附件、批注和全文，只读 |
| 单独处理视频 | [视频 MCP](video-service.md#mcp) | 下载或提交图文任务，读取文稿和图片 |
| 在自己的 Windows 电脑上查主题 | [本机只读服务](library-service.md#windows) | 列主题、搜索、看详情和学习路线 |
| 多客户端共享一个主题库 | [共享服务](library-service.md#docker) · [接入与权限](library-mcp.md) | 默认只读主题，可另授笔记读取、归档或计算权限 |

共享库写入与计算要先启用相应服务，再逐项取得本人批准。已有旧部署先看[迁移与回退](library-archive.md#migration)。手机端仍待宿主接入，当前范围见[未发布候选变更](../releases/unreleased.md)。

## 维护与实验 {#tools}

运行自查、卡片模板和知识图谱属于参考与实验工具。

- [运行维护](cards/runtime-maintenance.md)
- [知识图谱](features.md#graph)
- [完整功能手册](features.md)
