# 可信网关与服务接入契约

本文件描述 MyLibrary 共享服务对**受信网关**和宿主暴露的 HTTP/MCP 契约。它不定义消息平台机器人或宿主私有实现，也不把任何批准能力授予模型。

## 1. 身份与逐请求头

服务从 `Authorization: Bearer <token>` 解析客户端记录。`<token>` 是 64 位小写十六进制原始令牌，不解析额外前缀；每个请求重新加载注册表。

### 本地客户端

- 只发送 `Authorization`；不接受任何 `X-MyLibrary-*` 上下文头。
- 创建操作（`submit_job`、`preview_change`）必须带业务字段 `request_id`（`^[A-Za-z0-9_-]{1,96}$`）。服务端把它转换为该请求的内部 `message_id`；重试或幂等重发使用同一个 `request_id`，新操作使用新值。
- `POST /v1/files` 本地客户端必须带单值 `X-MyLibrary-Request: <request_id>`。
- 本地任务的主人在宿主交互终端用 `approve --job "$JOB"`（`JOB` 为已设置的预览任务号环境变量）独立批准；审批不经过 HTTP 或 MCP。

### 网关客户端

网关必须同时提供两份独立凭据和四个可信上下文头：

| 位置 | 名称 | 含义 |
| --- | --- | --- |
| 身份凭据 | `Authorization: Bearer <token>` | 模型侧/网关客户端静态令牌，来自 `clients/<id>/client.json` |
| 上下文头 | `X-MyLibrary-Subject` | 与注册记录 `subject_id` 相同的 64 位小写十六进制主人标识 |
| 上下文头 | `X-MyLibrary-Session` | 网关生成的 64 位小写十六进制会话标识 |
| 上下文头 | `X-MyLibrary-Message` | 本次消息的 64 位小写十六进制标识 |
| 上下文头 | `X-MyLibrary-Gateway` | 网关凭据原文，来自 `gateway/<id>/gateway.json`；服务端用 `gateway_sha256` 核对 |

规则：

- 四头必须齐全、逐字符合 64 位小写十六进制，且不得重复（包括大小写变体）或冲突。重复、缺失、冲突或主体不符一律拒绝。
- 网关客户端**不传** `request_id`；其 `message_id` 只来自 `X-MyLibrary-Message`。模型或客户端不得通过工具参数指定调用身份。
- 只有静态 Bearer、缺少全部四个可信头的网关客户端最多获得 `topics.read` 和四个主题只读工具；它不能上传、预览、提交或读取笔记。
- 网关转发层必须先删除外部请求中的同名 `X-MyLibrary-*` 头，再注入自己的头。`X-MyLibrary-Gateway` 不得进入浏览器、模型上下文或日志。
- 服务不读取机器人名称、Profile 目录或聊天平台配置；宿主必须自己验证主人私聊和“另一条明确回复”的确认事件。任意能读取网关凭据的进程都应视为受信调用者。

### 每次请求重新核对

- 客户端被禁用、删除或轮换凭据后，旧凭据在下一个请求即失效；客户端 ID 保持不变。
- 权限变更在同一请求重新加载注册表后生效。发布者还会按任务存储的动态权限和归属再次核对。
- 任务归属由 `(vault, marker, client_id, subject_id, session_id)` 形成稳定 scope，不随消息号或权限变化。不同客户端、主人、会话即使使用相同消息号也不能看到或操作彼此的任务、草稿、图片、暂存附件、回执和授权。
- 消息号在所绑定的 scope 内用于幂等和确认去重：预览/查询消息不能批准或执行其他任务；一个批准消息只能批准一个任务的一个阶段。

## 2. 端点

| 方法 | 路径 | 用途 |
| --- | --- | --- |
| GET | `/healthz` | 仅返回 `{"ok":true,"api_version":1}`，不暴露库或主人 |
| POST | `/mcp` | 认证客户端发现和调用业务工具（HTTPS Streamable HTTP，JSON 响应） |
| POST | `/v1/files` | 流式上传一个附件，返回本会话的附件任务号 |
| POST | `/v1/approvals` | 受信网关提交独立主人确认事件；不是 MCP 工具 |

