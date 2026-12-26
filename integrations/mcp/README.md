# MyLibrary 通用 MCP 接入

本目录是 MyLibrary 共享知识库服务的**接入契约、示例和通用 Agent 技能**。
一个服务实例绑定一个库别名、一个库标记和一个串行发布服务；本仓库只规定服务端与模拟网关的行为，不读取聊天平台、机器人 Profile 或宿主私有目录。

> **状态与边界**
>
> - 这是 [v0.2.0](../../docs/releases/v0.2.0.md) 的接入契约。真实宿主与消息网关仍需各自接入、联调和验收。
> - 仓库里的自动测试使用合成库、临时证书和两个模拟网关；模拟网关不证明真实消息平台中的主人身份、私聊范围或确认事件。
> - 示例只使用合成数据，**不包含真实凭据，不连接任何网关或模型，也不会启动服务**。

## 目录

| 文件 | 用途 |
| --- | --- |
| [`gateway-contract.md`](gateway-contract.md) | 端点、逐请求头、可信转发、`/mcp`、`/v1/files`、`/v1/approvals` 与返回格式 |
| [`permissions.md`](permissions.md) | 四个权限、工具矩阵、组合权限、客户端注册表与任务归属 |
| [`client.example.json`](client.example.json) | 单个客户端导出文件的形状占位，不含真实密钥 |
| [`skills/`](skills/) | 通用 Agent 技能：只读、归档、网页采集、视频/Worker |
| [`examples/gateway.py`](examples/gateway.py) | 离线模拟可信网关的请求头、审批事件与 MCP 结果解析 |
| [`examples/upload.py`](examples/upload.py) | 离线模拟 `/v1/files` 流式上传的请求头、摘要与返回处理 |

用户向手册见仓库文档站的[共享主题查询](../../docs/user-guide/library-service.md)、
[共享归档与迁移](../../docs/user-guide/library-archive.md)、
[本地网页采集](../../docs/user-guide/mobile-capture.md)和
[视频笔记](../../docs/user-guide/video-notes.md)。

## 角色与边界

- **一个库实例**：服务绑定 `vault` 别名、`.obsidian` 库标记和可选的专用 rclone 远端。调用方不能指定主机路径、实际库位置、网络地址、身份或权限。
- **权限分离**：归档权限（`archive.write`）与读取权限（`topics.read` / `notes.read`）是不同授权，需要读取时另行授予；`worker.execute` 也不授予归档。预览读取 `read_preview` 是任务依赖工具：归档写客户端可读取自己的长归档预览（无需启用 Worker），计算权限可读取自己的 Worker 草稿，两者不能互读；模型只能提交业务参数，**不能输入服务路径、主机路径或库位置**。
- **客户端注册表**：服务端只保存 `token_sha256` 等摘要，不保存明文令牌。每个请求重新读取注册表并核对当前授权；禁用或轮换后旧凭据立即失效。
- **查询与发布分离**：只读查询容器只读挂载元数据；发布容器独占可写库和日志；计算节点独占模型凭据和任务盘。Windows 本机查询服务仍只暴露四个只读主题工具。
- **Worker 网络与远端入口**：同机 Mini 下只有共享服务的 `publisher` 容器加入 `mylibrary-mini_access` 并加载只读三字段 `worker.json`（`origin`、`token`、`ca_pem`，由运行用户持有并仅该用户可读；运维临时 `probe` 例外）；普通 PC 与网关只连接共享 MCP（`/mcp`），使用各自客户端/网关导出，不接入 Worker 网络或持有 Worker 凭据。独立 Linux Worker 可在共享服务宿主用 `up --publish --worker --worker-client "$WORKER_CLIENT"` 显式连接（二字段私有 HTTPS 客户端文件 `origin`、`token`，由运行用户持有，标准受信 TLS、不含 `ca_pem`，`compose.library-worker-remote.yml` 的 `worker_remote` 出站网络，不回退 Mini）；详见 `scripts/worker_mini.md`、`scripts/worker.md` 与用户手册。
- **接口分工**：
  - `/mcp`：统一的 HTTPS Streamable HTTP MCP 端点。
  - `/v1/files`：唯一的附件上传入口，流式接收字节，不接收主机路径。
  - `/v1/approvals`：只给可信网关提交独立主人确认事件，**不是模型工具**。
  - `/healthz`：只报告存活与接口版本。

## 接入前准备

以下命令在受支持的 POSIX 宿主执行；可先运行只读的 `python3 -m scripts.library_service --help` 和 `python3 scripts/worker_service.py --help` 核对当前 CLI。

