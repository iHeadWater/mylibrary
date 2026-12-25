# 共享主题查询与通用 MCP 接入

MyLibrary 用一个共享服务向不同客户端提供同一份知识库：**默认只读**，写入和计算必须显式开启并经过独立批准。一个实例只绑定一个库别名、一个库标记和一个串行发布服务。服务不读取机器人名称、聊天平台配置或宿主私有目录。

> **状态**：本文描述第 3 批切换候选的部署与接入口径；相关入口**尚未发布或上线**。首次启用请先只读验证，再显式开启发布/Worker。旧手机直连入口和旧上传路径在切换时关闭；手机工作流需等待 MyOpenClaw 等宿主项目单独接入受信网关。迁移与回退步骤见[共享归档、Worker 与迁移切换](library-archive.md)。

通用客户端的工具、权限、请求头和返回格式见[通用 MCP 接入](library-mcp.md)；仓库内的接入契约、示例与技能见 `integrations/mcp/`。

## 本机与容器形态

| 形态 | 作用 | 入口 |
| --- | --- | --- |
| Windows 本机只读服务 | 同一用户的本机客户端共享主题元数据 | `python -m scripts.library_windows` |
| 只读查询容器 | 只读挂载库元数据和 TLS 配置 | `python -m scripts.library_service up` |
| 发布容器（显式） | 独占可写库、暂存和发布日志 | `up --publish` |
| 独立 Worker（显式） | 隔离执行视频/快读卡与模型调用 | `worker_service` / `compose.worker-mini.yml` 等 |

只读查询不需要模型密钥、视频工具或 Docker socket。写入或处理视频见[共享归档与隔离任务](library-archive.md)。

## Windows 本机共享只读服务

同一 Windows 用户的多个客户端/终端可以共用一个后台进程。只需在源码根目录运行以下 PowerShell 命令，无需 Docker、管理员权限或单独安装 OpenSSL。

```powershell
uv run hydrolitagent topics config show --json
uv run hydrolitagent topics list --json
uv run python -m scripts.library_windows up
uv run python -m scripts.library_windows check
```

启动前确认 `confirmed` 和 `available` 都为 `true`，并核对当前库。若尚未选库，先按[主题说明](topics.md)选择已有主题库。Windows 入口只读取已有的 `topics`，不会创建主题、写入库标记或重建索引。重复运行 `up` 会复用实例。`check` 会完成 TLS 和 MCP 握手、核对四个只读工具并实际查询主题总数。

### 接入其他客户端

服务只监听 `https://127.0.0.1:8766/mcp`。宿主可提供 stdio 转接程序，各客户端共用同一个 HTTPS 服务；转接程序验证服务证书并读取当前用户的私有凭据。Windows 库别名固定为 `local`。

```powershell
uv run python -m scripts.library_windows config
```

命令输出包含绝对路径的 MCP 客户端 JSON；将其中的 `mylibrary` 项合并到客户端的 `mcpServers`，保留其他服务，然后刷新工具列表。只向受信的本机客户端提供转接命令，不要把转接路径或凭据发到聊天或仓库。

新客户端调用 `list_topics` 时传 `{"vault":"local"}`；其余三个只读工具参数见下表。Windows 本机入口仍只开放主题列表、详情、路线和搜索，不提供笔记读取、归档、Worker 或 Zotero 服务。

### 管理后台进程

| 在 `uv run python -m scripts.library_windows` 后追加 | 效果 |
| --- | --- |
| `status` | 已停止时返回 `stopped`，运行中执行与 `check` 相同的查询 |
| `stop` | 停止本用户的 Windows 实例，保留配置和登录设置 |
| `serve` | 前台运行，适合停止后台实例后排查启动问题 |
| `enable-login` | 启动并检查服务，成功后为当前用户注册登录自启，默认关闭 |
| `disable-login` | 移除本仓库注册的登录项，不中断当前服务 |

登录启动会等待云盘挂载，最多两分钟。Windows 用户的私有配置目录为 `%LOCALAPPDATA%\MyLibrary-Read`，包含服务私钥和客户端凭据。不要分享该目录或将其提交到仓库。

