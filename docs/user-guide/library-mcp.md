# 通用 MCP 接入与权限

本页面向可信宿主、网关和客户端接入方，说明如何连接共享 MyLibrary 服务。仓库内的完整契约、示例和通用技能位于 `integrations/mcp/`：

- `integrations/mcp/gateway-contract.md`：端点、请求头、上传、独立审批与返回格式
- `integrations/mcp/permissions.md`：四权限、工具矩阵、客户端注册与任务归属
- `integrations/mcp/client.example.json`：客户端导出形状占位
- `integrations/mcp/skills/`：只读、归档、网页采集、视频四类通用技能
- `integrations/mcp/examples/`：离线合成示例（不连接网关、不使用真实凭据）

> 真实宿主与消息网关仍各自接入；“示例与模拟网关”不能证明真实消息平台身份、私聊范围或后台服务已上线。手机工作流需等 MyOpenClaw 等宿主项目单独接入。

## 端点

| 端点 | 用途 |
| --- | --- |
| `GET /healthz` | 仅返回 `{"ok":true,"api_version":1}` |
| `POST /mcp` | 认证客户端的 HTTPS Streamable HTTP MCP |
| `POST /v1/files` | 唯一附件上传入口，流式接收字节 |
| `POST /v1/approvals` | 仅受信网关提交独立主人确认事件，不是模型工具 |

内部服务默认不发布端口；桌面回环、Drive 出站与 Worker 网络分别显式启用。HTTPS 必须校验证书；不要跳过 TLS。

## 身份与请求头

- **本地客户端**：只带 `Authorization: Bearer <原始令牌>`；创建操作（`submit_job`、`preview_change`）带业务字段 `request_id`（`^[A-Za-z0-9_-]{1,96}$`），服务端把它作为内部消息号。重试复用原值，新操作使用新值。`/v1/files` 本地必须带 `X-MyLibrary-Request`。
- **网关客户端**：模型侧令牌和网关凭据互相独立。每次请求带四个可信头：
  - `X-MyLibrary-Subject`：与绑定 `subject_id` 相同的 64 位小写十六进制；
  - `X-MyLibrary-Session`、`X-MyLibrary-Message`：64 位小写十六进制合成标识；
  - `X-MyLibrary-Gateway`：独立网关凭据原文。
- 网关**不传** `request_id`（`/v1/files` 禁止 `X-MyLibrary-Request`）；消息号只来自由可信转发层注入的 `X-MyLibrary-Message`。
- 转发层先移除外部同名 `X-MyLibrary-*` 头，再注入自己的头。重复、冲突、缺失、主体不符或格式错误的头全部拒绝。服务不读取机器人名称、Profile 目录或聊天平台配置。
- 只有静态 Bearer、缺少全部四个可信头的网关客户端最多获得 `topics.read` 和四个主题只读工具。
- 每次受保护请求重新读取注册表；禁用或轮换后旧凭据立即失效，客户端 ID 不变。服务端只存摘要，不存明文令牌。

客户端导出 `client.json` 形状见 `integrations/mcp/client.example.json`：`vault`、`token`、`ca_pem`。凭据由宿主私有提供，不放进仓库、聊天或模型上下文。

## 四个权限

| 权限 | 主要行为 |
| --- | --- |
| `topics.read` | `list_topics`、`get_topic`、`search_topics`、`get_topic_route` |
| `notes.read` | `read_web_note`、`read_video_note`、`list_recent_videos` |
| `archive.write` | `/v1/files` 上传、`preserve_file`、`preview_change`、`commit_change`、`pending_change`、`get_receipt`；`read_preview` 读取自己的归档预览时按任务类别需要 |
| `worker.execute` | `check_worker`、`submit_job`、`authorize_job`、`read_image`、`release_job`；`read_preview` 读取计算草稿时按任务类别需要；`get_job` / `cancel_job` 按任务类别 |

组合与动态权限：

