# 使用指南

假设你想弄清楚一个问题，**山洪预警到底能提前多久？** 你手里有两篇论文、一段课程视频和一份业务报告。几个月后再读一篇新论文，你还希望记得上次为什么没有直接比较它们的结论。

下面用这个例子说明怎样建立自己的专业上下文。第一次使用先看[安装与配置](../getting-started/installation.md)和[5 分钟上手](../getting-started/quickstart.md)。要查具体命令、截图或产物位置，可以直接翻[功能手册](features.md)。

## 建立你的主题知识库 {#research}

先[选择主题库](topics.md#vault)，查找是否已有“山洪预警”主题。找到了就沿用，没找到再新建。打开主题后，先分清两页。

| 页面 | 谁来维护 | 放什么 |
|---|---|---|
| 学习路线 `index.md` | 你来写 | 要解决的问题、阅读顺序、阶段判断和疑问 |
| 素材索引 | mylibrary 自动生成 | 论文主题页、视频笔记、本地资料和链接的入口 |

可以先在学习路线里写一句话。

> 读每份资料时，记下预警从哪个时刻开始算，终点是水位超警还是洪峰到达。

即使手头只有一份讲义，也可以[把它加入主题](topics.md)。下面是另一个主题的素材索引示例，展示了不同来源在 Obsidian 里的排列方式。

![AI Scientist 主题素材索引](../assets/screenshots/topics-index-ai-scientist.png){width=520}

## 积累多源研究资料 {#collect}

### 论文与报告

按 DOI、arXiv 编号、标题、OpenReview 链接或本地 PDF [把论文加入 Zotero](paper-pipeline.md)。已有论文可以通过 [Zotero MCP](mcp-tools.md) 找到条目、批注和可读的全文。自己的报告和讲义可直接作为[主题材料](topics.md)保存。

![Zotero 条目下的 linked_file 附件](../assets/screenshots/zotero-ingest.webp){width=820}

- [核验会议论文](paper-pipeline.md#conference) · [PDF 下载与出版商处理](download-pdf.md) · [Zotero 附件同步](zotero-sync.md)

### 视频、访谈与网页 {#video}

课程里如果有一张解释预警时间的图，可以先生成[课程笔记](video-notes.md)，核对截图和时间点后再[导入](video-notes.md#import)。也可以按内容选择[访谈或精读模式](video-notes.md#modes)，逐个话题回顾对话或只听重点片段。把笔记导入主题所在的库时，可在预演确认后直接指定已有主题并立即核对索引；也可以先独立导入，再用 `topics add` 关联到主题。保留本机播放器文件后，可从笔记或索引打开交互式视频笔记。

![本地视频配合字幕生成的图文笔记](../assets/screenshots/features/10-video-notes.png){width=820}

遇到业务部门发布的预警标准，可以[保存网页摘录和自己的解读](mobile-capture.md)，也可以只登记原始链接。已有笔记、代码仓库和数据集页面都可以从[素材索引](topics.md)找到。

## 把资料转化为专业知识 {#evidence}

先做[文献卡](cards/index.md)，找出两篇论文各自如何定义预警提前量。带页码的引文方便回查。快读卡适合初筛，需要引用时再核对全文。代码校验检查引文、位置和覆盖率，结论是否成立仍要你自己判断。

![文献卡正文中的内嵌图](../assets/screenshots/card-inline-figure.png){width=820}

- [单篇论文输入](cards/paper-input.md) · [主体卡草稿](cards/subject-card-draft.md) · [校验规则](cards/subject-card-validation.md) · [两阶段制卡与自查](cards/run-and-doctor.md)

### 个人主题、候选主题和科研综合有什么关系？ {#themes}

| 入口 | 适合做什么 | 怎样用在自己的主题里 |
|---|---|---|
| [个人主题库](topics.md) | 长期跟踪一个问题，收集各种材料 | 在学习路线中写下判断和依据 |
| [论文候选主题池](cards/unified-theme-pool.md) | 从多张文献卡中发现共同问题，追踪证据变化 | 同一库里用 `mapping.toml` 的 `themes` 关联[主题阅读页](cards/reading-in-obsidian.md)，或引用单篇卡片 |
| [科研证据卡与人工主题综合](features.md#research-workflow) | 区分原文事实、作者解释和个人判断，人工筛选后形成专题卷宗 | 把选定的卷宗或结论加回个人主题，保留出处和适用条件 |

三者可以独立使用。候选主题不会自动变成你的个人主题。文献产物根和主题库可以分开设置，关联前先检查阅读页是否在同一库内。

![候选主题阅读页](../assets/screenshots/theme-page.png){width=820}

如果一篇论文算到水位超警，另一篇算到洪峰到达，可以在学习路线里记下“这两个提前量的终点不同，暂时不能直接比较”，附上对应页码，并写下下次需要核对的条件。

## 让 AI 使用你的专业 Context {#services}

接入 [Windows 本机只读服务](library-service.md#windows)后，换一个助手或开启新对话，也可以从同一份学习路线开始。

> 找到“山洪预警”主题，读我的学习路线和素材清单。我上次为什么没直接比较两篇论文？列出我还没核对的条件。只看到标题的资料，请注明尚未读到正文。

| 想交给助手的任务 | 选择的服务 | 能读到或处理什么 |
|---|---|---|
| 了解之前的研究进度 | [Windows 本机主题查询](library-service.md#windows) | 列表、搜索、素材清单和学习路线。无法通过这四个工具读取资料正文 |
| 核对论文里的原话 | [Zotero MCP](mcp-tools.md) | 条目、附件、批注和已索引的全文，只读 |
| 阅读网页或视频笔记 | [共享主题库](library-service.md#docker) | 默认只读主题，另授 `notes.read` 后可读取支持的笔记正文 |
| 生成视频笔记草稿 | [视频 MCP](video-service.md#mcp) | 下载或提交图文任务，取回文稿和图片，服务本身不写库 |
| 把新材料写入共享库或申请计算 | [共享归档与 Worker](library-archive.md#worker-jobs) | 按权限预览变更、申请计算和归档，各阶段分别审批 |

## 基于知识库开展研究与创作 {#publish}

下一次组会可以从“哪些研究的预警提前量可以比较”讲起。先按需要选择材料和工具。

- **拓展研究**。用[学者与机构统计](scholars/index.md)查找研究团队，用[科研判断练习](research-taste.md)练习设计关键实验，或用[实验性知识图谱](features.md#graph)探索文献之间的联系。内置练习可独立使用。
- **写作与分享**。从 Zotero 选取论文做[周度综述](features.md#weekly-review)，再按需[整理公众号草稿和配图](features.md#wechat)。
- **讲解与发布**。把单篇论文做成[动画课](paper-video.md)，或将已有音频[制作成 B 站视频](features.md#bilibili)。更多流程见[文献深度处理](literature.md)。

![每周文献综述](../assets/screenshots/weekly-review.png){width=820}

![论文动画课成片示例](../assets/showcase/drlim.jpg){width=820}

各工具分别保存产物。组会后，挑出值得保留的对比表和讲稿，[加入原主题](topics.md)，再在学习路线里补上这次的结论和下一步要验证的问题。

## 部署、共享与运行维护 {#tools}

- **本机使用**。先做[运行与模型自查](features.md#runtime-checks)。制卡相关问题见[运行维护](cards/runtime-maintenance.md)和[公共模板](cards/templates.md)。
- **多客户端共享**。按需[部署共享服务](library-service.md#docker)、[分配客户端权限](library-mcp.md)或[部署独立视频服务](video-service.md)。写入和计算需单独启用并由本人批准。
- **更新旧部署**。先看[迁移与回退](library-archive.md#migration)。手机端仍待宿主接入，当前范围见[v0.2.0 版本说明](../releases/v0.2.0.md)。
