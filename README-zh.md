<h1 align="center">mylibrary · 打造自己的主题知识库</h1>

<p align="center">
  <a href="https://iheadwater.github.io/mylibrary/"><b>在线文档</b></a> ·
  <a href="docs/user-guide/topics.md">建立第一个主题</a> ·
  <a href="docs/user-guide/index.md">使用指南</a> ·
  <a href="docs/user-guide/features.md">完整功能手册</a> ·
  <a href="README.md">English</a>
</p>

<p align="center">
  <a href="https://iheadwater.github.io/mylibrary/"><img src="https://img.shields.io/badge/docs-online-4f46e5?style=flat-square" alt="Documentation"></a>
  <img src="https://img.shields.io/badge/python-3.12%2B-3776AB?logo=python&logoColor=white&style=flat-square" alt="Python 3.12+">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-AGPL--3.0-2ea043?style=flat-square" alt="AGPL-3.0"></a>
</p>

mylibrary 帮你围绕长期关心的问题，在本地持续积累论文、课程视频、访谈、网页、代码和自己的笔记。每个主题都有一页自动更新的**素材索引**，也有一份由你编写的**学习路线**。

哪些证据改变了你的判断？哪些说法还需要核实？把这些思考和出处一起留下来，就逐渐形成了你自己的**专业上下文（context）**。下次读到新论文、准备组会，或与 AI 助手讨论时，都可以从上次的判断和疑问接着往下走。

## 一个主题怎样积累起来

以[「AI 能否端到端做科研？」](docs/assets/screenshots/topics-index-ai-scientist.png)为例。先收下两篇论文和作者的讲解视频，再把项目代码、实验记录和组会提纲放进同一个主题。读完后，在学习路线里写下一个具体问题。

> 论文说实验可以自动完成。演示里，谁选了数据集，谁定了评价指标？下次读新论文时，把这两步单独拿出来比较。

几个月后再打开这个主题，你能从索引回到论文和视频，也知道下一篇论文该重点看什么。

## 用 mylibrary 可以做什么

| 目标 | 从哪里开始 |
|---|---|
| **建立你的主题知识库** | 在[主题库](docs/user-guide/topics.md)写下问题和学习路线。把已有笔记、代码、讲义和链接放到同一份素材索引里。 |
| **积累多源研究资料** | 把[论文加入 Zotero](docs/user-guide/paper-pipeline.md)，为课程、访谈生成[图文笔记](docs/user-guide/video-notes.md)，保存[网页摘录和解读](docs/user-guide/mobile-capture.md)。 |
| **把资料转化为专业知识** | 用[文献卡](docs/user-guide/cards/index.md)核对原话和页码，从多篇论文中发现[候选主题](docs/user-guide/cards/unified-theme-pool.md)，在 [Obsidian](docs/user-guide/cards/reading-in-obsidian.md) 对照证据，写下自己的判断。 |
| **让 AI 使用你的专业 Context** | 让助手先[查主题、读学习路线](docs/user-guide/library-service.md)，再用 [Zotero MCP](docs/user-guide/mcp-tools.md) 核对论文。共享库可按权限提供网页和视频笔记正文。 |
| **基于知识库开展研究与创作** | [追踪研究团队](docs/user-guide/scholars/index.md)、[练习科研判断](docs/user-guide/research-taste.md)、[写综述与发布内容](docs/user-guide/literature.md)或[制作论文动画课](docs/user-guide/paper-video.md)。把值得保留的成果加回主题。 |
| **部署、共享与运行维护** | 按需[检查运行环境](docs/user-guide/cards/runtime-maintenance.md)、[部署视频服务](docs/user-guide/video-service.md)、[设置访问权限](docs/user-guide/library-mcp.md)或[审批归档与计算](docs/user-guide/library-archive.md)。 |

<details>
<summary>水文与水资源研究示例 · 从论文证据卡到候选主题</summary>

<img src="docs/assets/brand/hero-zh.webp" alt="水文研究中的论文证据卡和候选主题页" width="100%">
</details>

## 快速开始

需要 **Python 3.12–3.14** 和 [uv](https://docs.astral.sh/uv/)。先查看本机的主题库位置和已有主题。这两条查询不会创建主题或修改偏好。

```bash
git clone https://github.com/iHeadWater/mylibrary.git
cd mylibrary
uv sync --locked
uv run hydrolitagent topics config show --json
uv run hydrolitagent topics list --json
```

按[主题指南](docs/user-guide/topics.md)确认库的位置后，可以在仓库里请编码助手帮你整理第一批资料。

> 「找一下有没有‘山洪预警’主题。如果没有就建一个，把这份讲义和这条课程链接加进去，再给我看素材索引。」

也可以先运行 `uv run hydrolitagent taste start` 体验内置练习，无需主题库、Zotero 或模型密钥。其他依赖见[安装与配置](docs/getting-started/installation.md)和[5 分钟上手](docs/getting-started/quickstart.md)。

配好 Zotero 后，还可以请助手把论文读成证据卡。

> 「把 10.1038/s41586-024-07145-1 下载并加入 Zotero，然后根据全文做一张证据卡。」

配置或平台问题见[环境排障](docs/getting-started/troubleshooting.md)。

## 文档

[使用指南](docs/user-guide/index.md)用“山洪预警能提前多久”演示如何持续跟进一个问题。[功能手册](docs/user-guide/features.md)按上面六个目标整理了 20 项功能的命令、产物和截图，包括[人工主题综合](https://iheadwater.github.io/mylibrary/user-guide/features/#research-workflow)、[公众号草稿](https://iheadwater.github.io/mylibrary/user-guide/features/#wechat)、[B 站投稿](https://iheadwater.github.io/mylibrary/user-guide/features/#bilibili)和[实验性知识图谱](https://iheadwater.github.io/mylibrary/user-guide/features/#graph)。

本页对应仓库源码。[v0.2.0 版本说明](docs/releases/v0.2.0.md)介绍三种视频笔记和共享库升级步骤。共享服务默认只读。写入与计算需要单独启用并由本人批准，手机端仍待宿主接入。

## 开发

```bash
uv run mkdocs serve
uv run mkdocs build --strict
uv run pytest
```

代码结构、设计决策和测试约定见[架构](docs/development/architecture.md)和[贡献指南](docs/development/contributing.md)。

## 生态与许可证

[dailyinfo](https://github.com/iHeadWater/dailyinfo) 帮你发现新的科研动态。用 mylibrary 把值得跟进的资料和你的思考留在相应的主题里。

欢迎通过 issue 和 PR 参与。项目使用 [GNU Affero General Public License v3.0](LICENSE)。
