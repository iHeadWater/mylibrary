# 视频预检迁移说明（历史文件名）

> **迁移说明**：本文件名来自旧手机视频预检文档，为兼容旧链接保留。旧的手机私聊身份/Profile 目录检查、`--hermes` 路径和独立预检脚本已不再作为接入入口；不再提供旧安装器链接、哈希或目录配置说明。新检查通过共享服务完成，见[共享归档、Worker 与迁移切换](../docs/user-guide/library-archive.md)和[通用 MCP 接入](../docs/user-guide/library-mcp.md)。

## 现在如何检查

- **通用服务**：调用 `check_worker`（需要 `worker.execute`）检查 Worker 心跳、版本与视频配置；`online` 且 `video_configured=true` 只说明配置就绪，不证明第三方平台可达或模型已开通付费权限。返回字段不含凭据或主机路径。
- **容器/宿主**：使用 `python -m hydrolitagent.library_service.check health|pc|gateway|publish|worker`（第 3 批目标入口；以合并后实际命令为准）检查服务健康、只读客户端、网关和 Worker。探针不调用付费模型，不输出密钥。
- **本地采集**：本地 CLI 仍可执行 `uv run hydrolitagent capture doctor --json` 检查本地库配置与可选同步配置；它不测试外部连接，不读取旧手机 Profile 目录。

## 仍然有效的只读边界

- 检查只读取主题元数据、绑定标记和必要配置；不下载视频、不写库、不改共享权限、不运行模型。
- 缺少配置返回 `NODE_NOT_CONFIGURED` / `INVALID_NODE_CONFIG`；节点离线返回 `NODE_OFFLINE` / `NODE_VIDEO_UNAVAILABLE`；无法确认库或权限时停止并报告错误码，不要自动创建替代目录、改写绑定或猜测结果。
- 旧手机身份、会话环境变量和 Profile 文件不再用于授权；调用身份由服务端可信上下文和注册表决定，模型不能自设。
- 手机工作流切换后需等待 MyOpenClaw 等宿主项目单独接入可信网关并完成真实联调。
