# 论文动画课

在 mylibrary 的项目对话里说「把 Zotero 里的《论文题名》做成中文动画课」，或者提供条目键、DOI 或本地 PDF。默认制作横屏 1080p 视频：围绕一个核心机制组织动画，再回到论文原图或实验结果；旁白使用免费 Edge 中文语音，字幕和可编辑工程一并保留。

## 功能

- **输入**：Zotero 论文（可指定群组库）、条目键、DOI，或本地 PDF
- **流程**：确认论文 → 提取原图与关键结果 → 编写讲解稿和场景 → 生成动画 → 中文配音 → 渲染、导出字幕 → 检查
- **产物**：MP4、SRT、可编辑的 Remotion 工程、每条主要说法的出处记录
- **控制**：修改已完成的视频时另开运行以保留原版；中断后可以从原运行目录继续

## 效果示例

下面两期动画课由本工作流生成，均使用免费 Edge 中文旁白、自动字幕和可编辑的 Remotion 工程，合在一个 B 站稿件的两个 P 里：

| [![DrLIM 动画课](../assets/showcase/drlim.jpg)](https://www.bilibili.com/video/BV1njWu6dEv7?p=1) | [![CPC 动画课](../assets/showcase/cpc.jpg)](https://www.bilibili.com/video/BV1njWu6dEv7?p=2) |
|---|---|
| **DrLIM**（CVPR 2006）—— 用对比损失学习不变量映射 · [在 B 站看 P1](https://www.bilibili.com/video/BV1njWu6dEv7?p=1) | **CPC**（DeepMind 2018）—— 在潜空间预测未来 · [在 B 站看 P2](https://www.bilibili.com/video/BV1njWu6dEv7?p=2) |

## 步骤

### 1. 首次配置与更新

先安装 Git、Python 3.12–3.14、uv、Node.js 20+（含 npm）和 FFmpeg（含 FFprobe），并确保它们能在终端调用。使用 Zotero 输入时，还需打开 Zotero Desktop 并开启本地 API。然后在仓库根目录运行：

```powershell
uv sync --locked --extra paper-video
uv run --locked --extra paper-video python scripts/paper_video.py setup
```

同一命令也用于更新。它获取上游默认分支、安装本地渲染依赖，并用一句测试文本验证 Edge 中文语音和 Remotion。新版本通过检查才启用，失败时可继续使用上次成功安装的版本。日常运行沿用本机已验证的版本。上游工作流和工具缓存位于 `.tmp/paper2video/`。

### 2. 准备论文

最省事的方式是在项目对话里直接说：

> 「把 Zotero 里的《论文题名》做成中文动画课。」

agent 会先定位论文并整理输入：Zotero 条目用 `cards paper-input` 和 `scripts/paper_input.py` 生成 READY 记录，只有一个精确匹配时自动继续；有多个候选时会请你选。也可以自己准备：

```bash
# 从 Zotero 单篇输入准备（输入记录见「文献卡」页）
uv run --locked --extra paper-video python scripts/paper_video.py prepare --paper-input paper-input.json

# 或直接给本地 PDF
uv run --locked --extra paper-video python scripts/paper_video.py prepare --pdf paper.pdf
```

命令会打印本次运行的目录，后续所有制作都放在该目录内。

### 3. 生成并收口

agent 在运行目录里完成论文理解、讲稿、`notes/claims.md`、`scenes.json` 和镜头制作，然后运行：

```bash
uv run --locked --extra paper-video python scripts/paper_video.py finish <运行目录>
```

`finish` 会生成或复用配音、按实测旁白时长渲染、导出 SRT，并检查视频技术属性。渲染或配音中断时，按错误提示修复后用同一个运行目录再跑一次。需要真正的终端交互或联网的工具会在这里明确报错，不会静默跳过。

### 4. 验收

1. 打开 `out/` 下的 MP4，抽查画面、字幕和旁白发音。
2. 读 `notes/claims.md`，确认主要说法都有出处，示意图与论文数据有区分。
3. 如需修改，重新打开工程或另开一次运行，不要把已完成版本的产物直接当作新版本。

## 结果

每次生成写到 `outputs/paper2video/<PDF 指纹前缀>/<运行编号>/`：

```text
<运行目录>/
  out/                 # 最终 MP4 和 SRT
  notes/claims.md      # 主要说法的出处
  src/                 # 可编辑的 Remotion 工程
  public/              # 论文图等公开素材
  scenes.json          # 场景清单
  ...
```

技术检查通过只说明视频可以播放、时长和轨道等属性正常，不等于论文内容或旁白知识点已经过人工逐条核对。默认 Edge 中文语音会把旁白文本发送到微软的在线语音服务；介意时不要使用默认语音路径。

## 依赖与耗时

| 依赖 | 安装方式 |
|---|---|
| mylibrary 的 Python 依赖 | `uv sync --locked` 根据仓库的 `uv.lock` 安装到项目 `.venv` |
| 视频 Python 依赖 `edge-tts`、`jieba` 和 `numpy` | `pyproject.toml` 的 `paper-video` 可选依赖组，由 `uv sync --locked --extra paper-video` 安装 |
| Remotion、React 等视频依赖 | 配置流程调用 npm 安装，渲染时使用运行工程的 npm 锁文件；渲染浏览器由 Remotion 按需下载 |
| Git、Node.js、FFmpeg 和 FFprobe | 由使用者在系统中安装 |

一次约 3 分钟、10 个镜头的实测，从 PDF 就绪到成片验收约 **37 分钟**；其中约 32 分钟用于理解论文、编写讲稿和制作镜头，也包含安装运行依赖。中文配音约 7 秒，1080p 渲染和成片检查约 4 分钟。论文复杂度、定制动画数量、依赖下载和电脑性能都会影响耗时。

## 相关

- [文献卡与主题卡](cards/index.md) — 生成 READY 的 `paper-input.json`
- [文献深度处理](literature.md) — B 站投稿、公众号与周报
- [功能手册](features.md) — 所有功能的「做什么 → 怎么做 → 得到什么」
