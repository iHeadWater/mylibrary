# 前提与配置

先安装基础依赖。第一次使用可以先查看主题库，再按任务准备 Zotero、模型或服务凭据。每项功能的操作和产物见[功能手册](../user-guide/features.md)。

## 一、安装基础依赖

准备 Git、**Python 3.12–3.14** 和 [uv](https://docs.astral.sh/uv/)。在终端执行：

```bash
git clone https://github.com/iHeadWater/mylibrary.git
cd mylibrary
uv sync --locked
uv run hydrolitagent topics config show --json
uv run hydrolitagent topics list --json
```

最后两条命令只读查看库位置和已有主题。写入前先[确认主题库](../user-guide/topics.md#vault)，再按[5 分钟上手](quickstart.md)建立第一个主题。暂时不建库时，也可以[体验内置练习](quickstart.md#try)。后续命令都在仓库根目录运行。

> Windows 沙箱可能限制对同步盘等外部目录的写入。若 `paths --check` 失败，见[环境排障](troubleshooting.md)。

## 二、按能力看还要什么

| 你要做的事 | 额外需要 | 凭据放哪 |
|---|---|---|
| **建立主题、添加文件或链接** | 选择一个可用的[主题库根目录](../user-guide/topics.md#vault) | 无需模型密钥或 Zotero |
| **查 Zotero 条目和批注** | [Zotero MCP](../user-guide/mcp-tools.md) 的 10 个 Web API 工具需读权限 | `.env` 中的 `ZOTERO_API_KEY`、`ZOTERO_LIBRARY_ID` |
| **读本机索引全文和附件文件信息** | 另外 2 个工具需运行 Zotero Desktop 并允许其他应用通信 | 本机设置 `ZOTERO_LOCAL_BASE_URL=http://127.0.0.1:23119` |
| **下载 + 入 Zotero**（入库） | Zotero Web API 写权限、论文目录和 Zotero Desktop 中的链接附件根目录 | `.env`：`GDRIVE_PAPERS_PATH` |
| **机构访问下载 PDF** | **Playwright 浏览器**（首机一次 `uv run playwright install chromium`）+ 任意有订阅的机构会话 | 见 [论文 PDF 下载](../user-guide/download-pdf.md) |
| **文献卡与主题卡** | Zotero Desktop **正在运行**且**允许其他应用通信**；`direct` 执行者需要 **DeepSeek API key**（或其它 OpenAI 兼容 endpoint）。PDF 由 Python（PyMuPDF）先转换成 Markdown，**不需要 Poppler**；`cards run` 的 `in_session` 路径不需要任何 key | `.env`：`DEEPSEEK_API_KEY`（`direct`）；`in_session` 不需要 —— **都不进 Git** |
| **深度处理**（精读 / 公众号） | 看产出而定：**智谱**（配图）、**微信公众号**（发布） | `.env`：`ZHIPUAI_API_KEY` · `WECHAT_APPID` + `WECHAT_APPSECRET` 等 |
| **B 站投稿** | 安装 `ffmpeg` 和 `biliup` 并登录一次 B 站 | 见 [文献深度处理](../user-guide/literature.md) |
| **论文动画课** | `uv sync --locked --extra paper-video`，另装 Node.js 20+（含 npm）和 FFmpeg（含 FFprobe），再按[论文动画课指南](../user-guide/paper-video.md)运行配置命令 | 默认 Edge 配音无需 API key |
| **视频下载** | `uv sync --locked --extra video-notes`、FFmpeg 和 FFprobe。YouTube 还需 Node.js 22+ 或 Deno 2.3+ | [只下载媒体](../user-guide/video-notes.md#download)无需模型密钥 |
| **本机视频笔记** | 视频下载依赖、DeepSeek，可选百炼转写与视觉。`--cloud off` 仍会用 DeepSeek | [视频笔记](../user-guide/video-notes.md#models) |
| **独立视频服务** | 下载依赖，完整图文任务另需 DeepSeek 和百炼。可用 stdio 或 HTTP | [HTTP 私有客户端配置](../user-guide/video-service.md#http) |
| **扫描件 OCR / 复杂版面** | `uv sync --locked --extra ocr --extra layout`（可选） | 见 [文献卡与主题卡](../user-guide/cards/index.md) |
| **网页笔记与本地采集** | 本地 CLI `hydrolitagent capture` 保留；共享库可通过通用 MCP `web_note` 归档（未发布候选，真实网关接入尚未完成） | 本地采集不要求 Zotero、Drive 或模型密钥；共享服务凭据由宿主私有提供 |
| **共享主题/归档 MCP 服务** | 可选：Windows 本机只读服务或 Linux/Docker 只读+显式发布容器；独立 Worker 可选 | 见 [共享主题查询与通用 MCP 接入](../user-guide/library-service.md) · [共享归档与迁移](../user-guide/library-archive.md) |
| **科研品味训练** | [内置练习](../user-guide/research-taste.md)只需基础依赖。备课查询用[主题库](../user-guide/topics.md#vault) | 无需模型密钥 |

逐字段的环境变量清单见[配置参考](../user-guide/config.md)。
按对应指南使用环境变量或宿主私有凭据文件。不要把密钥写进源码、发到聊天或提交到仓库。

## 三、按需配置 `.env`

第一次使用时，把仓库根目录的 `.env.example` 复制为 `.env`。已有 `.env` 时直接编辑，保留原有配置。

`.env` 已被 Git 忽略。只填写上表中当前任务需要的字段。

```bash
# 通过 Zotero Web API 检索条目或写入时需要
ZOTERO_API_KEY=xxxxxxxxxxxxxxxxxxxxxxxx
ZOTERO_LIBRARY_ID=1234567
ZOTERO_LIBRARY_TYPE=user          # user（默认）或 group

# Zotero 本地全文检索（可选；需 Zotero Desktop 运行）
# 只填 host 根，/api/users/0 由服务自己补。旧名 ZOTERO_LOCAL_API_URL 仍兼容。
#   裸 host  -> http://127.0.0.1:23119
#   容器内   -> http://host.docker.internal:23119
ZOTERO_LOCAL_BASE_URL=http://127.0.0.1:23119

# 同步 PDF 时需要，替换为已有的论文目录
GDRIVE_PAPERS_PATH=D:/Research/Papers
```

**Zotero API key 怎么拿**：[zotero.org/settings/keys](https://www.zotero.org/settings/keys) →
**Create New Private Key**，按需选取文库和笔记读取权限。入库还要允许写入。记下 Key 和页面顶部的 **User ID**（数字）。

**入库还要在 Zotero 里配一次**：Preferences → Advanced → Files and Folders →
**链接附件根目录**（Zotero 里叫 Linked Attachment Base Directory）设成与 `GDRIVE_PAPERS_PATH` **同一个**路径；
并确认 ZotMoov / 「自动重命名并移动附件」对该文件夹**关闭**。

> 容器部署可与裸 host 共用一份凭据文件 `~/.config/zot/config.toml`
> （`[zotero] library_id / api_key`）；可用 `ZOTERO_CONFIG_PATH` 改路径。
> 裸 host **无需 TOML**，脚本在无 TOML 时自动回退 `.env`。

## 四、验证

```bash
uv run python -c "import pyzotero; print('pyzotero OK')"    # 依赖装好了吗
uv run hydrolitagent paths --check                          # 产物根能不能写（Windows 沙箱自查）
uv run python scripts/download_paper.py --setup-check       # 入库前再运行，会联网查询 Zotero 并试写、删除目录探针文件
```

`paths --check` 失败时按[环境排障](troubleshooting.md)处理 —— 那里给出原因判定与修复命令。

文献卡那条线的自检不需要你的论文或模型账号，见[文献卡与主题卡](../user-guide/cards/index.md)。

## 下一步

- [建立主题和添加资料](../user-guide/topics.md)
- **入库**（下载 PDF → Zotero）：[论文入库流水线](../user-guide/paper-pipeline.md)
- **完整功能地图**：[功能手册](../user-guide/features.md)
- **读库 / 精读 / 内容产出**：[用户指南总览](../user-guide/index.md)
- **文献卡与主题卡**：[文献卡与主题卡](../user-guide/cards/index.md)
