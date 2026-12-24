# 共享归档与隔离任务

手机和 PC 可以向同一个 MyLibrary 发布服务提交归档。**默认仍是[只读查询](library-service.md)**。P2 开放新建主题、链接、普通文件和发布恢复。P3 连接已有的隔离 Worker，处理视频和快读卡。MyOpenClaw 随主栈启动、真实飞书挂载和库切换单独进行。

## 先在临时库验证

在 Mac 或 Linux 的 Docker 宿主机上进入仓库根目录，沿用只读服务的 Python 3.12、OpenSSL 和 Docker Compose 要求。下列命令分别验证归档和包含 Worker 的整套流程，任选其一。首次构建需要网络。预先构建好同版本镜像可追加 `--no-build`。

```sh
python3 -m scripts.library_service smoke --publish
python3 -m scripts.library_service smoke --publish --worker
```

每次创建独立的临时项目、证书、任务目录和样例库。模拟道元私聊先预览新主题和第一条链接，验证同一条消息不能提交，再用新消息确认，随后传一份中文文件名的普通附件到自定义主题。PC MCP 和道元各自查询，逐页比对。结束时清理本次临时资源。

| 输出 | 验证范围 |
| --- | --- |
| `total=3`、`verified_commit=true` | 原有两个样例和一个新主题，提交和回执一致 |
| `attachment_verified=true` | 流式上传、哈希校验、入库和双端查询，发送端文件仍在 |
| `worker_brief_verified=true` | 启用了临时 Worker，用合成题录和样例正文走通申请、批准、处理、看稿与发布 |
| `live_feishu_verified=false` | 未连接真实飞书。示例 Worker 禁用视频和付费模型 |

## 持久部署

1. 在一台受信的 Docker 宿主机上按[绑定指南](library-service.md)选择一个库。新建测试配置用 `python3 -m scripts.library_service init-sample`。已有 P1 配置执行 `python3 -m scripts.library_service upgrade-client`，它只接受已知原版或当前版本，保留密钥、库绑定和数据。遇到 `CLIENT_MISMATCH` 请保留本地版本并核对变更。
2. 使用 My Drive 时，保持查询用的 `~/.local/share/mylibrary-read/rclone.conf` 和原 Zotero 配置不变。给发布容器**单独授权**，把仅含一个 `[gdrive]`、`type = drive`、`scope = drive` 的有效配置置于同级 `publish.conf`，权限 0600。不要复制只读令牌后改 scope。启动器检查配置与令牌是否复用，无法证明实际 OAuth 权限。这项授权的 Google 权限范围很大，宜用只共享目标库的独立身份。服务只按部署时绑定的库路径及 `.obsidian` 标识操作。每次访问按命令指定 My Drive 根，保留原 root_folder_id。
3. 确认原来的自动写入入口没有待恢复任务，让同一库同时只有这一套发布服务。PC 和道元查询可继续。真实库需要有 PC 已生成的完整主题索引。服务只在首次启用发布的自带样例库内初始化缺少的索引。
4. 仅归档时启动 `python3 -m scripts.library_service up --publish`。需要视频或快读卡时，在同一台 Mac mini 先按仓库的 `scripts/daoyuan_mini.md` 准备独立任务盘和 Worker。模型凭据只给 Worker。按下面的顺序运行。需要本机 PC MCP 时给第二行追加 `--pc`，只开放回环端口。

```sh
python3 scripts/daoyuan_service.py up
python3 -m scripts.library_service up --publish --worker
python3 -m scripts.library_service check
```

`check` 只做查询，主动验证发布需使用临时库。仅发布容器连接 `mylibrary-mini_access` 并读取 Worker 专用客户端配置。API 与发布容器通过私有 Unix 套接字通信，API 不挂载发布日志和可写云盘凭据。两个客户端都没有 Worker 凭据、模型密钥或 Docker socket。使用 `check_worker` 检查心跳、版本和视频配置。配置可见不证明平台可达或模型已经付费开通。

## 从手机或 PC 操作

道元使用[只读服务的接入方式](library-service.md)，另加载本仓库的 `integrations/daoyuan/mylibrary-archive/SKILL.md`。客户端仍是 `/opt/mylibrary/daoyuan_library.py`，操作名作为唯一参数，JSON 走标准输入。网关从可信飞书私聊获得主人、聊天、线程和消息标识。服务端只能验证网关传入的身份和消息是否分开，判断本人明确同意哪一步仍由受信网关负责。不要把客户端文件交给不受信的账号或进程。

PC 使用同一组 MCP 操作。PC 每次都传已绑定的 `vault`。新建申请与归档预览还需一个新的 `request_id`，重试复用原值。当前单主人部署把同一个 PC 凭据视为同一个受信客户端。PC 的备份、计算和写入需本人在宿主交互终端执行以下命令，核对内容并输入摘要末八位。批准后仍由原客户端调用对应操作。批准命令不通过 MCP 暴露。

```sh
python3 -m scripts.library_service approve --job <任务号>
```

### 链接和普通附件

主体参数示例使用道元格式。一次 `preview_change` 即可同时新建主题、添加链接。已有主题改用 `"topic":"已有标识"` 替代 new_topic。仅新建主题时去掉 link。