部署要求 HTTPS（`scheme == https`）、单值 `Host` 属于部署白名单、无 `Origin` 头。内部服务不发布公网端口；桌面回环、Drive 出站和 Worker 网络分别显式启用。

请求体上限：

| 入口 | 上限 |
| --- | --- |
| 元数据 MCP 请求 | 32 KiB |
| 普通发布 MCP 请求 | 128 KiB |
| `preview_change` 的 `web_note` 业务参数 | 1 MiB，另留有界封装（约 64 KiB） |
| `POST /v1/files` | 服务端上限 2048 MiB；附件写入器按类型再限制：视频 2 GiB，其他 4 MiB |

## 3. `/mcp` 工具与结果

MCP 使用 Streamable HTTP（`stateless_http=true`、`json_response=true`）。每个工具参数都包含已绑定的 `vault` 别名；除此之外只允许业务字段。未知字段、主机路径、身份、权限、凭据或实际库位置字段一律拒绝。

工具按部署和权限出现：

- **只读主题**（`topics.read`）：`list_topics`、`get_topic`、`search_topics`、`get_topic_route`。
- **只读笔记**（`notes.read`）：`read_web_note`、`read_video_note`、`list_recent_videos`。
- **归档**（`archive.write`）：`preview_change`、`commit_change`、`pending_change`、`get_receipt`、`preserve_file`。附件上传走 `/v1/files`，不是 MCP 工具。
- **计算**（`worker.execute`）：`check_worker`、`submit_job`、`authorize_job`、`read_image`、`release_job`；`get_job`、`cancel_job` 按原任务类别鉴权。
- **任务依赖预览**（`archive.write` 或 `worker.execute`）：`read_preview` 对任一任务权限的调用方可见，但执行时按任务归属 scope 与任务记录的 `required` 权限核对：`archive.write` 可读取自己的长归档预览（即使未启用 Worker），`worker.execute` 可读取自己的计算草稿；两类权限不能互读，纯 `topics.read`/`notes.read` 不发现该工具。未启用发布（无 publisher）时不暴露。归档预览与 `next` 从同一份脱敏文本分页计算。
- 未启用发布时，`/mcp` 不发现或执行写入工具；未启用 Worker 时，不发现计算工具，且权限集合中 `worker.execute` 被移除（`read_preview` 仍可按任务依赖规则供归档写客户端读取自己的归档预览）。
- `record_approval` 和 `approve` **从不**出现在 MCP 工具列表。

CallToolResult 形状：

```json
{
  "content": [
    {
      "type": "text",
      "text": "{\"ok\":true,\"vault\":\"sample\",\"api_version\":1,\"total\":2,\"topics\":[]}"
    }
  ],
  "structuredContent": {
    "ok": true,
    "vault": "sample",
    "api_version": 1,
    "total": 2,
    "topics": []
  },
  "isError": false
}
```

- `structuredContent` 与 `content[0].text` 描述同一结果；失败时 `ok=false`、`error` 为稳定大写错误码、`isError=true`。
- `read_image` 的 JPEG 另以 `ImageContent` 返回，同一结果的 JSON 不包含主机路径。
- 只读查询返回页级摘要 `result_sha256`；它只描述本次返回页，不能当作多文件事务版本。
- 分页使用 `next`（下一次 `offset`，空表示结束）。路线与笔记每页 4,000 字符；列表/详情默认 20、上限 50；搜索默认 3、上限 50；最近视频默认 5、上限 50，使用 `offset` 分页并标明时间依据（本地为修改时间 `mtime`，Drive 为文件创建时间）。
- `list_recent_videos` 和 `read_video_note` 只枚举已登记内容，不提供任意文件读取。

### 工具调用与批准边界

1. `preview_change` 在临时副本中计算计划，不改知识库；返回任务号、`confirmation`、摘要、拟写文件和受限的 Markdown 预览（先脱敏再分页）。
2. 主人在宿主或可信网关独立确认后，执行 `commit_change`、`authorize_job` 或 `preserve_file`，传原 `job` 和 `confirmation`。没有原预览或过期/变化时拒绝。
3. `confirmation` 由服务端从真实任务记录与预览生成，不是可由模型任意填写的批准令牌。审批接口只记录授权，不代替原会话执行操作。
4. 预览、查询、状态查询或请求消息不能复用为批准消息；批准消息不能跨任务/跨阶段复用。
5. 发布在同一库写锁内检查当前权限、库标记和原始快照；已开始的部分发布只重放已批准的相同字节，完成后重复请求返回原回执。
6. Worker 任务的计算许可与归档许可分开；失败后的新计算或重试需新的独立批准，避免重复计费。

