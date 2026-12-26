# 科研品味训练

如果一种神经模型的平均误差更小，值得专门生成训练数据来替代数值求解器吗？先想好要测什么、在什么条件下作决定，再看作者做了哪些实验。每轮只练一个判断。

## 开始一轮 {#start}

在仓库根目录打开编码助手，告诉它：

> 按 research-taste 带我练一题。先给背景和问题，等我回答后再讲论文里的证据。

如果助手没有发现指引，请它先读 [skills/research-taste/SKILL.md](https://github.com/iHeadWater/mylibrary/blob/main/skills/research-taste/SKILL.md)。也可以直接在终端查看首题。

```bash
uv run hydrolitagent taste start
```

默认是已核对公开全文的正式课 `case-002`。想先看演示，用 `uv run hydrolitagent taste start --case case-001`。内置课无需 Zotero、主题库或模型密钥，题目和证据随 Python 包分发。

![内置正式课的背景和首题](../assets/screenshots/features/18-research-taste-terminal.png){width=820}

## 从首题到迁移题 {#practice}

1. 先说明你的选择和理由。卡住时可以要一个提示，想先看解法也可以跳过。
2. 助手给出原文位置、实测结果和一个小算例。对照自己的判据，看看还缺哪项测量，哪些条件会让结论改变。
3. 说「继续」，在换了条件的情境里再试一次。论文实测与教学假设会分开标明。
4. 想复习时，请助手给一张复习单，下一次对话带回来。复习单只记公开案例、判断维度、完成情况和题号。

有自己的未公开想法时，说「我有想法了，先别问我细节」。按授课指引，助手会停止本轮，不追问，也不把想法写入复习单。

### 自己用命令查看材料

`start` 和 `step` 返回 `view`（本轮材料）和 `state`（下一步要用的状态）。每次只传上一次返回的 **`state` 对象**。例如，想查看首题提示时，运行下列命令，向标准输入提供这份 JSON 并结束输入。

```bash
uv run hydrolitagent taste step --state - --event hint
```

| 所在阶段 | 事件 |
|---|---|
| 首题或迁移题 | `hint` 看提示，`answered` 回答后看依据，`skip` 跳过本题 |
| 已看到首题解释 | `next` 进入迁移题 |
| 本轮尚未结束 | `stop` 结束练习。CLI 也接受 `private`，两者都返回 `state=null` |

CLI 只推进阶段和展示材料，不接收自然语言回答，也不会给回答自动打分。解释与反馈在对话中完成。结束后无需保存 `state`。

## 从主题里找备课候选 {#sources}

`start` 和 `step` 不访问个人库。只有备课时才需要 `sources`。先核对[主题库位置](topics.md#vault)，再把下面的主题标识换成已有主题。

```bash
uv run hydrolitagent topics config show --json
uv run hydrolitagent taste sources --topic cs-conference-papers
```

`sources` 只读主题登记的卡片引用，返回 `candidates` 中的条目键和卡片类型，另列 `warnings`。它不读取卡片正文。指定其他库时，两条命令都加同一个 `--vault "<库根>"`。

候选还要逐一核对公开全文中的原文位置、数据和适用条件。备好课包后用 `uv run hydrolitagent taste validate --file lesson.json` 检查结构。证据是否充分仍需人工判断。`start --case` 只接受内置案例编号。

Windows 上若遇到 `Failed to canonicalize script path`，依赖装好后可改用 `uv run --no-sync python -c "from hydrolitagent.cli import main; main()" taste start`。

[回到功能手册](features.md#research-taste) · [主题与素材](topics.md)
