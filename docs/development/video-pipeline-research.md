# Deep Research：中文长视频 → 笔记流水线技术选型

> 日期：2026-12-06 · 深度：标准（Thorough）· 场景：B 站技术讲座/科普，20–60 分钟
> 目标：把当前 23 分钟视频约 10 分钟的处理时间压下来，同时不牺牲中文笔记质量与配图精度。

## Executive Summary

当前流水线的瓶颈不在“写笔记”，而在**转写**与**重复看图**：这台机器上，23 分钟视频的 5.5 分钟花在 CPU 版 faster-whisper small（含首次 484 MB 模型下载），约 2 分钟花在 346 帧、70 次视觉模型调用上。GPU（RTX 4070 SUPER 12 GB）存在，但 `cublas64_12.dll` 缺失，CUDA 实际不可用。

外部生态已经给出三条成熟度不同的路径：

1. **字幕优先**：B 站有 `ai-zh` AI 字幕，但需要登录 cookie；有字幕时转写从分钟级降到秒级。这是最高杠杆，但受登录与字幕覆盖率限制。
2. **中文 ASR 换型**：SenseVoice-Small 在 CPU 上约 17× 实时（官方基准）；本机实测 23 分钟音频 **27.8 秒（约 50× 实时）**，以校对稿为参照 CER 4.73%，显著优于 Whisper small 的 9.01%；中文 CER 7.81%，明显优于 Whisper-large-v3 的 20.02%。Qwen3-ASR（Apache-2.0）与 FireRedASR2 精度更高但集成更重。
3. **关键帧去重**：pHash 去重可把 346 帧压到 86 帧（阈值 4）或 50 帧（阈值 8），视觉调用相应减少 4–7 倍；场景切分在这条动画讲解视频上只找到 4 个切点，不能单独依赖。

推荐**平台无关的最小改动方案**：保留现有笔记写作与配图编排，只替换入口三件事——无登录字幕的顺手尝试 → SenseVoice/Qwen3-ASR 换型 → pHash 预筛后再送视觉模型。不引入 cookie、浏览器扩展或平台专用登录流程；YouTube 这类能直接拿到字幕的就省一步，拿不到的一律走 ASR。预期 23 分钟视频从约 10 分钟降到 **2–3 分钟**，中文识别更准，DeepSeek 视觉调用减少一个数量级。视频原生大模型（Gemini agentic / Qwen3-VL）可以作为“选段与大纲”的第二方案，但不建议直接替换整条可溯源的本地流水线。

## Key Findings

1. **字幕只能当“顺手加速”，不能当主路径。** YouTube 的自动字幕通常无登录可取；B 站 AI 字幕需要登录，本机 `--cookies-from-browser` 被 Chrome/Edge 的 App-Bound Encryption 挡住。为一条字幕引入 cookie 导出/浏览器扩展，对“YouTube + B 站 + 本地文件”混合场景不划算。工程上只做 `yt-dlp --write-auto-subs` 的无登录尝试，失败即走 ASR。
2. **SenseVoice-Small CPU 比 Whisper 快一个数量级且更准。** FunASR 官方对比：SenseVoice-Small CPU 17.2× 实时、CER 7.81%；Whisper-large-v3 CER 20.02%（turbo 21.71%）。**本机实测 23 分钟音频 27.8 秒（约 50× 实时）；以现有校对稿为参照，CER 4.73%，Whisper small 为 9.01%；「测度」18 vs 6、「体积」22 vs 10（校对稿均为 18/22）。**GPU 上 SenseVoice 169.6×、Paraformer-Large 119.6×。
3. **Qwen3-ASR 是许可证最干净的中文强模型。** 0.6B/1.7B，Apache-2.0，单段最长 20 分钟，128 并发下 2000× 吞吐；中文 CER 2.4–5.9%（多基准）。FireRedASR2 精度更高（AISHELL-1 0.57–0.64%，WenetSpeech 4.3–4.5%），但更重、许可证需单独确认。
4. **faster-whisper GPU 只差一层 DLL。** `pip install nvidia-cublas-cu12 nvidia-cudnn-cu12` 即可；官方建议 large-v3-turbo + `BatchedInferencePipeline`，批量推理约再快 4 倍。本机 CUDA 模型能加载，但 encode 时报 `cublas64_12.dll not found`。
5. **场景切分不适合动画讲解。** ffmpeg 在 0.25 阈值下只找到 4 个场景切换；这条视频的“翻页”是渐变动画，不是硬切。pHash 去重更可靠：346 帧 → 86（距离 >4）/ 61（>6）/ 50（>8）。
6. **BiliNote 是 GitHub 上最接近的开源成品。** MIT、7.9k stars，支持 B 站/YouTube/抖音/本地文件；Fast-Whisper（CUDA）/MLX/Groq/BCut 多引擎；截图按 6 秒间隔采样，再拼成 **3×3 网格**（带时间戳）交给模型选插入点；输出 Markdown + 时间戳跳转。它是 Web/桌面应用，不是库；PyPI 上的 `bilinote-cli` 是第三方分支，不是官方 CLI。
7. **`lecture-to-notes` 的架构与我们的最接近。** MIT、早期项目（124 stars）：faster-whisper + 感知去重 + Surya OCR + 本地 VLM + 幻灯片与逐字稿对齐，输出带引用的笔记与双视图 HTML。它验证了“去重 + OCR + 布局对齐”这条路，但只在一台 Windows + 8 GB GPU 上验证过，不宜直接当依赖。
8. **`video-text-extractor`（vte）是另一条可借鉴的流水线。** PySceneDetect 场景切分 + 均匀采样 + pHash 去重 + 启发式/VLM 分类 + OCR（VLM 主、Tesseract 校验）+ 逐字稿主题分段，输出 Markdown + manifest；Ollama 优先（`qwen2.5vl:7b`）。
9. **VideoLingo 强在字幕/配音，不在笔记。** Apache-2.0、18k+ stars，Qwen3-ASR + ForcedAligner、三遍翻译、TTS，适合作为“字幕与时间轴”参考，不是笔记生成器。
10. **视频原生模型已经可用且便宜。** Gemini 低分辨率约 100 tokens/秒，1M 上下文可吃约 3 小时；23 分钟约 14 万 tokens，输入成本在“几美分”量级；`agentic` 模式对长视频最多省 88% token。Qwen3-VL-plus 262K 上下文、文本时间戳、约 ¥1/百万输入 token。它们适合做“通读选段/大纲”，但画面截图仍要本地抽，时间戳也可能幻觉。

