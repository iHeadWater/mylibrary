# PC 和道元共享主题查询

P1 提供一个只读容器。PC Agent 通过 MCP 接入，道元通过飞书私聊客户端接入。两端看到同一份主题位置、素材清单和学习路线。本服务不需要模型密钥、视频工具或本机 Zotero，也不会启动视频 Worker。

需要写入或处理视频时，按[共享归档与隔离任务](library-archive.md)显式启用发布服务。

## 先用两条样例验证

在 Mac 或 Linux 的 Docker 宿主机上进入 MyLibrary 源码根目录。需要 Python 3.12、OpenSSL、Docker 和 Compose v2.24 或更新版本。使用本机 Docker 引擎和默认构建器。宿主启动器依赖仓库的 `scripts/`，仅安装 Python wheel 无法启动服务。

```sh
python3 -m scripts.library_service smoke
```

第一次构建需要拉取镜像和依赖。运行检查时使用独立的内部网络，不发布端口，不挂载真实知识库、rclone 配置、聊天目录或模型凭据。测试完成后清理临时项目和配置，保留构建镜像。

启动器调用 PC 的 `topics new --no-build` 创建临时库。它包含默认目录下的「雷达降雨」和自定义目录 `方向/河流` 下的「河流洪水」。随后两个客户端分别完成四次查询，逐项比较返回页的哈希。成功输出包含以下字段。

| 字段 | 含义 |
| --- | --- |
| `ok=true`、`total=2` | MCP 握手、发现工具和两条主题查询通过 |
| `checks` | 列表、详情、路线和搜索四组结果的 SHA-256，摘要只代表返回页 |
| `simulated_feishu=true` | 通过道元独立脚本模拟了主人私聊，仅样例模式有该字段 |
| `daoyuan_config_verified=true` | 两份配置与服务证书匹配，客户端文件检查通过 |
| `live_feishu_verified=false` | 尚需在自己的飞书会话验证，容器测试不会代替本人发送消息 |

## 留一个服务给 PC 试用

`init-sample` 与下文的 `init-drive` 二选一。只想验证链路时直接用 `smoke`，它不占用持久配置目录。

```sh
python3 -m scripts.library_service init-sample
python3 -m scripts.library_service up --pc
python3 -m scripts.library_service check
python3 -m scripts.library_service stop
```

- 首次初始化在 `~/.local/share/mylibrary-read/` 生成独立证书、两份凭据及样例。已有目录会拒绝覆盖。`stop` 只停本服务，保留文件。相同源码与镜像可用 `up --no-build --pc`。
- `up` 默认不发布端口。需要宿主 PC 访问时加 `--pc`，这会增加一个普通 Docker 网络并仅把端口映射到 `127.0.0.1:8766`。重建时继续传此标志。其他电脑用受信隧道转发到本机同一端口，避免公网暴露。
- 为支持 Streamable HTTP 的 PC Agent 配置 `https://127.0.0.1:8766/mcp`。仅供该客户端使用 `pc/client.json` 中的 `ca_pem` 作信任证书，`token` 作 Bearer 密钥。通过受保护的凭据配置提供，不能粘贴到聊天或提交仓库。客户端不能单独信任证书时，勿跳过 TLS 校验。
- `GET /healthz` 仅返回服务存活状态及接口版本。`check` 会用独立的 PC 客户端实际查库。Drive 模式只核对道元配置，样例模式还会执行模拟私聊。证书有效期一年，换证需同步两份客户端配置。

### 工具与参数

每个 MCP 请求都要带工具定义中指定的 `vault` 别名。这里以样例库为例。

| 工具 | 参数示例 | 返回要点 |
| --- | --- | --- |
| `list_topics` | `{"vault":"sample","limit":20}` | 总数、标题、slug、相对目录、是否登记 |
| `search_topics` | `{"vault":"sample","query":"河流洪水"}` | 与 PC 一致的候选和命中理由 |
| `get_topic` | `{"vault":"sample","slug":"river"}` | 素材文件名、视频、引用、子题与路线是否存在 |
| `get_topic_route` | `{"vault":"sample","slug":"river"}` | 学习路线 Markdown，每页最多 4000 字符 |

