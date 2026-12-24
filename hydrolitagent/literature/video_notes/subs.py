"""字幕文件 → 与 ``transcript.json`` 同构的分段。

本地视频常常自带字幕：有的话就不必再跑一遍 whisper —— 省几十分钟，而且人工校对
过的字幕通常比 small 模型更准。

编码是实打实的坑：中文字幕 GBK / GB18030 很常见，UTF-8 BOM 也不少见，所以按
``utf-8-sig`` → ``gb18030`` 的顺序试。``.ass`` 暂时不认：样式标签和浮动定位太多，
解析出来的时间轴未必对得上画面，宁可用 ASR。
"""

from __future__ import annotations

import re
from pathlib import Path

_TIMESTAMP = r"(?:(\d{1,2}):)?([0-5]\d):([0-5]\d)[,.](\d{1,3})"
_TIME_LINE = re.compile(rf"{_TIMESTAMP}\s*-->\s*{_TIMESTAMP}(?:\s+.*)?")
# ``<i>`` 之类的富文本标签，以及 B 站字幕里的 ``{\an8}`` 定位指令
_MARKUP = re.compile(r"<[^>]+>|\{[^}]*\}")

SUFFIXES = (".srt", ".vtt")
_ALIASES = ("", ".zh", ".chs", ".zh-CN", ".zh-Hans")

Seg = dict[str, float | str]


def _seconds(hours: str | None, minutes: str, seconds: str, fraction: str) -> float:
    return (
        int(hours or 0) * 3600
        + int(minutes) * 60
        + int(seconds)
        + int(fraction.ljust(3, "0")[:3]) / 1000
    )


def _parse_blocks(text: str, *, rolling: bool = False) -> list[Seg]:
    """Read timing lines after an optional cue identifier, never inside comments."""
    segs: list[Seg] = []
    last_end = -1
    last_line = ""
    text = text.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    for block in re.split(r"\n[ \t]*\n", text):
        lines = block.strip().splitlines()
        if not lines or lines[0].split()[0] in {"NOTE", "STYLE", "REGION", "WEBVTT"}:
            continue
        offset = 0 if "-->" in lines[0] else 1
        if offset + 1 >= len(lines):
            continue
        match = _TIME_LINE.fullmatch(lines[offset].strip())
        if not match:
            continue
        start = round(_seconds(*match.group(1, 2, 3, 4)), 3)
        end = round(_seconds(*match.group(5, 6, 7, 8)), 3)
        body = [_MARKUP.sub("", line).strip() for line in lines[offset + 1 :]]
        body = [line for line in body if line]
        if not body:
            continue
        # YouTube automatic captions carry the previous line in a very
        # short cue and then at the top of the next two-line cue.
        if (
            rolling
            and last_end <= start <= last_end + 0.05
            and body[0] == last_line
            and (len(body) > 1 or end - start <= 0.05)
        ):
            body = body[1:]
        last_end = end
        if body:
            last_line = body[-1]
            segs.append({"start": start, "end": end, "text": " ".join(body)})
    return segs


def parse_srt(text: str) -> list[Seg]:
    return _parse_blocks(text)


def parse_vtt(text: str, *, rolling: bool = False) -> list[Seg]:
    return _parse_blocks(text, rolling=rolling)


def decode(raw: bytes) -> str:
    """``utf-8-sig`` → ``gb18030``；都不行就认输。"""
    for encoding in ("utf-8-sig", "gb18030"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise ValueError("字幕编码认不出来（试过 utf-8 与 gb18030）")


def load(path: Path) -> list[Seg]:
    """读一个字幕文件 → 分段列表。"""
    text = decode(path.read_bytes())
    segs = parse_vtt(text) if path.suffix.lower() == ".vtt" else parse_srt(text)
    if not segs:
        raise ValueError(f"{path} 里没解出任何字幕段")
    return segs


def find_sibling(video: Path) -> Path | None:
    """视频旁边的同名字幕。``.zh`` / ``.chs`` 这类语言后缀也认。"""
    for alias in _ALIASES:
        for suffix in SUFFIXES:
            candidate = video.with_name(f"{video.stem}{alias}{suffix}")
            if candidate.is_file():
                return candidate
    return None
