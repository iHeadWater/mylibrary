<h1 align="center">mylibrary · Build your knowledge base, topic by topic</h1>

<p align="center">
  <a href="https://iheadwater.github.io/mylibrary/"><b>Documentation</b></a> ·
  <a href="docs/user-guide/topics.md">Start a topic</a> ·
  <a href="docs/user-guide/index.md">User guide</a> ·
  <a href="docs/user-guide/features.md">Feature manual</a> ·
  <a href="README-zh.md">简体中文</a>
</p>

<p align="center">
  <a href="https://iheadwater.github.io/mylibrary/"><img src="https://img.shields.io/badge/docs-online-4f46e5?style=flat-square" alt="Documentation"></a>
  <img src="https://img.shields.io/badge/python-3.12%2B-3776AB?logo=python&logoColor=white&style=flat-square" alt="Python 3.12+">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-AGPL--3.0-2ea043?style=flat-square" alt="AGPL-3.0"></a>
</p>

mylibrary helps you build a local collection around questions you keep coming back to. Bring together papers, recorded lectures, interviews, web pages, code and your own notes. Each topic has an **index of sources** that mylibrary updates and a **reading plan** that you write.

What changed your mind? Which claims still need checking? Keep your reasoning alongside the sources. Over time, this becomes **your own research context**. When you read a new paper, prepare a talk or work with an AI assistant, you can pick up where you left off.

## How a topic grows

Suppose your question is [“Can AI do research end to end?”](docs/assets/screenshots/topics-index-ai-scientist.png) Start with two papers and a video of the authors explaining their work. Add the project code, experiment notes and a lab meeting outline. Leave yourself a question in the reading plan.

> The paper says the experiments ran automatically. In the demo, who chose the dataset and who defined the evaluation metric? Compare those two steps when reading the next paper.

Months later, the index takes you back to the papers and the demo. Your question tells you what to look for next.

## What you can do with mylibrary

| Goal | Where to start |
|---|---|
| **Build a personal knowledge base** | Give each [topic](docs/user-guide/topics.md) a question and a reading plan. Use the index to find your notes, code, handouts and links in one place. |
| **Collect sources in different formats** | [Add papers to Zotero](docs/user-guide/paper-pipeline.md), make [illustrated notes](docs/user-guide/video-notes.md) from lectures and interviews, and save [web excerpts with commentary](docs/user-guide/mobile-capture.md). |
| **Develop your understanding** | Check quotes and page numbers on [evidence cards](docs/user-guide/cards/index.md), identify [candidate themes](docs/user-guide/cards/unified-theme-pool.md) across papers and compare the evidence in [Obsidian](docs/user-guide/cards/reading-in-obsidian.md). |
| **Give AI your research context** | Ask an assistant to [find a topic and read your plan](docs/user-guide/library-service.md), then check a paper with [Zotero MCP](docs/user-guide/mcp-tools.md). A shared library can also grant access to web and video notes. |
| **Research, write and teach** | [Follow research groups](docs/user-guide/scholars/index.md), [practice scientific reasoning](docs/user-guide/research-taste.md), [write and publish reviews](docs/user-guide/literature.md) or [make an animated explainer](docs/user-guide/paper-video.md). Save useful outputs with the original topic. |
| **Deploy, share and maintain** | [Check your setup](docs/user-guide/cards/runtime-maintenance.md), [run a video service](docs/user-guide/video-service.md), [manage access](docs/user-guide/library-mcp.md) and [approve changes and computation](docs/user-guide/library-archive.md). |

<details>
<summary>Hydrology and water resources example · From evidence cards to a candidate theme</summary>

<img src="docs/assets/brand/hero-en.webp" alt="A hydrology paper's evidence card and a candidate research theme" width="100%">
</details>

## Quickstart

Requires **Python 3.12–3.14** and [uv](https://docs.astral.sh/uv/). Check which vault mylibrary uses and list your existing topics. Both queries are read-only.

```bash
git clone https://github.com/iHeadWater/mylibrary.git
cd mylibrary
uv sync --locked
uv run hydrolitagent topics config show --json
uv run hydrolitagent topics list --json
```

Once you've [confirmed your vault](docs/user-guide/topics.md), open the repo in your coding assistant and try this request.

> “Find my topic on flash flood warnings. If it doesn't exist, create it. Add this handout and course link, then show me the index.”

You can also run `uv run hydrolitagent taste start` for a built-in exercise without a vault, Zotero or model credentials. See [Installation](docs/getting-started/installation.md) and [Quickstart](docs/getting-started/quickstart.md) for other workflows.

Once Zotero is configured, try this request.

> "Download 10.1038/s41586-024-07145-1 into Zotero, then make an evidence card from the full text."

Setup and platform issues are covered in [Troubleshooting](docs/getting-started/troubleshooting.md).

## Documentation

The [user guide](docs/user-guide/index.md) follows a question about flash flood warnings from the first source to a lab meeting. The [feature manual](docs/user-guide/features.md) groups 20 features under the six goals above, including [human-reviewed synthesis](https://iheadwater.github.io/mylibrary/user-guide/features/#research-workflow), [WeChat drafts](https://iheadwater.github.io/mylibrary/user-guide/features/#wechat), [Bilibili submissions](https://iheadwater.github.io/mylibrary/user-guide/features/#bilibili) and [experimental knowledge graphs](https://iheadwater.github.io/mylibrary/user-guide/features/#graph).

These guides cover the source tree and are currently in Chinese. The [v0.2.0 release notes](docs/releases/v0.2.0.md) cover video note modes and migration for existing shared libraries. The shared service defaults to read-only access. Writes and computation require explicit setup and owner approval. Mobile integration is pending.

## Development

```bash
uv run mkdocs serve
uv run mkdocs build --strict
uv run pytest
```

See [Architecture](docs/development/architecture.md) and the [contributing guide](docs/development/contributing.md).

## Ecosystem and license

Use [dailyinfo](https://github.com/iHeadWater/dailyinfo) to discover new research. Keep the sources worth revisiting and your thoughts on them in mylibrary.

Issues and pull requests are welcome. mylibrary is licensed under the [GNU Affero General Public License v3.0](LICENSE).
