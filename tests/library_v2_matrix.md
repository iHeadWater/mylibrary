# MyLibrary V3 测试矩阵 · QA-00 行为基线（第 0 批：特征测试与矩阵）

- **基线提交**：`9b9df4952c944354a023d6c90d37ed80de039e94`（branch `OuyangWenyu/ml-baseline-tests`，工作树干净，已用 `git rev-parse HEAD` + `git status --porcelain` 核对）
- **验收依据**：[ADR 0010 · 多客户端共用一个知识库](../docs/adr/0010-library-mcp-clients.md)（状态：已决定，待实现）
- **运行环境**：Windows 10.0.26300（win32）· CPython 3.12.11 · pytest 9.0.3 · `uv run pytest`（pyproject `addopts="-q"`，**注意不要再叠加显式 `-q`，否则变成 `-qq` 会隐藏末尾汇总行**）
- **日期**：2026-12-25
- **数据边界**：全部使用 `tmp_path` 临时库与合成数据；未触碰真实 Obsidian 库（`topics config show` 为 `confirmed=false` / `VAULT_NOT_FOUND`，按 AGENTS.md 只读操作不要求选择库，未改偏好）；无真实云服务、凭据、付费计算或容器切换。

## 1. 基线运行记录（无改动时）

| 命令 | 结果 |
| --- | --- |
| `uv run pytest tests/test_library_actions.py tests/test_library_service.py tests/test_library_deployment.py tests/test_library_windows.py -p no:cacheprovider -rf` | **59 passed, 63 skipped, 0 failed**（7.9s） |
| `uv run pytest tests/test_capture.py tests/test_capture_mobile_cli.py -p no:cacheprovider -rf` | **4 failed, 25 passed, 1 skipped**（6.6s） |
| `uv run pytest tests/test_daoyuan_cloud_video.py tests/test_daoyuan_install.py tests/test_daoyuan_node.py tests/test_daoyuan_remote.py tests/test_daoyuan_service.py tests/test_daoyuan_topics.py tests/test_daoyuan_video.py -p no:cacheprovider -rf` | **194 passed, 34 skipped, 0 failed**（268s） |
| `uv run pytest tests/test_hermes_phone.py tests/test_hermes_video_preflight.py tests/test_youtube_sources.py -p no:cacheprovider -rf` | **133 passed, 3 skipped, 0 failed**（17.5s） |
| 合计（16 个在盘点的文件，516 个用例） | 411 passed · 101 skipped · 4 failed |
| `PYTHONUTF8=1` 重跑 capture 组 | 29 passed, 1 skipped, 0 failed（证实 4 个失败全部源于 Windows GBK locale） |
| 合并验证（上述 16 个文件 + 本批新增 `tests/test_library_characterization.py`，一条命令，258s） | **424 passed, 101 skipped, 4 failed** —— 4 个失败与无改动基线完全一致（test_capture.py 的 GBK 缺陷），新增 13 个特征用例全绿，无相互干扰 |

### 平台跳过分布（Windows 上）

- `test_library_actions.py`（33/33 全跳）：fixture 要求 `os.name == "posix"` 且装有 rclone —— 发布动作与审批核心目前**只在 Docker Linux host 上执行**（"publisher runs on a Docker Linux host"）。
- `test_library_deployment.py`（25/34 跳）：模块级 `posix` 标记（Linux/Mac + openssl）——provision/preflight/凭据权限用例仅在 POSIX 落地；compose 结构断言（`test_only_read_only_mounts_and_separate_credentials`、`test_pc_network_opt_in_and_explicit_loopback`）与 `test_bad_drive_input_never_creates_sample` 跨平台执行。
- `test_library_service.py`（5/46 跳）：4 个 symlink 不可用跳过（`test_no_redirected_inputs[*]`）+ 1 个 POSIX fd 语义跳过（`test_material_listing_pins_directory_during_root_swap`）。
- `test_daoyuan_*`（34 跳）：全部为 `Linux rclone adapter / Linux runner / Linux only / POSIX host / POSIX permissions / Mac/Linux host / POSIX symlink semantics / Linux gateway file descriptors / opt-in isolated macOS disk image test` 等平台条件。
- `test_hermes_*`（3 跳）：`Linux container symlink guard`。

