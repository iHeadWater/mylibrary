# MyLibrary 独立视频服务

只需取一份本地视频时，直接用[视频下载命令](video-notes.md)。需要多个客户端提交任务、接收进度和展示配图时，启动视频服务。两者均可脱离知识库运行。服务接收 YouTube 和 B 站单集链接，已有本地文件请用 `video run <文件>`。

## 本机启动

在仓库根目录运行。使用 Python 3.12 到 3.14、ffmpeg、ffprobe 和 Node.js 22+ 或 Deno 2.3+。下载不要求模型配置。服务生成完整笔记需要 DeepSeek 文本处理和百炼云端转写、视觉处理。配置方法见[视频笔记](video-notes.md)。即使本机安装了 Whisper，服务任务也不会回退到本地转写。直接执行 `video run` 时仍可按需选择 `--cloud` 模式。

```sh
uv run --locked --extra video-notes hydrolitagent video setup --json
uv run --locked --extra video-notes hydrolitagent video download "https://youtu.be/X4SyCMN4P8Y" --json
```

下载器只在显式配置后使用 `MYLIBRARY_YOUTUBE_COOKIES_FILE`（Netscape 格式）和 `MYLIBRARY_YOUTUBE_PROXY`。将本人有权使用的配置存放在项目和知识库之外。原文件只读，yt-dlp 只操作临时副本。遇到平台验证要求时停止并核查访问权限。

## MCP

将以下配置加入支持 stdio 的客户端，替换项目路径。原生 stdio 使用本机用户身份 `local`，仅供受信本机程序。多个本地 stdio 客户端共用该身份及其任务。如需客户端隔离，使用下文的 HTTP 凭据。

```json
{
  "mcpServers": {
    "mylibrary-video": {
      "command": "uv",
      "args": ["run", "--directory", "<项目根目录>", "--locked", "--extra", "video-notes", "hydrolitagent", "video", "mcp"]
    }
  }
}
```

本机默认状态目录为 `~/.mylibrary/video`，可用 `MYLIBRARY_VIDEO_STATE` 指定用户私有的本地绝对路径。目录包含 SQLite 数据库和各任务的媒体、文本、图片，勿放进知识库或共享同步盘。原生服务自动管理消费进程。指定 `--external-worker` 时，另用相同状态目录启动 `uv run --locked --extra video-notes python -m hydrolitagent.video_service.worker`。

## HTTP 和远程 MCP

创建私有 UTF-8 JSON 文件，并将其绝对路径写入 `MYLIBRARY_VIDEO_CLIENTS_FILE` 环境变量。每个客户端分配独立的随机令牌，可用 `python -c "import secrets; print(secrets.token_urlsafe(32))"` 生成。下列占位符必须替换。Windows 限制文件 ACL 至本人、SYSTEM 和 Administrators，Linux/macOS 使用文件权限 0600。变更凭据后重启 API。

```json
{
  "desktop": {"token": "<独立随机令牌>", "relay": false},
  "trusted-app": {"token": "<另一个独立随机令牌>", "relay": true}
}
```

```sh
uv run --locked --extra video-notes hydrolitagent video serve
```

默认地址为 `http://127.0.0.1:8767`。除 `GET /healthz` 外，所有请求都要提供 `Authorization: Bearer <token>`。Streamable HTTP MCP 使用 `/mcp`。远程连接需经受信 TLS 反向代理，并将上游 Host 固定为本机地址。勿直接暴露明文端口。

| MCP 工具 | HTTP | 输入 |
|---|---|---|
| `check_video_environment` | 通过 MCP 调用 | 无 |
| `get_video_info` | POST /v1/videos/info | url |
| `download_video` | POST /v1/videos/download | url、request_id |
| `submit_video_job` | POST /v1/jobs | url、request_id |
| `get_video_job` | GET /v1/jobs/{job} | job |
| 仅限授权代传端 | POST /v1/jobs/{job}/approve | confirmation、event_id |
| `authorize_video_job` | POST /v1/jobs/{job}/authorize | confirmation |
| `read_video_preview` | GET /v1/jobs/{job}/preview?offset=0 | offset 为字符位置 |
| `read_video_image` | GET /v1/jobs/{job}/images/{image} | image 从 1 开始 |
| `cancel_video_job` | POST /v1/jobs/{job}/cancel | 无额外参数 |

HTTP 的路径参数无需在 JSON 请求体中重复。MCP 工具调用时将对应的 job、image 放在参数中。首次提交使用新 request_id，网络重发沿用原值。下面的 PowerShell 示例只创建计算申请。