1. 准备私有部署目录和库绑定，确认初始为只读。首次样例用 `init-sample`；已有 My Drive 库用 `init-drive --binding`。初始化与迁移已经创建 `desktop` 客户端，先查看现有客户端，再按需给 `desktop` 显式授权；完整管理命令（含轮换、禁用/启用及旧配置立即失效说明）统一见[客户端注册、授权与轮换](../../docs/user-guide/library-service.md#clients)。
2. 仅当确实需要额外客户端时使用未占用的 ID（例如 `reader-2`）；可信网关另需独立导出，并用宿主变量安全引用主体标识：

   ```sh
   python3 -m scripts.library_service client list
   python3 -m scripts.library_service client add --id reader-2 --type local
   SUBJECT_ID="$MYLIBRARY_GATEWAY_SUBJECT_ID"
   python3 -m scripts.library_service client add --id gateway-example --type gateway --subject-id "$SUBJECT_ID"
   ```

   不要重复新增同名 `desktop` 客户端；不要把占位符直接粘进可执行 shell 命令。
3. 客户端导出文件位于 `clients/<id>/client.json`，形状见 [`client.example.json`](client.example.json)。可信网关另有 `gateway/<id>/gateway.json`，两份凭据必须独立。凭据轮换或禁用是独立的可选管理操作，会使旧配置立即失效，不要在首次上手中顺手执行。
4. 先验证只读，再显式启用发布；需要视频或快读卡时再显式启用 Worker。不要同时运行旧写入端和新发布端。
5. 把 `gateway/<id>/gateway.json` 交给受信网关宿主；把 `clients/<id>/client.json` 交给对应客户端宿主。两者都不能放进仓库、聊天或模型上下文。

## Agent 能做什么

Agent 只通过宿主暴露的 MCP 工具工作：

- 读取主题、路线、网页笔记和视频笔记；
- 为新建主题、链接、附件、网页笔记或 Worker 成果**申请预览**；
- 按预览返回的 `job` 和 `confirmation` 提交归档；
- 申请或查询 Worker 任务，读取已经校验的草稿和配图。

Agent **不能**：

- 读取或提交凭据、设置调用身份、指定库路径或磁盘路径；
- 自行批准 `preserve_file`、`authorize_job`、`commit_change`；
- 调用 `/v1/approvals`；
- 通过任意工具字段宣称“已批准”或伪造 `confirmation`。

批准只来自两条独立路径：

1. **本地客户端**：先把预览返回的任务号保存到环境变量 `JOB`，主人在宿主交互终端运行 `approve --job "$JOB"`。该命令不通过 MCP 暴露。
2. **可信网关**：网关先核对主人的另一条明确回复，再把事件提交到 `POST /v1/approvals`。网关必须持有独立网关凭据并注入完整可信会话头。

审批只记录授权；仍由原会话调用 `commit_change` / `authorize_job` 等操作执行。批准绑定任务归属、动作、预览摘要与确认消息，默认一小时有效；预览消息、查询消息或已用于其他任务的批准消息都不能复用。

## 结果与错误

MCP 工具返回统一的 CallToolResult：

- `content[0].text` 是同一结果的 JSON 文本；
- `structuredContent` 是结构化对象，至少包含 `ok`、`vault`、`api_version`；
- `isError=false` 表示业务成功；`isError=true` 时 `structuredContent.error` 是稳定的错误码；
- 图片类结果在同一次结果中附带 `ImageContent`，不返回本地路径。

只读与预览页通过 `next` 返回下一页偏移。不要从错误推断“空库”：`VAULT_UNAVAILABLE`、`DRIVE_UNAVAILABLE`、`UNAUTHORIZED`、`FORBIDDEN` 都表示无法确认结果。

## 离线运行示例

示例只依赖 Python 标准库，不发起网络请求，不读写真实凭据或知识库：

```sh
uv run python integrations/mcp/examples/gateway.py
uv run python integrations/mcp/examples/upload.py
```

它们演示请求头形状、合成审批事件校验、流式上传摘要与 MCP 结果解析；请勿把示例中的角色判断或占位值直接当作完整网关实现。真实网关还需自行完成消息平台身份核验、私聊检查、重复/冲突头清理、确认事件去重和宿主审计。

## 仍需宿主完成的事项

- 在消息平台核实主人与私聊范围，生成稳定、无明文个人信息的 `subject` / `session` / `message` 标识。
- 在可信转发层移除所有外部同名 `X-MyLibrary-*` 头，再注入网关头；服务不会信任模型或客户端自行填写的头。
- 记录独立主人确认事件，并在确认后调用 `/v1/approvals`。
- 为桌面客户端提供 `request_id` 之外的宿主身份和 TLS 信任配置。
- 手机工作流在切换后需等待 MyOpenClaw 等宿主项目单独接入受信网关；本仓库不实现宿主私有接入。
- 部署入口为 `scripts/library_service.py`、`scripts/worker_service.py` 与 `docker/` 下的 Compose 文件；真实宿主接入尚未完成前，本目录只作为接入契约和离线示例，不代表生产可用服务。
