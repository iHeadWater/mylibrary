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

mylibrary is a local-first research workspace for hydrology and water resources. It takes your Zotero library and turns it into traceable research assets: close reading, evidence cards, enduring themes, weekly reviews and videos.

## Why mylibrary

- **From one paper to a set of assets**: a DOI, arXiv ID, title, OpenReview link, CNKI record or local PDF goes into Zotero and comes out as an [evidence card](docs/user-guide/cards/index.md), [theme](docs/user-guide/cards/unified-theme-pool.md), [weekly review](docs/user-guide/literature.md) or [animated explainer](docs/user-guide/paper-video.md).
- **Every claim has a source**: cards use verbatim quotes, page anchors and coverage checks. `PASS` means deterministic rules passed — not a model's self-assessment, and not a substitute for scientific judgement.
- **Themes that last**: multiple cards form evolving candidate themes with versions, evidence references and focused readings. The result is an [Obsidian reading layer](docs/user-guide/cards/reading-in-obsidian.md) you can open as a vault.
- **Local-first**: Zotero, Markdown, Obsidian. The papers and cards stay readable, editable and movable.
- **Agent-native and scriptable**: open the repo in your coding agent and ask in natural language, or use the CLI and [MCP tools](docs/user-guide/mcp-tools.md).
- **Shareable MCP library**: a generic HTTPS MCP service exposes read-only topics by default, with opt-in serial publishing, independent owner approvals, streamed uploads and isolated Worker jobs. See [Generic MCP access](docs/user-guide/library-mcp.md), [Shared topic query](docs/user-guide/library-service.md) and [Shared archive and migration](docs/user-guide/library-archive.md). The current candidate is unreleased and real host/gateway integration is not complete; old phone-direct entrypoints are retired.

## Quickstart

Requires **Python 3.12–3.14** and [uv](https://docs.astral.sh/uv/). Keep Zotero Desktop running to read local PDFs from your library; video features additionally require Node.js 20+ and FFmpeg.

```bash
git clone https://github.com/iHeadWater/mylibrary.git
cd mylibrary
uv sync --locked
cp .env.example .env
uv run hydrolitagent paths --check
```

Zotero Web API credentials, model keys and video tools are only needed for the relevant workflows. See [Installation](docs/getting-started/installation.md) for the full setup and [Quickstart](docs/getting-started/quickstart.md) for the shortest path.

You can also open the repo in your coding agent and simply ask:

> "Download 10.1038/s41586-024-07145-1 into Zotero, then make an evidence card from the full text."

Setup and platform issues are covered in [Troubleshooting](docs/getting-started/troubleshooting.md).

## Documentation

- [User guide](docs/user-guide/index.md) — choose a workflow from ingest to evidence, content and video
- [Feature manual](docs/user-guide/features.md) — steps, outputs and examples for 17 features
- [MCP Server tools](docs/user-guide/mcp-tools.md) — the 12 Zotero tools, their arguments and return shapes
- [Generic MCP library access](docs/user-guide/library-mcp.md) — permissions, trusted gateway headers, independent approvals, uploads and Worker tools
- [Library service and deployment](docs/user-guide/library-service.md) · [Archive, Worker and migration](docs/user-guide/library-archive.md)
- [Architecture](docs/development/architecture.md) — code structure, data flow and boundaries

The detailed guides and feature manual are currently written in Chinese; the [project homepage](https://iheadwater.github.io/mylibrary/) is also in Chinese.

## Development

```bash
uv run mkdocs serve
uv run mkdocs build --strict
uv run pytest
```

See [Architecture](docs/development/architecture.md) and the [contributing guide](docs/development/contributing.md).

## Ecosystem and license

mylibrary handles what happens after papers enter Zotero. Upstream research monitoring is provided by [dailyinfo](https://github.com/iHeadWater/dailyinfo).

Issues and pull requests are welcome. mylibrary is licensed under the [GNU Affero General Public License v3.0](LICENSE).
