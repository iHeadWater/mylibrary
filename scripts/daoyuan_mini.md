# 在一台 Mac mini 上启动 MyLibrary 服务

适合运行 MyOpenClaw 的 Mac mini。MyLibrary 自己启动两个 Linux 容器，API 接收道元的任务，Worker 串行执行 PC 程序。测试时另起一个临时容器模拟客户端。CC 飞总和道元容器都不运行视频处理进程。

## 先验证能否启动

在 **Mac 宿主机** 上打开与本说明同版本的仓库根目录。需要 Python 3、OpenSSL、Docker Desktop、Compose v2.24 或更新版本。启动器只接受本机 Docker socket 和默认构建器。首次构建会下载镜像和依赖。预留至少 12 GiB 主盘可用空间。

```sh
python3 scripts/daoyuan_service.py smoke
```

1. 为本次检查创建临时目录、内网证书和单独的 Compose 项目。清空给测试容器的模型凭据，两个网络均不允许外网访问。
2. 等待 API 和 Worker 健康，客户端通过 HTTPS 提交一条虚构题录。Worker 调用 PC 快读卡程序，客户端读取正文。预期返回 `"sample": "ready"`。
3. 同时重启两个容器，再次检查证书、令牌、任务状态和正文。预期返回 `"restored": true`。退出时清理测试容器、网络和临时文件，保留构建镜像。
4. `video_configured=false` 和 `reason=SMOKE_ONLY` 表示视频已禁用。此项验证启动和通信，不验证宿主的 APFS、正式资源限额、视频平台或模型授权。可在 Linux Docker 主机运行同一检查。

## 在 Mac 上常驻

```sh
python3 scripts/daoyuan_service.py up
python3 scripts/daoyuan_service.py status
```

如果刚用同一版本完成上面的构建，可加 `up --no-build`。代码升级后重新执行完整的 `up`。等待旧任务结束后再升级。启动器只管理 `mylibrary-mini` 项目，不重启 MyOpenClaw，不挂载飞书、Drive、Zotero、代码目录或 Docker socket。

- **无密钥可启动。** `status=online`、`reason=MODEL_NOT_CONFIGURED` 表示服务连通，视频不可用。要启用视频，在宿主的受控环境提供 `DASHSCOPE_API_KEY` 和 `DEEPSEEK_API_KEY` 后再运行 `up`。仅 Worker 接收这两个变量。每次重新执行 `up` 都使用当时的环境。启动器不自动加载仓库的 `.env`，也不会从其他 Agent 提取凭据。不要把密钥粘贴到飞书或参数中。
- **视频配置检查。** 预期 `version=3d791f3.1`、`video_configured=true`、`endpoints_called=false`。此时尚未验证百炼或 DeepSeek 的付费权限。视频任务需要本人授权，平台访问、转写或画面理解失败时停止。不要在道元容器自行下载或处理视频。
- **同机有资源开销。** 模型推理使用云端接口。Mac mini 上的 Worker 负责下载、音视频处理、截图和渲染。Worker 上限为 2 核、4 GiB 内存，API 上限为 1 核、512 MiB 内存，每个容器最多 128 个进程。给 Docker Desktop、macOS 和其他 Agent 保留余量。容器限制无法保证其他进程永不受影响。
- **任务盘。** 首次 `up` 在 `~/.local/share/mylibrary-mini/` 下创建最大 8 GiB 的 APFS 稀疏磁盘映像 `jobs.sparseimage`。队列、媒体工作副本和待确认结果共用该容量。镜像层、Docker 日志和 Drive 上的原件不在任务盘内。启动前核对宿主剩余空间、挂载点、卷标识及容器实际看到的容量和 cgroup v2 限制。任务盘缺失或超限时拒绝处理。勿将任务目录换为无限额的共享文件夹。
- **macOS Docker Desktop（VirtioFS）容量核对。** 容器内 `statvfs('/jobs')` 会报告宿主卷的总容量，而不是 8 GiB APFS 镜像的大小，因此不能据此判断任务盘上限。`up` 在 macOS 上先由宿主校验 `check_disk()`（挂载点、卷标识、总容量与可用空间），确认无误后才传入 `MINI_HOST_CHECKED_VOLUME=1`；容器仍强制校验 cgroup v2 资源上限和 `/jobs/.volume` 卷标识，并按 `/jobs` 内实际常规文件字节数对照 7800 MiB 配额计算剩余空间（不跟随符号链接）。Linux 或手动 Compose 部署保持由容器内 `statvfs` 强制执行容量检查。
- **重启。** 容器设置了 `unless-stopped`。Mac 整机重启可能解除磁盘映像挂载，Docker Desktop 启动后重新执行 `up`。映像未挂载时不会自动创建替代目录。执行中的任务被中断后需要重新确认，避免重复计费。

