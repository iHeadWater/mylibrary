# ADR-0007：产物根可指向工作区外，与 Windows 沙箱冲突时按环境问题处理

## Status

Accepted

## Date

2026-12-02

## Context

[ADR-0003](0003-configurable-literature-output-root.md) 确立了产物根可配置:文件给默认值
(`configs/paths.toml` 的 `root = "outputs"`),环境变量覆盖(`HYDROLITAGENT_ROOT` 等)。
实际使用中产物根**常常指向工作区外** —— 同步盘上的 Obsidian vault、GDrive 论文目录 ——
这正是知识库能被 Obsidian 直接打开、被 Zotero 桌面端读取的前提。

某些编码助手的 Windows 沙箱采用了相反的假设:**只准写工作区内**。实测 Codex 的沙箱会给
工作区目录写一条完整性标签 ACE:

```
Mandatory Label\Low Mandatory Level:(I)(NW)
```

`(I)` 继承,整棵目录树被标记。Windows 强制完整性控制据此把从该目录启动的**任何**进程降为
Low 完整性(`S-1-16-4096`),而 Low 进程写不了工作区外。于是:

- 仓库内(`outputs/`)可写,仓库外一律 `PermissionError 13`
- 原子写入用的 `tempfile.mkstemp` 在同步盘上会**挂起**而非立即报错,表现为「命令卡死」
- **网络请求不受影响** —— Zotero Web API 建条目、挂 `linked_file` 附件一直正常

两种设计都没坏,是假设不兼容。

## Decision

1. **保持产物根可指向工作区外。** 这是产品能力,不为迁就某一类沙箱而收窄。

2. **把这类失败归为环境问题,提供可自查的诊断,而不是在代码里绕过。**
   新增 `hydrolitagent/_env.py` 与 `uv run hydrolitagent paths --check`:真实写探针 +
   进程完整性读取,失败时给出原因与修复命令,退出码 `3`。

3. **诊断归因保守:只在「Low 完整性 **且** 目标在工作区外」时才归因沙箱。**
   仓库内不可写、Medium 完整性、非 Windows 一律走通用权限错误。误报会把人引向错误方向 ——
   网络能力与仓库内写入都不受完整性影响。

4. **探针用 `Path.write_text` 而非 `tempfile.mkstemp`。** 后者在 Low + 同步盘下挂起,
   会把权限问题伪装成性能问题。

5. **文档口径:Claude Code 优先,Codex 标注 Windows 沙箱风险,但不禁止。**
   Linux / macOS 无此机制;禁止会无谓收窄可用工具。

## Consequences

**正面**

- 遇到同类问题的人跑一条命令即可定位,不必重排查 ACL / Defender / 同步盘
- 产物根语义不变,已有配置与产物不受影响
- `paths` 在不加 `--check` 时字段形状不变,既有消费者(skill、脚本)不受影响

**负面 / 需注意**

- 修复要用户执行 `icacls <repo> /setintegritylevel Medium /T /C`(管理员),
  属削弱沙箱边界,不能由工具自动做
- 清除标签后,该沙箱在此目录可能失效或重新打标签
- 备用规避(venv 放工作区外)依赖 `UV_PROJECT_ENVIRONMENT`,而该变量**全局生效**,
  设成系统级会串到其它项目;`uv.toml` 不支持该键,仓库 `.env` 也不生效

**明确不做**

- 不改 `codex-local-pdf-v1` 等协议字符串:它们是卡片 provenance 指纹
  (`card_validation.py`),改动会让已生成卡片校验失败
- 不在代码里检测并「绕过」沙箱:那是与宿主安全模型对抗,且无法可靠判定

## 排查要点(留给未来)

- 完整性标签**不在普通 ACL 列表里**。`(Get-Acl <dir>).Sddl` 看不到它
  (读 SACL 还需 `SeSecurityPrivilege`),必须 `icacls <dir>`。用错查法会误判成「与 ACL 无关」
- `/remove` 删不掉完整性标签,必须 `/setintegritylevel`
- 验证要在**非管理员**窗口做,否则父进程 High 会掩盖结果
- 删助手配置条目、退出助手、停服务、重启机器**都无效** —— 标签持久在文件系统上
- 判断某个 PDF 是谁写的:命名规则(管道 = `slug_from_doi`,Zotero = `作者 - 年份 - 标题`)、
  `.zotero-sync-index.json` 的 `updated`、`.playwright-mcp/` 有无暂存文件。
  「同步盘里有新论文」不等于「管道能写同步盘」

详见[环境排障](../getting-started/troubleshooting.md)。