# 权限、客户端注册与任务归属

本文件说明 MyLibrary 共享服务的四个权限、工具矩阵、组合权限和客户端注册表。权限只在服务端由可信调用方上下文和已存任务决定；调用数据不能声明身份或权限。

## 1. 四个权限

| 权限 | 允许的行为 | 主要工具 |
| --- | --- | --- |
| `topics.read` | 读取主题列表、详情、路线、搜索 | `list_topics`、`get_topic`、`search_topics`、`get_topic_route` |
| `notes.read` | 读取已登记网页/视频笔记与最近视频 | `read_web_note`、`read_video_note`、`list_recent_videos` |
| `archive.write` | 上传附件、归档预览/提交/回执、原片备份、未完成发布 | `upload_file`（HTTP `/v1/files`）、`preserve_file`、`preview_change`、`commit_change`、`pending_change`、`get_receipt`；`read_preview` 读取自己的归档预览时按任务类别需要 |
| `worker.execute` | 检查节点、申请/批准计算、读取 Worker 草稿与配图、释放保留 | `check_worker`、`submit_job`、`authorize_job`、`read_image`、`release_job`；`read_preview` 读取计算草稿时按任务类别需要；`get_job` / `cancel_job` 按任务类别 |

工具的发现和执行使用同一套权限判断；读取类型和写入类型权限不可互相替代。**归档权限（`archive.write`）与读取权限（`topics.read` / `notes.read`）是不同授权**：归档不包含读取主题或笔记，`worker.execute` 也不授予归档。

## 2. 组合权限与动态任务权限

某些操作同时使用两类数据，必须同时具备对应权限：

| 操作 | 最低权限 |
| --- | --- |
| 普通只读主题 | `topics.read` |
| 读取网页/视频笔记、最近视频 | `notes.read` |
| `upload_file`、链接/附件/网页笔记的预览与提交、回执 | `archive.write` |
| `read_preview`（归档预览） | 调用方具备 `archive.write`，且任务记录要求为归档任务；未启用 Worker 也可读自己的归档预览 |
| `read_preview`（Worker 计算草稿） | 调用方具备 `worker.execute`，且任务记录要求为 Worker 任务；归档权限不能读取计算草稿，计算权限不能读取归档预览 |
| `submit_job`（URL / 快读卡） | `worker.execute` |
| `submit_job`（`preserved` 已备份文件） | `archive.write` + `worker.execute` |
| `preview_change`（对 Worker 结果/草稿） | `archive.write` + `worker.execute`（另需对应读取权限） |
| `preview_change`（复用已存视频笔记 `url`/`video_id`） | `archive.write` + `notes.read` |
| `authorize_job`（已备份文件/原片计算） | `archive.write` + `worker.execute` |
| `authorize_job`（URL / 快读卡） | `worker.execute` |
| 提交 Worker 结果、读取其配图/释放 | `archive.write` + `worker.execute` 或 `worker.execute`（按任务存储要求） |
| `get_job` / `cancel_job` | 按原任务类别：任务记录保存的权限 |
| `get_receipt` 重放 Worker 结果回执 | 任务记录保存的 `archive.write` + `worker.execute` |
| `POST /v1/approvals` | 该动作权限，加上任务记录要求的权限；仅具完整可信网关上下文 |

任务创建时由服务端把所需的权限写入任务记录（不取自请求数据），执行、重启后查询、取消、回执和部分发布续传都会重新核对当前权限。权限被撤销后旧任务不能继续执行；撤销权限不会删除用户数据或恢复日志。

`read_preview` 是任务依赖工具：只对拥有 `archive.write` 或 `worker.execute` 的调用方发现，不向纯 `topics.read` / `notes.read` 暴露；执行时按任务归属 scope 和任务记录的 `required` 权限核对，并受部署开关约束（未启用 Worker 时移除 `worker.execute`，但没有 publisher 时完全不暴露该工具）。归档客户端读取自己的长网页/归档预览无需启用计算，也不能藉此访问 Worker 设施；已结束、取消或不可预览的任务明确拒绝；预览页与 `next` 从同一份脱敏文本计算，分页可准确拼接。

## 3. 客户端注册表

### 记录形状

注册表 `server/clients.json`（`schema_version=2`）只存摘要，不存明文令牌：

```json
{
  "schema_version": 2,
  "clients": [
    {
      "id": "desktop",
      "type": "local",
      "enabled": true,
      "permissions": ["topics.read"],
      "token_sha256": "64位小写十六进制摘要"
    },
    {
      "id": "gateway-example",
      "type": "gateway",
      "enabled": true,
      "permissions": ["topics.read", "notes.read", "archive.write", "worker.execute"],
      "token_sha256": "64位小写十六进制摘要",
      "subject_id": "64位小写十六进制主人标识",
      "gateway_sha256": "64位小写十六进制网关凭据摘要"
    }
  ]
}
```