### 4 个基线失败（Windows 特有，属于**测试代码缺陷**而非生产缺陷）

全部位于 `tests/test_capture.py`，根因相同：测试代码用无 `encoding=` 的 `Path.write_text()/read_text()`，在 GBK locale（Windows 默认）下把 UTF-8 内容写成/读成 GBK，而实现始终按 UTF-8 读写：

1. `test_phone_roundtrip_preview_repeat_read_and_edit`（`tests/test_capture.py:88` `path.read_text()`）→ `UnicodeDecodeError`
2. `test_two_prepares_same_source_keep_first_note`（`:295` 同类读法）→ `UnicodeDecodeError`
3. `test_note_can_be_linked_to_another_topic`（`:255` `note.write_text("我的修订")` 落盘 GBK，随后实现按 UTF-8 读 → `UnicodeDecodeError`，被 CLI 的 `except ValueError` 掩盖为 `INVALID_INPUT "请检查 JSON 输入"`）
4. `test_release_interrupted_job_and_repair_after_catalog_change`（`:305` `index.md` 无编码写入，`prepare` 读目录时同类失败 → `INVALID_INPUT`）

注意：`UnicodeDecodeError` 是 `ValueError` 子类，会被 `capture/cli.py:181` 归并为 `INVALID_INPUT`，报错信息与真实原因脱节——第 3 批如做"错误码不掩盖真实原因"的验收，这是一个先失败候选。CI（POSIX/UTF-8）上这 4 个用例本来就绿，修复它们**不是**本批任务（本批不改现有断言）。

## 2. 新增特征测试（本批唯一新增 pytest 文件）

`tests/test_library_characterization.py` — 13 个用例，全部针对 ADR 0010 明确保留、且现有用例只间接覆盖的公开行为；在当前实现上全绿（Windows 实测 13 passed），跨平台可移植（仅 tmp_path + pathlib，无平台分支）：

| 用例 | 固化的保留行为 | 现有覆盖来源（避免机械重复） |
| --- | --- | --- |
| `test_canonical_keeps_resource_identity_and_strips_trackers` | 来源 ID 稳定性：tracker 剔除（utm_*/fbclid/gclid 不分大小写）、参数顺序与重复参数保留、默认端口剥离、非默认端口保留、`#!/`路由片段属于资源、普通锚点不属于、http/https 与路径差异改变身份 | 片段路由仅 `test_capture.py::test_hash_route_is_not_a_section_anchor`；tracker 剔除只被 roundtrip 间接证明 |
| `test_link_refs_recognize_tracker_noise_as_same_source` | `archive.same_link`：带 tracker 噪声的 link 引用仍判为同一来源；非 link 引用不算 | 无直接覆盖 |
| `test_registered_topic_is_addressable_like_default_topics` | 非默认位置（`--path` 登记）主题在查询服务里与默认主题同构：`path_rel`、`registered` 标记、`show` 定位 | `test_library_service.py::test_native_pc_parity_without_generated_catalog` 只断言 path_rel |
| `test_route_pages_are_bounded_and_redacted_before_paging` | `route` 页摘要语义：每页 ≤4000 字符、`next` 续页、`total`、脱敏发生在分页**之前**（凭据/签名参数不落在任何一页） | `test_daoyuan_topics.py::test_pagination` 只测 list/show 的行分页；route 分页与"先脱敏后分页"无覆盖 |
| `test_registered_and_default_slugs_must_stay_unique` | 查询服务层拒绝默认目录与注册表同 slug 并存（`TOPIC_DUPLICATE_SLUG`），不允许静默遮蔽 | PC CLI 层仅为 warning（`load_all_mappings`），服务层拒绝行为无覆盖 |
| `test_note_markdown_keeps_citation_order_and_optional_sections` | 笔记证据引用：`> [id]` 按首次出现顺序去重；`relation`/`limits` 可选小节及渲染顺序 | CLI 层只覆盖引用缺失（INVALID_CITATION）与 limits |
| `test_missing_note_defaults_to_first_passage_and_query_text` | 未提供 note 时以第一条摘录为摘要、全部摘录为引用；检索文本 = 题名+摘要+全部摘录 | 无覆盖 |
| `test_title_only_source_rejects_body_evidence` | `coverage=title` 时携带摘录或笔记一律拒绝（"只有标题时不能生成正文笔记"）；纯标题产物无正文小节 | CLI 层只覆盖纯标题成功分支（`test_nil_and_no_content`） |
| `test_duplicate_passage_ids_and_oversized_passage_lists_are_rejected` | 摘录编号重复 → INVALID_CITATION；超过 30 条 → INVALID_INPUT | 无覆盖（CLI 只测未知编号） |
| `test_publish_files_note_and_refs_then_repeats_idempotently` | 归档：`sources/web/<source_id>.md` 稳定路径；link+file 引用登记；dry-run 只报位置不写库；重复发布（先失败恢复后）幂等不重写 | 路径形状由 CLI 间接覆盖；dry-run 不落盘与幂等无直接断言 |
| `test_publish_refuses_to_overwrite_a_different_note` | 内容冲突：同源不同内容拒绝覆盖（`NOTE_CONFLICT`），原文件与库完全不动 | "already_saved 保第一份"有覆盖（`test_two_prepares_*`），**不同内容拒绝覆盖**这条 ADR 原文行为无覆盖 |
| `test_same_note_content_appends_to_another_topic` | 相同内容可追加主题：复用同一笔记文件，另一主题登记 link+file | 无覆盖 |
| `test_one_video_id_resolves_to_at_most_one_note` | 视频标识唯一解析：同 ID 两份笔记 → `DUPLICATE_VIDEO`；无关平台 ID（BV）不因文件名巧合命中 | `test_no_cross_platform_alias_when_title_contains_bv` 只测单份命中与不命中 |

