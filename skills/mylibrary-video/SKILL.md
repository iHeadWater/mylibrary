---
name: mylibrary-video
description: Use MyLibrary's standalone CLI, MCP, or authenticated video API for downloading and verifying media, requesting video notes, and displaying complete drafts before a separate archive decision.
---

# MyLibrary 视频操作

只处理用户指定的视频。不要改动服务凭据、自动选择知识库、授权付费计算或自动入库。使用同一客户端身份查询任务。不要在会话里索取或粘贴令牌、cookies、代理密码或带签名的媒体地址。

## 模式和费用

默认只生成一个模式。课程 `lecture` 和访谈 `podcast` 含详细正文与全文整理，精读 `brief` 含摘要和精选回看。视频任务可传 `modes` 数组多选，先说明新增处理量、材料范围和计费风险，按批次取得授权。模型由配置提供，不要求用户指定。出错保留进度，不自动更换模型。多份稿件用 `mode` 指定预览与图片的版本，交付前分别核对。归档单独确认一个版本。

本机通过 `video config show` 查看默认设置，`video run` 可重复传 `--mode`。服务端提交用 `submit_video_job` 的 `modes`。本机 `video import` 仅传一个 `--mode`。

## 选择入口

- 只要本机媒体时，运行 `uv run --locked --extra video-notes hydrolitagent video download <URL> --json`。保留返回的 work_dir、媒体路径和核实时长。若需要明确位置，传 `--work-dir <空目录>`。
- 只取字幕时用 `video fetch <URL>`。没有字幕不代表无法生成完整图文。
- 本机已有原片时使用 `video run <原片路径>`。处理已下载的在线视频时，使用原 URL 和相同工作目录以保留来源 ID。直接 run 可调用付费模型，只在用户明确授权后执行。
- 使用视频服务时，通过 `mylibrary-video` MCP 或同一服务的认证 HTTP 接口提交任务。先用 `check_video_environment` 检查环境。只有用户要求单独下载时才发起 `download_video`。申请生成图文不需要提前下载。

## 完整图文任务

1. 确认视频来源和目标主题。若用户要求查重且已连接知识库，先按视频 ID 查目标主题及已有视频笔记。未连接知识库时，明确说明只能检查服务任务，不能声称已完成库内查重。
2. 调用 `submit_video_job`，传 url 和唯一 request_id。重发同一请求沿用该标识，保存 job。遇到 needs_consent 时展示来源、7200 秒上限和模型计费风险，等待用户另行确认。上限不是实际时长。
3. 提示用户通过宿主终端批准，或由显式获准的应用在独立人工确认后代传。客户端不能自行构造用户同意。用 `get_video_job` 核实 approved，再用当前 job 和 confirmation 调用 `authorize_video_job`。
4. 用 `get_video_job` 查询状态。失败时报告 stage、error 和 attempt，重试需要新的确认。遇到平台访问限制时停止。不要自行切换身份或网络。时长未知不能解释为视频超长。
5. ready 后调用 `read_video_preview`，从 offset=0 开始按 next 翻页，直到 next 为 null。用 `read_video_image` 从 1 读到 images，按正文顺序展示完整内容、时间点、图注和实际图片。若客户端无法显示图片，说明限制并给出可访问的完整预览位置，不把图注当作图片。
6. 在用户看到草稿之后单独确认目标库、主题和入库范围。视频服务不写库。获批后使用已有导入和主题命令，完成后回查。未经确认保留私有草稿。

接口映射、容器部署和错误码见 [视频服务使用指南](../../docs/user-guide/video-service.md)。