## Detailed Analysis

### A. 字幕：只做无登录的顺手尝试

- YouTube 通常有自动字幕，`yt-dlp --write-auto-subs` 无登录即可；B 站大多要登录；抖音/快手不确定。
- 设计：在 `resolve_target` 之后尝试一次 `yt-dlp --write-auto-subs --sub-langs <auto>`，**不传 cookie、不要求登录**；成功则交给现有 `asr.ensure_transcript(subs=...)`，失败静默走 ASR。
- 不引入浏览器扩展、cookie 文件、平台专用 API；这些会把“处理任意视频”变成“处理我登录过的平台”。
- 字幕质量仍要校对；技术术语错得多的字幕不如 ASR + 校对。

### B. 中文 ASR 换型

| 模型 | 中文 CER（公开基准） | CPU 速度 | 许可证 | 集成 |
|---|---|---|---|---|
| SenseVoice-Small 234M | 7.81%（FunASR 对比） | 17.2× 实时 | FunASR Model License 1.1（非 OSI，商用需署名） | FunASR / sherpa-onnx |
| Paraformer-Large 220M | 10.18%（同上） | GPU 119.6× | paraformer-zh 为 Apache-2.0 | FunASR |
| Qwen3-ASR 0.6B/1.7B | 2.4–5.9%（多基准） | 128 并发 2000× | Apache-2.0 | transformers/vLLM，较重 |
| FireRedASR2 | AISHELL-1 0.57–0.64% | 重 | 需单独确认 | 重 |
| Whisper large-v3/turbo | 20.02% / 21.71% | GPU 13.4×（v3） | MIT | 最成熟 |

结论：**不想装 CUDA 就用 SenseVoice-Small CPU**（80 秒量级）；**想许可证干净就 Qwen3-ASR**；**想最少改动就 faster-whisper GPU + cublas/cudnn**。三者都可保留 Whisper 作为兜底。

### C. 关键帧与配图

- 场景切分：本视频只有 4 个硬切，不适合作为唯一信号。
- pHash 去重：346 → 86（>4）/ 61（>6）/ 50（>8）。建议阈值 4–6，保留“渐变但内容不同”的画面，同时砍掉大量近似帧。
- OCR 文本变化：对幻灯片/代码类内容最准，可作为第二信号（RapidOCR 轻量，PaddleOCR 更重）。
- 网格化：BiliNote 用 3×3 网格 + 时间戳，一次调用看 9 帧；我们当前是 5 张独立图/次。网格能进一步减少调用数，但需要合成图与时间戳绘制。
- 推荐顺序：pHash 预筛 → 必要时 OCR 文本变化 → 5–9 帧/次批量描述。按 86 帧、9 帧/次计算约 10 次视觉调用（当前约 70 次）。