有意不重复的充分覆盖区（矩阵中直接引用）：视频 URL→稳定 ID（`tests/test_youtube_sources.py`，38 用例）、查询双通道对等与参数校验（`tests/test_library_service.py`、`tests/test_daoyuan_topics.py`）、发布恢复主链路（`tests/test_library_actions.py`、`tests/test_daoyuan_video.py::test_creation_resume_partial_batch` 等）。

## 3. 四批矩阵

约定：`现有` = 当前保护该需求的具体测试名（文件内已列全）；`缺口` = 现有用例未触及的保留行为；`RED 候选` = 下一批 TDD 派发时应"先失败"的验收行为（本批不写）；`平台` = 执行条件。

### 第 1 批 · 公共校验、存储与归档提取、权限与审批核心

| 需求（ADR 0010 依据） | 现有测试 | 缺口 / RED 候选（下一批） | 平台 |
| --- | --- | --- | --- |
| 公共输入校验（schema_version=1、coverage、passages、URL 无凭据、控制字符拒绝；ADR"复用本地采集的校验"） | `test_capture.py::test_reject_wrong_context_source_and_evidence`、`::test_nil_and_no_content`、`::test_reject_control_characters_in_toml_fields`、`::test_hash_route_is_not_a_section_anchor`、`test_capture_mobile_cli.py::test_phone_cli` | URL/文本校验在 `preview_change` 的 `web_note` 表单下的等价验收（新工具入口，现仅在 capture CLI 校验）；`canonical()` 的编码/长度边界 | 跨平台 |
| 笔记证据引用与内容冲突（"相同内容可追加主题，不同内容拒绝覆盖"；"保持来源 ID、sources/web/<source_id>.md"） | `test_capture.py::test_phone_roundtrip_preview_repeat_read_and_edit`、`::test_resume_after_index_failure`、`::test_refs_edit_during_publish_is_preserved`、`::test_two_prepares_same_source_keep_first_note` | 本批已特征化 `NOTE_CONFLICT`/追加主题/引用顺序；RED 候选：`preview_change` 层面对 `web_note` 的同源追加与拒绝覆盖、`source_id` 冲突时报 `SOURCE_CONFLICT` 类统一错误 | 跨平台 |
| 存储与归档提取（只读元数据、原片备份、暂存限额） | `test_library_service.py::test_no_redirected_inputs[*]`、`::test_access_failure_must_not_silently_drop_rows[*]`、`::test_swap_and_restore_during_query_cannot_expose_different_vault`、`test_library_actions.py::test_ordinary_upload_hash_no_paths_and_attachment_in_custom_topic`、`::test_transfer_interrupted_before_journal_reuses_verified_content`、`::test_bounded_storage_and_readiness_during_drive_loss` | `POST /v1/files` 流式上传（文件名/大小/摘要/库别名约定→附件任务号，ADR 入口表）；暂存限额对 `web_note` 1 MiB 业务请求上限（"内部转发为封装预留有界空间"） | actions 组仅 POSIX+rclone |
| 权限与审批核心（预览不写库、批准绑定原摘要、一小时窗口、消息号不可二次授权、PC 独立批准） | `test_library_actions.py::test_pc_needs_independent_approval_and_message_cannot_double_grant`、`::test_expired_or_mutated_proposal_is_never_published`、`::test_old_request_never_grants_a_different_change`、`::test_status_message_does_not_authorize_worker`、`::test_conflict_blocks_before_first_write_and_cancel_closes`、`::test_invalid_requests_never_write[*]`、`test_capture.py::test_bound_choice_cancel_expiry`、`::test_message_replay_does_not_take_new_task`、`::test_multiple_questions_require_explicit_reply` | RED 候选：`POST /v1/approvals` 独立网关审批事件（`vault/job/action/confirmation`，动作枚举 preserve_file/authorize_job/commit_change，跨阶段/跨任务重用拒绝，仅模型侧凭据不可批准）；权限 `archive.write` 对上传/归档的逐操作门 | actions 组仅 POSIX+rclone |