```powershell
$headers = @{ Authorization = "Bearer $env:VIDEO_CLIENT_TOKEN" }
$body = @{ url = "https://youtu.be/X4SyCMN4P8Y"; request_id = "example-001" } | ConvertTo-Json
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8767/v1/jobs -Headers $headers -ContentType application/json -Body $body
```

## 授权、预览和交接

1. `download_video` 是显式下载请求，直接排队，不调用模型。服务下载到状态目录的 `<job>/work/media.mp4`。接口仅返回元数据，不返回主机路径或原片字节。
2. 完整图文任务先返回 `needs_consent`。向用户展示来源、计费风险和上限。本人可在宿主交互终端运行 `uv run --locked --extra video-notes hydrolitagent video approve <job> --client desktop`。stdio 任务省略 `--client`。使用与服务相同的状态目录。
3. 只有明确授予 `relay` 的外部应用可替用户提交独立确认事件。应用必须验证用户身份、展示请求、等待单独的人工操作，再发送唯一 event_id 和当前 confirmation。此权限意味着服务信任应用对人工操作的核验，不应交给能自主生成确认事件的模型。MCP 不提供代传批准工具。
4. 原客户端通过 authorize 提交 confirmation 后才会执行。批准一小时有效。失败后检查 error 和 stage，重试完整任务需使用新的确认和事件。下载失败重试使用新的 request_id。
5. `ready` 后按 next 翻页直至 null，再读取全部 images。MCP 返回实际 JPEG，HTTP 的 jpeg 字段为 Base64。完整图文任务在私有工作目录生成 note.md、note.html 和 images。
6. 服务不会写入知识库。需要归档时先展示完整结果及目标，单独取得用户确认，使用现有导入和主题流程。主机可先用 `video import --work-dir <任务工作目录> --vault <库根>` 预演。保留或清理下载缓存由部署者管理。

## Docker

用独立 Compose 项目从仓库根目录构建，宿主机设置 `MYLIBRARY_VIDEO_CLIENTS_FILE`，配置文件需可由容器 UID 11003 读取。API 和 Worker 共用持久卷 `/state`。模型环境变量只提供给 Worker。模型处理需设置 `DASHSCOPE_API_KEY`、`DEEPSEEK_API_KEY` 及对应端点。容器没有本地 Whisper。

```sh
docker compose -f docker/compose.video.yml up -d --build --wait
docker compose -f docker/compose.video.yml exec api python -m hydrolitagent.video_service setup --json
docker compose -f docker/compose.video.yml exec api python -m hydrolitagent.video_service approve <job> --client desktop
docker compose -f docker/compose.video.yml down
```

若需要 cookies，设置文件路径，给所有 Compose 命令追加第二个配置文件，例如 `docker compose -f docker/compose.video.yml -f docker/compose.video-download.yml up -d --build --wait`。只有 Worker 挂载该文件。代理可单独配置。不要用 `down -v` 清理仍有待确认任务的服务。

## 失败诊断

| 代码 | 处理 |
|---|---|
| YOUTUBE_BOT_CHECK / YOUTUBE_AUTH_REQUIRED | 核对平台验证或登录提示，不推断为超时长 |
| METADATA_DURATION_UNKNOWN | 来源未报告有效时长。共享服务停止，PC 直接下载在已确认身份和格式时可限量尝试 |
| UNSUPPORTED_DURATION | 检查是否超过服务 7200 秒上限或短到无法抽帧 |
| JS_RUNTIME_MISSING / JS_COMPONENT_MISSING | 检查 Node.js 或 Deno 版本，恢复锁定的 video-notes 依赖 |
| COOKIES_INVALID / PROXY_UNAVAILABLE | 检查本机配置是否可用，勿将凭据贴入日志或会话 |
| DOWNLOAD_TIMEOUT / DOWNLOAD_SIZE_EXCEEDED | 本机未知时长试下载上限 30 分钟、2 GiB、720p，并保留 1 GiB 剩余空间 |
| MEDIA_INVALID | 保留原件，检查音视频轨、文件完整性和对应 meta.json，必要时换空目录重新下载 |
| CLOUD_UNAVAILABLE / CLOUD_FALLBACK_BLOCKED | 核对 Worker 的百炼配置、端点和权限。服务不会自行切换模型，重新计算需再次批准 |
| INVALID_AUTH_CONFIG | 核对配置路径、文件权限、令牌唯一性和客户端名。local 保留给 stdio |
