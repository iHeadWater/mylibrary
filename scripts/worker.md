# 独立 Linux Worker 部署

手机或远程客户端提交单条 YouTube/B 站视频、本地视频或快读卡时，发布服务把任务交给独立 Linux Worker；Worker 运行仓库的同一套 PC 处理程序，返回经哈希校验的图文草稿与配图。主人在独立渠道分别批准原片备份、计算和最终归档后，发布服务才写入已绑定的库。本地视频/附件只使用发布服务私有暂存目录，不读取手机 Profile 或附件缓存。

宿主入口为 `scripts/worker_service.py`（`smoke`/`up`/`status`/`stop`）、`docker/compose.worker.yml` 与 `docker/Dockerfile.worker`。接入契约见 `integrations/mcp/README.md`，用户手册见[共享归档、Worker 与迁移切换](../docs/user-guide/library-archive.md)。真实宿主与受信网关接入尚未完成，不要把示例或模拟网关当作已上线服务。

## 选择部署方式

只有一台 Mac mini 时，使用[同机任务盘说明](worker_mini.md)（`scripts/worker_service.py` 与 `docker/compose.worker-mini.yml`）。下文介绍另一台 Linux 主机上的独立 Worker 部署，适用于需要专用机器或独立任务盘的场景。

## 在另一台 Linux 主机部署

需要常在线的 Linux 主机、Docker Compose、受信 HTTPS 域名和独立任务盘。不要在客户端或网关容器中启动 Worker。Worker 不需要聊天平台权限、Drive、rclone、Zotero 或用户的真实库。

1. 在独立主机检出本版 MyLibrary 代码。运维侧将 `MYLIBRARY_DEDICATED_NODE=1`、`MYLIBRARY_NODE_TOKEN`、`DASHSCOPE_API_KEY`、`DEEPSEEK_API_KEY` 提供给 Compose。令牌用独立随机值（如 64 位十六进制）；只给 API 容器节点令牌，只给执行容器模型凭据。不要把这些值放进聊天、仓库、命令行参数或日志。
2. 节点需要能访问目标视频平台、兼容模型端点和文本模型端点。限制出站流量，拒绝访问内网服务及云主机元数据。未验证权限前不要发付费任务。容器内不装本地 Whisper 或模型。专用任务盘设置硬配额并监控空间；Compose 命名卷默认使用 Docker 数据盘，生产应映射至限额卷。单任务运行时有 8 GiB 软上限、512 MiB 空间保留、4 GiB 进程地址空间上限和 4 小时时限；应用巡检不能替代磁盘配额。
3. 从仓库根目录构建并启动。升级时也加 `--build`，不要沿用旧镜像；先等运行任务结束。用 `config -q` 检查语法，避免输出展开后的凭据。

```sh
docker compose -f docker/compose.worker.yml config -q
docker compose -f docker/compose.worker.yml up -d --build --wait --wait-timeout 120
docker compose -f docker/compose.worker.yml exec -T runner python -m hydrolitagent.worker.service standalone-runner-health
```

- 独立 Linux runner 健康检查使用 `standalone-runner-health`：执行专用节点条件检查，核对 `/jobs/heartbeat.json` 是真实、可读且不超过 45 秒的新鲜心跳，不依赖 Mac mini 专属的 `MYLIBRARY_SMOKE` 或卷标记；缺失、过期、未来时间或无效心跳失败。Mac mini 的 `runner-health` 保留完整卷与资源校验，二者不要混用。
- Linux 部署先执行 `docker compose -f docker/compose.worker.yml config -q` 检查语法；`up` 使用 `--wait --wait-timeout 120` 等待容器健康就绪后再手动执行健康检查，避免 `exec` 早于第一个心跳。

4. 用独立主机的 HTTPS 反向代理将该域名的 `/v1/` 和 `/read/` 原样转给回环地址 `127.0.0.1:8765`。只向受信发布服务网络开放 `/v1/`，允许授权预览访问 `/read/`。禁用请求体/响应缓存、请求体落盘、访问日志中的授权头及 Cookie；允许流式上传与长超时，文件最大 2 GiB。不要开放明文公网端口。仅限单主人；API 令牌持有者属于受信客户端，不能发给第三方。
5. 管理员将以下内容作为只读文件提供，必须是普通文件、由共享服务宿主上运行发布服务的同一用户持有且仅该用户可读（权限 `0600` 或 `0400`）；不要由 root 或其他用户持有，尤其不要把 root 所有的 `0600` 文件挂载给非 root 容器。用真实 HTTPS 源站和同一个节点令牌替换示意值；域名后不带路径、查询参数或末尾斜线。文件**只含两个字段** `origin` 和 `token`，使用标准受信 TLS（不含 `ca_pem`）；这一二字段格式只用于外部 Linux 标准 TLS，同机 Mini 的三字段 `worker.json`（含 `ca_pem`）见 `worker_mini.md`。它与设置文件和所有模型凭据分开存放。

```json
{"origin":"https://worker.example.org","token":"由宿主安全注入的节点令牌"}
```

6. 宿主通过通用 MCP 的 `check_worker` 检查 Worker 心跳、版本和视频配置；预期 `version=3d791f3.2`、`video_configured=true`、`endpoints_called=false`。它只检查节点心跳、依赖、版本及配置。付费权限、特定视频是否可访问、Drive 写权限都需另行验证。缺少配置返回 `NODE_NOT_CONFIGURED`。节点离线时保留原任务，禁止客户端自行下载、解析视频或回退本地处理。

