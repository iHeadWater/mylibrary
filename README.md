# mylibrary — Research workspace for hydrology and water resources

**English** · [简体中文](README-zh.md) · [Online documentation (Chinese)](https://iheadwater.github.io/mylibrary/)

mylibrary helps you collect papers in Zotero, read and organize them, and turn them into reusable evidence cards, reviews, articles, and animated explainers. The upstream [dailyinfo](https://github.com/iHeadWater/dailyinfo) project collects research updates before papers enter Zotero.

**Not sure where to start? Open the [feature manual](docs/user-guide/features.md): every feature is explained as "what it does → how to start → what you get", with a run screenshot.**

## Quick start

Open the cloned `mylibrary` folder in your coding agent — Claude Code is the recommended one. Run commands from the repository root.

> **Windows + Codex:** its sandbox may tag the workspace directory with a Low integrity label, which blocks writes to product directories outside the repo (sync drives, GDrive). Run `uv run hydrolitagent paths --check` first; see [Environment troubleshooting](docs/getting-started/troubleshooting.md).

```bash
git clone https://github.com/iHeadWater/mylibrary.git
cd mylibrary
uv sync --locked
cp .env.example .env
```

The project uses Git, Python 3.12–3.14, and [uv](https://docs.astral.sh/uv/). `uv sync --locked` installs the Python dependencies for the single `hydrolitagent` package into `.venv` from `uv.lock`. Fill in only the credentials needed for your workflow.

| Workflow | Additional setup |
|---|---|
| Query or write to Zotero through the Web API | Zotero API key and library ID |
| Read local Zotero PDFs | Zotero Desktop running with local API access enabled |
| Import PDFs as linked attachments | Configure the PDF folder and Zotero's Linked Attachment Base Directory |
| Generate cards through a model API | Set `DEEPSEEK_API_KEY` for the default direct runner. The current agent can also generate cards without a separate key |
| Create animated paper explainers | Install Node.js 20+ with npm and FFmpeg with FFprobe. Use `uv sync --locked --extra paper-video` for Python dependencies, then follow the [video setup guide](docs/user-guide/paper-video.md) for Remotion. |
| Generate video notes | Use `uv sync --locked --extra video-notes` and install FFmpeg. See [Video notes](docs/user-guide/video-notes.md) for cloud ASR/vision or local fallback. |
| Process scanned pages / complex layouts | `uv sync --locked --extra ocr --extra layout` (optional; the base install is unchanged). |

See the [installation guide](docs/getting-started/installation.md) for configuration details.

## Feature map

The [feature manual](docs/user-guide/features.md) gives the complete **what it does → how to start → what you get** for each capability. The tables below are a map; most tasks can be started by telling your agent in plain language or by running the command shown.

### Papers and knowledge assets

| Feature | How to start | What you get |
|---|---|---|
| [Download and ingest papers](docs/user-guide/paper-pipeline.md) | "Download this paper and add it to my Zotero"; or `uv run python scripts/download_paper.py --doi <DOI> --sync` | A Zotero item plus a `linked_file` PDF; reruns attach a missing PDF or skip identical content |
| [Search the Zotero library](docs/user-guide/mcp-tools.md) | "Which papers in my library are about ...?"; start the MCP server first | Read-only results for items, attachments, annotations, and indexed full text |
| [Literature cards and quick cards](docs/user-guide/cards/index.md) | "Turn this paper into a card"; for a quick look, "make a quick card for this paper" | Cards and immutable versions with quote, page-anchor, and coverage checks; quick cards are explicitly not evidence cards |
| [Topic pool](docs/user-guide/cards/unified-theme-pool.md) | "What themes do these papers form?"; or `uv run hydrolitagent cards themes-run --json` | Candidate topics, focused readings, evidence references, and versioned themes; formal themes still require human confirmation |
| [Obsidian reading layer](docs/user-guide/cards/reading-in-obsidian.md) | "Organize these outputs so I can read them"; or `uv run hydrolitagent cards index` | `HOME.md`, a card index, reading editions, and theme reading pages |

### Content production

| Feature | How to start | What you get |
|---|---|---|
| [Weekly literature review](docs/user-guide/literature.md) | "Write this week's literature review from papers added in the last 7 days" | Eight-section analysis cards for each paper plus a Chinese WeChat article, with an independent evaluation and revision loop |
| [WeChat weekly report, figures, and draft](docs/user-guide/literature.md) | Prepare a draft, then ask for the `weekly-report-skill` | A polished article, figures, and a WeChat draft (not mass-sent) |
| [Paper video](docs/user-guide/paper-video.md) | "Turn this paper into a Chinese animated explainer" | A 1080p MP4, SRT, editable project, and a claims ledger |
| [Bilibili upload](docs/user-guide/literature.md) | Prepare audio and run `bilibili_upload` | MP4 files with generated covers and Bilibili submissions (multiple audio files become multiple parts) |
| [Video notes](docs/user-guide/video-notes.md) | "Turn this video into Chinese notes" | Transcript, chapters, prose, and matched figures; imported into the vault only after human approval |

### Sources, capture, and statistics

| Feature | How to start | What you get |
|---|---|---|
| [Topic material library](docs/user-guide/topics.md) | Create a learning path and add materials; or use `uv run hydrolitagent topics new/add/search` | Topic folders, source/reference records, and a rebuildable index catalog |
| [Phone web capture](docs/user-guide/mobile-capture.md) | Send a public web page in an authorised Hermes private chat, then choose a topic | Saved web notes, topic references, and a rebuilt index |
| [Researcher and institution statistics](docs/user-guide/scholars/index.md) | `uv run hydrolitagent scholars resolve/stats/batch ...` | CSV/JSON/Markdown publication statistics plus per-paper audit details |
| [Research evidence cards and theme synthesis](docs/user-guide/features.md) | Use the `hydrology-evidence-cards` and `hydrology-theme-synthesis` skills | L0–L3 human-readable evidence cards, claim audits, and theme dossiers after the human screening gate |

### Maintenance and experimental tools

| Feature | How to start | What you get |
|---|---|---|
| [Runtime and model checks](docs/user-guide/cards/runtime-maintenance.md) | `paths --check`, `cards doctor`, `cards ai-config` | Diagnostics for the product root, converters, runners, and model selection |
| [Knowledge graph (experimental)](docs/development/architecture.md) | `prepare → extract → graph → query` | `graph.json`, an interactive HTML view, and query results |
| [Paper reproductions](docs/user-guide/features.md) | Enter `equation_from_data/` or `google_floodhub/` | Reproduction code and results for the two paper examples |

Paywalled downloads (ScienceDirect / Wiley / Nature and similar) need a browser and an institutional session; see [Paper PDF download](docs/user-guide/download-pdf.md).

## Showcase

Follow the main line — ingest, read, organize, publish, accumulate — and see what each step produces.

### 1. Ingest: download and add to Zotero

A DOI, arXiv ID, or title becomes a downloaded PDF and a Zotero entry. The PDF is attached as `linked_file`, so it uses no cloud quota.

![A linked_file attachment under a Zotero item](docs/assets/screenshots/zotero-ingest.webp)

[Paper ingestion pipeline →](docs/user-guide/paper-pipeline.md)

### 2. Read: search your own library

Twelve MCP tools: search, browse collections, read full text and annotations.

![Items in a Zotero collection](docs/assets/screenshots/zotero-query.webp)

[Zotero MCP tools →](docs/user-guide/mcp-tools.md)

### 3. Organize: read closely, write a weekly review

A batch of new papers is read in full, grouped by theme, and turned into analysis cards and a WeChat draft.

![Weekly review: new papers grouped by theme](docs/assets/screenshots/weekly-review.png)

[Literature workflows →](docs/user-guide/literature.md)

### 4. Publish: animated explainers and Bilibili

Two Chinese animated explainers from the same workflow, 1080p landscape, with narration and subtitles, as two parts of one upload:

| [![DrLIM explainer](docs/assets/showcase/drlim.jpg)](https://www.bilibili.com/video/BV1njWu6dEv7?p=1) | [![CPC explainer](docs/assets/showcase/cpc.jpg)](https://www.bilibili.com/video/BV1njWu6dEv7?p=2) |
|---|---|
| **DrLIM** · Hadsell, Chopra, LeCun, CVPR 2006 — learning invariant mappings with a contrastive loss · [Watch part 1 →](https://www.bilibili.com/video/BV1njWu6dEv7?p=1) | **CPC** · van den Oord, Li, Vinyals, DeepMind 2018 — predicting the future in latent space with InfoNCE · [Watch part 2 →](https://www.bilibili.com/video/BV1njWu6dEv7?p=2) |

Podcast audio can also be rendered to video and uploaded to Bilibili:

![Bilibili watch page after a successful upload](docs/assets/screenshots/bilibili-page.png)

[Paper video →](docs/user-guide/paper-video.md) · [Bilibili upload →](docs/user-guide/literature.md)

### 5. Accumulate: evidence cards, topics, reading layer

One paper produces one card; several cards cluster into a candidate topic. These are Obsidian screenshots with the product root opened as a vault (`outputs/cards/`, `outputs/reading/themes/`):

| [![Evidence card: properties, status, prose](docs/assets/screenshots/card-top.png)](docs/user-guide/cards/reading-in-obsidian.md) | [![Candidate theme page](docs/assets/screenshots/theme-page.png)](docs/user-guide/cards/unified-theme-pool.md) |
|---|---|
| **Evidence card** · the status banner comes from `validation.json` (`PASS` / `FAIL`), not from the model's self-assessment. `uv run hydrolitagent cards run prepare` | **Candidate topic** · several cards cluster into one topic; every claim carries an `EV-` evidence id you can trace back. `uv run hydrolitagent cards themes-run` |

The reading-layer home lists every card, one per line:

![Reading layer home: one card per line](docs/assets/screenshots/reading-layer-home.png)

[Evidence cards and topics →](docs/user-guide/cards/index.md) · [Reading in Obsidian →](docs/user-guide/cards/reading-in-obsidian.md)

### 6. Researcher and institution statistics

Query OpenAlex by person or institution and summarize output, author position, and research direction.

![Terminal output of publication statistics](docs/assets/screenshots/scholars-stats.webp)

[Publication statistics →](docs/user-guide/scholars/index.md)

### 7. Video notes

A Bilibili video or a local file becomes a transcript, proofread chapters, prose, and matched figures. You approve before it enters the vault.

![Chinese notes and figures produced by the video-notes pipeline](docs/assets/screenshots/video-notes-pipeline-dsh.webp)

[Video notes →](docs/user-guide/video-notes.md)

### 8. Topic source index

Create topics with `topics new` and add materials with `topics add`, or write `topics/<slug>/mapping.toml` by hand; the generator gathers paper topic pages, video notes, materials, and links into one index. It never touches the evidence chain, and reruns are idempotent.

![A generated topic source index page for an AI Scientist topic: paper themes, videos, materials, and links](docs/assets/screenshots/topics-index-ai-scientist.png)

[Topic source index →](docs/user-guide/topics.md)

## Command-line examples

```bash
# Start the Zotero MCP server on port 8002
uv run python -m hydrolitagent.zotero.server

# Download a PDF and add it to Zotero
uv run python scripts/download_paper.py --doi "10.1016/j.jhydrol.2023.130249" --sync

# Resolve a Zotero paper and inspect card settings
uv run hydrolitagent cards paper-input --user-library --item-key ABCD1234 --json
uv run hydrolitagent cards ai-config --json

# Build the reading index or check publication statistics
uv run hydrolitagent cards index --json
uv run hydrolitagent scholars resolve --name "Zhang San" --json

# Create a topic, add materials, and search by keyword
uv run hydrolitagent topics new ai-scientist --title "AI Scientist learning path"
uv run hydrolitagent topics search "AI Scientist" --json

# Phone web-capture protocol (called by Hermes)
uv run hydrolitagent capture --help
```

For additional commands, see the [feature manual](docs/user-guide/features.md), the [quick-start guide](docs/getting-started/quickstart.md), and [repository architecture](docs/development/architecture.md). Project agent skills live in [skills/](skills/).

## Documentation and tests

```bash
uv run mkdocs serve
uv run mkdocs build --strict
uv run pytest
```

The Zotero integration tests require a running local Zotero instance and suitable library fixtures. See [the test source](tests/test_zotero_local_api_integration.py).

## Contributing and license

Contributions are welcome. Open a pull request describing the change and include only material you have permission to share. mylibrary is licensed under the **GNU Affero General Public License v3.0**. See [LICENSE](LICENSE).
