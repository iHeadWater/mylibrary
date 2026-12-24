"""Single-file installer and zipapp entry point for MyOpenClaw's Daoyuan profile.

Run the verified script with Python 3.12+ -I -S in a Feishu DM. Only the
installer fetches data. The installed zipapp runs entirely from its own files.
"""

import hashlib
import io
import json
import os
import re
import subprocess
import sys
import tempfile
from contextlib import redirect_stdout
from pathlib import Path
from zipfile import BadZipFile, ZipFile, ZipInfo

REVISION = "028fb7c4152013048f4bebd59af356a90cdf63bd"
URL = f"https://codeload.github.com/iHeadWater/mylibrary/zip/{REVISION}"
PREFIX = f"mylibrary-{REVISION}/"
SKILL = "integrations/daoyuan/mylibrary-capture/SKILL.md"
MEMBERS = (
    "LICENSE",
    SKILL,
    "hydrolitagent/__init__.py",
    "hydrolitagent/_config.py",
    *(
        f"hydrolitagent/capture/{name}.py"
        for name in ("__init__", "archive", "cli", "delivery", "session", "source")
    ),
    *(
        f"hydrolitagent/topics/{name}.py"
        for name in (
            "__init__",
            "catalog",
            "cli",
            "config",
            "publish",
            "render",
            "scan",
            "search",
            "vault",
        )
    ),
)
# Hash uncompressed, allowlisted contents. GitHub may recompress a source ZIP.
EXPECTED = "da02326640ab8a57a60796ec8f3def382a8bd051fe8ac7ffa312baedb170c375"
LIMIT = 12 * 1024 * 1024


def download():
    from urllib.request import urlopen

    with urlopen(URL, timeout=30) as response:
        data = response.read(LIMIT + 1)
    if len(data) > LIMIT:
        stop("DOWNLOAD_TOO_LARGE")
    return data


def read_sources(data):
    with ZipFile(io.BytesIO(data)) as archive:
        files = {}
        for name in MEMBERS:
            with archive.open(PREFIX + name) as stream:
                content = stream.read(256 * 1024 + 1)
                if len(content) > 256 * 1024:
                    stop("SOURCE_TOO_LARGE")
                files[name] = content
        return files


def digest(files):
    hashes = {
        name: hashlib.sha256(content).hexdigest() for name, content in files.items()
    }
    return hashlib.sha256(json.dumps(hashes, sort_keys=True).encode()).hexdigest()


def build(data, target, expected):
    files = read_sources(data)
    if digest(files) != expected:
        stop("SOURCE_MISMATCH")
    skill = (
        files.pop(SKILL)
        .decode()
        .replace("name: mylibrary-capture", "name: mylibrary-phone")
    )
    skill = skill.replace(
        "PYTHONPATH=/opt/mylibrary-mobile /opt/hermes/.venv/bin/hydrolitagent",
        '/opt/hermes/.venv/bin/python3 -I -S "$HERMES_HOME/mylibrary-phone-test/app.zip"',
    )
    files["SKILL.md"] = (
        skill.split("仅当主人要求同步")[0]
        + "仅供本机独立试用库。同步关闭，不操作 Drive 或 Zotero。\n"
    ).encode()
    files["__main__.py"] = Path(__file__).read_bytes()
    # Store uncompressed with fixed metadata so a repeated install compares byte-for-byte.
    with ZipFile(target, "x") as app:
        for name, content in files.items():
            app.writestr(ZipInfo(name), content)


def install():
    context()
    if sys.argv[1:] != ["install"]:
        stop("EXPECTED_INSTALL")
    with tempfile.TemporaryDirectory() as tmp:
        target = Path(tmp) / "MyLibrary-Phone.zip"
        build(download(), target, EXPECTED)
        return subprocess.call([sys.executable, "-I", "-S", str(target), "install"])


def stop(code):
    print(json.dumps(dict(ok=False, error=code)))
    raise SystemExit(2)


# Kept self-contained for single-file, isolated (-I -S) execution.
PROFILE_HOME = "/opt/data/profiles/daoyuan"


def daoyuan_profile():
    profiles = (
        os.getenv("HERMES_PROFILE", ""),
        os.getenv("HERMES_SESSION_PROFILE", ""),
    )
    return "daoyuan" in profiles and all(p in ("", "daoyuan") for p in profiles)


