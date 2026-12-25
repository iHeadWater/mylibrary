# 前提与配置

**先配好这一页，再去用任何一项能力。** 这里是全部**公共前提**的唯一出处 —— 各功能页只写「本页额外需要什么」，不再重复。

想先看仓库现在能做什么、每项功能的完整步骤和产物，见[功能手册](../user-guide/features.md)。

## 配好之后怎么用

**打开本项目文件夹，用一个编码 agent 让它替你干活。**

「本项目文件夹」就是你 `git clone` 下来的 `mylibrary` 目录。在**这个目录里**开一个编码 agent ——
任选一个支持终端和本地文件的编码助手 —— 然后**说人话**：

> **Windows 沙箱：** 某些编码助手的 Windows 沙箱可能给工作区目录打 Low 完整性标签，导致写不了仓库外的产物目录
> （同步盘、GDrive）。配好后先跑 `uv run hydrolitagent paths --check`，
> 详见[环境排障](troubleshooting.md)。

> 「把 10.1038/s41586-024-07145-1 下载并入库」 · 「把《某某》这篇做成卡」 · 「看看能聚出哪些主题」

**⚠️ 所有操作都要在 `mylibrary` 目录里做。** 命令与产物路径都以它为基准；在别处运行会找不到依赖。
新开终端先回到这里：

```bash
cd /path/to/mylibrary
```

## 一、通用（每项能力都要）

| 需要 | 说明 |
|---|---|
| **Git** | |
| **Python 3.12–3.14** | `requires-python = ">=3.12,<3.15"` |
| **uv** | [安装指引](https://docs.astral.sh/uv/) |
| **Zotero 桌面版** | 至少运行过一次（生成本地数据库） |

```bash
git clone git@github.com:iHeadWater/mylibrary.git     # 或 https://github.com/iHeadWater/mylibrary.git
cd mylibrary
uv sync --locked
```

> 本仓库只有**一个包 `hydrolitagent`**。入口是 `uv run hydrolitagent …`；
> 文献卡与主题卡走子命令组 `uv run hydrolitagent cards …`。默认路径是 PDF→Markdown（Python + PyMuPDF），
> macOS / Linux / Windows 行为一致，**不需要 Poppler**。

## 二、按能力看还要什么

| 你要做的事 | 额外需要 | 凭据放哪 |
|---|---|---|
| **读 Zotero 库**（MCP 12 个工具） | Zotero **Web API key** | `.env`：`ZOTERO_API_KEY` · `ZOTERO_LIBRARY_ID` |
| **下载 + 入 Zotero**（入库） | 上面那条 + **GDrive 论文目录** + Zotero 里对应的「**链接附件根目录**」设置 | `.env`：`GDRIVE_PAPERS_PATH` |
| **机构访问下载 PDF** | **Playwright 浏览器**（首机一次 `uv run playwright install chromium`）+ 任意有订阅的机构会话 | 见 [论文 PDF 下载](../user-guide/download-pdf.md) |
| **文献卡与主题卡** | Zotero Desktop **正在运行**且**允许其他应用通信**；`direct` 执行者需要 **DeepSeek API key**（或其它 OpenAI 兼容 endpoint）。PDF 由 Python（PyMuPDF）先转换成 Markdown，**不需要 Poppler**；`cards run` 的 `in_session` 路径不需要任何 key | `.env`：`DEEPSEEK_API_KEY`（`direct`）；`in_session` 不需要 —— **都不进 Git** |
| **深度处理**（精读 / 公众号） | 看产出而定：**智谱**（配图）、**微信公众号**（发布） | `.env`：`ZHIPUAI_API_KEY` · `WECHAT_APPID` + `WECHAT_APPSECRET` 等 |
| **B 站投稿** | 安装 `ffmpeg` 和 `biliup` 并登录一次 B 站 | 见 [文献深度处理](../user-guide/literature.md) |
| **论文动画课** | `uv sync --locked --extra paper-video`，另装 Node.js 20+（含 npm）和 FFmpeg（含 FFprobe），再按[论文动画课指南](../user-guide/paper-video.md)运行配置命令 | 默认 Edge 配音无需 API key |
| **视频笔记** | `uv sync --locked --extra video-notes`，并安装 FFmpeg；可选配置 DashScope 云端 ASR/视觉，否则回退本地 | 见 [视频笔记](../user-guide/video-notes.md) |
| **扫描件 OCR / 复杂版面** | `uv sync --locked --extra ocr --extra layout`（可选） | 见 [文献卡与主题卡](../user-guide/cards/index.md) |
| **网页笔记与本地采集** | 本地 CLI `hydrolitagent capture` 保留；共享库可通过通用 MCP `web_note` 归档（未发布候选，真实网关接入尚未完成） | 本地采集不要求 Zotero、Drive 或模型密钥；共享服务凭据由宿主私有提供 |
| **共享主题/归档 MCP 服务** | 可选：Windows 本机只读服务或 Linux/Docker 只读+显式发布容器；独立 Worker 可选 | 见 [共享主题查询与通用 MCP 接入](../user-guide/library-service.md) · [共享归档与迁移](../user-guide/library-archive.md) |
| **只做离线校验** | **以上额外项都不需要** | — |

逐字段的环境变量清单见[配置参考](../user-guide/config.md)。
**密钥一律从环境变量读**，不要写进源码或提交。

## 三、凭据：`.env`

```bash
cp .env.example .env
```

`.env` 已被 Git 忽略。**按上表只填你要用的那几条** —— 空着不是错。

```bash
# 读 Zotero 库（必需）
ZOTERO_API_KEY=xxxxxxxxxxxxxxxxxxxxxxxx
ZOTERO_LIBRARY_ID=1234567
ZOTERO_LIBRARY_TYPE=user          # user（默认）或 group

# Zotero 本地全文检索（可选；需 Zotero Desktop 运行）
# 只填 host 根，/api/users/0 由服务自己补。旧名 ZOTERO_LOCAL_API_URL 仍兼容。
#   裸 host  -> http://127.0.0.1:23119
#   容器内   -> http://host.docker.internal:23119
ZOTERO_LOCAL_BASE_URL=http://127.0.0.1:23119

# 论文入库（必需，仅入库那条线）
GDRIVE_PAPERS_PATH=G:\我的云端硬盘\Documents\Papers\Zotero_Papers
```

**Zotero API key 怎么拿**：[zotero.org/settings/keys](https://www.zotero.org/settings/keys) →
**Create New Private Key** → 勾选 **Allow library access** 与 **Allow notes access** →
记下 Key 和页面顶部的 **User ID**（数字）。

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
uv run python scripts/download_paper.py --setup-check       # 入库链路自检（.env / API / GDrive）
```

`paths --check` 失败时按[环境排障](troubleshooting.md)处理 —— 那里给出原因判定与修复命令。

文献卡那条线的自检不需要你的论文或模型账号，见[文献卡与主题卡](../user-guide/cards/index.md)。

## 下一步

配好通用部分后，按你要做的事往下走：

- **入库**（下载 PDF → Zotero）：[论文入库流水线](../user-guide/paper-pipeline.md)
- **完整功能地图**：[功能手册](../user-guide/features.md)
- **读库 / 精读 / 内容产出**：[用户指南总览](../user-guide/index.md)
- **文献卡与主题卡**：[文献卡与主题卡](../user-guide/cards/index.md)