暂停服务时执行以下命令。保留私有配置、任务盘和历史记录。

```sh
python3 scripts/daoyuan_service.py stop
```

## 给 MyOpenClaw 的接入信息

服务启动后，`mylibrary-mini_access` 是专用 Docker 内网，API 为 `https://mylibrary-api:8765`。宿主机没有开放端口。前面的 `status` 用临时客户端从同一网络检查。此时 MyOpenClaw 还未接入。

1. 在 MyOpenClaw 的部署配置中，给 `hermes-daoyuan` 增加这个外部网络，保留它已有的网络。只允许受信的道元客户端接入。无需把 Worker 加入 Agent 的网络。不要把 Docker socket 授予聊天机器人。
2. 宿主私有的 `~/.local/share/mylibrary-mini/client/worker.json` 包含该服务的证书和令牌。由部署端只读提供给道元进程的 `$HERMES_HOME/mylibrary-video/worker.json`，权限 0600 或 0400，归运行用户或 root 所有且可读。应使用只给道元容器的单独挂载，避免写入所有 profile 共享的目录。不要输出内容、发到聊天、提交到仓库或挂载整个 `server/`。不要修改系统证书库。证书有效期为一年，到期前需安排宿主和客户端同步换证。
3. 按[道元客户端说明](daoyuan_video.md)安装或升级并刷新技能。在本人飞书私聊执行 `pc-doctor`。同机模式的 `pc-open` 返回 `delivery=chat`。飞书中分页阅读正文、图注和时间点，确认归档后在 Obsidian 查看配图。Docker 内网域名不能直接在手机浏览器打开。需要网页预览可使用[有受信 HTTPS 域名的部署](daoyuan_worker.md)。

## 故障检查

| 现象 | 处理 |
| --- | --- |
| `LOCAL_DOCKER_REQUIRED` | 核对 Docker Desktop 的本地 context、socket 和默认 builder。不要把部署切换到远端。 |
| `HOST_LOW_SPACE`、`NODE_LOW_SPACE` | 分别检查 Mac 主盘和任务盘可用空间。保留未归档结果与原件。 |
| `JOB_VOLUME_REQUIRED`、`JOB_VOLUME_MISMATCH`、`JOB_VOLUME_MISSING` | 检查原磁盘映像和 Docker Desktop 文件共享，确认容器看到了正确的挂载。不要删除卷标识或换空目录。 |
| `RESOURCE_LIMIT_REQUIRED` | 核对 Docker Desktop 的 Linux 容器 cgroup v2 是否实际支持 CPU、内存及进程上限。 |
| `INVALID_SERVICE_CONFIG` | 证书、私钥或令牌缺失或不匹配。保留原配置，停止升级。 |
| `SERVICE_COMMAND_FAILED` | 查看失败命令的前一条错误。可用 `docker ps -a --filter label=com.docker.compose.project=mylibrary-mini` 查看状态，仅检查这两个容器的启动日志。不要输出完整容器环境或展开后的 Compose 配置。 |
