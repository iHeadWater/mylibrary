# 运行维护

**状态文件、配置与日志。** 日常不必看这一页 —— 出问题、换机器、想改配置时再来。

安装与凭据见[前提与配置](../../getting-started/installation.md)。

![本次运行：paths --check 与 cards doctor 的实际输出](../../assets/screenshots/features/15-runtime-checks-terminal.png){width=820}

## 状态文件在哪

程序自己维护的状态都在**仓库根**：

| 位置 | 是什么 |
|---|---|
| `.runtime/` | 运行区（任务、锁、日志、快照） |
| `outputs/themes/` | 主题池 —— 从 `outputs/themes/index.md` 进，那是给人看的总入口 |

这些文件由程序**原子写入并校验哈希** —— **不要手工编辑**：手改会被判为漂移或冲突，
程序**保留现场而不覆盖**。`.runtime` 不存在是正常的，下次运行按需重建。

主题池只在一次变更的**全部**新版本就绪后才更新注册表；目录里有半成品**不代表**它已成为当前主题。

## 谁读哪份配置

| 命令 | 读什么 |
|---|---|
| `paper-input` | `configs/paper-input.toml` |
| `evidence-validate` | 包内资产 —— **不读**总配置 |
| `evidence-generate` / `themes-run` / `ai-config` | 总配置 `hydrolitagent/cards/assets/config/config.json` |

本机要覆盖后三者，用 `--config` 指向**另一份完整配置**（被 Git 忽略的 `config.local.json`）。它是**完整配置，不是只填几行的补丁文件**；系统**不做隐式合并**。

字段含义见[配置参考](../../development/platform/config.md)与[变量与密钥](../../development/platform/variables.md)。

## 日志

失败诊断写在 `.runtime/logs`，只含**已脱敏**的公开错误与上下文 ——
不保存原始事件、提示词或论文全文，且**不入库**。目录不可写时保留原失败结果并给出警告。

## 换机器

重新 `uv sync --all-packages --locked`、重新登录所选模型 CLI 即可；PDF 由 Python 转换，不需要另外配置 Poppler 路径。
**不要复制别人的 `.venv`、登录文件或账号凭据。**

要处理扫描件（没有文字层的 PDF）时，装两个可选依赖并在配置里把 `converter_id` 设为 `pymupdf-ocr`：

```bash
uv sync --extra ocr      # RapidOCR，约 80 MB，必需：没有它扫描件读不出字
uv sync --extra layout   # Docling，约 2 GB（含 torch），可选：只用来给公式/表格区域画框
```

不装 `layout` 也能识别文字，只是公式区域会保留成噪声文字、不贴图（`LAYOUT_REGIONS_UNAVAILABLE` 警告）。
第一次真正用到版面分析会下载模型（约 300 MB）；访问不了 HuggingFace 时先 `export HF_ENDPOINT=https://hf-mirror.com`。
`cards doctor` 在相应配置打开时会多出 `converter.ocr.*` 与 `converter.layout.*` 两行。

## 边界

- 只有 `evidence-generate` 与 `themes-run --ai-provider direct` 会**调用模型**；
  `paper-input` / `evidence-validate` / `ai-config` / `run prepare|finalize`（单篇或 `--theme`）不调用。
  `themes-run --ai-provider in_session` 等价于一次 `run prepare --theme`，同样不调用模型。
- 这些命令都**不改动 Zotero**、**不提交或推送 Git** —— **本地保存不等于已完成远端备份**。
- 想自查当前模型选择与产物落点：`uv run hydrolitagent cards ai-config --json`
  —— 它只读配置，**不证明**模型服务连通或 CLI 已登录。
