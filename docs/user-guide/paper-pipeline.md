# 论文入库流水线

从 DOI / arXiv ID / 标题 / OpenReview / CNKI 中文 DOI / 本地 PDF 到 Zotero 条目和可读 PDF 的完整流程。入库后，Zotero 条目下面挂着 HTML 快照与 **linked_file** 附件，PDF 本体留在本地，不占 Zotero 云端配额：

![Zotero 条目下的 linked_file 附件](../assets/screenshots/zotero-ingest.webp){width=820}

## 最短路径

```bash
# 首次只检查，不下载
uv run python scripts/download_paper.py --setup-check

# DOI：开放获取直接下载；付费墙按需打开浏览器完成机构登录
uv run python scripts/download_paper.py --doi "10.5194/nhess-21-559-2021" --sync

# arXiv；只有标题时 Crossref 检索；OpenReview 会议论文
uv run python scripts/download_paper.py --arxiv 2501.08086 --sync
uv run python scripts/download_paper.py --title "Global prediction of extreme floods in ungauged watersheds" --sync
uv run python scripts/download_paper.py --openreview <forum-url-or-id> --sync
```

不加 `--sync` 只下载 PDF；加 `--sync` 才创建/更新 Zotero 条目并挂 `linked_file`。第一次下载前可以加 `--dry-run`，只解析元数据可以加 `--resolve-only`。

## 流程概览

```text
输入（DOI / arXiv / 标题 / OpenReview / 中文 DOI / 本地 PDF）
  → 解析元数据
  → 下载 PDF（开放获取走 curl；付费墙走浏览器 + 机构会话）
  → 校验 PDF（大小、头部；样张/预览件不当全文）
  → 可选 --sync：复制到 GDRIVE_PAPERS_PATH + 写入 Zotero + linked_file 附件
  → 后续：Zotero Desktop 同步后，cards paper-input 才在本机看得到
```

下载与出版商细节（ScienceDirect、Wiley/AGU、Nature、AMS、CNKI、Copernicus、science.org、SSRN、OpenReview 等）见[论文 PDF 下载](download-pdf.md)；Zotero 查重、附件和索引细节见 [Zotero 入库](zotero-sync.md)。

## 输入方式

### DOI

```bash
uv run python scripts/download_paper.py --doi 10.1038/s41586-024-07145-1 --sync
```

### arXiv

```bash
uv run python scripts/download_paper.py --arxiv 2501.08086 --sync
```

`--batch` 清单每行可放一个 DOI、裸 arXiv 编号、OpenReview URL 或标题。

### 只有标题

```bash
uv run python scripts/download_paper.py \
  --title "Global prediction of extreme floods in ungauged watersheds" --sync
```

标题模式通过 Crossref 解析 DOI。遇到多个候选、空标题键或零重合候选时会列出候选并**退出码 2**，不会猜一个写入 Zotero；此时用 `--doi` 指定。中文标题不要用 `--title` 猜，先查 DOI 或走 CNKI 路径。

### OpenReview 会议论文

```bash
# 新论文：官方 PDF + 会议元数据一步入库
uv run python scripts/download_paper.py --openreview https://openreview.net/forum?id=<id> --sync

# 已有 Zotero 条目（例如先按 arXiv 入库）：批量原地回填会议字段
uv run python scripts/download_paper.py --sync-conference <manifest.csv> --dry-run
uv run python scripts/download_paper.py --sync-conference <manifest.csv> --json
```

OpenReview 的 `venue` / `_bibtex` 提供官方标题、作者、摘要、venue 与年份。`configs/conference_profiles.toml` 按 `venueid` 前缀决定条目类型（会议论文用 `conferencePaper`，TMLR 用 `journalArticle`），并补齐正式刊名或会议字段（`proceedingsTitle`、`conferenceName`）、`publisher` 和 `date`。