若报 `VAULT_MISMATCH`，先检查主题配置、盘符及同步状态。服务记录库路径和目录标识，遇到库被替换时会拒绝访问。确认要重新绑定时，先停止服务，将私有配置目录改名备份，核对目标库后再执行 `up`。若端口被 Docker 版或其他程序占用，先选择要保留的实例；两个版本共用端口，各自管理配置和进程。

## 在受支持的 Linux/Docker 宿主机部署只读服务

需要 Python 3.12、OpenSSL、Docker 和 Compose v2.24 或更新版本。使用本机 Docker 引擎和默认构建器。宿主启动器依赖仓库的 `scripts/`，仅安装 Python wheel 无法启动服务。

下面的命令是第 3 批目标入口；实际参数以当前检出的 `python3 -m scripts.library_service --help` 为准，切换前不要操作真实部署。

```sh
# 用临时库验证只读查询（不改真实库）
python3 -m scripts.library_service smoke

# 首次创建样例配置、启动、检查、停止
python3 -m scripts.library_service init-sample
python3 -m scripts.library_service up
python3 -m scripts.library_service check
python3 -m scripts.library_service stop
```

- 首次初始化在私有宿主目录（默认 `~/.local/share/mylibrary-read/`）生成独立 TLS 证书、客户端导出和样例库；已有目录会拒绝覆盖。
- `up` 默认只读且不发布端口。需要本机桌面客户端访问时加 `--pc`，只把 `127.0.0.1:8766` 映射到回环；其他主机用受信隧道转发到本机同一端口。重建时继续传该参数。
- 仅桌面客户端使用 `clients/desktop/client.json` 中的 `ca_pem` 作信任证书和 `token` 作 Bearer 凭据；通过受保护的凭据配置提供，不能粘贴到聊天或提交仓库。客户端不能单独信任证书时，不要跳过 TLS 校验。
- `GET /healthz` 只返回 `{"ok":true,"api_version":1}`。`check` 使用只读客户端实际查库。
- 新目录布局：`server/settings.json`（`schema_version=2` + 库绑定）、`server/clients.json`（客户端摘要注册表）、`server/{server.crt,server.key}`、`clients/<id>/client.json`，以及需要发布时的 `journal/`。服务端不保存明文令牌；`server/clients.json` 可按请求重载。

### 客户端注册与权限

宿主管理命令（POSIX 宿主；详细规则见 `integrations/mcp/permissions.md`）：

```sh
python3 -m scripts.library_service client add --id desktop --type local
python3 -m scripts.library_service client list
python3 -m scripts.library_service client permissions --id desktop --set topics.read,notes.read
python3 -m scripts.library_service client rotate --id desktop
python3 -m scripts.library_service client disable --id desktop
python3 -m scripts.library_service client enable --id desktop
```

- 新客户端默认只有 `topics.read`。四个权限为 `topics.read`、`notes.read`、`archive.write`、`worker.execute`。
- 客户端 ID 只能小写字母数字开头，其余为小写字母数字、下划线或短横线，最多 64 位；重复 ID、重复凭据摘要、未知字段或未知权限拒绝配置。
- 凭据轮换/禁用立即生效，客户端 ID 不变。列表、错误和日志不输出明文令牌。
- 可信网关除 `clients/<id>/client.json` 外另有独立的 `gateway/<id>/gateway.json`；没有完整可信会话头的静态网关最多只能使用四个主题只读工具。
- 只有配置了有效注册表且 `schema_version=2` 时才提供服务；无效配置拒绝服务，不回落到旧版权限。

### 只读工具与分页

每个 MCP 请求都带工具定义指定的 `vault` 别名（Windows 为 `local`）。示例：

