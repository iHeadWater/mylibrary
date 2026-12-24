# 用户指南

**先用这个顺序开始**：完成[前提与配置](../getting-started/installation.md) → 看[功能手册](features.md)挑一个任务 → 按对应页面的步骤做。每个功能在功能手册里都按「做什么 → 怎么做 → 得到什么」说明，并附运行截图；本页是按类别找页面的入口。

## 论文与知识资产

| 功能 | 页面 |
|---|---|
| 下载论文并加入 Zotero（DOI / arXiv / 标题 / OpenReview / CNKI / 本地 PDF） | [论文入库流水线](paper-pipeline.md) · [论文 PDF 下载](download-pdf.md) · [Zotero 入库（linked_file）](zotero-sync.md) |
| 查询自己的 Zotero 库（12 个 MCP 工具） | [MCP Server 工具](mcp-tools.md) |
| 单篇论文 → 文献卡 / 主体卡、校验与版本 | [文献卡与主题卡](cards/index.md)（细分页见下） |
| 轻量快读卡 | [在 Obsidian 里读产物](cards/reading-in-obsidian.md) |
| 多张卡 → 候选主题、主题池维护 | [统一文献池与主题池](cards/unified-theme-pool.md) |
| 生成读得进去的 Obsidian 阅读层 | [在 Obsidian 里读产物](cards/reading-in-obsidian.md) |

## 内容生产

| 功能 | 页面 |
|---|---|
| 一周文献 → 8 段分析卡 → 中文公众号文章 | [文献深度处理](literature.md) |
| 周报成稿、配图、封面与公众号草稿 | [文献深度处理](literature.md) |
| 单篇论文 → 中文论文动画课 | [论文动画课](paper-video.md) |
| 音频 → B 站视频稿件 | [文献深度处理](literature.md) |
| B 站 / 本地视频 → 中文视频笔记 | [视频笔记](video-notes.md) |

## 素材、采集与统计

| 功能 | 页面 |
|---|---|
| 新建、加素材、搜索和维护主题素材库 | [主题与素材（学习路线）](topics.md) |
| 手机私聊里收网页、选主题、读回笔记 | [手机私聊收网页](mobile-capture.md) |
| 按人 / 机构统计 OpenAlex 发文 | [学者与机构论文统计](scholars/index.md) |
| 科研证据卡 L0–L3 与人工筛选后的主题综合 | [功能手册](features.md) · [公共模板](cards/templates.md) |

## 运行维护与实验工具

| 功能 | 页面 |
|---|---|
| 产物根、模型、转换器、运行器自查 | [运行维护](cards/runtime-maintenance.md) · [环境排障](../getting-started/troubleshooting.md) |
| 知识图谱（实验性） | [模块架构](../development/architecture.md) |
| 论文复现 | [功能手册](features.md) |

## 文献卡与主题卡：细分页

从**你自己的** Zotero 文献出发：文献卡 → 代码校验 → 候选主题。默认路径是 PDF→Markdown，
macOS / Linux / Windows 行为一致，**不需要 Poppler**。
配好之后多数事直接跟 agent 说人话即可，见[概述](cards/index.md)。

| 页面 | 讲什么 |
|---|---|
| [概述](cards/index.md) | 是什么、14 个子命令、边界 |
| [单篇论文输入](cards/paper-input.md) · [主体卡草稿](cards/subject-card-draft.md) · [主体卡校验](cards/subject-card-validation.md) | 单篇三步 |
| [两阶段制卡与自查](cards/run-and-doctor.md) | `cards run prepare/finalize` 协议与 `cards doctor` 检查项 |
| [统一主题池](cards/unified-theme-pool.md) | 一个研究问题一个长期主题：候选演化、合并/拆分、正式主题保护 |
| [公共模板](cards/templates.md) · [运行维护](cards/runtime-maintenance.md) | 模板资产与排障 |
| [项目级设计](../development/platform/project-design.md) · [配置字段参考](../development/platform/config.md) | 开发者向 |

## 相关

- [功能手册](features.md) —— 每个功能的「做什么 → 怎么做 → 得到什么」，附实际运行截图
- [前提与配置](../getting-started/installation.md) —— 通用前提 + 按能力看额外要什么 + 凭据放哪
- [5 分钟上手](../getting-started/quickstart.md) —— 最短路径
- [模块架构](../development/architecture.md) —— 代码结构与数据流
- [ADR-0002](../adr/0002-zotero-two-clients-boundary.md) —— 为什么读 Zotero 保留两套客户端、各自服务哪种运行环境