列表和详情的 `limit` 为 1–50，默认 20。搜索默认为 3 条。列表、详情和路线用 `next` 返回值作下一次的 `offset`，为空表示结束。素材查询只读文件名和引用，关键词按主题、子题、路线标题和素材标题匹配，不检索附件全文。

## 按需绑定 Drive

这一步仅适用于部署人员已经核实目标库和只读授权的情况。不要直接挂载个人或 Zotero 的 rclone 配置。示例使用占位符，真实标识与配置留在宿主私有目录。

1. 准备仅包含一个 `[gdrive]` 的专用 rclone 配置。用独立的 Google 只读 OAuth 授权，显式设置 `type = drive` 和 `scope = drive.readonly`。检查配置文本无法证明已有令牌的实际权限，单改 scope 不会缩小已有授权。仅支持 My Drive。
2. 由部署端核对目标路径及其唯一的 `.obsidian` 目录 ID。只查询该库下这一层，取得目录的 `ID`。填入宿主私有的绑定文件。不要在飞书中发送配置、ID 或凭据。
3. 在空的持久配置位置执行 `python3 -m scripts.library_service init-drive --binding /private/binding.json`。将专用配置置于 `~/.local/share/mylibrary-read/rclone.conf`，由运行用户持有、权限 0600。保留原来的 Zotero 配置。此时才执行 `up` 或 `up --pc`。
4. Drive 模式增加出站网络。每次查询按命令指定 My Drive 根，读取前后均核对库标识。rclone 配置只读挂载，OAuth 需要更新时由宿主维护并重建服务。未通过验证时暂停查询，绝不换到样例库。

```json
{
  "vault": "research",
  "owner": "FEISHU_OPEN_ID",
  "remote": "gdrive:Documents/Papers/Obsidian",
  "marker": "OBSIDIAN_FOLDER_ID"
}
```

`owner` 是道元飞书应用下主人的 open_id，不带平台前缀。`sample` 是保留的测试别名。库路径只由部署端指定，调用方无法传路径或切库。独立审批后的实际部署仍需核实配额、API 授权、访问时间和设备同步状态。

## 道元接入边界

MyOpenClaw 自动启动和正式飞书切换安排在后续阶段。接入时将受信道元客户端接到 `mylibrary-read_access`，只读挂载导出的 `daoyuan/` 到 `/opt/mylibrary/`。部署端确保道元运行用户可读，并将 `integrations/daoyuan/mylibrary-read/SKILL.md` 单独提供给道元。其他 Agent 不共享该目录。不要挂载 `pc/`、`server/` 或 Docker socket。

客户端用原有网关会话验证主人和私聊身份，再访问固定的 `https://mylibrary:8766/v1/topics`。服务校验独立的道元凭据与已绑定的飞书身份。仅信任专用的单主人网关，服务无法直接向飞书核验由宿主传来的身份。任意能读取道元凭据的进程都应视为受信调用者。

- `UNAUTHORIZED`、`OWNER_DM_REQUIRED` 表示身份或凭据未通过。不要修改环境变量模拟主人。
- `VAULT_MISMATCH`、`VAULT_UNAVAILABLE`、`DRIVE_UNAVAILABLE` 表示无法确认或访问指定库。不要将失败解释成零个主题。
- `TOPIC_INDEX_MISSING` 表示主题自身缺少 `index.md`。缺少派生清单 `_generated/_topics.json` 不影响主题发现。
- `UNSAFE_TOPIC` 表示目录超出当前 rclone 安全规则。自定义目录支持中文和空格，通配字符、方括号以及保留目录等按原有规则拒绝。当前查询限 100 个主题。请求上限 32 KiB，单页结果上限约 1 MiB。

设计依据见[共享查询的权限边界](../adr/0009-library-query-service.md)。建主题、改索引、视频处理与付费授权均未开放到 P1。