def profile_owner():
    """Use only the routed profile's single literal allowlist entry. Never load dotenv."""
    import stat

    home = Path(PROFILE_HOME)
    if (
        os.getenv("HERMES_SESSION_PROFILE") != "daoyuan"
        or os.getenv("HERMES_HOME") != PROFILE_HOME
    ):
        return None
    try:
        if home.resolve() != home:
            return None
        path = home / ".env"
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            return None
        flags = getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        with open(path, "rb", opener=lambda p, f: os.open(p, f | flags)) as stream:
            if not os.path.samestat(info, os.fstat(stream.fileno())):
                return None
            data = stream.read(65537)
        text = data.decode("utf-8-sig").replace("\r\n", "\n")
    except (OSError, RuntimeError, UnicodeError):
        return None
    # Hermes splits Unicode lines. Reject unusual boundaries so assignments
    # cannot be hidden in a comment or another variable.
    if len(data) > 65536 or re.search(r"[\x00\v\f\r\x1c-\x1e\x85\u2028\u2029]", text):
        return None

    user = None
    for line in text.split("\n"):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].lstrip()
        key, sep, value = line.partition("=")
        key, value = key.strip(), value.strip()
        if not sep or not re.fullmatch(r"[A-Za-z_][A-Za-z_0-9]*", key):
            return None
        # Accept simple literals only. Never expand variables or interpret
        # a line inside a multiline string as an allowlist.
        if value.startswith(("'", '"')):
            if (
                len(value) < 2
                or value[-1] != value[0]
                or value[0] in value[1:-1]
                or "\\" in value
            ):
                return None
            value = value[1:-1]
        if key == "HYDROLITAGENT_CAPTURE_OWNER":
            return None
        if key == "FEISHU_ALLOWED_USERS":
            if user is not None or not re.fullmatch(r"[A-Za-z0-9_-]+", value):
                return None
            user = value
    if user and os.getenv("FEISHU_ALLOWED_USERS", user) == user:
        return "feishu:" + user
    return None


def context(*, prepare_capture=False):
    e = os.environ
    home = Path(e.get("HERMES_HOME", ""))
    if (
        not home.is_absolute()
        or not home.is_dir()
        or home != home.resolve()
        or home.parts[-3:] != ("data", "profiles", "daoyuan")
        or not daoyuan_profile()
    ):
        stop("DAOYUAN_REQUIRED")
    if (
        e.get("HERMES_SESSION_PLATFORM") != "feishu"
        or e.get("HERMES_SESSION_CHAT_TYPE") != "dm"
        or not all(
            e.get("HERMES_SESSION_" + k) for k in ("USER_ID", "MESSAGE_ID", "CHAT_ID")
        )
    ):
        stop("FEISHU_DM_REQUIRED")
    owner = e.get("HYDROLITAGENT_CAPTURE_OWNER")
    if owner is None:
        owner = profile_owner()
    if not owner or owner == "feishu:":
        stop("OWNER_NOT_CONFIGURED")
    if not re.fullmatch(r"feishu:[A-Za-z0-9_-]+", owner):
        stop("OWNER_MISMATCH")
    if owner != "feishu:" + e["HERMES_SESSION_USER_ID"]:
        stop("OWNER_MISMATCH")
    if prepare_capture:
        for k in list(e):
            if k.startswith("HYDROLITAGENT_"):
                del e[k]
        e["HYDROLITAGENT_CAPTURE_OWNER"] = owner
    return home, hashlib.sha256(owner.encode()).hexdigest()


def select(root):
    for name in ("vault", "state", "app.zip", "owner"):
        path = root / name
        if path.resolve() != path:
            stop("UNSAFE_PATH")
    if not (root / "vault").is_dir() or not (root / "state").is_dir():
        stop("TRIAL_MISSING")
    if any(
        f.is_symlink() or not f.is_file() or f.stat().st_nlink != 1
        for f in (root / "state").iterdir()
    ):
        stop("UNSAFE_PATH")
    os.environ.update(
        HYDROLITAGENT_TOPICS_VAULT=str(root / "vault"),
        HYDROLITAGENT_CAPTURE_STATE=str(root / "state"),
    )


