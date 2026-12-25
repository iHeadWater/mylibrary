# 共享归档、Worker 与迁移切换

所有客户端可以向同一个 MyLibrary 发布服务申请归档。**初始部署仍是只读查询**；写入、原片备份、计算和最终发布都必须显式启用并由主人独立批准。服务不实现聊天平台、机器人或宿主私有网关逻辑。

> **状态**：本文描述当前切换候选的目标契约；尚未发布或上线，真实宿主与受信网关接入尚未完成。真实部署切换前先执行 `migrate --dry-run` 并核实宿主已停旧服务；切换后手机工作流需等待 MyOpenClaw 等宿主项目单独接入受信网关。通用客户端契约见 `integrations/mcp/gateway-contract.md` 与 `integrations/mcp/permissions.md`。

## 从只读到写入

1. 先按[共享主题查询](library-service.md)只读部署并验证查询、注册表和客户端凭据。
2. 发布是显式开关：`up --publish` 只增加发布容器；需要视频或快读卡时再加 `--worker` 与独立 Worker 部署。不要在旧写入端和新发布端同时写同一个库。
3. 发布容器独占可写库、暂存和发布日志；查询容器不挂载可写库或发布凭据。API 与发布容器通过私有 Unix 套接字（受限 IPC）通信，不向模型暴露 Docker socket 或发布日志。
4. 网关不得静默退回本地写库；没有独立批准时，写入工具只返回 `APPROVAL_REQUIRED`，不改变库也不发起计费请求。

## 先在临时库验证

在受支持的 Linux/Docker 宿主机进入仓库根。下列命令分别验证只读、双模拟网关、归档和包含 Worker 的流程；首次构建需要网络，已构建同版本镜像可加 `--no-build`。

```sh
python3 -m scripts.library_service smoke
python3 -m scripts.library_service smoke --multi-client
python3 -m scripts.library_service smoke --publish
python3 -m scripts.library_service smoke --publish --worker
```

每次使用独立临时目录、证书、任务目录和样例库，并清理临时资源。`--multi-client` 创建两个仅工具 profile 的合成网关（一个具备本轮权限，一个只有 `topics.read`），验证三方只读结果一致、只读客户端无写权限，以及相同消息号不跨客户端串任务。输出字段包括：

| 输出 | 验证范围 |
| --- | --- |
| `ok=true`、`total=2` | MCP 握手、发现工具和只读查询通过 |
| `checks` | 列表、详情、路线和搜索的页级 SHA-256 摘要 |
| `--multi-client` 的 `isolated=true` | 两个模拟网关的查询与隔离验证通过 |
| `verified_commit=true` | 合成预览、独立批准、提交和回读一致 |
| `attachment_verified=true` | 流式上传、摘要校验、入库与双端查询；发送端原件仍在 |
| `worker_brief_verified=true` | 临时 Worker 用合成题录和样例正文走通申请、批准、处理、看稿与发布 |

模拟测试不代表真实网关、真实消息平台、真实 Drive OAuth 或真实 Worker 平台/模型调用；它们不能替代真实宿主联调。

## 持久部署与客户端

宿主命令目标入口为 `python3 -m scripts.library_service`（受支持的 POSIX 宿主）：

```sh
# 初始化样例或 Drive 绑定
python3 -m scripts.library_service init-sample
python3 -m scripts.library_service init-drive --binding /private/binding.json

# 只读 / 启用发布 / 启用 Worker（按需加 --pc 开放回环）
python3 -m scripts.library_service up
python3 -m scripts.library_service up --publish --worker

python3 -m scripts.library_service check
python3 -m scripts.library_service stop
```

目录布局（新架构）：

```text
<私有宿主目录>/
├── server/            # settings.json(schema_version=2)、clients.json、server.crt、server.key
├── clients/<id>/      # client.json: {vault, token, ca_pem}，按客户端单独导出
├── gateway/<id>/      # gateway.json: {gateway_token, subject_id}，仅给可信网关
├── journal/           # binding.json、state/、approvals.sqlite3（仅发布时）
├── archive/v1/        # 迁移备份与旧回执/批准的只读归档
└── sample/            # 仅样例库或由绑定指定的实际库位置
```

- `server/settings.json` 只含 `schema_version=2` 与库绑定（`vault`、`marker`、可选 `remote`），不存 `owner`、明文令牌或客户端列表。
- `server/clients.json` 只存客户端摘要；登记/权限/轮换/禁用使用 `client add|list|permissions|rotate|disable|enable`。详见[共享主题查询](library-service.md)和 `integrations/mcp/permissions.md`。
- 网关凭据与模型侧客户端令牌必须独立；网关转发层先移除外部同名头，再注入四个可信 `X-MyLibrary-*` 头。
- 模型侧只看到宿主暴露的 MCP 工具；`approve` 和 `record_approval` 从不出现在工具列表。附件只能通过 `POST /v1/files` 流式上传，主机路径不接受。
- My Drive 写入需要**独立**的 rclone 配置（`type=drive`、`scope=drive`），不能复制只读令牌后改 scope；发布配置写入 `journal` 前的绑定只含库别名、库标记与远端配置标识，不随客户端注册表变化。具体权限核对由宿主完成。