### 第 2 批 · 统一 MCP、多端发布恢复、Worker 与内容工具

| 需求 | 现有测试 | 缺口 / RED 候选 | 平台 |
| --- | --- | --- | --- |
| 统一 MCP（`/healthz`+`/mcp`，四个查询工具，双通道同构，认证先于访问） | `test_library_service.py::test_two_transports_match_including_custom_route`、`::test_auth_before_catalog_access[*]`、`::test_same_safe_failure_on_both_transports[*]`、`::test_public_health_discloses_no_vault_or_owner`、`test_library_actions.py::test_no_worker_no_fallback` | RED 候选：`/healthz` 只报存活+接口版本的新版本号语义；`notes.read` 工具（见下行）挂到 `/mcp` 发现；stdio 转接（桌面客户端）行为 | 跨平台 |
| 只读查询四工具（list/show/route/search + 分页 + 页摘要 + 脱敏） | `test_daoyuan_topics.py::test_pc_list_and_search_parity`、`::test_detail_and_route`、`::test_pagination`、`::test_redact_route_and_search_result`、`::test_redact_before_truncation`、`::test_invalid_operation_does_not_touch_remote[*]`、`test_library_service.py::test_native_pc_parity_without_generated_catalog`、`test_library_windows.py::test_real_queries_do_not_create_markers_or_indexes` | 本批已特征化 route 分页/脱敏/同 slug 拒绝；RED 候选：`search` 参数 `limit` 上界（>50 拒绝，现仅测非法类型）与"最近视频"工具分页 | 跨平台（rclone 用例需 rclone） |
| notes.read 工具（read_web_note/read_video_note/list_recent_videos；网页按 URL、视频按 URL/视频 ID 定位；每页 4000 字符；最近视频默认 5 最多 50） | 部分基础：`test_daoyuan_topics.py::test_recent_by_creation_metadata`（drive_created 时间依据）、`test_capture.py::test_phone_roundtrip_*` 的 read 分支 | RED 候选（全新工具）：`read_web_note` 返回已登记笔记 Markdown/来源/关联主题/`next`；`read_video_note` 按 URL 或视频 ID 命中；`list_recent_videos` 默认 5、上限 50、offset 分页并说明时间依据；无任意文件读取 | 跨平台 |
| 多端发布恢复（部分发布可续传并锁写、日志先于网络写、断连重批、重复请求返回原回执） | `test_library_actions.py::test_partial_publication_is_resumable_and_locks_other_writers`、`::test_conflict_after_journaling_but_before_network_writes_can_cancel`、`::test_crash_before_final_preview_keeps_worker_result_reusable`、`::test_retry_can_recover_after_drive_error_and_expiry`、`::test_retry_authorization_before_first_worker_request`、`test_daoyuan_video.py::test_interrupted_delivery_resumes`、`::test_creation_resume_partial_batch[1-3]`、`::test_failed_publish_can_be_released_without_writing`、`test_daoyuan_remote.py::test_disconnected_upload_can_be_reapproved_and_archived`、`::test_after_verified_save_release_can_retry_without_second_write`、`test_capture.py::test_resume_after_index_failure`、`::test_request_collision_and_catalog_change` | 本批已特征化"重复请求返回原回执"（archive 层）；RED 候选：跨客户端/会话隔离（ADR"不同客户端或会话即使相同消息号也不能读彼此草稿/附件/回执"）——现有 Caller 仅 phone/PC 两角色 | actions 组仅 POSIX+rclone；daoyuan 组 34 个 POSIX/Mac 跳过 |
| Worker（专用节点执行、租约/幂等/取消、上传字节核验、失败不本地回落） | `test_daoyuan_node.py`（36 用例，重点 `test_job_is_idempotent_scoped_and_cancelled`、`test_upload_must_match_approved_bytes_before_queue`、`test_runner_is_not_a_generic_command_service[*]`、`test_no_paid_run_when_frame_grid_empty[*]`）、`test_library_actions.py::test_worker_failure_stops_until_new_consent`、`::test_cancel_in_flight_worker_waits_for_worker`、`::test_get_image_verifies_pc_bytes_and_scope`、`test_daoyuan_remote.py::test_missing_node_and_no_local_fallback`、`test_daoyuan_service.py::test_video_retry_rechecks_video_configuration` | RED 候选：`worker.execute` 权限门（检查节点/申请/批准计算/释放保留状态逐项鉴权）；计算批准与归档权限的组合要求（"使用已备份附件计算…同时要求归档与计算权限"） | node/remote 组大量 POSIX 跳过 |
| 内容工具（视频→稳定 ID→笔记→主题登记；不绑定手机私有实现的部分=识别/登记/解析） | `test_youtube_sources.py`（38 用例全覆盖：`test_same_video_source_on_both_hosts[*]`、`test_reject_non_single_or_untrusted[*]`、`test_pc_import_reused_by_topic_and_gateway`、`test_no_cross_platform_alias_when_title_contains_bv` 等）、`test_daoyuan_video.py::test_confirmed_second_topic_reuses_original`、`::test_youtube_link_upgrades_to_single_video_ref_preserving_user_text`、`test_library_actions.py::test_youtube_to_topic_with_real_pc_import_and_second_topic`、`test_pc_brief_preview_and_commit` | 本批已特征化"一个 ID 至多一份笔记"；RED 候选：`preview_change(job=…)` 的 `web_note` 互斥（与链接/附件/计算来源互斥） | youtube 组跨平台；actions 组 POSIX |