```json
{
  "new_topic": {
    "slug": "ai-industry",
    "title": "AI 产业全景与前沿资讯",
    "goal": "跟踪产业格局与技术变化",
    "steps": ["梳理参与者", "核实关键数据"]
  },
  "link": {"url": "https://example.org/report", "title": "示例报告"}
}
```

链接按 PC 规则记录引用，网页正文不会自动下载。不要提交带凭据的链接。预览对外隐藏查询串，`parameters=true` 时检查原链接是否可以保留。预演和索引计算在临时副本中完成，待确认时库未改变。

普通文件先通过道元 `upload_file` 传网关已获授权的绝对路径。PC 通过 `python3 -m scripts.library_service upload --file /绝对路径 --request-id 本次请求标识` 发送，要求 `--pc` 已启用。取消后改用新标识。服务端只收文件名、字节流、大小和 SHA-256。用 `{"topic":"river","attachment":"上传任务号"}` 预览。当前支持 PDF、TXT、Markdown、DOCX、PNG、JPG 和 CSV，每份上限 4 MiB。

### 视频和快读卡

1. 在线视频用 `submit_job` 传 `{"url":"https://youtu.be/X4SyCMN4P8Y"}`。支持可直接识别的 YouTube 和 B 站单条视频。服务查重，返回已有来源或计算申请。链接会保留来源信息，原站下架后可用性无法保证。
2. 飞书或本地视频先上传。道元仅打开当前 profile 的附件缓存、`mylibrary-video/inbox` 或宿主明确设置的 `MYLIBRARY_VIDEO_ROOT`。单片最大 2 GiB。**备份、可能计费的计算、最终归档分别确认**。本人核对文件与备份位置后用 `preserve_file`，验证原片后用 `submit_job` 传 `{"preserved":"上传任务号"}`。不移动或删除发送端原件。
3. 看到 `needs_consent` 时核对节点、来源和费用风险。用 `authorize_job` 授权，三种确认接口均传原操作的 `job` 与 `confirmation`。道元每次都需另收一条本人确认消息。批准有效期一小时。视频时长上限不是计价估算。Worker 可以使用云端转写、画面理解和文本模型。下载、解码、抽帧和调用模型都在专用 Worker 完成。缺配置、媒体或模型失败时不会在道元回退处理。
4. `get_job` 按任务号查询进度。ready 后用 `read_preview` 读正文，按 next 传 offset 翻页。用 `read_image` 加从 1 开始的 image 序号读取经哈希校验的一张配图。手机只在请求时缓存单张 JPEG，目录为道元 profile 内的 `cache/mylibrary-previews`。总量达 32 MiB 时停止缓存，确认展示完毕后可清理这个目录中的预览图。
5. 用 `preview_change` 传 job、topic 或 new_topic，以及 `"note":{"summary":"摘要","reason":"跟主题的关系","limits":"证据边界"}`。采用实际文稿撰写。已归档的视频关联其他主题时改传同一 url 或本地 video_id，复用原有完整笔记、逐字稿和图片。每个主题保留自己的解读。
6. 快读卡使用 `submit_job` 提交 `brief`，内含经核验的 PC paper_input READY 题录 `paper` 和 Markdown 正文 `body`。沿用 Worker 的 PC 卡片保存程序，计算批准和确认发布仍分开。预览只传 job。无需把 PDF 或 Zotero 数据库交给容器。
7. 看完预览、目录、相似主题和拟写文件后，单独批准 `commit_change`。用 `get_receipt` 查路径和 `publish_version`，用 `get_topic` 回查素材。发布版本是本次写入内容的摘要。草稿和回执绑定原会话，其他已授权客户端可以查到已发布的主题。

## 失败恢复与存储

- `pending_change` 可找出本会话未完成的发布。clear 只表示没有中断的发布。中断后用原 job 和 confirmation 继续，服务核对已有文件并重放同一批内容。已完成的重复提交返回同一回执。已发布但出现 cleanup_pending 时用 `release_job` 重试解除 Worker 的保留标记。
- 同一库的写入串行。出现 `LIBRARY_BUSY` 时稍后查询原任务。写入前后会核对库标识、文件清单和内容。rclone 不提供跨文件事务或条件替换，手工编辑仍可能与最后一次写入发生竞争。发布期间请暂停其他写入。出现 `REMOTE_CHANGED` 时保留日志与远端版本并核对差异。未开始上传时可取消并重新预览。已部分写入的任务会阻止新写入，先核对并恢复到原版本或已提交版本，再续传，勿直接删日志。
- 计算失败或计费状态不明时先核实原因，收到新的授权申请再决定是否重试。用 `cancel_job` 取消未发布任务，stopping 表示仍在停止。断开 Drive 时仍能查询 Worker 和取消未发布任务。
- 发布容器的上传暂存总限额为 3 GiB，接收前还需保留至少 1 GiB 可用空间。视频发布回读通过后只清除本次上传的中转副本。普通文件上传任务可再次引用，用 `cancel_job` 释放不再需要的暂存件。日志另占空间，定期备份并监控 `~/.local/share/mylibrary-read/journal`。Worker 任务盘另有限额。
- 回退前先确认所有会话没有部分发布，备份状态和配置。用 `python3 -m scripts.library_service stop` 停止 API 与发布容器，重新执行不带 `--publish` 的 `up` 恢复只读。独立的 mini 栈由 `python3 scripts/daoyuan_service.py stop` 单独管理。
