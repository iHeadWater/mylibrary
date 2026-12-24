# 手机私聊收网页

用手机给道元发一篇公开网页，在同一私聊里读摘要、选主题、找回笔记。首轮使用**独立测试库**，无需 Zotero、Drive 或额外的模型 API 密钥。阅读网页和生成摘要使用当前 Agent 已获授权的工具及模型。CLI 只处理提交给它的摘录，不联网抓取网页。

## 从爱玛士切换到道元

道元使用独立的飞书应用。新版只允许道元的本人私聊。技能已移出 MyOpenClaw 镜像统一复制的 skills 目录。不同 profile 仍共享数据卷，入口限制不能隔离拥有宿主文件访问权限的进程。

旧入口的处理完全可选，使用道元无需停用其他机器人。

1. **按需停用旧入口。** 如果原来在爱玛士装过在线试用版，先核对默认目录下 `~/.hermes/skills/mylibrary-phone/SKILL.md` 的标识与程序路径。确认属于本试用版后，把该技能文件夹和 `~/.hermes/mylibrary-phone-test/app.zip` 移至不参与技能发现的独立备份目录，避免覆盖已有文件。保留 vault、state 和旧笔记。在爱玛士单独发 `/reload-skills`，确认命令已消失。没有安装时跳过。不要操作道元的目录。
2. **核对镜像和挂载。** 若默认服务使用过旧版 Compose 挂载，恢复原 Compose 文件列表并仅重建该旧服务。若镜像自带旧版 `/opt/mylibrary-skills/mylibrary-capture`，还需在默认 profile 禁用该技能或更新镜像，并检查 `/mylibrary-capture` 不再可用。新版不远程删除或自动迁移旧文件。
3. **核对道元身份。** 在线安装和试用程序每次都优先核对宿主设置的 `HYDROLITAGENT_CAPTURE_OWNER`。只有该变量不存在且网关标明 `HERMES_SESSION_PROFILE=daoyuan` 时，才只读检查道元自己的 `/opt/data/profiles/daoyuan/.env`。只接受一条 `FEISHU_ALLOWED_USERS`，须为单个与私聊用户完全一致的标识。配置须由可信宿主管理。程序不执行或导出该文件，不自行添加用户。进程缺少 `HERMES_PROFILE` 时可直接使用上述网关路由，若两者冲突则拒绝。源码挂载仍需显式传入主人标识。
4. **独立核对云盘。** 道元采用自己的运行配置。此前在爱玛士做的 Drive 检查不能证明道元也有权限。下方网页试用版只写自己的测试目录。

## 从飞书私聊在线安装

适用于 Mac mini 上已运行的道元（hermes-daoyuan）。需要本地终端、可写的 `/opt/data/profiles/daoyuan` 和 Python 3.12 以上。安装时容器要能访问 GitHub 的 raw 和 codeload 域名。主人绑定生效后，手机无需传附件，安装技能无需重启容器。

把下面这条消息发给道元，授权它在当前私聊执行一次安装。只使用本人信任的安装器版本。

```text
请在道元飞书私聊的本地终端，从 https://raw.githubusercontent.com/iHeadWater/mylibrary/d65f0535fb3c5cb37e1b62799c7d615d76e5a671/scripts/install_hermes_phone.py 下载到临时目录。先校验文件 SHA-256 为 46b415b47218be63a6fcc30a8d2ddbe6ae3c8df0f46005266cbab24547d8d3f3，一致后才用 /opt/hermes/.venv/bin/python3 -I -S "安装器实际路径" install 运行。不要修改身份或配置，不输出环境变量。失败就停下并返回错误码，成功后告诉我主题数。
```

看到 `ok=true`、`topics=2` 后，在同一私聊里单独发送 `/reload-skills`。接着发送 `/mylibrary-phone` 和一篇公开网页链接。可先试包含“山洪预警”或“雷达降水”的文章，回复编号后再发“看全文笔记”。已安装的试用技能直接调用本地程序，无需再次下载安装。网页阅读和模型仍使用 Hermes 现有能力。

