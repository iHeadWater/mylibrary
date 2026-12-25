# 视频归档迁移说明（历史文件名）

> **迁移说明**：本文件名来自旧手机直连文档，为兼容旧链接保留。旧的手机私聊安装、热升级、`--hermes`、`--app.zip` 和旧 `daoyuan` 客户端入口已退役（第 4 批清理），不再提供安装器链接、哈希或私有操作名。新的通用工作流见 `integrations/mcp/skills/mylibrary-video/SKILL.md`、[共享归档、Worker 与迁移切换](../docs/user-guide/library-archive.md)和[视频笔记](../docs/user-guide/video-notes.md)。

## 现在怎么用

- **共享服务 + 独立 Worker**：宿主通过通用 MCP 暴露工具；客户端调用 `check_worker`、`submit_job`、`authorize_job`、`get_job`、`read_preview`、`read_image`、`preview_change`、`commit_change`、`cancel_job`、`release_job`。模型的批准能力为零：原片备份、计算和最终归档都要主人从本地终端或可信网关独立确认。
- **本机 CLI**：`hydrolitagent.literature.video_notes` 的 `run` / `import` 仍可在个人电脑上生成并人工确认入库；这是本地工作流，不读取云端凭据或手机目录。
- **手机工作流**：切换后旧手机直连和旧上传路径关闭，手机界面与确认事件需由 MyOpenClaw 等宿主项目单独接入新的可信网关后再启用；本仓库不声称手机链路已上线。

## 仍然有效的边界

- 视频下载、解码、抽帧、转写和模型调用只在专用 Worker/本机 CLI 完成；客户端不能自行处理媒体、读取密钥或指定主机路径、网络地址和付费配置。
- 原片备份、可能计费的计算、最终归档必须分别批准；批准绑定任务、动作、预览摘要和确认消息，一小时有效，不能跨任务或阶段复用，也不能用预览/查询消息自批。
- 本地视频/附件只通过 `POST /v1/files` 上传到发布服务私有暂存目录（普通文件 4 MiB、视频 2 GiB、暂存总量 3 GiB）；取消可释放暂存，已备份原片保留，不移动或删除发送端原件。
- 重复加入其他主题时复用已有完整笔记、逐字稿和图片，只新增本主题解读；相同来源不同内容拒绝覆盖。
- 平台访问、模型或磁盘失败时停止并报告；不回退本地处理、不自动重复计费、不静默换库。
- `pending_change` 只查当前会话任务；存在未完成发布时其他写入只返回忙碌，不泄露他人任务。`cleanup_pending` 仅用 `release_job` 解除 Worker 保留。

## 迁移相关旧名称

旧版曾使用独立手机客户端、专属安装器、热升级和 `--hermes` 路径，并提供单独字幕简析和独立视觉插件。这些入口在切换时停用，旧客户端文件、旧回执和旧批准只归档不重放；配置与客户端注册迁移、恢复前置和回退限制见[迁移章节](../docs/user-guide/library-archive.md#migration)。旧版模板和完整契约以第 3 批通用 MCP 文档为准。