### D. 视频原生大模型

- Gemini：低分辨率 ~100 tok/s，1M 上下文约 3 小时；`agentic` 模式按需取帧/转写，长视频更省；时间戳用 `MM:SS`。适合“通读全片、选关键段、写大纲”。
- Qwen3-VL-plus：262K 上下文、长视频、文本时间戳，国内访问与计费更友好；23 分钟视频在上下文内。
- 但：输出是“模型说看到了什么”，不是可核验的逐帧描述；截图仍需本地抽；时间戳可能漂移；数据要出本机。
- 合理定位：用视频原生模型做 **大纲与选段**，用本地 ASR/字幕做 **逐字稿事实源**，用本地抽帧做 **最终配图**。不要用它一次性替代整条链路。

### E. 开源成品怎么用

- **BiliNote**：适合直接拿来跑“B 站→笔记”做对照；但它是应用，不是库，接入我们的产物体系（`sources/videos/`、`media/videos/`、topic refs）需要二次开发。可借鉴其 3×3 网格与 6 秒采样。- **video-text-extractor / lecture-to-notes**：适合借鉴“去重 + OCR + 对齐”的架构；后者与我们的目录/双视图最接近，但早期项目。
- **VideoLingo**：只在“字幕时间轴/翻译”层面参考，不用于笔记。
- **slidegeist / video2slides / course2md / Docling video pipeline**：幻灯片抽取的备选，适合“课件型”视频；对动画讲解的收益不如 pHash 去重。

### F. 云端视频理解：给链接/文件就能分析

结论先说：**这类服务有，但“粘贴任意网页链接就能分析”并不普遍**。大多数 API 要的是 `video_url`（指向 mp4 的直接链接）或上传文件；平台页面链接（B 站/YouTube 的 watch 页）只有少数服务原生支持。

| 服务 | 视频输入 | 链接支持 | 中文 | 成本量级 | 适合 |
|---|---|---|---|---|---|
| **Gemini** | 上传 / YouTube URL | YouTube 原生；B 站需先下载 | 好 | 23 分钟低分辨率约 14 万 input tokens，Flash 量级几美分 | YouTube 长视频、通读选段 |
| **Qwen3-VL-plus / qwen3.8**（DashScope） | `video_url` / 文件 | 直接媒体 URL；B 站需下载 | 好 | ¥1–3/百万 input tokens，23 分钟约 ¥0.1–1 | 国内、B 站下载后上传 |
| **Kimi K3**（Moonshot） | `video_url` | 直接媒体 URL | 好 | 按 token | 国内、长视频 |
| **Seed 2.x / 豆包**（火山方舟） | `video_url` | 直接媒体 URL | 好 | 按 token | 国内 |
| **DeepSeek 官方 API** | **不支持视频**（仅部分托管方支持） | — | — | — | 不要围绕它做视频 |
| **DeepSeek V4.1 Flash（火山/BytePlus 托管）** | 文件 ID，≤50 MB，16–1280 帧 | 托管方能力 | 好 | 按 token | 已用火山生态时 |
| **TwelveLabs** | 直接媒体 URL（不支持平台分享页） | 仅直接 mp4；≤2–4 小时 | 一般 | 索引 $2.50/小时 + 分析 $1.75/小时；免费 600 分钟 | 可检索的视频索引 |
| **VideoDB** | YouTube / 公共 URL / 本地 / 直播 | 支持 YouTube 与公共 URL | 一般 | $20/月含额度 | 视频检索、切片、Agent |
| **Azure Video Indexer** | 公共 URL / SAS / 上传 | 支持公共 URL | 好 | 按分钟 + LLM token | 企业、合规 |
| **NotebookLM** | YouTube URL | 仅 YouTube | 一般 | 免费 | 基于转写的问答，不出图 |

关键取舍：

- **DeepSeek 官方 API 不支持视频输入**（图片可以，视频会 400）；只有火山/BytePlus 这类托管方给 DeepSeek V4.1 Flash 加了视频能力（≤50 MB、抽帧、时间戳）。所以“用 DeepSeek 直接看视频”这条路，要么换托管方，要么回到抽帧+图片。
- **`video_url` 不是“网页链接”**：TwelveLabs 明确不支持平台分享页；Qwen/Kimi/Seed 的 `video_url` 也要直接媒体 URL。真正能直接吃 YouTube 页面链接的是 Gemini 和 NotebookLM；B 站页面链接基本都要先 `yt-dlp` 落地。
- **云端模型给的是“报告”，不是我们的产物**：它不会自动产出 `sources/videos/` 笔记、`media/videos/` 配图、topic refs；要接进现有体系，仍需要本地抽帧与写文件。
- **成本不是问题，网络与数据才是**：Gemini/Qwen 处理 23 分钟视频的输入成本都在“几美分到几毛钱”量级；真正的约束是能否稳定访问、视频是否允许出境、以及模型对公式/图表的还原是否可核验。

