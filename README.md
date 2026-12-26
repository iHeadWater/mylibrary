<p align="center">
  <img src="docs/assets/brand/hero-en.webp" alt="mylibrary — turn papers into reusable research assets" width="100%">
</p>

<p align="center">
  <a href="https://iheadwater.github.io/mylibrary/"><b>Documentation</b></a> ·
  <a href="docs/getting-started/quickstart.md">Quickstart</a> ·
  <a href="docs/user-guide/index.md">User guide</a> ·
  <a href="docs/user-guide/features.md">Feature manual</a> ·
  <a href="README-zh.md">简体中文</a>
</p>

<p align="center">
  <a href="https://iheadwater.github.io/mylibrary/"><img src="https://img.shields.io/badge/docs-online-4f46e5?style=flat-square" alt="Documentation"></a>
  <img src="https://img.shields.io/badge/python-3.12%2B-3776AB?logo=python&logoColor=white&style=flat-square" alt="Python 3.12+">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-AGPL--3.0-2ea043?style=flat-square" alt="AGPL-3.0"></a>
</p>

mylibrary is a local-first research workspace for hydrology and water resources. It connects your Zotero library to close reading, evidence cards, research themes, weekly reviews and videos. Each step keeps a link to the source.

## Why mylibrary

- **Turn a paper into a review or a video.** [Add a paper](docs/user-guide/paper-pipeline.md) by DOI, arXiv ID, title, OpenReview link or local PDF. Check conference metadata and attachments, write a [weekly review](docs/user-guide/literature.md) or make an [animated explainer](docs/user-guide/paper-video.md).
- **Check a claim against the source.** [Evidence cards](docs/user-guide/cards/index.md) keep verbatim quotes and page references. `PASS` covers checks on quotes, locations and coverage. Scientific judgment stays with the reader.
- **Follow a research question.** Group papers into [candidate themes](docs/user-guide/cards/unified-theme-pool.md), follow the evidence in [Obsidian](docs/user-guide/cards/reading-in-obsidian.md) and practice designing experiments with [research judgment exercises](docs/user-guide/research-taste.md).
- **Learn from video.** Download a single video or generate [illustrated notes](docs/user-guide/video-notes.md). Review them before adding them to a [topic](docs/user-guide/topics.md).
- **Use one library from several clients.** Work with a coding assistant, the CLI or MCP. The local Windows service reads topics. The shared service can also offer note retrieval, archiving and computation.

## Quickstart

Requires **Python 3.12–3.14** and [uv](https://docs.astral.sh/uv/). Check where the project writes its output and open a built-in exercise. The exercise runs without Zotero, a vault or model credentials.

```bash
git clone https://github.com/iHeadWater/mylibrary.git
cd mylibrary
uv sync --locked
uv run hydrolitagent paths --check
uv run hydrolitagent taste start
```

Look for `view.question`. You can also open the repo in your coding assistant and ask it to “use research-taste to give me one question and wait for my answer.” See [Installation](docs/getting-started/installation.md) and [Quickstart](docs/getting-started/quickstart.md) for the dependencies used by each workflow.

Once Zotero is configured, try this request.

> "Download 10.1038/s41586-024-07145-1 into Zotero, then make an evidence card from the full text."

Setup and platform issues are covered in [Troubleshooting](docs/getting-started/troubleshooting.md).

## Documentation

- [User guide](docs/user-guide/index.md) · [Feature manual](docs/user-guide/features.md) — example requests, commands, outputs and screenshots
- **Research** · [Local web capture](docs/user-guide/mobile-capture.md) · [Author and institution statistics](docs/user-guide/scholars/index.md) · [Evidence cards and human-reviewed synthesis](https://iheadwater.github.io/mylibrary/user-guide/features/#research-workflow)
- **Publishing** · [WeChat drafts and figures](https://iheadwater.github.io/mylibrary/user-guide/features/#wechat) · [Bilibili submissions](https://iheadwater.github.io/mylibrary/user-guide/features/#bilibili) · [Animated explainers](docs/user-guide/paper-video.md)
- **Connect an assistant** · [Zotero MCP](docs/user-guide/mcp-tools.md) · [Standalone video service](docs/user-guide/video-service.md) · [Local Windows and shared topic queries](docs/user-guide/library-service.md)
- **Share a library** · [MCP access and permissions](docs/user-guide/library-mcp.md) · [Approvals, archiving and migration](docs/user-guide/library-archive.md)
- **Maintenance and experiments** · [Runtime checks](docs/user-guide/cards/runtime-maintenance.md) · [Knowledge graphs](https://iheadwater.github.io/mylibrary/user-guide/features/#graph) · [Architecture](docs/development/architecture.md)

These guides cover the source tree and are currently in Chinese. The shared service in the [unreleased changes](docs/releases/unreleased.md) defaults to read-only access. Writes and computation require explicit setup and owner approval. Mobile integration is pending.

## Development

```bash
uv run mkdocs serve
uv run mkdocs build --strict
uv run pytest
```

See [Architecture](docs/development/architecture.md) and the [contributing guide](docs/development/contributing.md).

## Ecosystem and license

mylibrary handles paper ingestion, reading and content production. Upstream research monitoring is provided by [dailyinfo](https://github.com/iHeadWater/dailyinfo).

Issues and pull requests are welcome. mylibrary is licensed under the [GNU Affero General Public License v3.0](LICENSE).
