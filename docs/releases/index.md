# 版本说明

版本号来自 **git tag**（`hatch-vcs`）：打了 `vX.Y.Z` 并通过 Release checks 后自动发布，
`pyproject.toml` 不手写版本号。查当前解析结果：

```bash
uv run python -c "from importlib.metadata import version; print(version('hydrolitagent'))"
```

带 `.devN` 后缀表示当前 checkout 在某个 tag **之后**还有 N 个提交，尚未发版。

每个版本的完整改动清单以 **GitHub Release** 为准（自动汇总该区间的 PR）；本站只为
里程碑版本写详细说明。

## 全部版本

| 版本 | 日期 | 主要变化 | 详情 |
|---|---|---|---|
| **v0.2.0** | 2026-12-26 | 三种视频笔记与本机回看、个人主题库、共享 MCP 与审批迁移、科研品味训练、会议论文核验 | [本站说明](v0.2.0.md) · [Release](https://github.com/iHeadWater/mylibrary/releases/tag/v0.2.0) |
| **v0.1.7** | 2026-12-18 | OpenReview 会议论文、扫描件 OCR、主题新建与位置查询、轻量快读卡、云端 ASR、下载与主题流水线改进 | [本站说明](v0.1.7.md) · [Release](https://github.com/iHeadWater/mylibrary/releases/tag/v0.1.7) |
| v0.1.6 | 2026-12-03 | 主题素材索引、产物可写性自查 `paths --check`、视频笔记文档、index/README 对齐与效果展示补全 | [本站说明](v0.1.6.md) · [Release](https://github.com/iHeadWater/mylibrary/releases/tag/v0.1.6) |
| v0.1.5 | 2026-12-01 | 主题池审计与孤儿归档、论文动画课、补 PDF 流程固化、制卡图注与中文双栏重建 | [本站说明](v0.1.5.md) · [Release](https://github.com/iHeadWater/mylibrary/releases/tag/v0.1.5) |
| v0.1.4 | 2026-11-04 | 阅读层转义、表题在下的表格抽取、主题来源取舍、提示词 v9 | [Release](https://github.com/iHeadWater/mylibrary/releases/tag/v0.1.4) |
| v0.1.3 | 2026-11-04 | 阅读层自动刷新与完整性校验、主题精读版式与接地容错 | [Release](https://github.com/iHeadWater/mylibrary/releases/tag/v0.1.3) |
| v0.1.2 | 2026-11-03 | 贡献指南的发布章节改为 hatch-vcs 流程 | [Release](https://github.com/iHeadWater/mylibrary/releases/tag/v0.1.2) |
| v0.1.1 | 2026-11-03 | 统一产物根 `HYDROLITAGENT_ROOT`、阅读页改人读的作者年份、DeepSeek 默认值修复 | [Release](https://github.com/iHeadWater/mylibrary/releases/tag/v0.1.1) |
| v0.1.0 | 2026-10-28 | 文献卡平台解耦（PDF→Markdown 优先、agent 无关、跨平台）、中文期刊 CNKI DOI 下载入库 | [Release](https://github.com/iHeadWater/mylibrary/releases/tag/v0.1.0) |
| v0.0.3 | 2026-10-26 | 学者与机构论文统计（OpenAlex） | [Release](https://github.com/iHeadWater/mylibrary/releases/tag/v0.0.3) |
| v0.0.2 | 2026-10-19 | 下载兜底（science.org / SPA）、Zotero 增量索引、版本随 tag 自动发布 | [Release](https://github.com/iHeadWater/mylibrary/releases/tag/v0.0.2) |
| v0.0.1 | 2026-10-12 | 首次源码发布 | [本站说明](v0.0.1.md) · [Release](https://github.com/iHeadWater/mylibrary/releases/tag/v0.0.1) |

## 未发布

下一版的进展见[未发布变更](unreleased.md)。旧共享库升级请先看 [v0.2.0 版本说明](v0.2.0.md)。

发版流程见[贡献指南](../development/contributing.md)。