**对本案的建议**：如果主要处理 YouTube，Gemini 是“给链接就能分析”的最短路径；如果主要处理 B 站/国内站点，用 **Qwen3-VL 或火山方舟**，流程仍是 `yt-dlp` 下载 → 上传/直链 → 让模型出时间戳大纲与分节笔记，配图继续本地抽。DeepSeek 官方 API 不作为视频方案。

**本机已验证（2026-12-06，私有 MaaS 端点）**：`llm-ai1wblgsozjwvo6j.cn-beijing.maas.aliyuncs.com` 的 OpenAI 兼容接口列出 195 个模型，包含 `qwen3-vl-plus`、`qwen3.8-max`、`qwen3.8-omni-flash`、`qwen3-asr-flash-realtime`、`fun-asr-flash`、`kimi-k3` 等。实测：

- 文本：`qwen3-vl-plus` 正常；
- 单帧图片：base64 `image_url` 正常，能准确读出 `μ(□)=Volume`；
- 本地视频：**base64 `video_url` 直接可用，不需要公网 URL**；30 秒片段正常，2 分钟 / 1.8 MB 片段 22.8 秒返回带时间戳的中文分段描述，公式与幂集结构识别准确。
- **云端 ASR：`qwen3-asr-flash` 走 OpenAI 兼容 `chat/completions`，`input_audio.data` 用 data URI 即可；5 分钟 mp3（64 kbps）8.6 秒转完，23 分钟按 5 块估算约 43 秒。** 限制是单次 ≤5 分钟 / ≤10 MB base64、一次一个音频；`/audio/transcriptions` 在该端点 404。原生 `fun-asr-flash` 在补上 `parameters.format` 后调通：60 秒 2.7 秒、5 分钟 14.1 秒，返回句级/字级时间戳，因此最终选用它做云端 ASR。

这意味着“整段视频分析”不必先上 OSS：按 2–5 分钟切块、逐块 base64 发送即可；也可以只把 `qwen3-vl-plus` 用于帧描述，替换 DeepSeek vision。云端 ASR 则让整条链路可以完全脱离本地模型，代价是网络依赖与音频上传。

## Contrarian Views And Risks

- **字幕不一定更好**：技术讲座的术语、公式、口音，平台 AI 字幕可能错得比 Whisper+校对更多。应做 A/B，而不是默认字幕优先。
- **SenseVoice 许可证不是 OSI**：FunASR Model License 1.1 允许商用但要求署名、含终止条款；若要干净，Qwen3-ASR（Apache-2.0）更稳。
- **pHash 会误杀**：渐变出现的公式/曲线可能被判定为“近似”；阈值过低会丢关键图。建议保留 OCR/文本变化作为第二信号，并对“布局段”人工抽检。
- **GPU 不是免费提速**：cublas/cudnn 约 1 GB DLL，版本错配会反复报错；如果只跑中文，SenseVoice CPU 更简单。
- **BiliNote 的截图与笔记风格不可控**：它的目标是通用笔记，不是“可溯源、带图注、进主题库”的证据型笔记；直接替换会丢失现有质量约束。
- **视频原生模型有幻觉与合规风险**：时间戳、数字、公式都可能错；数据出境/上云需确认。

## Open Questions

1. 无登录时各平台的字幕覆盖率：YouTube / B 站 / 抖音 / 本地文件分别能拿到什么格式、命中率多高。
2. SenseVoice vs Qwen3-ASR vs Whisper-large-v3 在本领域术语（概率测度、PDF、产流）上的实测 CER，需要 3–5 分钟人工标注样本。
3. Gemini / Qwen3-VL 对 23 分钟视频的实际输入 token 与账单，需要在控制台核对。
4. 是否值得把 DeepSeek flash vision 换成 Qwen3-VL（中文图表理解可能更好），还是保持现状只做批量化。
5. BiliNote 的 3×3 网格在我们的“先描述、再编排”两段式里是否真的省时，还是只适合它的一步式生成。

## Sources