安装器每次安装会下载 [MyLibrary 固定版本](https://github.com/iHeadWater/mylibrary/tree/028fb7c4152013048f4bebd59af356a90cdf63bd) 的源码 ZIP，仅在内存读取指定文件，核对内容摘要后生成本地应用。只写入 `$HERMES_HOME/mylibrary-phone-test/` 和 `$HERMES_HOME/skills/mylibrary-phone/`。前者保留应用、试用库和待确认任务。多个 profile 共享宿主数据卷，请只用公开试读资料。试用版禁用同步，不操作真实 Drive 或 Zotero。

- `OWNER_NOT_CONFIGURED` 或 `OWNER_MISMATCH` 表示无法核实主人。显式主人为空或不匹配时拒绝回退。单人白名单模式不接受通配符、重复项、多用户、链接文件、超过 64 KiB 或格式不明确的配置。部分飞书应用给出的是租户 user_id，和应用 open_id 不同。不要让模型自行设置身份。
- `SKILL_CONFLICT` 或 `TRIAL_VERSION_CONFLICT` 表示本机已存在不同版本（可能是早期手传包）。保留原有文件，先核对来源。安装器不会替换旧版本。
- `SOURCE_MISMATCH` 表示源码校验失败。停止安装，不跳过校验。

下文的 Compose 接入供需要自行挂载源码的开发者使用。它的命令是 `/mylibrary-capture`，测试库和在线安装版分开，任选一种即可。

## 开发者离线验收

![本地协议 prepare → commit](../assets/screenshots/features/12-mobile-capture-terminal.png){width=820}

在 MyLibrary 仓库根执行以下命令。需要 Python 3.12 以上和 uv。测试使用临时目录和模拟的飞书私聊环境。

```bash
uv sync --locked
uv run --no-sync pytest tests/test_capture.py tests/test_capture_mobile_cli.py tests/test_topics_search.py tests/test_hermes_phone.py -rs
```

测试会模拟跨进程选择、重复回复、取消、过期和恢复。若安装了 rclone，还会用隔离的本地后端测试回读与冲突保护。无需提供真实用户信息。

## 在 Mac mini 挂载源码

按 [MyOpenClaw 12ed778](https://github.com/OuyangWenyu/myopenclaw/tree/12ed778f26d32fb783f16de57634f45c29aadf33) 的 `hermes-daoyuan` 服务设计，使用其 Hermes v0.23.0 本地终端、`~/.hermes:/opt/data` 和现有命令入口。先确认正在用道元的私聊。其他 profile 有独立网关和技能配置，叠加文件不改它们。

1. 使用含本次改动的 MyLibrary 目录。已有 MyOpenClaw 镜像应带 `/opt/hermes/.venv/bin/hydrolitagent`。挂载前检查道元的 `skills/mylibrary-capture`，如已有同名目录先停止，避免遮蔽。宿主端目录和用户标识只留在本机。
2. 在 Mac 的 MyOpenClaw 仓库根运行以下命令。替换 MyLibrary 所在目录，确认宿主已有的 `DAOYUAN_FEISHU_ALLOWED_USERS` 只包含本人并与网关注入标识一致。如果已使用其他 Compose 叠加文件或特定项目名，保留原参数，在最后追加本文件。
3. 先检查测试目录没有已有资料。命令会创建独立库，并在执行 `up` 时重建道元容器，现有会话可能短暂中断。不开新端口，不改变镜像，不触碰 Zotero，也不修改 Google Drive。

```bash
export MYLIBRARY_SRC="$HOME/code/mylibrary"
compose_mobile() {
  docker compose -f docker-compose.yml -f "$MYLIBRARY_SRC/docker/compose.hermes-capture.yml" "$@"
}
compose_mobile config --quiet
mkdir -p "$HOME/.hermes/profiles/daoyuan/mylibrary-test/vault"
compose_mobile up -d --no-deps --no-build hermes-daoyuan
mobile_topics() {
  compose_mobile exec -T -e PYTHONPATH=/opt/mylibrary-mobile hermes-daoyuan /opt/hermes/.venv/bin/hydrolitagent topics "$@"
}
mobile_topics config show --json
mobile_topics list --json
```

确认显示 `/opt/data/profiles/daoyuan/mylibrary-test/vault`、`confirmed=true`、`available=true`。如目录不对应、不可写或已存在同名主题，停止并核对。首次使用空库时建立以下测试主题。

```bash
mobile_topics new flood --title 山洪预警 --json
mobile_topics new radar --title 雷达降水 --json
mobile_topics search "山洪预警与雷达降水" --json
```

叠加文件把 MyLibrary 的 Python 包和技能目录以只读方式挂载，技能命令通过 `PYTHONPATH=/opt/mylibrary-mobile` 优先读取本次代码。不要在容器中安装完整 MyLibrary 依赖，以免覆盖现有 Hermes 依赖。重启或更新 MyOpenClaw 时，记得保留叠加参数。恢复原配置时，使用**原有** Compose 文件列表执行 `up -d --no-deps --no-build hermes-daoyuan`。测试文件留在 `~/.hermes/profiles/daoyuan/mylibrary-test/`。

## 用真实手机验收

从本人私聊触发 `/mylibrary-capture` 或说“把这篇网页整理到知识库”。初次让 Hermes 执行技能中的 `capture doctor --hermes`。这个检查需要实际私聊上下文，单独的 docker exec 无法代替。检查返回的是布尔值和主题数，不输出用户 ID。

| 操作 | 期待结果 |
|---|---|
| 发一篇含“山洪预警”和“雷达降水”的可读网页 | 收到要点、阅读范围、来源、候选依据和编号 |
| 回编号，再发“看全文笔记” | 看到归档结果以及带摘录的完整笔记，无需打开电脑 |
| 重发链接，或换带 utm_source 的同一网址 | 找回已有笔记，保留手工修订 |
| 连发两篇，直接回 1 | 无法确定文章时先澄清。引用其中一篇后只处理那一篇 |
| 回“只看”或“取消” | 退出待选任务，不写笔记 |
| 发登录墙网页 | 标明只有标题或摘要，无正文依据时不制笔记 |

默认要求有一条独立回复。即使 Agent 在输入中填入 topic，也只能推荐给你确认。只有在宿主显式设置 `HYDROLITAGENT_CAPTURE_AUTO_EXACT=1` 后，标题唯一精确匹配已有主题名或标识才允许同轮提交。先试默认行为。手机上记录首条可读回复耗时、确认次数、是否选对、能否打开正文。

## 接口与数据

所有调用使用 `hydrolitagent capture 动作 --json`。默认从标准输入读取一个 UTF-8 JSON 对象，也可用 `--input 文件`。在 Hermes 使用 `--hermes`。本地脚本需自己提供唯一 request_id，Hermes 默认使用网关消息标识。库选择遵循[主题配置](topics.md)。同一任务使用相同的库，未确认的默认位置不能提交。首选在宿主固定库位置。

```json
{
  "schema_version": 1,
  "source": {
    "url": "https://example.org/flood",
    "title": "山洪预警与雷达降水",
    "coverage": "excerpt",
    "passages": [{"id": "p3", "text": "使用雷达降雨估计洪峰。"}]
  },
  "note": {
    "summary": "文章用雷达降雨估计洪峰。",
    "citations": ["p3"],
    "relation": "可作为山洪预警的输入资料。",
    "limits": "只看到方法摘录，尚未核对验证结果。"
  }
}
```

| 动作 | 输入与返回 |
|---|---|
| `doctor` | 检查私聊身份、库状态、主题数和可选同步配置，不测试外部连接 |
| `prepare` | 上述请求，coverage 选 full、abstract、excerpt、title。title 不传摘录或笔记。正文省略 note 时仅摘录，不编造结论。返回候选和 request_id，预演加 `--dry-run` 不留任务 |
| `commit` | `{"choice":1}` 或 `{"slug":"flood"}`，多篇同时待选还需 request_id。预演加 `--dry-run`。使用已保存的草稿，忽略回复中重传的正文 |
| `cancel` | `{}` 或指定 request_id。中断任务需显式指定原请求，返回 released 仅解除任务，不删除已写文件 |
| `read` | `{"url":"https://example.org/flood"}`，从本地找回正文和归档主题 |
| `sync` | 与 read 同样的输入。仅显式启用远端后可用。支持 `--dry-run` |

索引登记遵循现有 `refs.toml` 规则，写入会规范化该文件。网页笔记存于 `sources/web/<来源标识>.md`，多主题可共用。来源标识使用规范化网址，保留业务参数及常见单页应用路由，去掉常见追踪参数。主题的人工正文、映射、科研证据卡和候选研究主题保持不变。引用编号校验不代表事实核查。

- `REQUEST_AMBIGUOUS` 表示需要明确原文章。选择在 30 分钟后过期。取消或过期后请重新发链接。
- `INDEX_FAILED` 表示笔记和引用已在本地，检查生成页是否有人工修改、主题是否断链。解决后用原 request_id 和 slug 重试。出现 `CATALOG_CHANGED` 重新确认，已进入写入阶段的任务需先解除。
- `SESSION_REQUIRED`、`PRIVATE_CHAT_REQUIRED` 或 `OWNER_REQUIRED` 时，检查终端是否为 Hermes 本地后端、私聊用户是否正确。不要手填会话变量绕过。信任边界是本机命令执行者和已授权的网关，不能用它隔离有任意 Shell 权限的用户。
- 私聊任务按库、平台、用户、会话及线程区分。状态保存在库外的 SQLite 文件，默认 `~/.local/state/hydrolitagent/capture`。写操作会清理超过 7 天的任务记录。测试配置使用 `/opt/data/profiles/daoyuan/mylibrary-test/state`。所有采集进程共用同一个状态目录以串行写库，外部手工编辑与传统 CLI 不受此锁约束。笔记目录需支持硬链接，建议放在本地磁盘。

## 可选的 Google Drive 阅读副本

模板默认不设置远端。确认该 profile 有权限使用独立、私有的 rclone 测试子目录后，才在本机配置 `HYDROLITAGENT_CAPTURE_REMOTE`，例如 `mydrive:MyLibrary-Mobile-Test`。不要沿用论文 PDF 目录，也不要假设其他 profile 的 rclone 配置在此可用。只有确认后端是 Google Drive 时才设置 `HYDROLITAGENT_CAPTURE_DRIVE_LINK=1`。将这些变量加入本机专用叠加配置，不提交凭据。

明确要求同步时，仅复制一份已归档的 Markdown，按字节回读核实。若远端同名文件存在但内容不同，报告冲突，不覆盖。读取文件 ID 成功时可返回沿用现有权限的查看链接。不会创建公开分享链接。Drive 预览不可用或同步失败时，仍可在手机私聊里读正文。此功能只发送阅读副本，不双向同步主题库。
