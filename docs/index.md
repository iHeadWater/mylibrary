---
hide:
  - navigation
  - toc
---

# mylibrary

**把论文变成能复用的科研资产**

mylibrary 是面向水文与水资源研究的本地知识工作台。它从 Zotero 接手论文，把精读、证据卡、主题综合、周报和视频生产串成一条可追溯的流水线。

[5 分钟上手](getting-started/quickstart.md){ .md-button .md-button--primary }
[使用指南](user-guide/index.md){ .md-button }
[完整功能手册](user-guide/features.md){ .md-button }

需要先配置环境？看[安装与配置](getting-started/installation.md)和[环境排障](getting-started/troubleshooting.md)。

## 按目标浏览

<div class="grid cards" markdown>

-   :material-tray-arrow-down: **收论文**

    ---

    按 DOI、标题或链接入库，挂载 PDF，核对 OpenReview 会议论文。

    [:octicons-arrow-right-24: 论文入库](user-guide/paper-pipeline.md)

-   :material-card-text-outline: **做证据卡**

    ---

    把论文读成带逐字引文、页锚点和覆盖率校验的卡片。

    [:octicons-arrow-right-24: 文献卡与主题卡](user-guide/cards/index.md)

-   :material-graph-outline: **组织成主题**

    ---

    多张卡聚成会演化的候选主题，在 Obsidian 中阅读和追溯。

    [:octicons-arrow-right-24: 主题池](user-guide/cards/unified-theme-pool.md)

-   :material-pencil-outline: **写成内容**

    ---

    写周度综述，做公众号配图，或把讲解音频做成 B 站视频。

    [:octicons-arrow-right-24: 周报](user-guide/literature.md) · [公众号](user-guide/features.md#wechat) · [B 站投稿](user-guide/features.md#bilibili)

-   :material-movie-open-outline: **做论文动画课**

    ---

    核心机制讲成中文动画，带旁白、字幕和可编辑工程。

    [:octicons-arrow-right-24: 论文动画课](user-guide/paper-video.md)

-   :material-video-outline: **把视频变成笔记**

    ---

    下载 YouTube 或 B 站单集，也能从本地视频生成带图笔记，核对后再导入。

    [:octicons-arrow-right-24: 视频笔记](user-guide/video-notes.md)

</div>

## 继续做研究

[科研品味训练](user-guide/research-taste.md) ·
[科研证据卡与人工主题综合](user-guide/features.md#research-workflow) ·
[主题素材库](user-guide/topics.md) ·
[网页笔记](user-guide/mobile-capture.md) ·
[学者与机构统计](user-guide/scholars/index.md) ·
[知识图谱](user-guide/features.md#graph)

## 让助手连接资料

| 想做的事 | 从这里开始 |
|---|---|
| 在 Zotero 里找论文、批注和全文 | [Zotero MCP](user-guide/mcp-tools.md) |
| 让客户端提交视频任务，取回文稿和图片 | [独立视频服务](user-guide/video-service.md) |
| 在同一台 Windows 电脑上查主题 | [Windows 本机只读服务](user-guide/library-service.md#windows) |
| 多个客户端共用一个库，按需申请写入或计算 | [共享主题查询](user-guide/library-service.md#docker) · [客户端权限](user-guide/library-mcp.md) · [审批、归档与迁移](user-guide/library-archive.md) |

共享服务默认只读。涉及切换旧部署或手机接入，先看[未发布候选变更](releases/unreleased.md)。

## 参考

- [完整功能手册](user-guide/features.md) — 逐项查看助手请求、步骤、产物与截图
- [运行自查](user-guide/features.md#runtime-checks) — 检查产物根、转换器和模型配置
- [模块架构](development/architecture.md) — 代码结构、数据流与边界
- [贡献指南](development/contributing.md) — 运行测试与添加新工具
- [版本说明](releases/index.md) — 版本记录与发布状态
