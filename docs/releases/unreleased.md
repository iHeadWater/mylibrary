# 未发布候选变更

本页记录当前源码中的候选变更。尚未正式发布，真实宿主与手机网关的接入仍待联调。正式版本以 GitHub Release 和 Git 标签为准。

## 使用入口

| 能力 | 先试哪一步 |
|---|---|
| [会议论文核验](../user-guide/paper-pipeline.md#conference) | `--verify-conference` 只读检查题录，`--check-pdf` 可比较官方 PDF 与已有附件。回填前先预演 |
| [科研品味训练](../user-guide/research-taste.md) | `uv run hydrolitagent taste start` 直接打开内置正式课。备课候选查询跟随主题库选择 |
| [视频下载与图文笔记](../user-guide/video-notes.md) | 本机可分别提取字幕、下载媒体、生成笔记及预演导入 |
| [独立视频服务](../user-guide/video-service.md) | 通过 stdio MCP 或带认证的 HTTP 提交单集链接，取回草稿与配图。完整计算单独批准，服务不写库 |
| [Windows 本机查询](../user-guide/library-service.md#windows) | 同一用户下共享四个主题只读工具 |
| [共享库 MCP](../user-guide/library-mcp.md) | 一个实例绑定一个库，客户端分别授权。默认只读，发布与 Worker 需另行开启 |

下面的切换说明适用于共享库服务。已有旧部署先阅读[迁移前检查](../user-guide/library-archive.md#migration)。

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
- `read_preview` 改为任务依赖：归档写客户端可在未启用 Worker 时读取自己的长归档预览，计算权限可读取自己的 Worker 草稿，两类权限不能互读；预览与 `next` 从同一份脱敏文本分页（每页 5,500 字符）。
- 宿主探测自动选择启用且含 `topics.read` 的本地 `desktop` 或首个同等权限本地客户端；没有可用本地只读客户端时 `check` 只返回 `{"ok":true,"api_version":1,"check":"health_only"}`（非库查询），有授权却查询失败不降级。`smoke` 仍用全部合成客户端查询。
- 同机默认 Worker 只让发布容器加入 `mylibrary-mini_access` 并加载只读三字段 `worker.json`（`origin`、`token`、`ca_pem`，由运行用户持有）；新增独立远端 Linux Worker 入口 `up --publish --worker --worker-client "$WORKER_CLIENT"`（二字段私有 HTTPS 客户端文件 `origin`、`token`，由运行用户持有，标准受信 TLS、不含 `ca_pem`，`compose.library-worker-remote.yml` 的 `worker_remote` 出站网络，不回退 Mini）；Linux runner 使用 `standalone-runner-health`。
- 迁移停机检查接受合法私有空 `runner.lock` 与有界可解析旧 `heartbeat.json`（心跳不代表已排空），并允许已完成回执的空同 job `.started` 标记归档；真实/预演均不删除文件，其余未知文件、活动任务、非空/链接标记仍拒绝。已完成回执的合法重放会清理自身匹配的私有空普通 `.started` 标记。
- 默认初始只读；发布与 Worker 显式启用。原片备份、计算与最终归档分别独立批准，一小时有效，批准消息不能跨任务/阶段重用；晚批准不延长已过期预览。
- 提供 `migrate [--dry-run]` 与 `rollback [--dry-run]`：仅离线迁移，先检查旧服务已停并排空旧任务/备份，保留原桌面令牌与 TLS，旧手机凭据作废，旧回执/批准只归档不重放；遇未完成发布、活跃计算、未知/损坏记录或绑定不符阻止切换，不自动删日志或替用户放弃任务。重复迁移不覆盖备份，回退不覆盖知识库、不并行运行两个发布端。
- 本机 Windows 只读服务保持四个主题只读工具；Docker 宿主机入口使用 `scripts/worker_service.py`、`compose.worker-mini.yml` / `compose.worker.yml` / `compose.library-worker-remote.yml` / `Dockerfile.worker` 等隔离 Worker 部署，宿主生命周期由 `scripts/library_service.py` 管理。

## 迁移提示

1. 切换前先排空旧手机与 Worker 任务，备份配置、日志、证书和 Worker 状态；按[共享归档、Worker 与迁移切换](../user-guide/library-archive.md#migration)执行 `migrate --dry-run`。
2. 迁移后先只读验证，再显式启用发布与 Worker；不要同时运行旧写入端和新发布端。
3. 回退前同样排空任务，使用 `rollback --dry-run` 核对匹配备份；旧批准不可重放，知识库和 Worker 任务盘不重建。
4. 本地 CLI `hydrolitagent capture` 保留；通用 MCP 接入、权限与示例见[通用 MCP 接入](../user-guide/library-mcp.md)和仓库 `integrations/mcp/`。

---

[← 全部版本](index.md)