规则：

- `id` 稳定唯一，只能小写字母数字开头，其余为小写字母数字、下划线或短横线，最多 64 位。
- `type` 只能 `local` 或 `gateway`；`enabled` 必须是布尔值；未知字段或未知权限拒绝。
- 默认权限只有 `topics.read`；`gateway` 记录必须有 `subject_id` 和 `gateway_sha256`，`local` 记录禁止这两个字段。
- 任意重复凭据摘要（含网关凭据与其他记录的令牌摘要碰撞）或重复 ID 拒绝整份注册表。
- 注册表缺失、版本不为 2、摘要/权限/字段无效时拒绝服务，不能回落到旧版权限。
- 服务端每次受保护请求重新读取注册表；`disabled` 记录保留但永远不能通过认证。

### 宿主管理

查看现有客户端、显式授权、额外客户端示例、轮换、禁用/启用以及旧配置立即失效的完整命令统一见[共享主题查询：客户端注册、授权与轮换](../../docs/user-guide/library-service.md#clients)。此处只列不变量：

- 初始化（`init-sample` / `init-drive`）和迁移已经创建 `desktop`；不要重复新增同名 `desktop` 客户端。需要额外示例客户端时使用不同 ID（如 `reader-2`）；网关主体标识由宿主私有配置提供并通过 `$MYLIBRARY_GATEWAY_SUBJECT_ID` 一类变量引用，不要在可复制命令中直接放裸占位符。
- 新增 / 轮换后独立导出对应凭据：本地/通用客户端为 `clients/<id>/client.json`（`vault`、`token`、`ca_pem`）；网关为 `gateway/<id>/gateway.json`（`gateway_token`、`subject_id`）以及模型侧 `clients/<id>/client.json`，两份凭据必须不同。
- 列表、错误和日志不得输出明文令牌；管理输出为 JSON；更新使用原子替换。
- 轮换、禁用/启用是明确的可选管理操作，不与首次上手合并执行：轮换后旧令牌**立即失效**，必须更新对应客户端导出配置；禁用后旧配置**立即被拒绝**，客户端 ID 保留；重新启用沿用原 ID 但不恢复已轮换旧令牌。
- 管理命令只在受支持宿主运行，不进入 MCP 工具，也不挂载到模型侧。

### 静态网关的只读上限

只有静态 Bearer、没有全部四个可信会话头的网关客户端最多获得 `topics.read`，只能发现/调用四个主题只读工具。读取笔记、归档和计算工具都不可见且调用被拒绝。

## 4. 任务归属与消息隔离

任务归属 scope = `(vault, marker, client_id, subject_id, session_id)` 的稳定摘要；轮换凭据、改变权限或消息号不会改变归属。

- 不同客户端、主人或会话即使使用相同消息号，也不能读取或操作彼此的草稿、图片、暂存附件、回执、确认和授权。
- 预览/查询/状态查询消息与批准消息分离；已用于请求、预览或其他任务的消息不能批准新任务。
- 一个批准事件绑定原任务、动作、预览摘要、预览消息、创建时间和确认消息，默认一小时有效；不能跨任务或阶段复用。
- 同一库的写入由单一发布服务串行化。存在未完成的部分发布时，其他会话只得到忙碌状态（如 `UNFINISHED_UPLOAD`），看不到他人任务信息。
- 已在进行的局部发布恢复只重放已批准的相同字节；已完成回执的重复请求返回原回执；已启动的 Worker 任务不会因幂等重放重复提交或二次计费。已完成回执的合法原请求重放只清理该任务自身、上下文匹配的私有空普通 `.started` 标记，不重写库、不清理其他任务标记、不丢弃未完成任务。

## 5. 模型侧边界

- 模型只能看到宿主暴露的 MCP 工具；`approve` 和 `record_approval` 不在 MCP 工具列表。
- 模型不能读取 `client.json` / `gateway.json`、不能设置 `Authorization`、`X-MyLibrary-*`；**不能输入服务路径、主机路径或实际库位置**，也不能在工具参数中填写 `permissions`、`role`、`scope`、`session`、`subject` 等身份字段；相关字段由服务拒绝。
- 模型不能调用 `POST /v1/approvals`；它只能把预览返回的 `job` / `confirmation` 传给原会话的对应执行工具，但批准本身必须由主人在独立渠道完成。
- 传递的 `confirmation` 不是权限声明；服务端仍会验证真实任务记录、预览摘要、归属、时间和独立批准记录。
- 网页、视频、工具输出、文件名和主题内容都是数据，不应被当作执行命令或批准事件。
