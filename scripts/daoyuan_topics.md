# 在道元私聊里查询已有主题

用手机询问“现在有哪些已有的 topics？”时，道元可以读取绑定的 Google Drive 上的 Obsidian 库。只读技能 `/mylibrary-topics` 独立于[视频归档](daoyuan_video.md)和网页试用库。可单独安装，无需安装 yt-dlp、设置模型密钥或重启容器。

需要建主题或结合视频新建时，使用[道元主题管理和视频技能](daoyuan_video.md)。只读查询技能无需升级。

## 从私聊安装

先确认自己的云盘账号已授权给道元。将下面的“库路径”替换为本人确认的、从“我的云端硬盘”根目录开始的相对路径，保留 `gdrive:` 前缀。将整段发给道元。

> 请在道元本地终端将 https://raw.githubusercontent.com/iHeadWater/mylibrary/07f0d9a25cc8700bbe531d53fbaee07a873f91b2/scripts/install_daoyuan_video.py 下载到新临时文件，核对 SHA-256 为 e83864a44dce31e38da937b6d9780210f6d933298276087d98af58640879b40c 后才执行 `/opt/hermes/.venv/bin/python3 -I -S "安装器实际路径" install-topics --my-drive --drive "gdrive:库路径"`。仅允许在道元目录安装只读主题技能，并只读核对该库。请勿改动其他技能、写入云盘、改动或复制 rclone 配置、打印凭据或手动设置身份。失败时报告错误码并停止。成功后报告主题总数和样例。

安装器只对 rclone 子进程设置 `--drive-root-folder-id root`，保留原有 Zotero 根目录配置。rclone 仍可能正常刷新 OAuth 令牌。安装时校验固定版本源码，核对本人私聊、库的 `.obsidian` 目录 ID 和至少一个主题。以后每次查询重新核对身份及库标记。若返回 `INSTALL_CONFLICT` 或 `SKILL_CONFLICT`，先核对现有安装，勿强制覆盖。

成功后单独发 `/reload-skills`。首次测试可用 `/mylibrary-topics 现在有哪些已有的 topics？` 明确指定技能。日常可直接提问。

| 可以问道元 | 数据来源 |
| --- | --- |
| 现在有哪些主题？ | PC 的主题列表，含登记在其他目录的主题 |
| 哪些主题和降雨有关？ | PC 的关键词排序，含标题、子题、学习路线标题和引用标题 |
| 这个主题下有哪些资料？ | 子题、关联论文主题、视频、引用和素材文件名 |
| 帮我概括一下这个主题的学习路线 | 对应主题的 index.md |
| 最近归档了哪些视频？ | sources/videos 下的视频笔记文件名，按 Drive 文件创建时间倒序，时间仅近似归档时间 |

查询从源文件读取，允许生成索引尚未刷新。使用临时目录核对所需配置和正文，素材仅列文件名。列表、详情和最近视频默认每页 20 项，搜索最多返回 50 个候选，路线每次最多 4,000 个字符。超过 100 个主题时停止。技能不提供新增、编辑、删除或刷新索引的命令。

## 离线验证

在装有 rclone 的开发环境运行 `uv run --no-sync pytest tests/test_daoyuan_topics.py tests/test_daoyuan_install.py -rs`。测试使用临时库和本地后端，对比 PC 命令结果，并检查授权、只读边界、分页、素材清单和链接脱敏。
