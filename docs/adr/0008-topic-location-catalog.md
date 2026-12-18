# ADR-0008：主题位置用私有 vault 内的相对路径清单记录，不引入数据库

## Status

Accepted

## Date

2026-12-17

## Context

主题层（`hydrolitagent/topics`）按 topic 组织知识库：默认位置是
`<vault>/topics/<slug>/`，放在 vault 其他目录的主题登记在 `topics/_registry.toml`。
实际使用中已经出现"主题明明存在，但人和 Agent 都找不到它"的情况：

- `topics` 只有 `new` / `add` / `remove` / `build`，没有位置查询入口；`build --json`
  也不返回每个主题的位置；
- `_generated/.topics-layer.json` 只记生成文件哈希，没有全量目录页；
- 默认位置是隐式约定，只有非默认位置会进注册表；外部 vault 只能靠 `paths` / `.env`
  得知，且不同用户的 vault 路径各不相同。

因此需要一份"记录每个 topic 在哪里"的持久清单，以及只读查询入口。讨论中提出过
是否引入数据库；同时明确了两条约束：

1. **对每个人都可用且各不相同**：每个用户配置自己的 vault，不同 vault 的主题集合、
   自定义位置各不相同；不能写死某个人的盘符路径；
2. **被存储且私密**：索引要真实落盘、可同步/迁移，但不能因此进入代码仓库或泄露给
   其他用户/vault。

## Decision

1. **不引入数据库**（SQLite/ORM 均不引入）。位置的事实源继续是 vault 内的主题目录与
   `topics/_registry.toml`；完整清单由 `topics build` 生成为
   `topics/_generated/_topics.json`（机器）与 `_topics.md`（人），作为派生记录随 vault
   存储。清单可随时重建，删掉 `_generated/` 不会丢失位置。
2. **清单只存 vault 相对 POSIX 路径与元数据**（`slug`、`title`、`path`、`registered`、
   `mapping` / `index` / `generated`），不存绝对路径、盘符、用户名、主机名、时间戳、
   素材内容或视频 URL。同一份 vault 换机器/换路径后重新 build 的字节一致。
3. **`topics list` / `topics show <slug>` 是只读查询**，实时从目录 + 注册表解析，不依赖
   `_topics.json`，也不写盘。索引缺失时人类输出提示运行 `topics build`，JSON 的
   `catalog_exists` 为 `false`。`build` 是唯一写清单的命令。
4. **首次写盘由 `topics build` 触发**；`new` / `add` / `remove` 默认顺带 build，因此新建
   或改动主题时自动更新。已有 vault 实现后跑一次 `topics build` 补建全部现有主题。
   不把 `list` / `show` 变成写命令（不为首次查询自动补建）。
5. **每人的 vault 根由各自配置决定**：沿用 `HYDROLITAGENT_ROOT` /
   `HYDROLITAGENT_LITERATURE_ROOT`、`configs/paths.toml` 的通用默认 `outputs` 与
   `--vault`；不在代码、文档或测试里写死个人路径。仓库只放通用代码/文档/测试。
6. **隐私边界 = vault 边界**：清单只含 vault 内本来就有的主题元数据，访问控制沿用
   vault 自身权限；不新增中心服务、遥测或网络请求，也不另建本机"私有缓存"。
   仓库根 `.gitignore` 忽略 `/topics/`，防止产物根指回仓库根时个人主题/索引被提交。
7. 若未来出现跨 vault 汇总、上千主题或全文检索需求，只在 `$DSH_HOME` 或仓库
   `.cache/` 建**可重建**缓存，且不存私密内容的权威副本；届时重新评估本 ADR。

## Consequences

**正面**

- 不依赖任何特定机器：位置随 vault 同步/拷贝/共享；多用户、多 vault 天然隔离；
- 纯文本、可 diff、可重建；没有同步盘上的数据库锁/冲突/二进制合并问题；
- 查询入口明确（`list` / `show`），人和 Agent 不必知道 vault 绝对路径也能定位主题；
- 仓库不出现个人主题清单或路径；清单泄露面不超过 vault 本身。

**负面 / 需注意**

- 清单只在 `build` 时更新，未 build 时可能滞后；因此 `list` / `show` 始终以实时扫描为准。
- 手工移动已登记的非默认位置主题后，需修改 `_registry.toml` 或移回默认位置，否则
  `topics list` 会报 `REGISTRY_PATH_MISSING`；不做 `topics move`。
- 共享 vault 的协作者能看到索引（与主题正文同级）；同一共享 vault 内按人隐藏或按人
  覆盖位置不在本次范围（需要用户级 overlay），私密主题应放私有 vault。
- 不新增索引加密、权限改造或本地私有缓存；云盘/磁盘未加密时清单同样未加密。
- 不同 OS/盘符的绝对路径只在运行时输出中出现（人类 `topics list` 首行 `VAULT`，
  以及 `list --json` / `show` 的 `vault` / `path`）；不应把它写回清单或公开粘贴。

## 明确不做

- 数据库、跨 vault 汇总、全局知识库搜索、迁移脚本；
- `topics move/rename`、`--ensure-index`、首次 `list/show` 自动写盘；
- 把默认主题写进 `_registry.toml`（避免同一位置两处事实源）；
- 修改 `themes/`、`reading/`、`cards/`、`HOME.md` 的生成逻辑。

## Revisit triggers

- 主题数量/跨 vault 查询量增长到全量扫描成为瓶颈，或需要全文检索；
- 出现"同一共享 vault 内按人隐藏/覆盖位置"的真实需求（届时评估用户级 overlay，
  而非全局数据库）；
- 需要把位置索引纳入更强的加密/权限模型（届时与 vault 的加密方案一起评估）。