回填会原地更新条目，重复运行幂等，默认不改附件和笔记。只有指定 `--refresh-pdf` 才会刷新旧 PDF。可用 `--verify-conference <manifest.csv> --check-pdf --json` 只读核验。新条目的字段映射与适用范围见[论文 PDF 下载](download-pdf.md)的 OpenReview 一节。

### 中文期刊（CNKI 注册 DOI）

```bash
# 解析页能找到刊社文章页时
uv run python scripts/download_paper.py --doi <DOI> --sync

# 只知道刊社文章页或 PDF 直链时
uv run python scripts/download_paper.py --doi <DOI> --landing-url <文章页> --sync
uv run python scripts/download_paper.py --doi <DOI> --pdf-url <PDF 直链> --sync

# 知网独家刊：走已登录的机构会话
uv run python scripts/download_paper.py --doi <CNKI DOI> --cnki --sync
```

CNKI 注册 DOI 不在 Crossref / DataCite，脚本会经 `chndoi.org` 解析题名和刊社链接，再读刊社页面的 `citation_*`。如果解析页只能给出 CNKI 链接（该站点的证书/访问限制会导致自动下载失败），脚本会报错并提示改用 `--landing-url` 或 `--pdf-url`，不会反复空跑。

### 没有 DOI / arXiv 的本地 PDF

实验报告、公司报告、会议讲义等没有标识符的 PDF 用 `--add-from-pdf`：

```bash
uv run python scripts/download_paper.py --add-from-pdf report.pdf \
  --pdf-title "Report title" \
  --pdf-authors "Author A;Author B" --pdf-date 2026-11-24 \
  --pdf-item-type report --pdf-institution "OpenAI"
```

题名省略时依次尝试 PDF 元数据 `/Title` 和首页首行；读不出题名会报错，不会存占位标题。`--pdf-*` 可覆盖题名、作者、日期、条目类型、 venue、机构、报告编号、摘要、标签、文件名和来源 URL；`--pdf-allow-duplicate` 用于库里已有同名 `blogPost` 等情况。按题名去重，重跑会返回已有条目的 key。

### 批量与补缺口

```bash
# 每行一个 DOI / arXiv 编号 / OpenReview URL / 标题
uv run python scripts/download_paper.py --batch list.txt --sync

# 列出最近入库但缺可读 PDF 的条目；--fix 对有 DOI 的重跑下载
uv run python scripts/download_paper.py --missing-pdf --since 2026-11-01 --json
uv run python scripts/download_paper.py --missing-pdf --fix --cnki
```

条目 `extra` 中若写有 `PDF: 不可用`，普通 `--missing-pdf` 仍会列出来，但 `--fix` 会跳过；要重试就删掉该行。

## 只建条目 / 手动补附件

```bash
# 仅元数据建 Zotero 条目（不下载 PDF）
uv run python -m hydrolitagent.zotero.paper_to_zotero --metadata-only "10.1038/s41586-024-07145-1"

# 把本地已有 PDF 挂到已有 DOI 条目
uv run python scripts/download_paper.py --attach paper.pdf --doi 10.1038/s41586-024-07145-1

# 给已有条目挂 GDrive 里的 PDF（linked_file）
uv run python -m hydrolitagent.zotero.zot_link_gdrive <ZOTERO_KEY> <filename>
```

`zotero_sync` 也接受 `--replace`、`--skip-existing`、`--dry-run`、`--json`。重复运行同一 DOI 时：条目缺 PDF 会补挂；已挂且内容相同会幂等跳过；附件内容不同则报冲突，只有 `--replace` 才覆盖。`--attach` 是给已有条目补 PDF，`--add-from-pdf` 则是给没有 DOI 的 PDF 新建条目。

## 元数据来源

- **Crossref**：DOI 的期刊/会议元数据（标题、作者、摘要、卷期页等）。
- **arXiv**：arXiv DOI 的预印本元数据；若 arXiv 元数据里给出正式 DOI，会再用 Crossref 升级元数据。
- **Semantic Scholar**：arXiv 元数据里没有正式 DOI 时，尝试补充已发表 DOI。
- **OpenReview**：会议论文的官方标题、作者、摘要、venue 和年份。
- **CNKI 解析页 + 刊社页面**：中文期刊题名、作者、刊名、卷期页。
- **PDF 元数据 / 首页**：`--add-from-pdf` 的题名兜底；不会用摘要冒充全文。