def result(command, *args):
    buf = io.StringIO()
    with redirect_stdout(buf):
        rc = command(list(args) + ["--json"])
    if rc:
        stop("TRIAL_CHECK_FAILED")
    return json.loads(buf.getvalue())


def create(root, identity, source):
    with tempfile.TemporaryDirectory(dir=root.parent, prefix=".phone-") as tmp:
        work = Path(tmp) / "trial"
        work.mkdir()
        (work / "vault").mkdir()
        (work / "state").mkdir()
        (work / "owner").write_text(identity)
        (work / "app.zip").write_bytes(source.read_bytes())
        select(work)
        cfg = result(topics, "config", "show")
        if (
            not cfg["confirmed"]
            or not cfg["available"]
            or cfg["vault"] != str(work / "vault")
        ):
            stop("VAULT_NOT_CONFIRMED")
        if result(topics, "list")["topics"]:
            stop("VAULT_NOT_EMPTY")
        for slug, title in [("flood", "山洪预警"), ("radar", "雷达降水")]:
            result(topics, "new", slug, "--title", title)
        if result(capture, "doctor", "--hermes")["topics"] != 2:
            stop("TRIAL_CHECK_FAILED")
        work.rename(root)


def main():
    home, identity = context(prepare_capture=True)
    os.umask(0o077)
    root = home / "mylibrary-phone-test"
    source = Path(sys.argv[0]).resolve()
    args = sys.argv[1:]
    installing = args == ["install"]
    skill = home / "skills/mylibrary-phone/SKILL.md"
    if installing:
        with ZipFile(source) as z:
            content = z.read("SKILL.md")
        if skill.resolve() != skill or (
            skill.parent.exists()
            and (
                not skill.is_file()
                or skill.read_bytes() != content
                or not root.exists()
            )
        ):
            stop("SKILL_CONFLICT")
        if root.is_symlink():
            stop("UNSAFE_PATH")
        if not root.exists():
            create(root, identity, source)
    select(root)
    if not (root / "owner").is_file() or (root / "owner").read_text() != identity:
        stop("TRIAL_OWNER_CONFLICT")
    if installing:
        if (root / "app.zip").read_bytes() != source.read_bytes():
            stop("TRIAL_VERSION_CONFLICT")
        d = result(capture, "doctor", "--hermes")
        if not (d["available"] and d["confirmed"] and d["hermes"]):
            stop("TRIAL_CHECK_FAILED")
        if not skill.exists():
            skill.parent.mkdir(parents=True, exist_ok=True)
            with skill.open("xb") as f:
                f.write(content)
        print(json.dumps(dict(ok=True, topics=d["topics"], next="/reload-skills")))
        return 0
    if args[:2] in (["topics", "list"], ["topics", "config"], ["topics", "search"]):
        if args in (
            ["topics", "config", "show", "--json"],
            ["topics", "list", "--json"],
        ) or (
            len(args) == 4
            and args[1] == "search"
            and not args[2].startswith("-")
            and args[-1] == "--json"
        ):
            return topics(args[1:])
    if (
        len(args) >= 2
        and args[0] == "capture"
        and args[1] in ("doctor", "prepare", "commit", "read", "cancel")
    ):
        if all(
            v in ("--hermes", "--json", "--input", "-", "--dry-run") for v in args[2:]
        ):
            return capture([*args[1:], "--hermes"])
    stop("UNSUPPORTED_TRIAL_COMMAND")


if __name__ == "__main__":
    if sys.version_info < (3, 12):
        stop("PYTHON_312_REQUIRED")
    try:
        # Isolated mode ignores PYTHONUTF8. JSON on pipes must remain UTF-8.
        for stream in (sys.stdin, sys.stdout, sys.stderr):
            if stream is not None:
                stream.reconfigure(encoding="utf-8")
        if __spec__ is None:
            raise SystemExit(install())
        from hydrolitagent.capture.cli import main as capture
        from hydrolitagent.topics.cli import main as topics

        raise SystemExit(main())
    except (BadZipFile, KeyError, EOFError):
        stop("INVALID_DOWNLOAD")
    except (OSError, RuntimeError, ValueError) as exc:
        stop("TRIAL_" + type(exc).__name__.upper())
