"""Add local playback without requiring an application server or external scripts."""

from __future__ import annotations

from html import escape
import json
import os
from pathlib import Path
import re
from urllib.parse import quote

from . import online


def stamp(t):
    hours, rest = divmod(int(t), 3600)
    return f"{hours:02}:{rest//60:02}:{rest%60:02}"


def cue(meta, t):
    second = int(t)
    href = (
        f"#t={second}" if meta.get("source") == "file" else online.watch_url(meta["id"], second)
    )
    return f"[{stamp(second)}]({href})"


def enhance(rendered, video, work, meta, mode, sections, seconds, clips):
    try:
        src = quote(Path(os.path.relpath(video, work)).as_posix(), safe="/")
    except ValueError:  # separate Windows drives
        src = Path(video).resolve().as_uri()

    def link(match):
        return f'<a class="cue" data-second="{match[2]}" href="{match[1]}">{match[3]}</a>'

    body = rendered.split("<main>", 1)[1].split("</main>", 1)[0]
    body = re.sub(
        r'<a href="([^"]*?(?:[?#&]|&amp;)t=(\d+)s?)">(\d+:\d\d(?::\d\d)?)</a>',
        link,
        body,
    )
    # Number chapter headings only. An optional listening guide comes first.
    anchors = iter(range(len(sections)))
    body = re.sub(
        r"<h2>(?=[一二三四五六七八九十〇零\d]+、)",
        lambda _: f'<h2 id="chapter-{next(anchors, -1)}">',
        body,
    )
    nav = "".join(
        f'<a href="#chapter-{i}" data-start="{t}"><time>{stamp(t)}</time>'
        f'<span>{escape(s["title"])}</span></a>'
        for i, (t, s) in enumerate(zip(seconds, sections))
    )
    name = {"lecture": "课程", "podcast": "访谈", "brief": "精读"}[mode]
    title = escape(str(meta["title"]))
    source = ""
    if meta.get("source") != "file":
        source = f'<a href="{escape(online.watch_url(meta["id"]))}" target="_blank" rel="noreferrer">原片 ↗</a>'
    playlist = ""
    if clips:
        length = sum(float(c["end"]) - float(c["start"]) for c in clips)
        playlist = (
            f'<button id="listen" aria-pressed="false">▶　连续精听 · {stamp(length)}</button>'
        )
    payload = escape(json.dumps(clips, ensure_ascii=False), quote=True)
    cover = re.search(r'<figure><img src="(images/f[0-9]+\.jpg)"', body)
    poster = f' poster="{cover[1]}"' if cover and (work / cover[1]).is_file() else ""
    template = (Path(__file__).with_name("assets") / "player.html").read_text(encoding="utf8")
    values = dict(
        title=title,
        nav=nav,
        source=source,
        mode=name,
        payload=payload,
        playlist=playlist,
        poster=poster,
        src=escape(src, quote=True),
        body=body,
        duration=stamp(round(meta["duration"])),
    )
    return re.sub(r"@@(\w+)@@", lambda m: values[m[1]], template)
