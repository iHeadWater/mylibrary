<p align="center">
  <img src="docs/assets/brand/hero-zh.webp" alt="mylibrary：把论文变成可复用的科研资产" width="100%">
</p>

<p align="center">
  <a href="https://iheadwater.github.io/mylibrary/"><b>在线文档</b></a> ·
  <a href="docs/getting-started/quickstart.md">5 分钟上手</a> ·
  <a href="docs/user-guide/index.md">使用指南</a> ·
  <a href="docs/user-guide/features.md">完整功能手册</a> ·
  <a href="README.md">English</a>
</p>

<p align="center">
  <a href="https://iheadwater.github.io/mylibrary/"><img src="https://img.shields.io/badge/docs-online-4f46e5?style=flat-square" alt="Documentation"></a>
  <img src="https://img.shields.io/badge/python-3.12%2B-3776AB?logo=python&logoColor=white&style=flat-square" alt="Python 3.12+">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-AGPL--3.0-2ea043?style=flat-square" alt="AGPL-3.0"></a>
</p>

mylibrary 是面向水文与水资源研究的本地知识工作台。它从 Zotero 接手你的论文库，把下载、精读、证据卡、主题综合、周报和视频生产串成一条可追溯的流水线。

## 为什么是 mylibrary

- **从论文到作品**。用 DOI、arXiv 编号、标题、OpenReview 链接或本地 PDF [入库](docs/user-guide/paper-pipeline.md)，核对会议论文的作者、会议信息和 PDF，再写[周报](docs/user-guide/literature.md)或做[论文动画课](docs/user-guide/paper-video.md)。
- **回到原文核对**。[证据卡](docs/user-guide/cards/index.md)保留逐字引文和页码。`PASS` 表示通过了引文、定位和覆盖率等规则，科学判断仍需人来做。
- **跟踪一个研究问题**。多篇文献聚成[候选主题](docs/user-guide/cards/unified-theme-pool.md)，可以在 [Obsidian](docs/user-guide/cards/reading-in-obsidian.md) 里顺着证据读回原文，也能用[科研品味训练](docs/user-guide/research-taste.md)练习设计关键实验。
- **把视频变成资料**。下载单集，或从视频生成[带图笔记](docs/user-guide/video-notes.md)，核对后再收入[主题素材库](docs/user-guide/topics.md)。
- **从不同客户端查同一个库**。可以用编码助手、CLI 或 MCP。Windows 本机服务只读主题，共享服务可按需开放笔记、归档与计算。

## 快速开始

需要 **Python 3.12–3.14** 和 [uv](https://docs.astral.sh/uv/)。先在仓库根目录检查产物路径，再打开一节内置练习。练习无需 Zotero、主题库或模型密钥。

```bash
git clone https://github.com/iHeadWater/mylibrary.git
cd mylibrary
uv sync --locked
uv run hydrolitagent paths --check
uv run hydrolitagent taste start
```

看到 `view.question` 就可以开始作答。把仓库交给编码助手，告诉它「按 research-taste 带我练一题，先等我回答」。入库、制卡和视频处理的依赖按需配置，见[安装与配置](docs/getting-started/installation.md)和[5 分钟上手](docs/getting-started/quickstart.md)。

配好 Zotero 后，也可以直接说：

> 「把 10.1038/s41586-024-07145-1 下载并加入 Zotero，然后根据全文做一张证据卡。」

配置或平台问题见[环境排障](docs/getting-started/troubleshooting.md)。

## 文档

- [使用指南](docs/user-guide/index.md) · [完整功能手册](docs/user-guide/features.md) — 按目标查看助手请求、命令、产物与截图
- **研究资料** · [本地网页采集](docs/user-guide/mobile-capture.md) · [学者与机构统计](docs/user-guide/scholars/index.md) · [科研证据卡与人工主题综合](https://iheadwater.github.io/mylibrary/user-guide/features/#research-workflow)
- **内容生产** · [公众号周报与配图](https://iheadwater.github.io/mylibrary/user-guide/features/#wechat) · [B 站投稿](https://iheadwater.github.io/mylibrary/user-guide/features/#bilibili) · [论文动画课](docs/user-guide/paper-video.md)
- **连接助手** · [Zotero MCP](docs/user-guide/mcp-tools.md) · [独立视频服务](docs/user-guide/video-service.md) · [Windows 本机与共享主题查询](docs/user-guide/library-service.md)
- **共享资料** · [通用 MCP 接入与权限](docs/user-guide/library-mcp.md) · [审批归档与迁移](docs/user-guide/library-archive.md)
- **维护与实验** · [运行自查](docs/user-guide/cards/runtime-maintenance.md) · [知识图谱](https://iheadwater.github.io/mylibrary/user-guide/features/#graph) · [模块架构](docs/development/architecture.md)

本页对应仓库源码。[未发布候选](docs/releases/unreleased.md)中的共享服务默认只读。写入与计算需要单独启用并由本人批准，手机端仍待宿主接入。

## 开发

```bash
uv run mkdocs serve
uv run mkdocs build --strict
uv run pytest
```

代码结构、设计决策和测试约定见[架构](docs/development/architecture.md)和[贡献指南](docs/development/contributing.md)。

## 生态与许可证

mylibrary 负责论文入库、阅读与内容生产。上游科研情报采集由 [dailyinfo](https://github.com/iHeadWater/dailyinfo) 提供。

欢迎通过 issue 和 PR 参与。项目使用 [GNU Affero General Public License v3.0](LICENSE)。