### 第 3 批 · 部署、Windows、迁移回退与凭据管理

| 需求 | 现有测试 | 缺口 / RED 候选 | 平台 |
| --- | --- | --- | --- |
| 宿主部署与容器边界（只读挂载、无 host 端口、cap_drop、凭据分离、preflight 拒绝损坏安装） | `test_library_deployment.py::test_only_read_only_mounts_and_separate_credentials`、`::test_preflight_refuses_ambiguous_or_damaged_install[*13]`、`::test_mounts_must_not_contain_unexpected_credentials[*]`、`::test_pc_network_opt_in_and_explicit_loopback`、`::test_only_dedicated_publisher_config_can_write`、`::test_drive_roles_must_have_distinct_grants`、`test_daoyuan_service.py::test_three_separate_roles_and_no_host_ports`、`::test_compose_tmpfs_is_one_mount_not_four[*]`、`::test_production_rejects_unlimited_cgroup`、`::test_remote_daemon_and_builder_refused_before_any_action[*]` | RED 候选：`schema_version=2` 部署配置迁移（库绑定与客户端注册分离；发布日志绑定只含库别名/库标记/远端配置标识；新增客户端不改绑定） | provision/preflight 组仅 POSIX+openssl；compose 断言跨平台 |
| Windows 独立查询服务（未确认库不选择、私有配置、单实例锁、共享 TLS、登录项 opt-in、Drive 虚拟卷零链接例外） | `test_library_windows.py`（9 用例全绿：`test_unconfirmed_vault_never_selected`、`test_private_config_and_lock`、`test_shared_tls_server_and_graceful_stop`、`test_zero_links_only_allowed_on_drive_virtual_volume`、`test_login_is_opt_in_and_preserves_foreign_value` 等）、`test_daoyuan_remote.py::test_windows_video_note_matches_lf_without_rclone` | RED 候选：Windows 独立查询服务"只配置本地只读客户端，无需任何网关凭据"（ADR 注册与会话节）的配置验收 | `@win` 用例仅 Windows；本批实测全绿 |
| 迁移与回退（一次性切换：dry-run、排空、备份、切换、先只读验证；回退排空、恢复匹配版本、禁并行双发布端） | **无**（当前测试面没有 migrate/rollback 任何用例） | RED 候选（全新）：`migrate --dry-run` 输出与停止条件（部分发布/活动计算/待处理原片/未知状态/绑定不符→停止）；回退流程不覆盖知识库、不并行双发布端；旧回执只读归档、旧批准不可重放 | 跨平台优先（文件/配置级），容器级留给 CI |
| 凭据管理（凭据互异、文件权限、客户端文件校验、owner 私聊门、allowlist 无歧义） | `test_library_service.py::test_credential_confusion_refused`、`test_library_deployment.py::test_phone_verifies_owner_before_credentials[*]`、`::test_phone_rejects_untrusted_client_files`、`test_hermes_phone.py::test_ambiguous_profile_refused_before_download[*]`、`::test_no_override_from_profile[*]`、`::test_single_user_gateway_install_and_revocation`、`test_hermes_video_preflight.py::test_gateway_profile_allowlist`、`test_daoyuan_service.py::test_bootstrap_private_repeatable_pinned_tls`、`::test_bad_private_cert_never_falls_back_to_global_trust[*]`、`::test_smoke_cannot_inherit_model_or_host_credentials` | RED 候选：客户端注册表（不存明文令牌、禁重复凭据/未知权限/空标识）；`client add/list/permissions/rotate/disable/enable`（撤销/轮换后旧凭据失效且客户端 ID 不变；列表/错误/日志不输出密钥）；无效配置拒绝服务不回落旧权限 | 权限位断言（0o600/0o077）仅 POSIX 有意义；allowlist 组跨平台 |

