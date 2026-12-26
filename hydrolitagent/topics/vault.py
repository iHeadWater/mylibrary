"""Machine-local topic preferences. Never change the literature or graph roots."""
from __future__ import annotations

import json
import os
import sys
from dataclasses import dataclass
from pathlib import Path

from hydrolitagent import _config as cfg

from .config import TopicsError, is_redirected
from .publish import atomic_write_text

ENV = "HYDROLITAGENT_TOPICS_VAULT"


def preference() -> Path:
    return Path.home() / ".config" / "hydrolitagent" / "topics.json"


def candidates() -> list[Path]:
    """Read only Obsidian's local registry. Never crawl cloud drives."""
    home = Path.home()
    if sys.platform == "darwin":
        base = home / "Library/Application Support"
    elif os.name == "nt":
        base = Path(os.environ.get("APPDATA", home / "AppData/Roaming"))
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME", home / ".config"))
    try:
        data = json.loads((base / "obsidian/obsidian.json").read_text(encoding="utf-8"))
        return sorted({Path(v["path"]) for v in data["vaults"].values()
                       if Path(v["path"]).is_absolute() and (Path(v["path"]) / ".obsidian").is_dir()})
    except (OSError, ValueError, TypeError, AttributeError, KeyError):
        return []


def problem(root: Path, obsidian: bool = False) -> str | None:
    try:
        return _check_folders(root, obsidian)
    except (OSError, RuntimeError):
        return "VAULT_OFFLINE"


def _check_folders(root: Path, obsidian: bool) -> str | None:
    if root != root.resolve():
        return "VAULT_REDIRECTED"
    if not root.is_dir():
        return "VAULT_NOT_FOUND"
    if obsidian and not (root / ".obsidian").is_dir():
        return "VAULT_OFFLINE"
    for folder in (root, root / "topics", root / "topics/_generated"):
        if folder != root and is_redirected(folder):
            return "GENERATED_DIR_REDIRECTED" if folder.name == "_generated" else "TOPIC_DIR_REDIRECTED"
        if folder != root and not folder.exists():
            continue
        if not folder.is_dir():
            return "GENERATED_DIR_INVALID" if folder.name == "_generated" else "VAULT_INVALID"
        if not os.access(folder, os.R_OK | os.W_OK | os.X_OK):
            return "VAULT_NOT_WRITABLE"
        # A disconnected file provider can still return cached stat information.
        try:
            with os.scandir(folder) as entries:
                next(entries, None)
        except OSError:
            return "VAULT_OFFLINE"
    return None


@dataclass(frozen=True)
class Choice:
    root: Path
    source: str
    obsidian: bool = False

    @property
    def confirmed(self):
        return self.source != "fallback"

    def status(self):
        issue = problem(self.root, self.obsidian)
        return dict(vault=str(self.root), source=self.source, confirmed=self.confirmed,
                    available=issue is None, issue=issue)

    def require(self, *, writing: bool = True):
        issue = problem(self.root, self.obsidian)
        if not writing and issue == "VAULT_NOT_WRITABLE":
            return
        if issue:
            raise TopicsError(issue, f"主题库不可用，请检查挂载和权限或重新选择：{self.root}")


def absolute(raw: str, *, base: Path | None = None) -> Path:
    if not raw.strip() or "\x00" in raw:
        raise TopicsError("VAULT_INVALID", "目录不能为空")
    try:
        path = Path(raw).expanduser()
        return (base / path if base else path).resolve()
    except (RuntimeError, ValueError) as exc:
        raise TopicsError("VAULT_INVALID", f"无法解析目录：{raw}") from exc


def local_outputs() -> Path:
    root = cfg.DEFAULT_LITERATURE_ROOT
    if is_redirected(root):
        raise TopicsError("VAULT_REDIRECTED", "outputs 是链接，请明确输入实际目录")
    if not root.exists():
        if preference().exists():
            raise TopicsError("VAULT_NOT_FOUND", "已有偏好，不能自动重建缺失的 outputs")
        root.mkdir()
    return root


def remember(root: Path, *, obsidian: bool = False) -> Choice:
    choice = Choice(root, "saved", obsidian or (root / ".obsidian").is_dir())
    choice.require()
    atomic_write_text(preference(), json.dumps(
        {"vault": str(root), "obsidian": choice.obsidian}, ensure_ascii=False
    ) + "\n")
    return choice


def saved_choice() -> Choice | None:
    """Read the saved topic root without following or normalizing the selected path."""
    try:
        text = preference().read_bytes()
    except FileNotFoundError:
        return None
    try:
        data = json.loads(text)
        path = data["vault"]
        if not isinstance(path, str) or not Path(path).is_absolute() or "\x00" in path:
            raise ValueError
        return Choice(Path(path), "saved", bool(data.get("obsidian")))
    except (ValueError, TypeError, KeyError) as exc:
        raise TopicsError("VAULT_CONFIG_INVALID", f"请重新设置 {preference()}") from exc


def resolve(raw, literature_root) -> Choice:
    if raw is not None:
        return Choice(absolute(raw), "argument")
    dotenv = cfg.read_dotenv_values()
    if ENV in os.environ or ENV in dotenv:
        value = os.environ.get(ENV, dotenv.get(ENV, ""))
        return Choice(absolute(value, base=cfg.PROJECT_ROOT), ENV)
    saved = saved_choice()
    if saved is not None:
        return saved
    try:
        root = literature_root()
    except (RuntimeError, ValueError) as exc:
        raise TopicsError("VAULT_CONFIG_INVALID", str(exc)) from exc
    for key in (cfg.LITERATURE_ROOT_ENV, cfg.ROOT_ENV):
        if os.environ.get(key) or dotenv.get(key):
            return Choice(absolute(str(root)), key)
    path = absolute(str(root))
    fallback = absolute(str(cfg.DEFAULT_LITERATURE_ROOT))
    return Choice(path, "fallback" if path == fallback else "literature_config")


def select(args, default: Choice) -> Choice:
    if args.json or args.quiet or not sys.stdin.isatty() or not sys.stderr.isatty():
        raise TopicsError("VAULT_SELECTION_REQUIRED",
                          "请用 topics config set-vault 保存目录，或本次传 --vault")
    options = [default.root, *candidates()]
    print("首次写入，请选择要记住的主题库根目录", file=sys.stderr)
    for number, path in enumerate(options, 1):
        print(f"{number}. {path}", file=sys.stderr)
    print("输入编号或自定义目录，回车取消：", end="", file=sys.stderr, flush=True)
    try:
        answer = input().strip()
    except (EOFError, KeyboardInterrupt):
        answer = ""
    if not answer:
        raise TopicsError("VAULT_CANCELLED", "已取消，未写入")
    if not answer.isdecimal():
        return remember(absolute(answer))
    if len(answer) > 8 or not 1 <= int(answer) <= len(options):
        raise TopicsError("VAULT_INVALID", "无效编号")
    if int(answer) == 1:
        return remember(local_outputs())
    return remember(absolute(str(options[int(answer) - 1])), obsidian=True)
