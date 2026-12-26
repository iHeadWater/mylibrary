"""⑤ 写正文：逐节写，只依据本节素材；最后另写一份口语化「全文整理」。

温度 0.4 —— 这一步要的是「像人写的」，不是「可复现」。同一份逐字稿跑两遍
得到两份措辞不同的正文是正常现象，别拿两次产物做逐字节比对。

写作规则全部在 ``assets/style.md``，代码不藏风格。
"""

from __future__ import annotations

import json
import tempfile
from pathlib import Path

from . import fmt
from .proofread import strip_heading

STYLE_PATH = Path(__file__).with_name("assets") / "style.md"
HEADINGS = {"正文": "body", "全文整理": "spoken"}


def save_checkpoint(path: Path, records: list) -> None:
    """在同一目录写完、关闭后再替换，保留旧版的 JSON 数组格式。"""
    stream = tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=path.parent, suffix=".tmp", delete=False
    )
    tmp = Path(stream.name)
    try:
        with stream:
            json.dump(records, stream, ensure_ascii=False, indent=1)
            stream.write("\n")
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def _read_parts(path: Path, limit: int) -> list[str]:
    if not path.exists():
        return []
    parts = json.loads(path.read_text(encoding="utf-8"))
    if (
        not isinstance(parts, list)
        or len(parts) > limit
        or not all(isinstance(part, str) and part.strip() for part in parts)
    ):
        raise ValueError(f"{path.name} 断点与章节不符")
    return parts


def load_style(path: Path | None = None) -> dict[str, str]:
    """把 ``style.md`` 按 ``## `` 标题拆成 ``{"body":…, "spoken":…}``。"""
    text = (path or STYLE_PATH).read_text(encoding="utf-8")
    parts: dict[str, list[str]] = {}
    current: str | None = None
    for line in text.splitlines():
        if line.startswith("## "):
            current = line[3:].strip()
            parts[current] = []
        elif current is not None:
            parts[current].append(line)
    style = {
        key: "\n".join(parts.get(name, [])).strip()
        for name, key in HEADINGS.items()
    }
    missing = [name for name, key in HEADINGS.items() if not style[key]]
    if missing:
        raise RuntimeError(f"{STYLE_PATH} 缺少小节：{'、'.join(missing)}")
    return style


def write_body(client, sec: dict, blocks: list[dict], meta: dict, style: str) -> str:
    src = "\n".join(
        f"[{n}] {fmt(blocks[n - 1]['start'])} {blocks[n - 1]['text']}"
        for n in range(sec["from"], sec["to"] + 1)
    )
    body = client.ask(
        f"""你在写一篇中文笔记的其中一节。视频是 B 站教学视频《{meta['title']}》。

【这一节要写】
标题：{sec['title']}
对应素材（[段号] 时间 正文）：
{src}

【写作规则】
{style}

直接输出正文。""",
        max_tokens=2400,
        temperature=0.4,
    )
    body = strip_heading(body)
    if not body:
        raise ValueError("模型返回空正文")
    return body


def write_full(
    client, chunk: list[tuple[dict, str]], style: str, *, index: int
) -> str:
    src = "\n\n".join(f"《{s['title']}》\n{b}" for s, b in chunk)
    part = client.ask(
        f"""下面是一期教学视频某几节的成稿正文。请改写成口语化讲解，用于笔记末尾的「全文整理」。

【风格规则】
{style}

【要改写的正文】
{src}

直接输出。""",
        max_tokens=3000,
        temperature=0.6,
    )
    if not part.strip():
        raise ValueError("模型返回空全文整理")
    if not part.startswith("###"):
        part = f"### 第 {index} 部分\n\n" + part
    return part


def group_size(n_sections: int) -> int:
    """每份「全文整理」覆盖几节。达到 8 节时分成最多 5 组。"""
    n_group = 5 if n_sections >= 8 else 3
    return (n_sections + n_group - 1) // n_group


def ensure_bodies(
    work: Path,
    sections: list[dict],
    blocks: list[dict],
    meta: dict,
    client,
    *,
    style: dict[str, str] | None = None,
    log=print,
) -> tuple[list[str], list[str]]:
    """按正文节数和全文整理组数分别续写，每次仅保存已完成的前缀。"""
    style = style or load_style()

    bodies_path = work / "bodies.json"
    bodies = _read_parts(bodies_path, len(sections))
    for sec in sections[len(bodies) :]:
        body = write_body(client, sec, blocks, meta, style["body"])
        bodies.append(body)
        save_checkpoint(bodies_path, bodies)
        log(f"  [{len(bodies)}/{len(sections)}] {sec['title']} → {len(body)} 字")

    full_path = work / "full.json"
    size = group_size(len(sections))
    starts = range(0, len(sections), size)
    full_parts = _read_parts(full_path, len(starts))
    for start in starts[len(full_parts) :]:
        chunk = list(zip(sections[start : start + size], bodies[start : start + size]))
        part = write_full(client, chunk, style["spoken"], index=len(full_parts) + 1)
        full_parts.append(part)
        save_checkpoint(full_path, full_parts)
        log(f"  全文整理 [{len(full_parts)}] → {len(part)} 字")
    return bodies, full_parts
