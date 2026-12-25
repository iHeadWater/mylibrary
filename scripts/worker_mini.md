# Mac mini 任务盘与隔离 Worker 部署

适合运行多客户端宿主的 Mac mini。MyLibrary 使用独立 Linux 容器：查询/发布服务通过受信内网接收任务，Worker 串行执行视频与快读卡程序。模型凭据只给 Worker；客户端、查询服务和 API 容器都不运行视频处理进程。宿主入口为 `scripts/worker_service.py`（子命令 `smoke`、`up`、`status`、`stop`，可用只读 `--help` 查看参数），Compose 文件为 `docker/compose.worker-mini.yml`、`docker/compose.worker.yml` 与 `docker/Dockerfile.worker`。通用接入和迁移见 `integrations/mcp/README.md` 与[共享归档、Worker 与迁移切换](../docs/user-guide/library-archive.md#worker-deployment)。真实宿主与受信网关接入尚未完成，不要把示例或模拟网关当作已上线服务。

## 先验证能否启动

在 **Mac 宿主机**上打开与本说明同版本的仓库根目录。需要 Python 3、OpenSSL、Docker Desktop、Compose v2.24 或更新版本。启动器只接受本机 Docker socket 和默认构建器；拒绝远端 Docker daemon/context 和自定义 builder。首次构建会下载镜像和依赖，建议预留至少 12 GiB 主盘可用空间。

```sh
python3 scripts/worker_service.py smoke
```

1. 为本次检查创建临时目录、内网证书和单独的 Compose 项目。清空给测试容器的模型凭据，两个网络均不允许外网访问。
2. 等待 API 与 Worker 健康，客户端通过受信 HTTPS 提交一条虚构题录；Worker 调用快读卡程序，客户端读取正文。预期返回 `"sample": "ready"`。
3. 同时重启两个容器，再次检查证书、令牌、任务状态和正文。预期返回 `"restored": true`。退出时清理测试容器、网络和临时文件，保留构建镜像。
4. `video_configured=false` 和 `reason=SMOKE_ONLY` 表示视频已禁用。此项验证启动和通信，不验证宿主的 APFS、正式资源限额、视频平台或模型授权。

## 在 Mac 上常驻

```sh
python3 scripts/worker_service.py up
python3 scripts/worker_service.py status
```

如果刚用同一版本完成构建，可加 `--no-build`。代码升级后重新执行完整的 `up`，并等待旧任务结束。启动器只管理独立 Worker 项目，不重启宿主其他服务，不挂载聊天平台、Drive、Zotero、代码目录或 Docker socket。

- **无密钥可启动。** `status=online`、`reason=MODEL_NOT_CONFIGURED` 表示服务连通，视频不可用。要启用视频，在宿主的受控环境提供 `DASHSCOPE_API_KEY` 和 `DEEPSEEK_API_KEY` 后再执行 `up`。仅 Worker 接收这两个变量。每次重新执行 `up` 都使用当时的环境；启动器不自动加载仓库 `.env`，也不从其他服务提取凭据。不要把密钥粘贴到聊天、参数或日志中。
- **视频配置检查。** 预期 `version=3d791f3.1`、`video_configured=true`、`endpoints_called=false`。此时尚未验证云端模型或第三方平台的付费权限。视频任务需要主人独立授权；平台访问、转写或画面理解失败时停止。不要在客户端容器自行下载或处理视频。Mac mini 保留 `runner-health` 的完整卷与资源校验；`standalone-runner-health` 只用于独立 Linux `compose.worker.yml`（见 `scripts/worker.md`）。
- **同机有资源开销。** 模型推理使用云端接口。Worker 负责下载、音视频处理、截图和渲染，上限为 2 核、4 GiB 内存；API 上限为 1 核、512 MiB 内存，每个容器最多 128 个进程。给 Docker Desktop、macOS 和其他任务留余量；容器限制无法保证其他进程永不受影响。
- **任务盘。** 首次 `up` 在私有宿主目录下创建最大 8 GiB 的 APFS 稀疏磁盘映像 `jobs.sparseimage`。队列、媒体工作副本和待确认结果共用该容量；镜像层、Docker 日志和 Drive 原件不在任务盘内。启动前核对宿主剩余空间、挂载点、卷标识及容器实际看到的容量和 cgroup v2 限制。任务盘缺失或超限时拒绝处理。勿将任务目录换为无限额的共享文件夹。
- **macOS Docker Desktop（VirtioFS）容量核对。** 容器内 `statvfs('/jobs')` 会报告宿主卷的总容量，而不是 8 GiB APFS 镜像的大小，不能据此判断任务盘上限。`up` 在 macOS 上先由宿主校验 `check_disk()`（挂载点、卷标识、总容量与可用空间），确认无误后才传入 `MINI_HOST_CHECKED_VOLUME=1`；容器仍强制校验 cgroup v2 资源上限和 `/jobs/.volume` 卷标识，并按 `/jobs` 内实际常规文件字节数对照 7800 MiB 配额计算剩余空间（不跟随符号链接）。Linux 或手动 Compose 部署保持由容器内 `statvfs` 强制执行容量检查。
- **重启。** 容器设置了 `unless-stopped`。Mac 整机重启可能解除磁盘映像挂载；Docker Desktop 启动后重新执行 `up`。映像未挂载时不会自动创建替代目录。执行中的任务被中断后需要重新授权确认，避免重复计费。

暂停服务时执行以下命令。保留私有配置、任务盘和历史记录。

```sh
python3 scripts/worker_service.py stop
```

## 网络与凭据边界

同机 Worker 启动后，`mylibrary-mini_access` 是仅由 Worker API 与共享发布服务使用的专用 Docker 内网；API 使用内网 HTTPS 地址 `https://mylibrary-api:8765`，宿主机不开放端口。

- **只允许发布容器加入 Worker 网络并加载 `worker.json`**：共享服务宿主执行同机发布 `up --publish --worker` 时，只有 `publisher` 容器加入 `mylibrary-mini_access`，并只读挂载宿主私有 `~/.local/share/mylibrary-mini/client/worker.json` 到 `/publish/worker.json`。运维专用临时 `probe` 服务（tools profile / smoke/status）是例外，也通过该内网执行只读检查。
- **普通 PC 与网关不接入 Worker 网络**：普通 PC 客户端和网关只连接共享 MCP 服务（`/mcp`），分别使用自己的 `clients/<id>/client.json` 与可信网关的 `gateway/<id>/gateway.json`。它们不加入 `mylibrary-mini_access`，不挂载 `worker.json`，不持有 Worker 令牌或 Worker 网络访问权；查询 API 容器也不加入 Worker 网络。
- 不要把 Worker 加入客户端/网关网络；不要把 `worker.json` 放进通用客户端导出、共享 profile 目录、聊天、日志或仓库；不要把 Docker socket 授予任何容器或聊天机器人。
- 同机 Mini 的 `worker.json` 由 `worker_service.py` 生成，必须是宿主私有普通文件（权限 `0600` 或 `0400`，由运行服务的同一宿主用户持有且仅该用户可读；不要由 root 或其他用户持有，也不要把 root 所有的 `0600` 文件挂载给非 root 服务）。文件**含三个字段** `origin`、`token`、`ca_pem`：`origin` 固定为 `https://mylibrary-api:8765`，`ca_pem` 用于校验 Mini 服务端证书。
- Mini 证书有效期一年。续期或轮换证书/令牌时，须同步更新服务端证书以及服务端/客户端 `worker.json` 中的 `origin`、`token`、`ca_pem`，两份 `worker.json` 必须一致；缺字段或不匹配会在启动或连接时报 `INVALID_SERVICE_CONFIG` / `INVALID_NODE_CONFIG`。不要输出文件内容或把令牌放进命令行参数、日志和聊天。
- 只有连接外部 Linux 标准受信 TLS Worker 的 `--worker-client` 文件是**两个字段** `origin` 和 `token`（不含 `ca_pem`）；不要把同机 Mini 的三字段文件删掉 `ca_pem` 后当作远端配置，也不要把二字段文件用于 Mini。
- 客户端通过通用 MCP 接口工作（见 `integrations/mcp/README.md` 和[通用 MCP 接入](../docs/user-guide/library-mcp.md)）：先只读检查，再申请任务、分别取得原片备份/计算/归档同意、看稿和提交。模型不能自行批准，也不能从工具参数指定路径、身份或凭据。
- 连接另一台独立 Linux Worker 时不要复用本机 Mini 网络或三字段 `worker.json`；应按 `scripts/worker.md` 准备二字段 `--worker-client` 文件。
- 手机工作流在切换后需等待 MyOpenClaw 等宿主项目单独接入可信网关；不要安装旧手机直连客户端或使用旧的私有会话入口。

## 故障检查

| 现象 | 处理 |
| --- | --- |
| `LOCAL_DOCKER_REQUIRED` / 远端 daemon/builder 被拒 | 核对本机 Docker context、socket 和默认 builder；不要把部署切到远端。 |
| `HOST_LOW_SPACE`、`NODE_LOW_SPACE` | 分别检查宿主主盘和任务盘可用空间，保留未归档结果与原件。 |
| `JOB_VOLUME_REQUIRED`、`JOB_VOLUME_MISMATCH`、`JOB_VOLUME_MISSING` | 检查原磁盘映像和 Docker Desktop 文件共享，确认容器看到正确的挂载；不要删除卷标识或换空目录。 |
| `RESOURCE_LIMIT_REQUIRED` | 核对 Docker Desktop 的 Linux 容器 cgroup v2 是否实际支持 CPU、内存及进程上限。 |
| `INVALID_NODE_CONFIG` / `INVALID_SERVICE_CONFIG` | 证书、私钥或令牌缺失/不匹配；保留原配置，停止升级。 |
| `SERVICE_COMMAND_FAILED` | 查看失败命令的前一条错误；只检查本项目的容器启动日志，不要输出完整容器环境或展开的 Compose 配置。 |