## 独立批准与防重

原片备份、计算和最终归档分别批准：

1. **本地客户端**：主人在宿主交互终端运行以下命令，核对任务摘要后输入确认串末 8 位；该命令不通过 MCP 暴露，且要求交互 TTY。

   ```sh
   python3 -m scripts.library_service approve --job <任务号>
   ```

2. **可信网关**：网关核实主人另一条明确回复后，用独立网关凭据把 `{vault, job, action, confirmation}` 提交到 `POST /v1/approvals`；`action` 只能是 `preserve_file`、`authorize_job`、`commit_change`。

规则：

- 批准绑定任务归属（库、标记、客户端、主人、会话）、动作、原预览摘要、预览消息、创建时间和确认消息；有效期一小时。
- 预览、查询、状态查询或请求消息不能复用为批准消息；一个批准消息只能批准一个任务的一个阶段，跨任务/阶段重用直接拒绝。错误动作在批准时拒绝。
- 晚批准不会延长已过期预览；本地 `approve` 和首次执行都核对任务原始 `created` 与当前时间的差值在 `[0, 3600]` 秒内，无效时间戳拒绝。网关由 `ApprovalStore` 执行同等窗口。
- 批准只记录授权，由原会话调用对应执行工具（`preserve_file` / `authorize_job` / `commit_change`）完成操作。
- 已开始的局部发布恢复只重放已批准的相同字节；已完成回执重复请求返回原回执；已启动 Worker 的幂等重放不重复提交或二次计费。
- 存在未完成发布时其他写入只返回忙碌（如 `UNFINISHED_UPLOAD`），不泄露他人任务信息。

## 归档流程

### 链接、普通附件与网页笔记

- `preview_change` 可以组合 `new_topic` 或 `topic` 与 `link`、`attachment` 或 `web_note`，但不能同时使用互斥来源。预览在临时副本中完成，不改库。
- 普通文件先通过 `POST /v1/files` 获取附件任务号；桌面宿主可用 `upload --file <本地文件> --request-id <标识>`。服务端只收文件名、大小、字节流和 SHA-256，单份普通文件上限 4 MiB，暂存总量 3 GiB，接收前保留足够磁盘空间。取消上传任务会释放未使用的暂存件。
- 网页笔记复用本地采集的 `schema_version=1`、`source`、`note` 证据校验；只有标题不能发布正文；同一来源相同内容可追加主题，不同内容拒绝覆盖。笔记写入 `sources/web/<来源标识>.md`，链接与文件引用登记到主题。
- 查看预览后另行批准 `commit_change`。发布器逐批比对快照、拒绝覆盖未知文件、回读校验，完成后用 `get_receipt` 回查路径与 `publish_version`。

### 视频与快读卡（独立 Worker）

