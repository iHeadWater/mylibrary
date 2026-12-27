# 共享归档、独立 Worker 与迁移

在共享库中保存一条链接、网页笔记或附件，先让客户端展示预览，经过独立批准，再由原会话提交。需要处理视频或快读卡时，另启用 Worker。远程的候选发现、多主题视频交付和归档写入只在启用发布的可写共享库 MCP 上提供；Windows 本机只读服务只查询主题，不提供这些写操作。

| 你现在要做什么 | 从哪里开始 |
|---|---|
| 第一次试用 | [用临时库演练](#smoke) |
| 已有旧版部署 | [先排空任务，离线迁移](#migration) |
| 已能查询主题，准备开放写入 | [启用发布和授权](#publish) |
| 归档一条链接或一份笔记 | [预览与回查](#archive) · [独立批准](#approval) |
| 处理视频或快读卡 | [申请计算与审稿](#worker-jobs) · [部署 Worker](#worker-deployment) |

> 本页适用于 [v0.2.0](../releases/v0.2.0.md) 的共享库服务。手机端仍待宿主接入。请勿在同一个库同时运行旧写入端和新发布端。

## 先在临时库验证 {#smoke}

在受支持的 Linux/Docker 宿主机进入仓库根。以下命令分别验证只读、双模拟网关、归档和包含 Worker 的流程；首次构建需要网络，已构建同版本镜像可加 `--no-build`。`--worker` 需要同时带 `--publish`。

```sh
python3 -m scripts.library_service smoke
python3 -m scripts.library_service smoke --multi-client
python3 -m scripts.library_service smoke --publish
python3 -m scripts.library_service smoke --publish --worker
```

`smoke` 用临时证书、样例库和两个合成网关演练，结束后清理临时资源。`gateway-a` 按启用的功能获得权限，`gateway-b` 始终只有 `topics.read`。

| 输出 | 验证范围 |
| --- | --- |
| `ok=true`、`total=2` | 只读 MCP 握手、发现工具和查询 |
| `checks` | 列表、详情、路线和搜索的页级 SHA-256 摘要 |
| `total=3`、`verified_commit=true` | 启用发布：合成预览、独立批准、提交、回执一致 |
| `attachment_verified=true` | 流式上传、摘要校验、入库与双端查询；发送端原件仍在 |
| `worker_brief_verified=true` | 临时 Worker 用合成题录和样例正文走通申请、批准、处理、看稿与发布 |
| `simulated_gateways=2` | 每次 smoke 创建的两个合成网关 |
| `isolated=true` | `--multi-client` 的只读网关拒写与隔离检查 |

模拟测试不代表真实网关、真实消息平台、真实 Drive OAuth 或真实 Worker 平台/模型调用；它们不能替代真实宿主联调。

## 持久部署与启用发布 {#publish}

宿主命令位于 `python3 -m scripts.library_service`（受支持的 POSIX 宿主）。初始化有两种**互斥路径**，只选择其中一条执行，不要逐行全部运行；已有私有目录会拒绝覆盖（`ALREADY_INITIALIZED`）。

**路径 A：样例库（仅本地验证）**

```sh
python3 -m scripts.library_service init-sample
```

**路径 B：已有 My Drive 库**（宿主先准备私有绑定 JSON，包含 `vault`、`marker`、`remote`，不含 owner/凭据）

```sh
python3 -m scripts.library_service init-drive --binding /private/binding.json
```

初始化会创建 TLS 证书、`clients/desktop/client.json` 和 `server/` 配置；`desktop` 默认只有 `topics.read`。**仅开启服务或启动发布不会自动授予任何客户端权限**，需要在[客户端注册、授权与轮换](library-service.md#clients)中显式授权。

只读启动与检查：

```sh
python3 -m scripts.library_service up
python3 -m scripts.library_service check
python3 -m scripts.library_service stop
```

检查是否得到实际的主题总数。只有 `health_only` 时先核对[本地只读客户端](library-service.md#docker)是否可用。`stop` 停止 API 和发布容器，保留配置。

### 启用共享发布与可选 Worker

先用 `client list` 查看已有客户端。`--set` 会设置完整权限列表，以下示例按需要**只选一条**。单独归档需要 `archive.write`，读取主题和笔记另行授权，使用 Worker 还需 `worker.execute`。

```sh
# 仅桌面回环发布和归档
python3 -m scripts.library_service client permissions --id desktop --set topics.read,notes.read,archive.write

# 需要 Worker 时再加上 worker.execute
python3 -m scripts.library_service client permissions --id desktop --set topics.read,notes.read,archive.write,worker.execute
```

再显式开启共享发布（本机桌面访问需要 `--pc`，只监听 `127.0.0.1:8766`）：

```sh
python3 -m scripts.library_service up --pc --publish
```

需要视频或快读卡时，**前置条件**是先独立部署并启动 Worker。**同机默认（Mac mini）**先运行 `python3 scripts/worker_service.py up`（生成 `~/.local/share/mylibrary-mini/client/worker.json`），然后在共享服务宿主运行：

```sh
python3 -m scripts.library_service up --pc --publish --worker
```

- 同机默认不传 `--worker-client`：publisher 加入 `mylibrary-mini_access` 外部网络并只读加载 `worker.json`。该文件由 `worker_service.py` 生成，必须是运行用户持有的私有普通文件（权限 `0600` 或 `0400`；不要由 root 持有，也不要把 root 所有的 `0600` 文件挂载给非 root 服务），内容为**三个字段** `origin`、`token`、`ca_pem`；`ca_pem` 用于校验 Mini 服务端证书，证书续期或令牌轮换时须同步更新服务端和客户端 `worker.json` 中的三个字段。`--worker` 必须和 `--publish` 一起使用；没有独立 Worker 或配置不匹配时启动失败，不会在本机回退处理。
- `--pc` 只增加回环端口映射；不需要本机桌面端口时可省略，但宿主 `upload` 等本机桌面操作需要该回环服务。

**独立 Linux Worker（显式远端）**：先按 `scripts/worker.md` 在另一台 Linux 主机启动 `docker/compose.worker.yml`（健康检查使用 `standalone-runner-health`）。在共享服务宿主准备绝对路径的私有节点客户端文件：必须是普通文件、权限 `0600` 或 `0400`，由共享服务宿主提供、由运行发布服务的用户持有（不要由 root 持有，也不要把 root 所有的 `0600` 文件挂载给非 root 服务）；内容**只含** `origin` 和 `token` 两个字段，`origin` 必须是标准受信 HTTPS，不含用户名、路径、查询串、片段或内网 Mini 别名，不含 `ca_pem`。只有同机 Mini 的三字段 `worker.json` 才带 `ca_pem`。然后：

```sh
WORKER_CLIENT=/private/worker.json
python3 -m scripts.library_service up --publish --worker --worker-client "$WORKER_CLIENT"
```

- `--worker-client` 只用于持久 `up --publish --worker`；`smoke` 禁止远端。显式指定后禁止回退到同机 Mini。
- 远端模式使用 `docker/compose.library-worker-remote.yml`：Compose 创建独立出站网络 `worker_remote`，只有 publisher 加入并只读挂载 `/publish/worker.json`；API 仅设置 `MYLIBRARY_WORKER=1`，不挂载 worker.json 或节点令牌，不启动第二个 Worker、不要求外部 Mini 网络，也不把客户端文件内容放入日志或进程参数。需要本机桌面回环时可在命令中追加 `--pc`。
- 远端 Linux Worker 的排空由管理员另行确认；迁移工具只检查本地 `mylibrary-mini`，不会控制远程机器。
- **网络与凭据边界（同机）**：只有发布容器 `publisher` 加入 `mylibrary-mini_access` 并加载 `worker.json`；运维专用临时 `probe` 服务是例外。普通 PC 与网关只连接共享 MCP（`/mcp`），使用各自 `clients/<id>/client.json` 与可信 `gateway/<id>/gateway.json`，不接入 Worker 网络、不持有 Worker 凭据；查询 API 不加入 Worker 网络。详见 `scripts/worker_mini.md`。
- 不要同时运行旧写入端和新发布端。

目录布局（默认私有宿主目录 `~/.local/share/mylibrary-read/`）：

```text
~/.local/share/mylibrary-read/
├── server/            # settings.json(schema_version=2)、clients.json、server.crt、server.key
├── clients/<id>/      # client.json: {vault, token, ca_pem}，按客户端单独导出
├── gateway/<id>/      # gateway.json: {gateway_token, subject_id}，仅给可信网关
├── journal/           # binding.json、state/、state/approvals.sqlite3（仅发布时创建）
├── archive/v1/        # 迁移时归档的旧 v1 布局（旧 server/pc/daoyuan 等）
├── archive/v2/        # 回退时归档的当前 v2 布局；回退后保留
├── sample/            # 仅本地样例库；My Drive 绑定时不存实际库
├── rclone.conf        # 可选的只读 Drive 授权（权限 0600）
└── publish.conf       # 可选的发布写入 Drive 授权（权限 0600）
```

- `server/settings.json` 只含 `schema_version=2` 与库绑定（`vault`、`marker`，Drive 绑定再加 `remote`），不存 `owner`、明文令牌或客户端列表。
- `server/clients.json` 只存客户端摘要；登记/权限/轮换/禁用使用 `client add|list|permissions|rotate|disable|enable`。详见[共享主题查询](library-service.md#clients)和 `integrations/mcp/permissions.md`。
- 网关凭据与模型侧客户端令牌必须独立；网关转发层先移除外部同名头，再注入四个可信 `X-MyLibrary-*` 头。
- 模型侧只看到宿主暴露的 MCP 工具；`approve` 和 `record_approval` 从不出现在工具列表。附件只能通过 `POST /v1/files` 流式上传，主机路径不接受。
- 网关独立审批记录位于 `~/.local/share/mylibrary-read/journal/state/approvals.sqlite3`；请求/执行消息台账位于同目录的 `messages/`。`journal/binding.json` 只含库绑定，不含客户端、权限或凭据。
- My Drive 写入需要**独立**的 rclone 配置：`~/.local/share/mylibrary-read/rclone.conf`（只读，`scope = drive.readonly`）供查询使用，`~/.local/share/mylibrary-read/publish.conf`（写入，`scope = drive`）供发布使用；两者均由运行用户持有、权限 `0600`，且授权令牌/refresh token 必须不同（不能复制只读令牌后改 scope）。绑定 My Drive 时实际库在远端 Drive，`sample/` 不存实际 Drive 库；发布配置写入 `journal` 前的绑定只含库别名、库标记与远端配置标识，不随客户端注册表变化。

## 独立批准与防重 {#approval}

原片备份、计算和最终归档分别批准：

1. **本地客户端**：先把预览返回的 20 位任务号保存到当前 shell 的环境变量 `JOB`，再在宿主交互终端运行以下命令，核对任务摘要后输入确认串末 8 位；该命令不通过 MCP 暴露，且要求交互 TTY。

    ```sh
    python3 -m scripts.library_service approve --job "$JOB"
    ```

2. **可信网关**：网关核实主人另一条明确回复后，用独立网关凭据把 `{vault, job, action, confirmation}` 提交到 `POST /v1/approvals`；`action` 只能是 `preserve_file`、`authorize_job`、`commit_change`。

规则：

- 批准绑定任务归属（库、标记、客户端、主人、会话）、动作、原预览摘要、预览消息、创建时间和确认消息；有效期一小时。
- 预览、查询、状态查询或请求消息不能复用为批准消息；一个批准消息只能批准一个任务的一个阶段，跨任务/阶段重用直接拒绝。错误动作在批准时拒绝。
- 晚批准不会延长已过期预览；本地 `approve` 和首次执行都核对任务原始 `created` 与当前时间的差值在 `[0, 3600]` 秒内，无效时间戳拒绝。网关由 `ApprovalStore` 执行同等窗口。
- 批准只记录授权，由原会话调用对应执行工具（`preserve_file` / `authorize_job` / `commit_change`）完成操作。
- 已开始的局部发布恢复只重放已批准的相同字节；已完成回执重复请求返回原回执；已启动 Worker 的幂等重放不重复提交或二次计费。已完成回执的合法原请求重放只清理该任务自身、上下文匹配的私有空普通 `.started` 标记，不重写库、不清理其他任务标记或丢弃未完成任务。
- 存在未完成发布时其他写入只返回忙碌（如 `UNFINISHED_UPLOAD`），不泄露他人任务信息。

## 归档流程 {#archive}

下面以 Docker 样例库为例，在 `river` 主题中添加一个链接。先确认该客户端有 `archive.write`，并已启用发布。真实部署需要替换 `vault`、`topic` 和链接。

1. 本地客户端调用 `preview_change`，参数如下。每个新请求换一个 `request_id`，网络重发沿用原值。可信网关的消息号来自网关，省略 `request_id`。

    ```json
    {
      "vault": "sample",
      "request_id": "river-link-001",
      "topic": "river",
      "link": {"url": "https://example.org/flood", "title": "山洪预警资料"}
    }
    ```

2. 核对预览中的来源、目标主题和拟写文件。还有后续页面时，用 `read_preview` 传原 `vault`、`job`，把 `next` 作为 `offset`，直至读完。此时库还没有改变。
3. 由本人在[宿主终端或可信网关](#approval)独立批准。原会话再用 `commit_change` 传 `vault`、原 `job` 和 `confirmation`。批准本身不会提交。
4. 看到 `saved` 后，用 `get_receipt` 传 `vault` 和 `job`，核对路径与 `publish_version`。中断时先看[失败恢复](#recovery)。

下图在隔离测试库 `demo` 运行，独立批准步骤由本地测试模拟。上面的 Docker 样例使用 `sample`。Windows 本机的 `local` 只提供主题读取。

![隔离样例中的归档预览与提交回执](../assets/screenshots/features/20-library-archive-terminal.png){width=820}

### 链接、普通附件与网页笔记

- `preview_change` 可以组合 `new_topic` 或 `topic` 与 `link`、`attachment` 或 `web_note`，但不能同时使用互斥来源。预览在临时副本中完成，不改库。
- 给视频单集地址加 `link.as_link: true` 时，即使该视频已有归档笔记，也只把它保存为原始链接，不修改已有笔记或增加视频登记；命令行对应 `topics add --as-link`。原始链接、仅笔记与合并条目见[主题素材说明](topics.md#video-states)。
- 普通文件先通过 `POST /v1/files` 获取附件任务号；桌面宿主可用 `upload --file <本地文件> --request-id <标识>`。服务端只收文件名、大小、字节流和 SHA-256：单份普通文件上限 4 MiB，视频上限 2 GiB，`POST /v1/files` 通道单次上限 2048 MiB；暂存总量 3 GiB，接收前需至少保留约 1 GiB 可用空间。取消上传任务会释放未使用的暂存件。
- 网页笔记复用本地采集的 `schema_version=1`、`source`、`note` 证据校验；只有标题不能发布正文；同一来源相同内容可追加主题，不同内容拒绝覆盖。笔记写入 `sources/web/<来源标识>.md`，链接与文件引用登记到主题。
- 查看预览后另行批准 `commit_change`。发布器逐批比对快照、拒绝覆盖未知文件、回读校验，完成后用 `get_receipt` 回查路径与 `publish_version`。
- 预览较长时，可用 `read_preview` 按 `next` 的 `offset` 逐页读取（每页 5,500 字符）。初始预览与后续页从**同一份脱敏文本**计算，保证拼接一致和凭据/签名参数不泄漏。归档写客户端（`archive.write`）无需启用 Worker 即可读取自己的归档预览；不能读取 Worker 计算草稿。已结束（已保存/取消/释放）或不可预览任务明确拒绝；无发布服务时不暴露该工具。
- 已完成回执的合法原请求重放只清理该任务自己的空普通 `.started` 标记；非空、链接、其他任务或未完成任务的标记不受影响。

### 视频与快读卡（独立 Worker） {#worker-jobs}

每次 MCP 调用都传 `vault`。本地客户端调用 `submit_job` 和 `preview_change` 时各用一个新的 `request_id`。重发同一请求时沿用原值。可信网关不传 `request_id`。

视频可在 `submit_job` 中附加 `modes`，例如 `["podcast", "brief"]`。三种模式与[本机笔记](video-notes.md#modes)一致。视频精读使用 `modes: ["brief"]`，论文快读卡仍使用单独的 `brief` 对象。按整批确认费用。通过 `read_preview`、`read_image` 的 `mode` 选取版本，分页时保持选择。多模式任务的 `preview_change` 必须带单个 `mode`，不指定会返回 `MODE_REQUIRED`。每次只归档一个版本，已有来源继续查重。服务与节点同步升级到协议 `3d791f3.2`，保留旧版单稿读取。

1. 调用 `check_worker` 查看心跳和视频配置。`online` 及 `video_configured=true` 只反映当前配置，无法证明平台可访问或付费模型可用。下载、解码、抽帧、转写和模型调用只在 Worker 运行。
2. 用 `submit_job` 申请计算。在线单集传 `url`。本地视频先通过 `POST /v1/files` 上传，经独立批准后用 `preserve_file` 备份原片，再传 `preserved`。快读卡传 `brief`，包含已核实的 `READY` 输入 `paper` 和正文 `body`。
3. 收到 `needs_consent` 时，核对数据范围、处理节点与费用风险。本人独立批准后，由原会话调用 `authorize_job`。若计算失败，先查费用与尝试次数，再由本人决定是否重新批准。
4. 用 `get_job` 查进度。到 `ready` 后用 `read_preview` 按 `next` 读完草稿，用 `read_image` 从第 1 张开始核对配图。读取计算稿需要 `worker.execute`。
5. 审稿后再预览归档。视频用 `preview_change` 传计算任务的 `job`、目标 `topic` 或 `new_topic`，以及包含 `summary`、`reason`、`limits` 的 `note`。快读卡的来源只传 `job`。计算结果归档要同时有 `worker.execute` 和 `archive.write`。最后按[归档流程](#archive)另行批准和提交。

**先发现候选，再选择主题。** 对已获授权的视频任务（`job`，尚未授权返回 `CLOUD_CONFIRMATION_REQUIRED`），或已归档视频来源（`url` / `video_id`），调用 `preview_change` 时传 `match_topics: true` 和对应来源即可。`job` 可另传 `mode`：多模式任务不给 `mode` 返回 `MODE_REQUIRED`，乱传返回 `INVALID_REQUEST`；`url` / `video_id` 只接受自身键与 `match_topics`，不能附加 `mode` 或其他键，且必须已有对应归档笔记（缺失返回 `NOT_FOUND`，来源 ID 不符返回 `SOURCE_CONFLICT`）。`match_topics` 必须是布尔 `true`。返回 `status="discovery"` 与按主题标识排序的 `matched_topics` 字符串列表，匹配已登记视频和已保存的视频原链接，覆盖默认位置与登记位置的主题。该调用不写库、不签发新批准、不消耗或锁定任务，随后仍可用同一任务正常预览归档；发现结果只用于选择，不能直接提交。

**归档到多个主题。** 正常 `preview_change` 仍传已有 `job` 或 `url` / `video_id`，再传主主题 `topic`（或 `new_topic`）、`note`，以及可选的 `additional_topics`（主主题之外、显式选中的已有主题标识列表）。`additional_topics` 至少一项、不重复、为有效主题标识、不能包含主主题，并且必须同时有视频来源与 `topic` 或 `new_topic`；未知主题返回 `INVALID_CHOICE`，格式或组合错误返回 `INVALID_REQUEST`，都在改动前失败。只有主主题需要解读并写入 `materials/视频解读/`；额外主题不写解读材料，只登记同一份完整视频笔记并重建各自索引。多主题时预览返回按标识排序的 `selected_topics`（含主主题和额外主题）与包含所有主题改动的 `files`；单主题响应保持原有字段，不新增 `selected_topics`。`commit_change` 保持不变，只与预览绑定，不能通过提交参数扩大选择；多主题回执同样包含 `selected_topics`，并保留原主主题、来源、解读与索引字段，篡改的选择在写入前失败。原有权限、重复与过期检查、分页、脱敏、字节重放和失败重试规则不变，已有单主题接口继续可用。不要输出或传入主机绝对路径。

已有视频笔记要追加到另一个主题时，用 `url` 或 `video_id` 复用正文、逐字稿和配图，需 `notes.read` 和 `archive.write`。只保存链接时直接预览 `link`，无需生成空笔记。取消计算不会删除已经备份的原片。

服务未启用或节点离线时，先检查[Worker 部署与任务盘](#worker-deployment)。这组任务与[独立视频服务](video-service.md)分别管理，不能混用任务号、客户端凭据或批准记录。

## 失败恢复与存储 {#recovery}

- `pending_change` 查找本会话未完成的发布；`clear` 只表示没有中断的发布。它只返回当前会话任务，其他会话只得到忙碌状态；调用同时核对任务归属和已存权限。
- 中断后用原 `job` 与 `confirmation` 续传；已完成的重复提交返回同一回执，不重写库；合法原请求重放只清理该任务自身、上下文匹配的私有空普通 `.started` 标记，不清理其他任务标记或丢弃未完成任务。已发布但回执带 `cleanup_pending` 时，用 `release_job` 重试解除 Worker 保留标记。
- 同一库写入串行。`LIBRARY_BUSY` 时稍后查询原任务；`REMOTE_CHANGED` 表示快照或回读变化，停止并核对差异，未开始上传时可取消并重新预览；已部分写入会阻止新写入，先核对并恢复到原版本或已提交版本再续传，勿直接删日志或强推覆盖。
- 计算失败或计费状态不明时先核实原因；收到新的独立授权后再决定是否重试。`cancel_job` 取消未发布任务，`stopping` 表示仍在停止。断开 Drive 时仍能查询 Worker 和取消未发布任务。
- 发布暂存、发布日志和 Worker 任务盘分别占空间。定期备份并监控日志和任务盘；不要在聊天或日志中输出凭据、确认串或完整容器环境。

### 旧生成页与索引升级 {#index-upgrade}

远程预览会在临时副本中复现所选主题的生成页、位置清单与 `.topics-layer.json`，并与远程基线逐字节摘要核对。若旧版生成格式已无法由当前生成器复现（例如同一视频的原始链接与已登记视频原先分列，现在应合并为一行），或本地镜像缺少材料，预览不会覆盖远程页面、迁移或自动改写，而可能返回 `INDEX_STALE` 或 `INDEX_CONFLICT`；生成页被手改或构建失败也可能是 `INDEX_CONFLICT`。处理时先在可信的完整本地副本上确认并保留任何手工编辑，对**完整主题库**运行：

```bash
uv run hydrolitagent topics build --vault "<库根>" --json
```

确认构建成功、没有 `dirty`，检查更新后的生成页和相关文件，再同步到远程库后重新预览。不要用不完整镜像代替完整库，也不要自动迁移；未核对前不要提交。此命令会写入本地库，执行前确认目标并做好备份，不要拿真实个人库做演练。

## 迁移与回退 {#migration}

切换是**一次性离线迁移**。`migrate --dry-run` / `rollback --dry-run` 只检查并返回 `status=ready`，不修改任何配置或知识库；真实执行前会通过本地 Docker 检查拒绝仍在运行的 `mylibrary-read` / `mylibrary-mini` 项目及挂载旧私有目录的容器，并检查旧手机与本地 Worker 任务已排空。远端 Linux Worker 不由迁移工具控制，管理员须另行确认其已排空。本仓库测试会模拟宿主停机检查，不能代替真实切换审批。

### 迁移前

1. 备份配置、日志、证书、客户端导出和 Worker 状态；停止新旧服务和独立 Worker，确认没有未完成发布、活跃计算、待处理原片备份、未知/损坏记录或绑定不符。遇到任一情况必须明确停止并人工处理，不能自动删日志或替用户放弃任务。
2. **Worker 合法停机元数据**：正常停机后，本地 Worker 任务目录（`~/.local/share/mylibrary-mini/disk/jobs/`，容器 `/jobs`）允许遗留私有空普通文件 `runner.lock` 与私有、有界、可解析的 `heartbeat.json`（允许旧协议版本）；心跳只作合法停机元数据，**不作为已排空证据**。POSIX 上仍持有排他锁、非空/链接/非私有锁文件、卷标识或目录权限不匹配、未知文件、损坏/非空数据库或任何活动/未释放任务仍会阻止迁移。检查不删除任何文件；以上规则同样适用于真实迁移与真实回退，dry-run 保持只读。
3. **已完成回执的空标记**：完整成功回执（校验任务记录/已完成结果、确认摘要与选择、无未完成写集或 `cleanup_pending`）同一 `job` 遗留的空普通 `.started` 标记允许迁移或回退并随状态完整归档；`--dry-run` 不会删除标记。非空、孤立、链接、伪终态、未完成或需 cleanup 的标记仍拒绝。
4. 另行排空旧独立手机任务和备份；迁移不会搬动或重建原数据与 Worker 任务盘。
5. 先执行只读预演：

    ```sh
    python3 -m scripts.library_service migrate --dry-run
    ```

    预演只检查并返回 `schema_version=2`、`status=ready`，不修改任何配置或知识库。

### 执行切换并复核

1. 仅在预演返回 `status=ready` 且备份核对无误后执行 `python3 -m scripts.library_service migrate`。
2. 使用 `python3 -m scripts.library_service up` 只读启动。核对 `client list` 和 `check` 的结果，确认客户端能读到预期主题。仅有 `health_only` 时仍需实际查询。
3. 确认旧写入端已经停用，再按需[启用发布和 Worker](#publish)。真实手机端仍需另行接入。

### 需要回退时

先排空任务，停止新版服务和 Worker。执行 `python3 -m scripts.library_service rollback --dry-run` 检查备份与当前布局。确认回退后才运行 `python3 -m scripts.library_service rollback`。回退恢复部署配置，知识库中的内容保持不变。

### 迁移与回退边界

- 迁移只接受真实旧版布局（`schema_version` 升级到 2）；拒绝未知/伪造结构，并检查未完成发布、活跃计算、待处理备份、未知/损坏记录或绑定不符，遇到即阻止。
- 保留原桌面客户端的令牌和 TLS 证书，导出到 `clients/desktop/client.json`；旧手机凭据作废，不能继续认证。
- 旧布局目录（`server/`、`pc/`、`daoyuan/` 及已有 `journal/`，以及相关 rclone 授权副本）归档到 `~/.local/share/mylibrary-read/archive/v1/`，只读保留、不重放旧回执或旧批准；同样允许合法停机元数据中的空 `runner.lock`、旧 `heartbeat.json` 与已完成回执的空普通 `.started` 随旧状态归档，不删除原知识库，不移动 Worker 任务盘。
- 真实迁移在版本化备份和临时切换计划下执行；中途失败尝试恢复原状态并报告 `MIGRATION_RECOVERY_REQUIRED`，不会静默覆盖。迁移成功后初始仍为只读，先核对健康检查与只读查询，再显式启用发布/计算。
- 重复执行 `migrate` 遇到已有 `archive/v1` 或新布局返回 `ALREADY_MIGRATED`，不得二次覆盖备份。
- 回退要求存在匹配的 `archive/v1` 且当前没有 `archive/v2`；它把当前 v2 布局（`server/`、`clients/`、`gateway/` 及已有 `journal/`）归档到 `~/.local/share/mylibrary-read/archive/v2/`，再恢复原 v1 配置，**保留 `archive/v1` 与 `archive/v2`**。回退不覆盖知识库、不并行运行两个发布端，拒绝忙碌、绑定不符或证书不一致；Worker 合法停机元数据与已完成回执空标记的规则同样适用。
- 回退恢复的旧批准不可重放；已完成发布与旧回执只保留归档。回退后若再执行迁移会因已有 `archive/v1` 被拒绝，需要人工保留归档并重新核对。
- 切换后旧手机直连和旧 `--hermes` 入口保持退役；手机工作流要等 MyOpenClaw 等宿主项目单独接入受信网关并完成真实联调。旧版 `upgrade-client` 命令已移除，不再作为升级路径。

## Worker 部署与任务盘 {#worker-deployment}

独立 Worker 和同机 Mac mini 部署继续使用隔离容器与限额任务盘；入口为 `scripts/worker_service.py`（`smoke`/`up`/`status`/`stop`，其中 `up`/`status`/`stop` 仅在 macOS 上）、`docker/Dockerfile.worker`、`docker/compose.worker.yml`（Linux 主机）与 `docker/compose.worker-mini.yml`（Mac mini）。

- **同机 Mac mini**：持久目录为 `~/.local/share/mylibrary-mini/`；首次启动在 `disk/` 挂载最大 8 GiB 的 APFS 稀疏磁盘映像 `jobs.sparseimage` 作为任务盘，队列、媒体工作副本和待确认结果共用该容量（容器内按约 7800 MiB 配额统计）；镜像层、Docker 日志和 Drive 原件不在任务盘内。启动前核对宿主剩余空间（至少约 12 GiB）、挂载点、卷标识以及容器实际看到的容量和 cgroup v2 限制；任务盘缺失或超限时拒绝处理。不要改为无限额共享文件夹。
- **macOS Docker Desktop（VirtioFS）**：容器内 `statvfs` 可能报告宿主卷容量而不是 APFS 镜像大小，因此由宿主先校验挂载点、卷标识、总容量（≤ 8 GiB）与可用空间（≥ 1 GiB），再把 `MINI_HOST_CHECKED_VOLUME=1` 传入；容器仍强制校验 cgroup 上限与卷标识，并逐字节统计常规文件配额（不跟随符号链接）。Linux/Docker 部署由容器内 `statvfs` 强制执行。
- **隔离**：API 与 Worker 只通过专用内网和受信 HTTPS 通信，无宿主端口、无 Docker socket；Worker 单独获模型凭据，API/客户端/探针看不到模型密钥。Mac mini Worker 上限为 2 核/4 GiB 内存，API 为 1 核/512 MiB，每个容器最多 128 个进程；Linux `compose.worker.yml` 使用固定 UID、只读根文件系统和命名任务卷。心跳与配置检查不调用付费模型、不输出密钥；配置可见不证明平台可达或模型已开通付费权限。
- **健康检查**：Mac mini 保留 `runner-health` 的完整卷与资源校验；独立 Linux `docker/compose.worker.yml` 的 runner 使用 `python -m hydrolitagent.worker.service standalone-runner-health`，检查专用节点条件、`/jobs/heartbeat.json` 真实性/可读性与 45 秒新鲜度，不依赖 Mini 的 `MYLIBRARY_SMOKE` 或卷标记；过期、未来、无效或缺失心跳失败。完整部署步骤与远端发布入口见 `scripts/worker.md`。
- **重启与清理**：容器 `unless-stopped`；Mac 重启后若任务盘未挂载需重新执行 `scripts/worker_service.py up`，不会自动创建替代目录。中断任务需重新授权/确认，避免重复计费。停服保留私有配置、任务盘和历史记录；取消任务不删除已备份原片。

更细的同机任务盘说明见仓库 `scripts/worker_mini.md`（Mac mini 任务盘与隔离 Worker 部署），独立 Linux 主机部署见 `scripts/worker.md`。
