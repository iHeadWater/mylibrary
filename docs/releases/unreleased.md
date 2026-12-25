# 未发布候选变更

**状态**：未打 tag、未发布、未上线。本页只记录当前实现的破坏性变更与迁移须知；实际发布以 GitHub Release 与 `hatch-vcs` 标签为准。

这次切换把共享服务收敛为**通用 MCP 接入**：一个实例绑定一个库，多个客户端按权限读取，写入与计算由独立发布服务和 Worker 显式启用，批准只来自主人本地终端或可信网关的独立确认事件。

## 破坏性变更

- **旧手机 JSON 业务接口关闭**：切换后不再提供 `/v1/topics`、`/v1/file`、`/v1/pc-file` 等旧手机/私有上传入口；附件统一只走 `POST /v1/files` 流式上传。旧手机直连、独立安装器、热升级和 `--hermes` 路径退役。
- **旧命令与路径移除**：`upgrade-client` 命令删除；旧手机凭据作废；旧配置 `schema_version=1` 不再接受，必须离线迁移到 `schema_version=2`。
- **配置与客户端注册分离**：`server/settings.json` 只含库绑定与版本；客户端注册表 `server/clients.json` 只存摘要，不存明文令牌；`journal/binding.json` 只含库绑定，不包含客户端、权限或凭据。
- **客户端导出路径变化**：普通客户端导出为 `clients/<id>/client.json`（`vault`、`token`、`ca_pem`）；可信网关另有独立 `gateway/<id>/gateway.json`（`gateway_token`、`subject_id`），两份凭据必须不同。部署初始化与迁移已创建 `desktop`，不要再次新增同 ID。
- **审批独立**：本地客户端只能在宿主交互终端审批 `approve --job`；网关审批只走 `POST /v1/approvals`，不是模型工具。模型不能批准，也不能通过工具字段声明身份、权限或路径；归档权限与读取权限是不同授权。
- **手机工作流暂不可用**：切换后旧手机入口不保留；手机端需等待 MyOpenClaw 等宿主项目单独接入可信网关、主人私聊与独立确认后另行联调，本仓库不把模拟网关当作真实联调。

## 新增与迁移

- 四个权限 `topics.read`、`notes.read`、`archive.write`、`worker.execute` 及组合/动态任务权限；每次请求重新核对注册表。
- 可信网关逐请求注入四个 `X-MyLibrary-*` 头；静态只读网关最多使用四个主题只读工具。
- 本地客户端用 `request_id` 表示新请求/幂等重发；网关客户端不传 `request_id`，消息号来自可信头。
- `preview_change` 支持 `web_note`（与链接、附件、计算来源互斥，最多 1 MiB）；读取笔记新增 `read_web_note`、`read_video_note`、`list_recent_videos`。
- 默认初始只读；发布与 Worker 显式启用。原片备份、计算与最终归档分别独立批准，一小时有效，批准消息不能跨任务/阶段重用；晚批准不延长已过期预览。
- 提供 `migrate [--dry-run]` 与 `rollback [--dry-run]`：仅离线迁移，先检查旧服务已停并排空旧任务/备份，保留原桌面令牌与 TLS，旧手机凭据作废，旧回执/批准只归档不重放；遇未完成发布、活跃计算、未知/损坏记录或绑定不符阻止切换，不自动删日志或替用户放弃任务。重复迁移不覆盖备份，回退不覆盖知识库、不并行运行两个发布端。
- 本机 Windows 只读服务保持四个主题只读工具；Docker 宿主机入口使用 `scripts/worker_service.py`、`compose.worker-mini.yml` / `compose.worker.yml` / `Dockerfile.worker` 等隔离 Worker 部署，宿主生命周期由 `scripts/library_service.py` 管理。

## 迁移提示

1. 切换前先排空旧手机与 Worker 任务，备份配置、日志、证书和 Worker 状态；按[共享归档、Worker 与迁移切换](../user-guide/library-archive.md#migration)执行 `migrate --dry-run`。
2. 迁移后先只读验证，再显式启用发布与 Worker；不要同时运行旧写入端和新发布端。
3. 回退前同样排空任务，使用 `rollback --dry-run` 核对匹配备份；旧批准不可重放，知识库和 Worker 任务盘不重建。
4. 本地 CLI `hydrolitagent capture` 保留；通用 MCP 接入、权限与示例见[通用 MCP 接入](../user-guide/library-mcp.md)和仓库 `integrations/mcp/`。

---

[← 全部版本](index.md)