元数据失败时脚本会报错或退回到已有来源；下载成功但 Zotero 同步失败时退出码为 3，PDF 已经保存在本地。各输入模式的具体失败处理见[论文 PDF 下载](download-pdf.md)。

## 条目类型映射

| Crossref 类型 | Zotero 类型 | 字段路由 |
|---|---|---|
| `journal-article` | `journalArticle` | `publicationTitle`, `volume`, `issue`, `pages`, `ISSN` |
| `proceedings-article` | `conferencePaper` | `proceedingsTitle`, `ISBN`, `ISSN`, `publisher` |
| `book-chapter` | `bookSection` | `bookTitle`, `ISBN`, `publisher` |
| `book` | `book` | `ISBN`, `publisher` |
| 其他 | `preprint` | 期刊信息放入 `extra` 字段 |

!!! warning "conferencePaper 字段注意"
    `conferencePaper` 使用 `proceedingsTitle` 而非 `publicationTitle`；使用 `publicationTitle` 会导致 Zotero API 返回 400。

## 配置

| 配置项 | 位置 | 说明 |
|---|---|---|
| Zotero API 凭据 | `.env`：`ZOTERO_API_KEY`、`ZOTERO_LIBRARY_ID`（或旧的 `~/.config/zot/config.toml`） | 写入 Zotero 条目/附件必需 |
| PDF 目录 | `.env`：`GDRIVE_PAPERS_PATH` | `--sync` 时复制 PDF 到此处 |
| Zotero 链接附件根目录 | Zotero Desktop → 设置 → 高级 → 文件和文件夹 | 设为与 `GDRIVE_PAPERS_PATH` 相同的路径 |
| 浏览器 | `uv run playwright install chromium` | 只有付费墙/机构访问下载才需要 |

完整配置与凭据说明见[前提与配置](../getting-started/installation.md)和[Zotero 配置参考](config.md)。

> 旧版 `scripts/run_paper_pipeline.sh` 依赖外部 `paper-fetch` 项目，仍保留给旧容器/兼容流程；新机器直接用上面的 `scripts/download_paper.py`。容器里的 myopenclaw/Hermes 入口另行保留。

## 排错

| 现象 | 处理 |
|---|---|
| 标题歧义 / 中文题名配到无关论文 | 脚本会列候选并以退出码 2 停止；改用 `--doi`，CNKI DOI 先核对解析页 |
| `--sync` 后 Zotero 里搜不到或 `paper-input` 看不到 | 写入的是 Zotero Web API；在 Zotero 中同步一次，再用 `paper-input --item-key <key>` |
| 付费墙 / WAF / 人机验证 | 按[论文 PDF 下载](download-pdf.md)中的相应出版商流程处理；WAF 拦截后不要连续重试 |
| 只拿到 2 页 preview | 不会作为全文附件挂入；条目保留元数据，可在 `extra` 写 `PDF: 不可用（原因）` 让 `--missing-pdf --fix` 跳过 |
| Windows 写 GDrive 报 `PermissionError 13` | 跑 `uv run hydrolitagent paths --check`，按[环境排障](../getting-started/troubleshooting.md)处理 |
| `--add-from-pdf` 读不出题名 | 用 `--pdf-title` 补题名（扫描件无文字层时无法自动读） |

## 相关文档

- [论文 PDF 下载（机构访问）](download-pdf.md) — 出版商路由、验证、失败模式
- [Zotero 入库（linked_file）](zotero-sync.md) — 查重索引、附件与同步规则
- [功能手册](features.md) — 所有功能的「做什么 → 怎么做 → 得到什么」
- [ADR-0001：linked_file 设计](../adr/0001-zotero-linked-file-sync.md)