- Worker 独占模型凭据和执行环境；下载、解码、抽帧、转写和模型调用只在 Worker 完成，不在网关或查询服务回退本地处理。
- 在线单条视频用 `submit_job` 传 `url`；本地视频先上传并单独批准 `preserve_file` 备份原片，再用 `submit_job` 传 `preserved`；快读卡传经核实的 READY `paper_input` 题录与正文 `brief`。桌面题录的 `pdf.local_path` 仅在该 READY 位置被丢弃，不传递、不用于文件读取。
- `get_job` 查询状态；`ready` 后用 `read_preview` 分页读文稿、`read_image` 按序号读经哈希校验的配图；失败或中断时核对费用与尝试次数，重新授权后再重试。
- `preview_change` 传 `job`、`topic`/`new_topic` 与 `note`（摘要、关系、局限）；快读卡预览只传 `job`。已有完整笔记追加另一主题时用原 `url` 或 `video_id`，复用正文、逐字稿和图片，只新增解读。
- Worker 任务盘、资源限额、隔离网络和 Mac mini 任务盘说明见[Worker 部署与任务盘](#worker-deployment)。
- 手机视频工作流在切换后需等待 MyOpenClaw 等宿主项目单独接入受信网关；本仓库不提供旧手机直连或热升级路径。仅保存 YouTube 链接只在用户明确要求时预览，不创建空笔记；取消任务不删除已备份原片。

## 失败恢复与存储

- `pending_change` 查找本会话未完成的发布；`clear` 只表示没有中断的发布。它只返回当前会话任务，其他会话只得到忙碌状态；调用同时核对任务归属和已存权限。
- 中断后用原 `job` 与 `confirmation` 续传；已完成的重复提交返回同一回执。已发布但回执带 `cleanup_pending` 时，用 `release_job` 重试解除 Worker 保留标记。
- 同一库写入串行。`LIBRARY_BUSY` 时稍后查询原任务；`REMOTE_CHANGED` 表示快照或回读变化，停止并核对差异，未开始上传时可取消并重新预览；已部分写入会阻止新写入，先核对并恢复到原版本或已提交版本再续传，勿直接删日志或强推覆盖。
- 计算失败或计费状态不明时先核实原因；收到新的独立授权后再决定是否重试。`cancel_job` 取消未发布任务，`stopping` 表示仍在停止。断开 Drive 时仍能查询 Worker 和取消未发布任务。
- 发布暂存、发布日志和 Worker 任务盘分别占空间。定期备份并监控日志和任务盘；不要在聊天或日志中输出凭据、确认串或完整容器环境。

## 迁移与回退 {#migration}

切换是**一次性离线迁移**。真实执行前先核对本地宿主相关服务已停、旧手机与 Worker 任务已另行排空；本仓库的测试会 mock 宿主停机检查，不能代替真实切换审批。

### 迁移前

1. 备份配置、日志、证书、客户端导出和 Worker 状态；确认没有未完成发布、活跃计算、待处理原片备份、未知/损坏记录或绑定不符。遇到任一情况必须明确停止并人工处理，不能自动删日志或替用户放弃任务。
2. 另行排空旧独立手机任务和备份；迁移不会搬动或重建原数据与 Worker 任务盘。
3. 先执行只读预演：

   ```sh
   python3 -m scripts.library_service migrate --dry-run
   ```

   dry-run 只检查，不修改任何配置或知识库。

### 迁移执行

- 只接受真实旧版布局（`schema_version` 升级到 2）；拒绝未知/伪造结构。
- 保留原桌面客户端的令牌和 TLS 证书，导出到 `clients/desktop/client.json`；旧手机凭据作废，不能继续认证。
- 旧手机客户端文件、旧回执和旧批准移到 `archive/v1/` 只读归档，不重放；不删除原知识库，不移动 Worker 任务盘。
- 真实切换保留版本化备份；中途失败恢复到原状态；成功后的新部署初始只读，先核对健康检查与只读查询，再显式启用发布/计算。
- 重复执行 `migrate` 不得二次覆盖既有备份。

### 回退限制

- 回退前同样排空任务，停止新版 API/发布/Worker 服务，确认备份匹配当前绑定且没有忙碌任务。
- 先 `rollback --dry-run`，确认后 `rollback` 复用原版本化备份恢复旧配置；不覆盖知识库或并行运行两个发布端，拒绝忙碌或绑定不符。
- 回退复用的旧批准不会重放；已完成发布与旧回执只保留归档。
- 切换后旧手机直连和旧 `--hermes` 入口保持退役；手机工作流要等 MyOpenClaw 等宿主项目单独接入受信网关并完成真实联调。旧版 `upgrade-client` 命令已移除，不再作为升级路径。

## Worker 部署与任务盘 {#worker-deployment}

独立 Worker 和同机 Mac mini 部署继续使用隔离容器与限额任务盘；部署入口为 `scripts/worker_service.py`、`docker/Dockerfile.worker`、`docker/compose.worker.yml` 与 `docker/compose.worker-mini.yml`（命令与 Compose 服务名以当前检出的 `--help` 和 Compose 文件为准）。

- **同机 Mac mini**：首次启动在私有宿主目录下创建最大 8 GiB 的 APFS 稀疏磁盘映像作为任务盘，队列、媒体工作副本和待确认结果共用该容量；镜像层、Docker 日志和 Drive 原件不在任务盘内。启动前核对宿主剩余空间、挂载点、卷标识以及容器实际看到的容量和 cgroup v2 限制；任务盘缺失或超限时拒绝处理。不要改为无限额共享文件夹。
- **macOS Docker Desktop（VirtioFS）**：容器内 `statvfs` 可能报告宿主卷容量而不是 APFS 镜像大小，因此由宿主先校验挂载点、卷标识、总容量与可用空间，再把 `MINI_HOST_CHECKED_VOLUME=1` 传入；容器仍强制校验 cgroup 上限与卷标识，并逐字节统计常规文件配额（不跟随符号链接）。Linux/Docker 部署由容器内 `statvfs` 强制执行。
- **隔离**：API 与 Worker 只通过专用内网和受信 HTTPS 通信，无宿主端口、无 Docker socket；Worker 单独获模型凭据，API/客户端/探针看不到模型密钥。资源上限（CPU、内存、进程、任务盘、磁盘剩余）由 cgroup v2 与任务盘共同执行。心跳与配置检查不调用付费模型、不输出密钥；配置可见不证明平台可达或模型已开通付费权限。
- **重启与清理**：容器 `unless-stopped`；Mac 重启后若任务盘未挂载需重新执行启动入口，不会自动创建替代目录。中断任务需重新授权/确认，避免重复计费。停服保留私有配置、任务盘和历史记录；取消任务不删除已备份原片。

更细的同机任务盘说明见仓库 `scripts/worker_mini.md`（Mac mini 任务盘与隔离 Worker 部署），独立 Linux 主机部署见 `scripts/worker.md`。
