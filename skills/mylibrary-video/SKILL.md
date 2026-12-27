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

## 本机导入与主题库

导入到主题前先运行 `uv run hydrolitagent topics config show --json`。实际写入只在 `confirmed` 与 `available` 都为真时继续；未确认时请用户选定并保存主题库，不要自动把默认位置传给 `--vault`。只读预演可直接用明确的 `--vault <路径>` 临时核对。同一任务的所有主题命令使用同一个已确认的 `--vault "<库根>"`，不要在聊天、文档或提交中写出实际个人路径。

1. 先只读预演，不加 `--into-vault`。用 `--match-topics` 列出全部匹配的已有主题，或用重复的 `--topic <标识>` 查看指定的已有主题：

   ```bash
   uv run --locked --extra video-notes hydrolitagent video import <来源> --vault "<库根>" --match-topics --json
   ```

   成功 JSON 含 `operation="video_import"`、`ok=true`、`matched_topics`（全部匹配的已有主题标识，已排序）、`selected_topics`（本次选择，去重并排序）、`dry_run=true`、`note` 和 `exit_code=0`；`note` 是当前机器绝对路径，不要在会话中泄露。预演不写笔记、引用或索引。`--match-topics` 与 `--topic` 不能同时使用；本版本只用于发现预演，带 `--into-vault` 会被 `MATCH_TOPICS_REQUIRES_EXPLICIT_SELECTION` 拒绝。显式 `--topic` 只接受已有主题（不存在返回 `TOPIC_NOT_FOUND`），可选择尚无该视频链接的已有主题，也包括登记在 `topics/_registry.toml` 的任意位置主题。
2. 把全部候选（`matched_topics`）和预演结果展示给用户，请用户确认准确主题列表，并另行取得归档批准。不要把全部候选自动当成已选，也不要替用户归档。
3. 获批后只用明确确认的列表，重复 `--topic` 并加 `--into-vault`：

   ```bash
   uv run --locked --extra video-notes hydrolitagent video import <来源> --vault "<库根>" --topic <主题1> --topic <主题2> --into-vault --json
   ```

   带主题写入会在一次调用中登记、重建并核对选中主题的索引，成功 JSON 含 `ok=true`、`dry_run=false`、`matched_topics`、`selected_topics`、`vault`、`note`、逐主题 `verification` 与 `exit_code=0`（`vault` 和 `note` 是本机绝对路径，不要泄露）。**不需要**再手工运行 `topics add` 或 `topics build`；立即用 `topics show <slug> --json` 或生成页核对，再报告结果。相同命令重复执行会复用同一笔记，不重复追加日志或引用。
4. 目标已手改、无效、生成页被手改，或同一视频 ID 已有冲突笔记时在写入前拒绝（`ok=false`、`exit_code=2`）；写入阶段中途失败返回 `ok=false`、`partial=true`、`recoverable=true`、`failed` 与 `remaining_topics`，不会报告成功。报告原因、失败主题和可重跑恢复状态并停止，不自行清理、覆盖或改用未确认主题。
5. 省略全部主题参数时保持原有独立导入行为；之后需要关联主题时重新按上述预演并取得确认，或使用 `topics add`。`--no-html-link` 可保留不写本机播放器入口。
6. `--link-only` 只刷新已有唯一同源笔记的本机播放器入口，保留正文、配图和导入日志，不改引用、主题归属或视频状态；不能与 `--topic` 或 `--match-topics` 同用，也不要代替主题登记。本机播放器是 `file:///` 地址，只在本机本用户有效，跨设备或共享导入应使用 `--no-html-link`，并避免暴露本机路径。
7. 素材索引区分原始链接、仅笔记和合并条目：原始链接只保存 URL；仅笔记没有 URL 链接；同一视频的原链接与已归档笔记（含播放器）合并为一行。`topics add <URL> --as-link` 强制只保存原始链接；旧笔记和旧占位链接不做追溯迁移。

## 共享库 MCP 归档视频

Windows 本机只读服务不写入，也不提供归档发现或提交；以下只适用于启用发布的可写共享库 MCP，并受现有权限约束。

- 候选发现：对已获授权的视频任务（`job`，否则 `CLOUD_CONFIRMATION_REQUIRED`），或已归档视频来源（`url` / `video_id`），传 `match_topics=true` 与来源调用 `preview_change`。`job` 可另传 `mode`（多模式缺 `mode` 返回 `MODE_REQUIRED`）；`url`/`video_id` 只接受自身键与 `match_topics`，不能加 `mode` 或其他键，且必须已有归档笔记（缺失 `NOT_FOUND`，来源不符 `SOURCE_CONFLICT`）。返回 `status="discovery"` 和已排序的 `matched_topics`；不写库、不签发新批准、不消耗或锁定任务。先向用户展示全部候选，由用户选择。
- 正常预览：传 `job` 或 `url` / `video_id`、主主题 `topic`（或 `new_topic`）、`note`，以及可选的 `additional_topics`（主主题之外、显式选中的已有主题标识列表；不可重复、不能包含主主题，必须配视频来源与主主题）。只有主主题需要解读并写入解读材料，额外主题复用完整来源、登记并重建索引。多主题预览才返回排序的 `selected_topics` 与包含全部改动的 `files`，单主题保持原字段。
- 提交：用户独立批准后，原会话用原 `job` 与 `confirmation` 调用 `commit_change`。提交不能扩大选择；多主题回执包含 `selected_topics`，并保留原主主题、来源、解读与索引字段。未知、重复或无效的额外主题会在改动前失败。
- 只保存原始链接：`link.as_link=true` 即使视频已归档也强制只登记原始链接，不改已有笔记。不要传主机路径或暴露绝对路径；原有权限、重复与过期处理、分页、脱敏和重试规则不变。若预览返回 `INDEX_STALE` 或 `INDEX_CONFLICT`，不要自行重建或覆盖；告知用户需在可信完整本地副本保留手改并对完整库运行 `topics build`、同步后再预览（见[失败恢复](../../docs/user-guide/library-archive.md#index-upgrade)）。

## 完整图文任务

1. 确认视频来源和目标主题。若用户要求查重且已连接知识库，先按视频 ID 查目标主题及已有视频笔记。未连接知识库时，明确说明只能检查服务任务，不能声称已完成库内查重。
2. 调用 `submit_video_job`，传 url 和唯一 request_id。重发同一请求沿用该标识，保存 job。遇到 needs_consent 时展示来源、7200 秒上限和模型计费风险，等待用户另行确认。上限不是实际时长。
3. 提示用户通过宿主终端批准，或由显式获准的应用在独立人工确认后代传。客户端不能自行构造用户同意。用 `get_video_job` 核实 approved，再用当前 job 和 confirmation 调用 `authorize_video_job`。
4. 用 `get_video_job` 查询状态。失败时报告 stage、error 和 attempt，重试需要新的确认。遇到平台访问限制时停止。不要自行切换身份或网络。时长未知不能解释为视频超长。
5. ready 后调用 `read_video_preview`，从 offset=0 开始按 next 翻页，直到 next 为 null。用 `read_video_image` 从 1 读到 images，按正文顺序展示完整内容、时间点、图注和实际图片。若客户端无法显示图片，说明限制并给出可访问的完整预览位置，不把图注当作图片。
6. 在用户看到草稿之后单独确认目标库、主题和入库范围。视频服务不写库。获批后按上面的导入与主题流程执行，完成后回查。未经确认保留私有草稿。

接口映射、容器部署和错误码见 [视频服务使用指南](../../docs/user-guide/video-service.md)。
