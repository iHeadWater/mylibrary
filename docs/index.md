---
hide:
  - navigation
  - toc
---

# mylibrary

**打造自己的主题知识库**

围绕长期关心的问题，把论文、课程视频、访谈、网页、代码和笔记收进同一个主题。mylibrary 在本地维护素材索引，你在学习路线里写下自己的判断、依据和待解问题。这些积累逐渐形成你的**专业上下文**。下次写作、研究或与 AI 助手讨论时，你就能从上次留下的问题继续。

[建立第一个主题](user-guide/topics.md){ .md-button .md-button--primary }
[5 分钟上手](getting-started/quickstart.md){ .md-button }
[使用指南](user-guide/index.md){ .md-button }
[完整功能手册](user-guide/features.md){ .md-button }

需要先配置环境？看[安装与配置](getting-started/installation.md)和[环境排障](getting-started/troubleshooting.md)。

## 按目标浏览

<div class="grid cards" markdown>

-   :material-folder-open-outline: **建立你的主题知识库**

    ---

    选一个想追踪的问题，写下学习路线，再从素材索引找到相关资料。

    [:octicons-arrow-right-24: 建立主题](user-guide/topics.md) · [示例](user-guide/index.md#research)

-   :material-tray-arrow-down: **积累多源研究资料**

    ---

    收录学术文献、课程、访谈和网页，也可以直接整理手头的报告和讲义。

    [:octicons-arrow-right-24: 论文](user-guide/paper-pipeline.md) · [视频](user-guide/video-notes.md) · [网页](user-guide/mobile-capture.md)

-   :material-card-text-outline: **把资料转化为专业知识**

    ---

    从原文核对证据，比较多篇论文，记下结论成立的条件和自己的判断。

    [:octicons-arrow-right-24: 文献卡](user-guide/cards/index.md) · [候选主题](user-guide/cards/unified-theme-pool.md) · [人工综合](user-guide/features.md#research-workflow)

-   :material-chat-outline: **让 AI 使用你的专业 Context**

    ---

    让助手先读你的学习路线，再按权限查询资料清单、笔记或论文全文。

    [:octicons-arrow-right-24: 选择服务](user-guide/index.md#services) · [主题查询](user-guide/library-service.md#windows)

-   :material-pencil-outline: **基于知识库开展研究与创作**

    ---

    追踪研究团队，练习科研判断，写综述或制作动画课。把有用的成果加回原主题。

    [:octicons-arrow-right-24: 研究与创作](user-guide/features.md#publish) · [周报](user-guide/literature.md) · [动画课](user-guide/paper-video.md)

-   :material-server-outline: **部署、共享与运行维护**

    ---

    检查本机环境，按需部署服务，决定每个客户端能查看和处理哪些资料。

    [:octicons-arrow-right-24: 运行自查](user-guide/features.md#runtime-checks) · [权限](user-guide/library-mcp.md) · [迁移](user-guide/library-archive.md#migration)

</div>

## 继续做研究

跟着[山洪预警的例子](user-guide/index.md)，从一份讲义入手，对比论文中的指标定义，再请助手根据上次留下的疑问准备组会。

[科研判断练习](user-guide/research-taste.md) ·
[学者与机构统计](user-guide/scholars/index.md) ·
[知识图谱（实验性）](user-guide/features.md#graph) ·
[公众号](user-guide/features.md#wechat) ·
[B 站投稿](user-guide/features.md#bilibili)

## 让助手连接资料

| 想做的事 | 从这里开始 |
|---|---|
| 在 Zotero 里找论文、批注和全文 | [Zotero MCP](user-guide/mcp-tools.md) |
| 让客户端提交视频任务，取回文稿和图片 | [独立视频服务](user-guide/video-service.md) |
| 在同一台 Windows 电脑上查主题 | [Windows 本机只读服务](user-guide/library-service.md#windows) |
| 多个客户端共用一个库，按需申请写入或计算 | [共享主题查询](user-guide/library-service.md#docker) · [客户端权限](user-guide/library-mcp.md) · [审批、归档与迁移](user-guide/library-archive.md) |

共享服务默认只读。涉及切换旧部署或手机接入，先看[v0.2.0 升级说明](releases/v0.2.0.md)。

## 参考

- [完整功能手册](user-guide/features.md) — 逐项查看助手请求、步骤、产物与截图
- [运行自查](user-guide/features.md#runtime-checks) — 检查产物根、转换器和模型配置
- [模块架构](development/architecture.md) — 代码结构、数据流与边界
- [贡献指南](development/contributing.md) — 运行测试与添加新工具
- [版本说明](releases/index.md) — 版本记录与发布状态
