# 独立 Linux Worker 部署（历史文件名）

> **迁移说明**：本文件名来自旧部署入口，为兼容旧链接保留。新架构使用中性入口 `scripts/worker_service.py`、`docker/compose.worker.yml`、`docker/Dockerfile.worker`（旧 `docker/compose.daoyuan-worker.yml`、`Dockerfile.daoyuan-worker`、`scripts/daoyuan_service.py` 属旧名称，第 4 批移除）。第 3 批命令参数以合并后的 `python3 scripts/worker_service.py --help` 为准；接入契约见 `integrations/mcp/README.md`，用户手册见[共享归档、Worker 与迁移切换](../docs/user-guide/library-archive.md)。

手机或远程客户端提交单条 YouTube/B 站视频、本地视频或快读卡时，发布服务把任务交给独立 Linux Worker；Worker 运行仓库的同一套 PC 处理程序，返回经哈希校验的图文草稿与配图。主人在独立渠道分别批准原片备份、计算和最终归档后，发布服务才写入已绑定的库。本地视频/附件只使用发布服务私有暂存目录，不再读取旧手机 Profile 或附件缓存。

## 选择部署方式

只有一台 Mac mini 时，使用[同机任务盘说明](daoyuan_mini.md)（第 3 批入口为 `scripts/worker_service.py` 与 `docker/compose.worker-mini.yml`）。下图/下文介绍另一台 Linux 主机上的独立 Worker 部署，适用于需要专用机器或独立任务盘的场景。

## 在另一台 Linux 主机部署

需要常在线的 Linux 主机、Docker Compose、受信 HTTPS 域名和独立任务盘。不要在客户端或网关容器中启动 Worker。Worker 不需要聊天平台权限、Drive、rclone、Zotero 或用户的真实库。

1. 在独立主机检出本版 MyLibrary 代码。运维侧将 `MYLIBRARY_DEDICATED_NODE=1`、`MYLIBRARY_NODE_TOKEN`、`DASHSCOPE_API_KEY`、`DEEPSEEK_API_KEY` 提供给 Compose。令牌用独立随机值（如 64 位十六进制）；只给 API 容器节点令牌，只给执行容器模型凭据。不要把这些值放进聊天、仓库、命令行参数或日志。
2. 节点需要能访问目标视频平台、兼容模型端点和文本模型端点。限制出站流量，拒绝访问内网服务及云主机元数据。未验证权限前不要发付费任务。容器内不装本地 Whisper 或模型。专用任务盘设置硬配额并监控空间；Compose 命名卷默认使用 Docker 数据盘，生产应映射至限额卷。单任务运行时有 8 GiB 软上限、512 MiB 空间保留、4 GiB 进程地址空间上限和 4 小时时限；应用巡检不能替代磁盘配额。
3. 从仓库根目录构建并启动。升级时也加 `--build`，不要沿用旧镜像；先等运行任务结束。用 `config -q` 检查语法，避免输出展开后的凭据。

```sh
docker compose -f docker/compose.worker.yml config -q
docker compose -f docker/compose.worker.yml up -d --build
docker compose -f docker/compose.worker.yml exec -T runner python -m hydrolitagent.worker.service runner-health
```

（`compose.worker.yml`、`scripts/worker_service.py` 与上述健康检查为第 3 批目标入口；若当前检出尚未合并 T09/T10，请按实际 `--help`、Compose 服务名和容器健康检查输出核对。）

4. 用独立主机的 HTTPS 反向代理将该域名的 `/v1/` 和 `/read/` 原样转给回环地址 `127.0.0.1:8765`。只向受信发布服务网络开放 `/v1/`，允许授权预览访问 `/read/`。禁用请求体/响应缓存、请求体落盘、访问日志中的授权头及 Cookie；允许流式上传与长超时，文件最大 2 GiB。不要开放明文公网端口。仅限单主人；API 令牌持有者属于受信客户端，不能发给第三方。
5. 管理员将以下内容作为只读文件提供，必须是普通文件、归运行用户或 root 所有且仅该用户可读（例如 `0600`）。用真实 HTTPS 源站和同一个节点令牌替换示意值；域名后不带路径、查询参数或末尾斜线。它与设置文件和所有模型凭据分开存放。

```json
{"origin":"https://worker.example.org","token":"由宿主安全注入的节点令牌"}
```

6. 宿主通过通用 MCP 的 `check_worker` 检查 Worker 心跳、版本和视频配置；预期 `version=3d791f3.1`、`video_configured=true`、`endpoints_called=false`。它只检查节点心跳、依赖、版本及配置。付费权限、特定视频是否可访问、Drive 写权限都需另行验证。缺少配置返回 `NODE_NOT_CONFIGURED`。节点离线时保留原任务，禁止客户端自行下载、解析视频或回退本地处理。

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

手机工作流在切换后需等待 MyOpenClaw 等宿主项目单独接入可信网关；旧手机直连安装、热升级和 `--hermes` 入口已退役，接口说明见 `integrations/mcp/skills/mylibrary-video/SKILL.md`。

## 隔离回归

在独立 Linux 测试机安装 rclone、FFmpeg、PyAV、yt-dlp 和 NumPy 后执行以下测试。真实解码用合成色块和音轨，平台与模型都使用模拟响应；缺少可选依赖时部分用例会跳过。生产节点只部署服务，不运行开发测试。

```sh
uv run --no-sync pytest tests/test_worker_service.py tests/test_v2_worker.py tests/test_v3_deployment.py -rs
```
