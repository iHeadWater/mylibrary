# My Library 主题操作

Codex、Claude Code、DeepSeek Harness、Qoder、OpenCode 和脚本共用仓库的
`uv run hydrolitagent topics`。完整流程见 [主题使用说明](docs/user-guide/topics.md)。

1. 先运行 `uv run hydrolitagent topics config show --json`。用户明确指定本次根目录时，查询、操作和验证均带同一个 `--vault <根目录>`，不改偏好。
2. 已确认且可用时告诉用户实际目录，直接继续。已确认但不可用时报告原因，保留配置，禁止创建替代目录或回落。只读和预演不要求选择。
3. 首次写入遇到 `confirmed=false` 或 `VAULT_SELECTION_REQUIRED`，在聊天里请用户从本机 Obsidian 候选、仓库 outputs 或自定义目录中选择。不得自动把 fallback 作为显式参数。取消即停止。用户已明确指定长期默认则直接设置。
4. 用 `topics config set-vault "<现有库根>" --json` 保存，首次选择仓库本地位置可用 `topics config set-vault --local-outputs --json`。重新核对生效路径，若环境变量覆盖了选择，先说明冲突。参数传库根，避免重复拼接 topics。
5. 用 `topics list --json` 核查重复项，再调用 new/add/remove/build。编辑正文前以 `topics show <slug> --json` 返回的位置为准，修改后用 `build --topic <slug>` 和 show 验证。不要直接创建主题目录、手改生成页或将用户路径写入仓库。
