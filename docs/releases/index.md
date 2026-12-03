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
| **v0.1.5** | 2026-12-01 | 主题池审计与孤儿归档、论文动画课、补 PDF 流程固化、制卡图注与中文双栏重建 | [本站说明](v0.1.5.md) · [Release](https://github.com/iHeadWater/mylibrary/releases/tag/v0.1.5) |
| v0.1.4 | 2026-11-04 | 阅读层转义、表题在下的表格抽取、主题来源取舍、提示词 v9 | [Release](https://github.com/iHeadWater/mylibrary/releases/tag/v0.1.4) |
| v0.1.3 | 2026-11-04 | 阅读层自动刷新与完整性校验、主题精读版式与接地容错 | [Release](https://github.com/iHeadWater/mylibrary/releases/tag/v0.1.3) |
| v0.1.2 | 2026-11-03 | 贡献指南的发布章节改为 hatch-vcs 流程 | [Release](https://github.com/iHeadWater/mylibrary/releases/tag/v0.1.2) |
| v0.1.1 | 2026-11-03 | 统一产物根 `HYDROLITAGENT_ROOT`、阅读页改人读的作者年份、DeepSeek 默认值修复 | [Release](https://github.com/iHeadWater/mylibrary/releases/tag/v0.1.1) |
| v0.1.0 | 2026-10-28 | 文献卡平台解耦（PDF→Markdown 优先、agent 无关、跨平台）、中文期刊 CNKI DOI 下载入库 | [Release](https://github.com/iHeadWater/mylibrary/releases/tag/v0.1.0) |
| v0.0.3 | 2026-10-26 | 学者与机构论文统计（OpenAlex） | [Release](https://github.com/iHeadWater/mylibrary/releases/tag/v0.0.3) |
| v0.0.2 | 2026-10-19 | 下载兜底（science.org / SPA）、Zotero 增量索引、版本随 tag 自动发布 | [Release](https://github.com/iHeadWater/mylibrary/releases/tag/v0.0.2) |
| v0.0.1 | 2026-10-12 | 首次源码发布 | [本站说明](v0.0.1.md) · [Release](https://github.com/iHeadWater/mylibrary/releases/tag/v0.0.1) |

## 未发布

`main` 上 v0.1.5 之后的改动尚未打 tag，包括：

- **主题素材索引**（`hydrolitagent topics build`）：人工主题映射 → 跨媒介素材索引，
  见[主题素材索引](../user-guide/topics.md)
- **视频笔记文档**：B 站 / 本地音视频 → 中文笔记，见[视频笔记](../user-guide/video-notes.md)
- **环境排障与 `paths --check`**：产物目录可写性自查与 Windows 沙箱诊断，
  见[环境排障](../getting-started/troubleshooting.md)
- **文档对齐**：index 与 README 同构，效果展示按流程顺序补全

发版流程见[贡献指南](../development/contributing.md)。