- **归档权限与读取权限是不同授权**：`archive.write` 不包含 `topics.read` / `notes.read`，需要读取时另行授予；`worker.execute` 也不授予归档。
- `read_preview` 是任务依赖工具：只对拥有 `archive.write` 或 `worker.execute` 的调用方发现，纯 `topics.read`/`notes.read` 看不到；执行时按 scope 和任务记录中的 `required` 权限核对。`archive.write` 客户端即使未启用 Worker 也可读取自己的长网页/归档预览；`worker.execute` 可读取自己的计算草稿；两种权限不能互读，已结束或不可预览任务明确拒绝，无 publisher 时完全不暴露。
- `submit_job` 带 `preserved`、`preview_change` 使用已备份原片或 Worker 结果时，需要 `archive.write` + `worker.execute`。
- 复用已存视频笔记（`url` / `video_id`）需要 `archive.write` + `notes.read`。
- 任务记录保存服务端计算出的最低权限；后续执行、重启查询、取消、回执和续传都重新核对当前权限。权限撤销后旧任务不能继续执行，也不删除用户数据。
- 未启用发布/Worker 的部署不发现或执行对应工具（`read_preview` 按上述任务依赖规则处理）。

客户端注册、查看、显式授权、轮换和禁用的命令与安全边界统一见[共享主题查询：客户端注册、授权与轮换](library-service.md#clients)。初始化与迁移已创建 `desktop`，不要再次新增同 ID；额外示例客户端使用不同 ID（如 `reader-2`），网关主体标识通过宿主变量安全引用。默认权限仅 `topics.read`；重复 ID、重复凭据摘要、未知字段/权限或格式错误拒绝整份注册表；无效注册表拒绝服务，不回落旧权限。

## 独立批准与防重

模型**不能批准**：`approve` / `record_approval` 不出现在 MCP 工具列表；`POST /v1/approvals` 不是模型工具。模型**不能输入服务路径、主机路径或库位置**（也不能填写 `role`、`permissions`、`subject`、`session`、凭据来宣称身份）；这类字段由服务直接拒绝，路径与配置只由宿主管理。

- **本地宿主**：先把预览返回的任务号保存到环境变量 `JOB`，主人在交互终端核对预览后执行 `approve --job "$JOB"`，输入确认串末 8 位。该命令不通过 MCP 暴露。
- **可信网关**：网关验证主人的另一条明确回复后提交 `POST /v1/approvals`，正文只含 `vault`、`job`、`action`、`confirmation`；`action` 限 `preserve_file`、`authorize_job`、`commit_change`。错误动作、缺少权限、静态只读网关或本地客户端都会拒绝。
- 审批绑定任务归属、动作、预览摘要/消息、创建时间与确认消息，默认一小时有效。预览、查询、状态查询/请求消息不能再用作批准消息；同一批准消息只能批准一个任务的一个阶段。
- 晚批准不延长已过期预览；本地批准同样核对任务原始 `created` 与当前时间，过期或无效时间戳不能执行。
- 发布包含原片备份、计算、最终归档三个阶段，逐阶段确认；失败后的新计算或重试需新的独立批准，不自动重复计费。
- 已开始的局部发布重试只重放已批准的相同字节；已完成回执重复请求返回原回执；已启动 Worker 的幂等重放不重复提交。

## 附件、预览与返回

- 附件**只走 `POST /v1/files`**：`Authorization`、`X-MyLibrary-Vault`、`X-Filename`（百分号编码）、`X-Content-SHA256`、`Content-Length`；本地加 `X-MyLibrary-Request`，网关加四个可信头和网关凭据且禁止 `X-MyLibrary-Request`。禁止分块传输、主机路径、Profile/手机缓存路径。
- 普通文件上限 4 MiB；视频上限 2 GiB，并由独立备份同意保护；`POST /v1/files` 通道单次上限 2048 MiB；暂存总量 3 GiB，接收前需至少保留约 1 GiB 可用空间。上传返回附件任务号，再作为 `preview_change` 的 `attachment`。
- `preview_change` 支持 `new_topic`/`topic` 与 `link`、`attachment`、`web_note` 或 Worker 成果来源；互斥来源不能混用。`web_note` 最多 1 MiB 业务参数，只有标题不能发布正文。预览不改库。
- MCP 返回 CallToolResult：`content[0].text` 是 JSON 文本，`structuredContent` 是同结果对象（`ok`、`vault`、`api_version` 等），`isError` 标记失败；图片以 `ImageContent` 返回。
- 分页用 `next` 作为下一次 `offset`；路线与笔记每页 4,000 字符；列表/详情默认 20、上限 50；最近视频默认 5、上限 50 并标明时间依据。预览 `read_preview` 每页 5,500 字符，从同一份脱敏文本计算页与 `next`，可逐页准确拼接。失败返回稳定错误码；不要从错误推断空库。
- 请求上限：元数据 MCP 32 KiB，普通发布 MCP 128 KiB，`web_note` 1 MiB + 有界封装。完整错误码与请求/响应示例见 `integrations/mcp/gateway-contract.md`。