## 4. `/v1/files` 流式附件

唯一附件上传路径。调用方不能提交主机路径；请求体就是文件字节流，必须普通文件大小与 SHA-256 自洽。

### 请求头

| 头 | 本地客户端 | 网关客户端 |
| --- | --- | --- |
| `Authorization` | 必需 | 必需 |
| `X-MyLibrary-Vault` | 必需，等于绑定别名 | 必需 |
| `X-Filename` | 必需，URL 百分号编码 | 必需 |
| `X-Content-SHA256` | 必需，64 位小写十六进制 | 必需 |
| `Content-Length` | 必需，精确字节数 | 必需 |
| `X-MyLibrary-Request` | 必需，合法 `request_id` | **禁止**（`INVALID_REQUEST`） |
| `X-MyLibrary-Subject` / `Session` / `Message` / `Gateway` | 禁止 | 全部必需 |

约束：

- 禁止 `Transfer-Encoding`（含分块编码）；上传体按 `Content-Length` 流式读取，不整段缓存在 API 进程。
- 文件名经 URL 解码后必须是干净单文件名：非空、不含路径分隔符、不以 `.` 开头、长度有限。写入器只接受 PDF、TXT、Markdown、DOCX、PNG、JPG、CSV 和常见视频格式（mp4/mov/m4v/webm/mkv/avi）。
- 服务端只使用私有发布状态目录下的暂存路径，不接受 Profile 目录、手机附件缓存或任意路径。
- 上传接收前检查暂存总量和可用磁盘空间；单次上传总暂存上限 3 GiB，预留空间不足返 `LOW_DISK_SPACE`，超限返 `STAGING_FULL`。
- 传输中途变化、长度或摘要不符返 `INCOMPLETE_UPLOAD` / `INVALID_ATTACHMENT`；没有对应预览或权限返 `FORBIDDEN`；校验失败不留下半截暂存文件。

### 返回

```json
{
  "ok": true,
  "vault": "example-library",
  "api_version": 1,
  "job": "0123456789abcdef0123",
  "status": "uploaded",
  "filename": "example.pdf",
  "size": 13,
  "sha256": "..."
}
```

- 普通文件返回 `status=uploaded`，其 `job` 作为 `preview_change` 的 `attachment`。
- 视频文件额外检查文件标记和本地指纹，返回 `status=needs_backup_consent`、`confirmation` 与备份目标；批准前不写入知识库。
- 同一 `request_id`（本地）或同一可信消息（网关）重试会复用已校验的暂存内容；内容不一致返 `JOB_CONFLICT`。
- 已上传附件仍受原会话 scope 约束；`cancel_job` 可释放不再需要的暂存件。原片备份保留在库内，取消不删除已备份原片。

## 5. `/v1/approvals`

只接受具有完整可信网关上下文的客户端；静态只读网关、本地客户端和 MCP 工具调用均拒绝。语义是“网关已经核实主人另一条明确回复”，不是模型审批。

### 请求

`Content-Type: application/json`，正文必须严格只有以下四个字段：

```json
{
  "vault": "example-library",
  "job": "0123456789abcdef0123",
  "action": "commit_change",
  "confirmation": "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
}
```

- `action` 只允许 `preserve_file`、`authorize_job`、`commit_change`。
- `job` 为 20 位小写十六进制；`confirmation` 为 64 位小写十六进制；`vault` 为绑定别名。
- 动作必须匹配该任务当前待批准的阶段；错误动作在批准时直接拒绝。
- 客户端必须持有该动作要求的权限及任务绑定权限（见 [`permissions.md`](permissions.md)）。

### 绑定与防重

批准记录持久化在发布服务私有状态目录 `journal/state/approvals.sqlite3`，绑定：