## 在共享服务宿主连接远端 Linux Worker

同机 Mac mini 的默认方式是共享服务宿主执行 `up --publish --worker`（不带 `--worker-client`），复用 Mini 的 `mylibrary-mini_access` 网络与 `~/.local/share/mylibrary-mini/client/worker.json`（三字段 `origin`、`token`、`ca_pem`）。连接另一台 Linux 主机时，在上面的独立 Worker 部署完成后，在**共享服务宿主**运行显式远端入口：

```sh
WORKER_CLIENT=/private/worker.json
python3 -m scripts.library_service up --publish --worker --worker-client "$WORKER_CLIENT"
```

- `--worker-client` 只接受由共享服务宿主提供、由该宿主运行发布服务的用户持有的绝对路径私有普通文件：非符号链接、仅一个硬链接，权限 `0600` 或 `0400`，所有者为当前运行用户。内容**仅含** `origin` 和 `token` 两个字段，不得包含 `ca_pem`；`origin` 须为符合现有 `worker.transport` 校验的标准受信 HTTPS 源站（无用户名、路径、查询串、片段或内网 Mini 别名），使用标准受信 TLS。文件权限、大小和重定向/硬链接均受校验；不要输出文件内容或把令牌放进命令行参数/日志。
- 显式指定 `--worker-client` 后走 `docker/compose.library-worker-remote.yml` 叠加：Compose 创建独立出站网络 `worker_remote`，只让 `publisher` 加入并只读挂载 `/publish/worker.json`；API 仅设置 `MYLIBRARY_WORKER=1`，不挂载节点令牌，不启动第二个 Worker，不要求外部 Mini 网络。需要本机桌面回环时再给同一条 `up` 命令加 `--pc`。
- `--worker-client` 仅用于持久 `up --publish --worker`；`smoke` 禁止远端。显式远端模式不会回退使用本机 Mini。
- 远端 Linux Worker 的排空由管理员在该远端主机另行确认；本机迁移/回退工具不会控制远程机器。详细共享服务手册见[共享归档、Worker 与迁移切换](../docs/user-guide/library-archive.md)。

## 工作流边界

- **计算授权与归档确认分开**。无可用字幕时，只有 Worker 配置允许且主人独立批准后，才由 Worker 走云端转写、画面理解和文字整理；平台访问受限或没有可用画面时停下并报告。完整笔记至少需要一张可用截图；时长需满足抽帧条件且不超过两小时。
- **附件与本地文件**先经 `/v1/files` 上传到发布服务私有暂存目录，再由宿主独立批准 `preserve_file` 备份原片并核对长度/哈希；Worker 只接收已校验文件，不接触任意路径。文件变化立即停止。中断后可重新授权续传；取消不删除已备份原片。
- **归档**在主题目录写入本主题解读，在 `sources/videos/` 保留一份完整正文，配图与时间戳逐字稿位于 `media/videos/<笔记名>/`；主题构建器更新引用、主题索引和目录。重复加入其他主题用原 URL 或 `video_id`，保留原文和配图。已有简略笔记需人工核对，禁止静默覆盖。
- **中断**时只查原任务。节点重启不会自动重试付费任务；先核实上一轮费用及状态，再明确授权恢复。发布器逐批回读验证，发布后核对图片与元数据。Drive 不能原子提交多个文件，出现外部改动时暂停，不覆盖、不回滚。
- **保留和清理**：节点正常完成后清理工作副本，图文结果和未完成执行缓存最多暂存七天；取消任务进入清理队列。提交中断时锁定远端产物，直到恢复成功或主人明确放弃恢复。回执出现 `cleanup_pending` 时用 `release_job` 重试解锁。停用前先处理未完成任务，保留任务盘和绑定。

## 组件分工

| 组件 | 负责内容 |
| --- | --- |
| `hydrolitagent.worker.contract` | 允许的结构化参数、能力标识、产物清单、大小及哈希 |
| `hydrolitagent.worker.client` / `transport` | 节点连接、来源识别、提交、授权、查询、取消、重试和预览 |
| `hydrolitagent.worker.node` / `runner` / `reader` | 任务状态、隔离执行、超时和只读预览 |
| `hydrolitagent.worker.pipeline` | 复用 PC 处理程序，校验章节覆盖、全文、布局、截图与逐字稿 |
| `hydrolitagent.worker.delivery` / `hydrolitagent.archive.publication` | 发布目标由写入端推导；图片分批传输，远端不能指定库或任意路径 |

手机工作流在切换后需等待 MyOpenClaw 等宿主项目单独接入可信网关；本仓库不提供旧手机直连或热升级路径，接口说明见 `integrations/mcp/skills/mylibrary-video/SKILL.md`。

## 隔离回归

在独立 Linux 测试机安装 rclone、FFmpeg、PyAV、yt-dlp 和 NumPy 后执行以下测试。真实解码用合成色块和音轨，平台与模型都使用模拟响应；缺少可选依赖时部分用例会跳过。生产节点只部署服务，不运行开发测试。

```sh
uv run --no-sync pytest tests/test_worker_service.py tests/test_v2_worker.py tests/test_v3_deployment.py -rs
```