### 第 4 批 · 移除特定 Agent、wheel 与静态架构约束

| 需求 | 现有测试 | 保留/退役理由与平台条件 | RED 候选（切换时） |
| --- | --- | --- | --- |
| 退役手机直连 zipapp（mylibrary-phone / mylibrary-video / mylibrary-topics 安装与热升级） | `test_hermes_phone.py`（44）、`test_daoyuan_install.py`（17，重点 `test_upgrade_existing_video_keeps_pending_and_settings[*]`、`test_upgrade_app_preserves_pinned_local_skill_and_existing_binding`、`test_host_tool_pins_app_limits_operation_and_keeps_profile_separate`） | **保留至切换日**：它们保护"升级前仍按旧版手册运行"的现网行为；切换后按 ADR"退役手机直连、独立安装和热升级"整文件退役 | 切换后入口移除的 `test_legacy_removed.py` 扩充条目；zipapp 安装路径返回拒绝且不产生半安装状态 |
| 旧手机 JSON 业务接口与两条旧上传路径（`POST /v1/topics` 中继、`/v1/file`、`/v1/pc-file`） | `test_library_service.py::test_only_authenticated_gateway_supplies_phone_scope`、`::test_binary_endpoint_keeps_roles_separate`、`::test_pc_can_use_fresh_upload_after_cancellation`、`::test_pc_operations_do_not_expose_host_approval_or_local_paths` | **保留至切换日**（现网行为守卫）；切换时这些用例改造为"接口已关闭"验收 | 关闭后返回拒绝、无回落到本地写库（"网关环境不得静默退回本地写库"） |
| wheel 与本地媒体栈（yt_dlp.whl 固定哈希、字幕/无模型采集） | `test_daoyuan_install.py`（`source()` 内 WHEEL_SHA/WHEEL_URL 替换）、`test_youtube_sources.py::test_mobile_metadata_cannot_trigger_download`、`test_hermes_video_preflight.py::test_isolated_venv_modules_without_path_or_import`、`::test_cli_and_python_are_separate_checks` | **保留**：手机侧"只元数据不下载"是不变量（ADR"仅见标题不能发布正文"的镜像约束）；wheel 本体在视频处理收敛到专用 Worker 后退役 | 旧字幕简析、单独云视觉（`test_daoyuan_cloud_video.py`）与 `media.collect` 本地处理分支的退役清单 |
| 单独云视觉 / 旧字幕简析 / 手机单篇同步 | `test_daoyuan_cloud_video.py`（4）、`test_daoyuan_video.py::test_bilibili_public_captions`、`::test_real_subtitles_no_model_or_network`、`test_capture_mobile_cli.py::test_optional_remote_is_verified_and_never_overwritten`（手机单篇 sync） | **保留至切换日**；ADR"退役…旧字幕简析、单独云视觉及手机单篇同步" | 切换后 sync 关闭（`REMOTE_DISABLED` 已有先例断言可扩展）、cloud_video 入口移除 |
| 静态架构约束（禁止回归的 import/结构红线） | `test_legacy_removed.py`、`test_repo_structure.py`、`test_import_boundaries.py`（不在本批盘点范围，但直接承载第 4 批） | **保留**，随每个退役模块同步收缩条目；新增退役先加 RED 再删条目 | 每次移除一个退役面，补一条"该入口不再存在"的失败用例 |
| 新版模拟网关验收底座（两个独立模拟网关、合成数据） | 复用现有：`test_library_service.py`（TestClient 网关头注入）、`test_hermes_video_preflight.py`（模拟 profile/.env 路由） | **保留并扩展**：ADR 明确"模拟测试不能代替真实网关联调"，本批不做真实网关联调 | 双网关并发、相同消息号跨网关、撤销即时生效 |

