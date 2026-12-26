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

- **从一篇论文到一套资产**：DOI、arXiv、标题、OpenReview、CNKI 或本地 PDF，进 Zotero，变成[证据卡](docs/user-guide/cards/index.md)、[主题](docs/user-guide/cards/unified-theme-pool.md)、[周报](docs/user-guide/literature.md)和[论文动画课](docs/user-guide/paper-video.md)。
- **每个判断都有出处**：证据卡带逐字引文、页锚点和覆盖率校验；`PASS` 表示确定性规则通过，不是模型自评，也不替代科学判断。
- **主题会持续生长**：多张卡聚成候选主题，保留版本、证据引用和定向精读；产物直接变成可阅读的 [Obsidian 阅读层](docs/user-guide/cards/reading-in-obsidian.md)。
- **本地优先**：Zotero、Markdown、Obsidian；原始文献和卡片都在你手里，可读、可改、可迁移。
- **agent 和 CLI 都能用**：打开仓库直接对编码助手说话，或运行命令、接入 [MCP 工具](docs/user-guide/mcp-tools.md)。

## 快速开始

需要 **Python 3.12–3.14** 和 [uv](https://docs.astral.sh/uv/)。读取 Zotero 里的 PDF 时需要 Zotero Desktop 正在运行；视频功能另需 Node.js 20+ 与 FFmpeg。

```bash
git clone https://github.com/iHeadWater/mylibrary.git
cd mylibrary
uv sync --locked
cp .env.example .env
uv run hydrolitagent paths --check
```

Zotero Web API、模型 API 和视频工具只在用到对应功能时配置。完整步骤见[安装与配置](docs/getting-started/installation.md)，最短路径见[5 分钟上手](docs/getting-started/quickstart.md)。

也可以直接在你的编码助手里打开这个仓库，然后说：

> 「把 10.1038/s41586-024-07145-1 下载并加入 Zotero，然后根据全文做一张证据卡。」

配置或平台问题见[环境排障](docs/getting-started/troubleshooting.md)。

## 文档

- [使用指南](docs/user-guide/index.md) — 按“收论文 → 做证据 → 出内容”讲清楚每条工作流
- [完整功能手册](docs/user-guide/features.md) — 16 个功能的步骤、产出与示例
- [MCP Server 工具](docs/user-guide/mcp-tools.md) — 12 个工具的用途、参数与返回
- [模块架构](docs/development/architecture.md) — 代码结构、数据流与边界

## 开发

```bash
uv run mkdocs serve
uv run mkdocs build --strict
uv run pytest
```

代码结构、设计决策和测试约定见[架构](docs/development/architecture.md)和[贡献指南](docs/development/contributing.md)。

## 生态与许可证

mylibrary 负责入库之后的文献与内容工作；入库之前的科研情报采集由 [dailyinfo](https://github.com/iHeadWater/dailyinfo) 提供。

欢迎通过 issue 和 PR 参与。项目使用 [GNU Affero General Public License v3.0](LICENSE)。
