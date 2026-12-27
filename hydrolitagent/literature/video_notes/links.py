"""A local Obsidian link to a player kept beside its video and stills."""

from pathlib import Path
import re
from urllib.parse import unquote

LABEL = "▶ 打开交互式视频笔记"
_FRONT = re.compile(r"\A\ufeff?---\r?\n.*?\r?\n---[ \t]*\r?\n(?:[ \t]*\r?\n)*", re.S)
_LINK = re.compile(r"\[" + re.escape(LABEL) + r"\]\(<(file:///[^\s<>]+)>\)(?=\r?\n|$)")
_LOCAL = re.compile(
    r"file:///(?!/)(?:[a-zA-Z]:/)?(?:[a-zA-Z0-9_~./-]|%[a-fA-F0-9]{2})*note\.html"
)


def _valid(uri):
    if not _LOCAL.fullmatch(uri) or not uri.endswith("/note.html"):
        return False
    path = unquote(uri[8:])
    return (
        not path.startswith(("/", "\\"))
        and "\\" not in path
        and ".." not in path.split("/")
        and path.isprintable()
    )


def player_uri(work: Path) -> str | None:
    """Only advertise a regular, interactive player at a local path."""
    page = work / "note.html"
    if page.is_symlink() or not page.is_file():
        return None
    uri = page.resolve().as_uri()
    if not _valid(uri):
        return None
    with page.open("rb") as stream:
        if not re.search(rb"<video(?:\s|>)", stream.read(65536), re.I):
            return None
    return uri


def _entry(text):
    front = _FRONT.match(text)
    return front.end() if front else 0


def read_link(text: str) -> str | None:
    """Parse only our first-line marker. Never probe a path read from a vault."""
    match = _LINK.match(text, _entry(text))
    if match and _valid(match[1]):
        return match[1]
    return None


def markdown(uri: str) -> str:
    if not _valid(uri):
        raise ValueError("无效的本机播放器地址")
    return f"[{LABEL}](<{uri}>)"


def attach(text: str, uri: str) -> str:
    pos = _entry(text)
    match = _LINK.match(text, pos)
    if match:
        return text[:pos] + markdown(uri) + text[match.end() :]
    newline = "\r\n" if "\r\n" in text else "\n"
    return text[:pos] + markdown(uri) + newline * 2 + text[pos:]


def detach(text: str) -> str:
    """Remove only a recognized first-line player marker; keep other Markdown."""
    pos = _entry(text)
    match = _LINK.match(text, pos)
    if not match or not _valid(match[1]):
        return text
    newline = "\r\n" if "\r\n" in text else "\n"
    rest = text[match.end() :]
    if rest.startswith(newline * 2):
        rest = rest[len(newline) * 2 :]
    elif rest.startswith(newline):
        rest = rest[len(newline) :]
    return text[:pos] + rest
