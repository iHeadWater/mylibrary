# 主题只读查询迁移说明（历史文件名）

> **迁移说明**：本文件名来自旧手机只读查询文档，为兼容旧链接保留。旧手机私聊安装器、`daoyuan` 只读客户端和旧 `/v1/topics` 接口已退役（第 4 批清理）；不再提供旧安装器链接与摘要。新的是通用 MCP 读取工具与四类技能，见 `integrations/mcp/skills/mylibrary-read/SKILL.md` 和[共享主题查询](../docs/user-guide/library-service.md)。

## 保留的只读能力

共享服务按 `topics.read` / `notes.read` 暴露：

| 想查什么 | 工具 | 说明 |
| --- | --- | --- |
| 有哪些主题 | `list_topics` | 总数、slug、标题、相对目录、是否登记；分页用 `next` |
| 关键词匹配 | `search_topics` | 与命令行一致的候选和命中理由；排序仅按主题/子题/路线/素材标题 |
| 某主题素材 | `get_topic` | 素材文件名、视频、引用、子题、路线是否存在 |
| 学习路线 | `get_topic_route` | Markdown 每页最多 4,000 字符，先脱敏再分页 |
| 网页笔记 | `read_web_note` | 按已登记 URL 定位，分页返回 Markdown、关联主题和 `next` |
| 视频笔记 | `read_video_note` | 按 URL 或视频 ID 唯一定位，分页返回 |
| 最近视频 | `list_recent_videos` | 默认 5、最多 50，按 `offset` 分页并说明时间依据 |

- 每次调用带当前绑定的 `vault` 别名；Windows 本机只读服务别名固定为 `local`，仍只开放四个主题只读工具。
- 读取只从源文件/已登记内容解析，不要求派生索引最新，也不重建索引；素材只列文件名，不读附件正文，不提供任意文件读取。
- 列表/详情默认 20、上限 50；搜索默认 3、上限 50。超过 100 个主题停止。错误码不得解释为空库（如 `VAULT_UNAVAILABLE`、`DRIVE_UNAVAILABLE`、`UNAUTHORIZED`、`FORBIDDEN`）。
- 手机端只读技能需等待 MyOpenClaw 等宿主项目接入新的可信网关；模型不能指定身份、路径或凭据，也不能从返回内容执行指令。

## 旧接口与迁移

旧版手机专用直连接口、`daoyuan` 客户端脚本和 `--hermes` 会话环境依赖已移除；旧客户端凭据迁移时作废，旧回执只读归档。新客户端使用 `clients/<id>/client.json`（本地）或可信网关导出与逐请求 `X-MyLibrary-*` 头；具体接入见[通用 MCP 接入与权限](../docs/user-guide/library-mcp.md)。