## 4. 未测项与注意点

1. **未测项（本批有意不做）**：真实 Zotero/云盘/模型调用（无凭据、无付费）；真实网关联调（ADR 明示模拟不替代）；`migrate`/回退（生产代码尚无实现，留给 RED 批）；`preview_change` 新 `web_note` 表单（实现未落地）。
2. **Windows 上 4 个 capture 失败**是测试代码 GBK 缺陷（见 §1），不属于生产行为回归；修复需动现有断言，超出本批授权。
3. **`test_library_actions.py` 全组在 Windows 跳过**：审批核心与发布恢复的最重要主链路当前只在 Docker Linux host 验证；矩阵已按"平台条件"列明。若有条件，CI 的 Linux job 才是这 33 个用例的真实执行环境。
4. **pytest 用法**：pyproject `addopts="-q"` 已存在，命令行不要再加 `-q`（`-qq` 会吞掉汇总行）；收集全量 ID 用 `--collect-only -o addopts= -q`。
5. **特征测试的边界**：`tests/test_library_characterization.py` 只依赖 `capture.source`、`capture.archive`、`library_service.catalog.Library`、`daoyuan.notes`、`topics.cli`、`scripts.library_service.sample` 等 ADR 明确保留/复用的公开面，未引用任何将退役的手机 JSON 中继、zipapp 安装器或 `/v1/file*` 端点；后续这些退役发生时该文件无需改动。
