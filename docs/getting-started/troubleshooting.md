# 环境排障

产物写不进去、命令像卡死、`PermissionError 13` —— 先跑这一条:

```bash
uv run hydrolitagent paths --check
```

它会**真实写一个临时文件**再删掉,然后告诉你能不能写、不能写的原因和修复命令。
目录不存在时会先建出来(与真实流程一致)。设了 `GDRIVE_PAPERS_PATH` 时**一并探测**它 ——
PDF 入库有第二个落点,只探产物根会漏掉「下载能跑、复制失败」。
可写退出 `0`,任一不可写退出 `3`。加 `--json` 得到机器可读结果。

## 产物根写不进去(Windows)

### 症状

- `PermissionError: [Errno 13] Permission denied`,目标是产物根或 GDrive 论文目录
- 命令**长时间无输出**,像性能问题(原子写入用的 `tempfile.mkstemp` 在这种情形下会挂起,
  而不是立刻报错)
- 仓库内(`outputs/`)能写,仓库外一律失败
- **网络操作正常** —— Zotero 查询、建条目、挂附件都不受影响

### 30 秒判定

```bash
uv run hydrolitagent paths --check
```

输出里若出现:

```
FAIL 产物根不可写：PermissionError: [Errno 13] ...
原因：当前进程是 Low 完整性（S-1-16-4096）…
```

就是这个问题。手工兜底:

```bash
uv run python -c "import subprocess;o=subprocess.run(['whoami','/groups'],capture_output=True,text=True).stdout;print([l for l in o.splitlines() if 'S-1-16' in l])"
```

`S-1-16-4096` = Low,`S-1-16-8192` = Medium(正常)。

### 根因

某些编码助手(实测:Codex 的 Windows 沙箱)会给工作区目录写一条完整性标签 ACE:

```
Mandatory Label\Low Mandatory Level:(I)(NW)
```

`(I)` 表示继承,所以整棵目录树都被标记。Windows 的强制完整性控制据此把**从该目录启动的
任何进程**降为 Low,而 Low 进程只能写同样低标记的位置 —— 产物根在工作区外,于是被拒。

本仓库的产物根**允许也常常指向工作区外**(同步盘上的 Obsidian vault、GDrive 论文目录,
见 [ADR-0003](../adr/0003-configurable-literature-output-root.md))。沙箱的「只准写工作区内」
与之正面冲突。两边都没坏,是两种设计假设不兼容。

> **查法很关键**:这条标签**不在普通 ACL 列表里**。
> PowerShell `(Get-Acl <dir>).Sddl` 看不到它(读 SACL 还需要 `SeSecurityPrivilege`),必须用:
> ```
> icacls "D:\path\to\mylibrary"
> ```
> 输出里找 `Mandatory Label\Low Mandatory Level`。用错查法会误判成「与 ACL 无关」。

### 修复

**管理员**命令行:

```
icacls "D:\path\to\mylibrary" /setintegritylevel Medium /T /C
```

文件多时要跑几分钟(实测约 29 万个文件)。完成后原 `.venv` 直接可用,不需要任何环境变量。

两个坑:

- **`/remove` 删不掉完整性标签**,必须用 `/setintegritylevel`
- **验证要在非管理员窗口做**。管理员窗口的父进程是 High,子进程继承 High,会掩盖真实结果

复查:

```bash
uv run hydrolitagent paths --check
```

### 这些做法都没用(都实测过)

| 做法 | 为什么无效 |
|---|---|
| 删 `~/.codex/config.toml` 里的项目条目 | 助手启动时会重新写回 |
| 退出编码助手 | 标签在文件系统上,与进程无关 |
| 停掉沙箱服务 | 实测服务 Stopped 后仍是 Low |
| 重启机器 | 标签持久 |
| 卸载助手 | 不保证清除已写入的 ACE |

### 不想动 ACL 时的备用规避

把虚拟环境放到**工作区外的兄弟目录**,解释器就不在标记范围内:

```bash
# 一次性安装
UV_PROJECT_ENVIRONMENT=D:/Code/mylibrary-venv uv sync --all-extras

# 之后在本项目的终端里
export UV_PROJECT_ENVIRONMENT=D:/Code/mylibrary-venv
uv run ...
```

注意:

- 该变量**全局生效**。设成系统级会让**其它项目**也用这个 venv,在别处 `uv sync` 会互相破坏。
  只在本项目的终端里 export,别 `setx`
- `uv.toml` **不支持**这个键;仓库 `.env` 里写也**不生效**(uv 在读 `.env` 之前就定了环境)

## 怎么判断一个 PDF 是谁写的

排查时容易误以为「管道一直能跑」,其实是另一条路在写。三条独立证据:

| 证据 | 本仓库管道 | Zotero 桌面端 / ZotMoov |
|---|---|---|
| **文件名** | `slug_from_doi(DOI).pdf`,如 `2026GL126021.pdf` | `作者 - 年份 - 标题.pdf` |
| **同步索引** | 每次 `--sync` 成功都会更新 `GDrive/.zotero-sync-index.json` 的 `updated` | 不碰这个文件 |
| **本地暂存** | `.playwright-mcp/` 里有对应 PDF | 不经过这里 |

Zotero 桌面端是正常完整性进程,**不受沙箱影响**;它写进 GDrive 的文件照常同步到云。
所以「G 盘里有新论文」不等于「管道能写 G 盘」。

## 为什么 Zotero 建条目、挂附件一直正常

`--sync` 做三件事,只有中间一步是本地文件写入:

| 步骤 | 类型 | Low 完整性下 |
|---|---|---|
| 下载 PDF 到 `.playwright-mcp/` | 本地写(**仓库内**) | ✅ 正常 |
| 复制 PDF 到 GDrive 论文目录 | 本地写(**仓库外**) | ❌ 被拒;`--sync` 进程退出 **3**(屏幕文字里的 `code 4` 是同步内部码) |
| 建 Zotero 条目 + `linked_file` 附件 | **网络 HTTPS** | ✅ 正常 |

`linked_file` 附件只存一个路径字符串(`attachments:xxx.pdf`),**PDF 本体不上传到 Zotero
服务器**。文件实体在你的同步盘里,由同步客户端自己上云,由 Zotero 桌面端按「链接附件根目录」
读取。沙箱管文件系统,不管网络。

## 选编码助手

- **Claude Code**:推荐。它的权限限制是进程内的,不改 Windows 完整性级别
- **其它 harness / 普通终端**:同样不受影响
- **Codex**:可用,但 **Windows 上其沙箱可能给工作区打 Low 完整性标签**,导致本页描述的问题。
  Linux / macOS 无此机制。若产物根指向工作区外,建议先跑一次 `paths --check`

## 相关

- [前提与配置](installation.md) —— 通用前提与凭据
- [论文 PDF 下载](../user-guide/download-pdf.md) —— 下载本身的失败模式
- [ADR-0003](../adr/0003-configurable-literature-output-root.md) —— 产物根为什么可指向外部