| 工具 | 参数示例 | 返回要点 | 权限 |
| --- | --- | --- | --- |
| `list_topics` | `{"vault":"sample","limit":20}` | 总数、标题、slug、相对目录、是否登记 | `topics.read` |
| `search_topics` | `{"vault":"sample","query":"河流洪水"}` | 与命令行一致的候选和命中理由 | `topics.read` |
| `get_topic` | `{"vault":"sample","slug":"river"}` | 素材文件名、视频、引用、子题与路线是否存在 | `topics.read` |
| `get_topic_route` | `{"vault":"sample","slug":"river"}` | 学习路线 Markdown，每页最多 4000 字符 | `topics.read` |
| `read_web_note` | `{"vault":"sample","url":"https://example.org/a"}` | 已登记网页笔记、关联主题、`next` | `notes.read` |
| `read_video_note` | `{"vault":"sample","video_id":"BV..."}` 或 `url` | 已登记视频笔记、关联主题、`next` | `notes.read` |
| `list_recent_videos` | `{"vault":"sample","limit":5}` | 最近视频、`total`、`next`、`time_basis` | `notes.read` |

- 列表和详情 `limit` 为 1–50，默认 20；搜索默认 3 条；最近视频默认 5 条、最多 50 条。分页用 `next` 作为下一次 `offset`，为空表示结束。
- 路线、网页笔记与视频笔记每页最多 4000 字符，先脱敏再分页。
- 素材查询只读文件名和引用，不检索附件全文；笔记按已登记 URL/视频 ID 定位，不提供任意文件读取。
- 结果带 `ok`、`vault`、`api_version`、`result_sha256`（仅页级摘要）和业务字段；失败返回稳定错误码，见[通用 MCP 接入](library-mcp.md)。
- `UNAUTHORIZED` / `FORBIDDEN` / `VAULT_MISMATCH` / `VAULT_UNAVAILABLE` 等表示未获得结果，不能解释成零个主题。`TOPIC_INDEX_MISSING` 表示主题自身缺 `index.md`；缺少派生清单不影响主题发现。
- 请求上限：元数据 MCP 32 KiB，普通发布 MCP 128 KiB，`web_note` 业务参数 1 MiB 加有界封装；单页结果约 1 MiB；最多 100 个主题。非法路径、主机路径、身份或权限字段一律拒绝。

## 按需绑定 Drive

这一步仅适用于部署人员已经核实目标库和只读授权的情况。不要直接挂载个人或 Zotero 的 rclone 配置。示例使用占位符，真实标识与配置留在宿主私有目录。

1. 准备仅包含一个 `[gdrive]` 的专用 rclone 配置。用独立的 Google 只读 OAuth 授权，显式设置 `type = drive` 和 `scope = drive.readonly`。检查配置文本无法证明已有令牌的实际权限，单改 scope 不会缩小已有授权。仅支持 My Drive。
2. 由部署端核对目标路径及其唯一的 `.obsidian` 目录 ID。只查询该库下这一层，取得目录的 `ID`。填入宿主私有的绑定文件，不要在聊天中发送配置、ID 或凭据。
3. 在空的持久配置位置执行 `python3 -m scripts.library_service init-drive --binding /private/binding.json`。将专用配置置于 `~/.local/share/mylibrary-read/rclone.conf`，由运行用户持有、权限 0600，保留原来的 Zotero 配置。此时才执行 `up` 或 `up --pc`。
4. Drive 模式增加出站网络。每次查询按命令指定 My Drive 根，读取前后均核对库标识。rclone 配置只读挂载；OAuth 需要更新时由宿主维护并重建服务。未通过验证时暂停查询，绝不换到样例库。

```json
{
  "vault": "research",
  "marker": "OBSIDIAN_FOLDER_ID",
  "remote": "gdrive:Documents/Papers/Obsidian"
}
```

`sample` 是保留的测试别名。库路径只由部署端指定，调用方无法传路径或切库。独立审批后的实际部署仍需核实配额、API 授权、访问时间和设备同步状态。读取与发布使用**不同**的 rclone 授权配置，详见[共享归档与隔离任务](library-archive.md)。

## 迁移与旧入口

- 切换时关闭旧手机 JSON 接口和旧上传路径；旧 `upgrade-client` 命令移除。
- 配置和客户端注册迁移到 `schema_version=2`，保留原桌面客户端令牌和 TLS；旧手机凭据作废，旧回执与旧批准只归档不重放。
- 完整迁移前置、dry-run、备份、切换后初始只读和回退限制见[共享归档、Worker 与迁移切换](library-archive.md)。

设计依据见 [ADR 0010：多客户端共用一个知识库](../adr/0010-library-mcp-clients.md)。