- BiliNote（GitHub，MIT，7.9k stars）：https://github.com/JefferyHcool/BiliNote
- BiliNote 源码（截图 3×3 网格、6 秒间隔）：本地 clone `backend/app/utils/video_reader.py`、`backend/app/services/note.py`
- bilinote-cli（第三方 PyPI 分支，非官方）：https://pypi.org/project/bilinote-cli/
- FunASR vs Whisper 中文基准（SenseVoice 17.2× CPU、CER 7.81%）：https://www.funasr.com/en/blog/funasr-vs-whisper-benchmark.html
- Qwen3-ASR 开源博客（0.6B/1.7B、20 分钟、2000× 吞吐）：https://qwen.ai/blog?id=qwen3asr
- FireRedASR2 论文（AISHELL-1 0.57–0.64%、WenetSpeech 4.3–4.5%）：https://www.alphaxiv.org/abs/2501.14350
- ASR 2025–2026 选型长文（中文系统对比）：https://ruoqijin.com/blog/asr-deep-dive-2025-2026
- faster-whisper CUDA 依赖与批量推理：https://github.com/SYSTRAN/faster-whisper/issues/584
- Gemini 视频理解（token 数学、agentic、时间戳）：https://aistudio.google.com/docs/video-understanding
- Qwen3-VL-plus（262K、长视频、价格）：https://help.aliyun.com/zh/model-studio/qwen3-vl-plus
- video-text-extractor（PySceneDetect + pHash + OCR/VLM）：https://pypi.org/project/video-text-extractor/
- lecture-to-notes（faster-whisper + 感知去重 + Surya OCR + 本地 VLM）：https://github.com/drpwchen/lecture-to-notes
- awesome-video-to-slides（幻灯片抽取工具清单）：https://github.com/itsyujay/awesome-video-to-slides
- VideoLingo（Apache-2.0，字幕/配音，Qwen3-ASR）：https://github.com/Huanshere/VideoLingo
- Docling video pipeline（Whisper + 场景变化抽帧）：https://docling-project.github.io/docling/_generated/examples/video_pipeline/
- SenseVoice / Qwen3-ASR 许可证对比：https://speechtotext.dev/compare/sensevoice-vs-qwen3-asr/
- B 站字幕需要登录（yt-dlp 提示）与下载工具：https://github.com/lululu811/bilibili-subtitle-downloader
- TwelveLabs 定价（索引 $2.50/小时、分析 $1.75/小时）：https://www.twelvelabs.io/pricing
- TwelveLabs Analyze 文档（直接媒体 URL，不支持平台分享页）：https://docs.twelvelabs.io/v1.3/docs/guides/analyze-videos-and-images/videos
- VideoDB（YouTube/公共 URL 摄入、分析器与检索）：https://videodb.io/blog/ai-agent-watch-youtube
- 多模型视频理解现状（Gemini/Qwen/Kimi/Seed 支持，DeepSeek/GPT/Claude/Grok/GLM 不支持）：https://docs.apiyi.com/en/live/2026-10/video-understanding-multi-model
- 火山方舟 DeepSeek V4.1 Flash（视频 ≤50 MB、16–1280 帧）：https://docs.volcengine.com/docs/ark/deepseek-v4-1-flash?lang=zh
- Azure AI Video Indexer LLM 总结：https://learn.microsoft.com/azure/azure-video-indexer/prompt-overview

## 本机实测（2026-12-06，BV1wJK16UEjC，23:06）

| 项 | 结果 |
|---|---|
| faster-whisper small CPU int8 | 577 段，5.5 分钟（含 484 MB 模型下载） |
| SenseVoice-Small ONNX CPU | 1386s 音频 → **27.8s（RTF 0.020）**；CER vs 校对稿 **4.73%**（Whisper 9.01%）；「测度」18 vs 6、「体积」22 vs 10 |
| qwen3-asr-flash 云端 | 5 分钟 mp3 → **8.6s**；23 分钟按 5 块估算 **~43s**；单次 ≤5 分钟 / ≤10 MB base64 |
| 抽帧 | 每 4 秒一帧，346 帧 |
| 视觉调用 | 5 帧/次，约 70 次；帧阶段约 2 分钟 |
| pHash 去重 | 346 → 86（>4）/ 61（>6）/ 50（>8） |
| ffmpeg 场景切分 | 0.25 阈值仅 4 个切点 |
| GPU | RTX 4070 SUPER 12 GB；CUDA 模型可加载，encode 报 `cublas64_12.dll` 缺失 |
| B 站字幕 | 未登录只有 danmaku；不把 cookie/扩展作为方案依赖 |

## Rerun Inputs

```yaml
workflow: firecrawl-deep-research
topic: 中文长视频（B站 20–60 分钟）→ 中文笔记+配图流水线选型
depth: thorough
output: markdown
```