- 任务 scope（库别名、库标记、客户端、主人、会话）；
- `job`、`action`、`confirmation`；
- 预览消息 `preview_message` 与预览创建时间 `created`；
- 批准消息 `X-MyLibrary-Message`。

规则：

- 批准消息必须不同于预览消息；预览消息、查询消息和请求消息都不能再用于批准。
- 同一批准消息只能批准一个任务的一个阶段；跨任务/跨阶段重用会在记录时直接拒绝（`APPROVAL_EVENT_REUSED`）。
- 有效期为预览创建后一小时（`[0, 3600]` 秒）；过期、未来时间戳或无效时间戳拒绝（`CONFIRMATION_EXPIRED` / `INVALID_APPROVAL`）。晚批准不会延长已过期预览。
- 本地客户端由宿主 `approve --job` 记录批准；`Actions.approve` 与首次执行同样检查任务原始 `created` 与当前时间，过期批准不能执行，未首次执行的本地批准也受同一小时限制。
- 已开始的局部发布重试、已完成回执的重复请求、已启动 Worker 任务的幂等重放不触发重复计费或重复提交；它们只验证原绑定并回放已批准结果。已完成且原请求成功授权的提交重放会清理自身对应、上下文匹配的私有空普通 `.started` 标记，不重写库、不清理其他任务标记、不丢弃未完成任务。
- 本地批准过期或无效返回 `APPROVAL_REQUIRED` / `CONFIRMATION_EXPIRED`；网关缺少批准记录返回 `APPROVAL_REQUIRED`。

成功返回服务结果（`ok=true`）；只写批准记录，绝不写知识库或发起计费请求。

## 6. 错误处理

服务返回稳定大写错误码，不包含主机路径、凭据或内部堆栈。常见映射：

| 错误码 | 含义 |
| --- | --- |
| `UNAUTHORIZED` | 缺少或错误的 Bearer 凭据 |
| `INVALID_CALLER` / `FORBIDDEN` | 身份头不完整/冲突，或缺少所需静态/动态权限 |
| `VAULT_MISMATCH` / `VAULT_UNAVAILABLE` | 库别名、标记或路径不一致/不可访问 |
| `INVALID_REQUEST` / `REQUEST_TOO_LARGE` | 参数边界、组合或尺寸无效 |
| `JOB_CONFLICT` / `JOB_BUSY` / `UNFINISHED_UPLOAD` | 任务幂等冲突、重复来源活跃、存在未完成发布 |
| `APPROVAL_REQUIRED` / `CONFIRMATION_REQUIRED` / `CONFIRMATION_EXPIRED` / `APPROVAL_EVENT_REUSED` | 缺少、错误、过期或重用的批准/确认 |
| `REMOTE_CHANGED` / `VERIFY_FAILED` / `STALE_CATALOG` | 库快照变化或回读校验失败 |
| `INDEX_CONFLICT` / `REF_CONFLICT` / `MATERIAL_EXISTS` / `SOURCE_CONFLICT` / `NOTE_CONFLICT` | 预览或索引前提冲突，停止并核对 |
| `STAGING_FULL` / `LOW_DISK_SPACE` | 暂存总量或磁盘空间不足 |
| `NOT_SAVED` / `NOT_REGISTERED` / `INVALID_TOPIC` / `INVALID_LINK` / `INVALID_ATTACHMENT` | 任务未保存、内容未登记或输入无效 |

## 7. 模拟网关的局限

本仓库的集成测试使用两个合成网关、临时证书和临时库，能验证：

- 逐请求认证、头冲突/缺失拒绝、权限矩阵、跨客户端同消息隔离；
- `/v1/files` 流式上传、摘要/大小校验、暂存限额与恢复；
- `/v1/approvals` 绑定、防重、一小时期限和权限拒绝；
- 查询、预览、批准、提交、回执和部分发布恢复。

它**不能**替代：

- 真实消息平台中的主人私聊验证、确认事件来源校验和消息去重；
- 真实网关的 TLS 终止、头清理、网络隔离、配额和审计；
- 真实 Drive OAuth 范围、真实 Worker 平台访问或真实模型调用；
- 生产部署服务、证书轮换和宿主切换。

宿主接入方必须自行补齐上述部分；本仓库不声称已完成真实网关联调或生产上线。
