"""QA-01 T01 RED: frozen storage/common interfaces the V3 split must provide.

Owner: storage. Frozen interface (do not narrow when implementing):

- ``hydrolitagent.common``: ``Problem``, ``clean`` — same semantics as the
  current ``scripts.hermes_video_preflight`` helpers, without depending on it.
- ``hydrolitagent.storage.validation``: ``safe_path``, ``entries``,
  ``drive_flags`` — same signatures and constraints as today.
- ``hydrolitagent.storage.drive``: ``Drive``, ``checked``, ``topic_folder``,
  ``digest``, ``MANIFEST``, ``CATALOG``, ``MIB`` — same as
  ``hydrolitagent.daoyuan.drive`` (constructor validation only is tested here;
  no subprocess/network is allowed or exercised).
- ``hydrolitagent.storage.local``: ``Local`` — same signature and constraints
  as ``hydrolitagent.library_service.catalog.Local`` (marker, list_files,
  retrieve, single-link regular files only).

Every test below makes real behavior assertions; a missing module or member
fails that test loudly instead of breaking collection. No skips, no network.
"""

import dataclasses
import hashlib
import importlib
import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]


def v2(name, *members):
    """Import a frozen-interface module; missing pieces fail the caller test."""
    try:
        module = importlib.import_module(name)
    except ModuleNotFoundError as exc:
        pytest.fail(f"QA-01 RED: 冻结接口 {name} 尚未实现，请按矩阵创建：{exc}")
    missing = [member for member in members if not hasattr(module, member)]
    if missing:
        pytest.fail(f"QA-01 RED: {name} 缺少冻结接口成员 {missing}")
    return module


def forbidden_subprocess(script):
    """Run a fresh interpreter; stdout is 'OK' when no legacy module was pulled in."""
    result = subprocess.run(
        [sys.executable, "-c", script],
        cwd=REPO,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=120,
    )
    if result.returncode != 0:
        pytest.fail(
            "QA-01 RED: 新模块导入失败（接口未实现或依赖了 scripts/旧专属包）：\n"
            + result.stderr[-1500:]
        )
    return result.stdout.strip()


@pytest.fixture
def vault(tmp_path):
    """Disposable synthetic vault: default topic, registered custom-path topic."""
    root = tmp_path / "Vault"
    (root / ".obsidian").mkdir(parents=True)
    (root / ".obsidian/mylibrary.id").write_text("marker-id\n", encoding="utf-8")
    (root / "topics/rain").mkdir(parents=True)
    (root / "topics/rain/mapping.toml").write_text(
        'topic = "rain"\ntitle = "雷达降雨"\n', encoding="utf-8"
    )
    (root / "topics/rain/index.md").write_text("# 雷达降雨\n产流模型\n", encoding="utf-8")
    (root / "topics/_skip").mkdir()
    (root / "topics/_skip/mapping.toml").write_text(
        'topic = "skip"\ntitle = "应被忽略"\n', encoding="utf-8"
    )
    folder = root / "方向/河流"
    (folder / "materials/资料").mkdir(parents=True)
    (folder / "mapping.toml").write_text(
        'topic = "river"\ntitle = "河流洪水"\n', encoding="utf-8"
    )
    (folder / "index.md").write_text("# 河流洪水\n", encoding="utf-8")
    (folder / "refs.toml").write_text(
        '[[ref]]\nkind = "link"\nvalue = "https://example.org/a"\ntitle = "资料"\n',
        encoding="utf-8",
    )
    (folder / "materials/资料/案例.pdf").write_bytes(b"PRIVATE PDF")
    return root


# ---------------------------------------------------------------- common
def test_common_problem_and_clean_keep_existing_semantics():
    common = v2("hydrolitagent.common", "Problem", "clean")
    assert issubclass(common.Problem, Exception)
    with pytest.raises(common.Problem, match="VAULT_MISMATCH"):
        raise common.Problem("VAULT_MISMATCH")
    # clean：非空字符串、去首尾空白后不变、无控制字符、限长。
    assert common.clean("雷达降雨", 240) is True
    assert common.clean("flood", 10) is True
    assert common.clean("", 10) is False
    assert common.clean("  x", 10) is False
    assert common.clean("x" * 11, 10) is False
    assert common.clean("a\x00b", 10) is False
    assert common.clean(5, 10) is False
    assert common.clean(None, 10) is False


# ------------------------------------------------------------ validation
def test_validation_safe_path_keeps_vault_relative_rule():
    validation = v2("hydrolitagent.storage.validation", "safe_path")
    assert validation.safe_path("topics/rain/mapping.toml") is True
    assert validation.safe_path("方向/河流/index.md") is True
    assert validation.safe_path("a/b/c") is True
    for bad in (
        "",
        ".",
        "..",
        "../x",
        "a/../b",
        "a//b",
        "a/",
        "/abs",
        "a\\b",
        "a:b",
        "https://example.org/a",
        " x",
        "x ",
        "x" * 1025,
        None,
        5,
    ):
        assert validation.safe_path(bad) is False, bad


def test_validation_entries_validate_generated_topic_catalog():
    validation = v2("hydrolitagent.storage.validation", "entries")
    common = v2("hydrolitagent.common", "Problem")
    entry = {
        "slug": "rain",
        "title": "雷达降雨",
        "path": "topics/rain",
        "mapping": "topics/rain/mapping.toml",
    }
    catalog = {"schema_version": 1, "topics": [entry]}
    assert validation.entries(catalog) == [entry]
    damaged = [
        {},
        {"schema_version": True, "topics": [entry]},
        {"schema_version": 2, "topics": [entry]},
        {"schema_version": 1, "topics": []},
        {"schema_version": 1, "topics": [entry, entry]},
        {"schema_version": 1, "topics": [dict(entry, slug="Rain")]},
        {"schema_version": 1, "topics": [dict(entry, slug="rain_x")]},
        {"schema_version": 1, "topics": [dict(entry, slug="")]} ,
        {"schema_version": 1, "topics": [dict(entry, title="")]} ,
        {"schema_version": 1, "topics": [dict(entry, path="../outside")]},
        {"schema_version": 1, "topics": [dict(entry, mapping="topics/rain/other.toml")]},
        {"schema_version": 1, "topics": [dict(entry, path="topics/river")]},
        {"schema_version": 1, "topics": ["rain"]},
    ]
    for bad in damaged:
        with pytest.raises(common.Problem):
            validation.entries(bad)


def test_validation_drive_flags_enforce_gdrive_my_drive():
    validation = v2("hydrolitagent.storage.validation", "drive_flags")
    common = v2("hydrolitagent.common", "Problem")
    assert validation.drive_flags("gdrive:Documents/Papers/Obsidian", True) == (
        "--drive-root-folder-id",
        "root",
    )
    assert validation.drive_flags("gdrive:Vault", True) == (
        "--drive-root-folder-id",
        "root",
    )
    assert validation.drive_flags("gdrive:Vault", False) == ()
    assert validation.drive_flags("gdrive:", False) == ()
    for bad_remote in (
        "local:/tmp",
        "s3:bucket",
        "gdrive",
        "",
        "gdrive:/root",
        "gdrive:../secret",
        "gdrive:a//b",
        "gdrive:a\\b",
        "gdrive:a:b",
    ):
        with pytest.raises(common.Problem, match="INVALID_DRIVE"):
            validation.drive_flags(bad_remote, True)
    with pytest.raises(common.Problem, match="INVALID_DRIVE"):
        validation.drive_flags("gdrive:", True)


# ----------------------------------------------------------- storage.drive
def test_drive_module_keeps_constants_checked_and_topic_folder():
    drive = v2(
        "hydrolitagent.storage.drive",
        "Drive",
        "checked",
        "topic_folder",
        "digest",
        "MANIFEST",
        "CATALOG",
        "MIB",
    )
    common = v2("hydrolitagent.common", "Problem")
    assert drive.CATALOG == "topics/_generated/_topics.json"
    assert drive.MANIFEST == "topics/_generated/.topics-layer.json"
    assert drive.MIB == 1024 * 1024
    assert drive.digest("雷达".encode()) == hashlib.md5(
        "雷达".encode(), usedforsecurity=False
    ).hexdigest()
    assert drive.checked("topics/rain/mapping.toml") == "topics/rain/mapping.toml"
    assert drive.checked(drive.MANIFEST) == drive.MANIFEST
    for bad in (
        "../x",
        "/abs",
        "a\\b",
        "a:b",
        "",
        "a//b",
        "topics/.hidden/x",
        "topics/rain/.secret",
        ".obsidian/mylibrary.id",
    ):
        with pytest.raises(common.Problem, match="UNSAFE_PATH"):
            drive.checked(bad)
    assert drive.topic_folder("方向/河流") == "方向/河流"
    assert drive.topic_folder("topics/rain") == "topics/rain"
    for bad in (
        "media/videos/x",
        "sources/web/x",
        "zotero/papers/x",
        "cards/abc/x",
        "reading/x",
        "video-notes/x",
        "MEDIA/x",
        "topics/_generated/x",
        "topics/_generated",
        "a*b/x",
        "a[1]/x",
        "a?b/x",
    ):
        with pytest.raises(common.Problem, match="UNSAFE_TOPIC"):
            drive.topic_folder(bad)


def test_drive_constructor_validates_remote_without_any_subprocess(monkeypatch):
    drive = v2("hydrolitagent.storage.drive", "Drive")
    common = v2("hydrolitagent.common", "Problem")

    def no_rclone(*args, **kwargs):
        raise AssertionError("Drive 构造只做远端名校验，不得启动 rclone 子进程")

    monkeypatch.setattr(subprocess, "run", no_rclone)
    good = drive.Drive("gdrive:Documents/Papers/Obsidian")
    assert good.remote == "gdrive:Documents/Papers/Obsidian"
    assert good.flags == ("--drive-root-folder-id", "root")
    assert drive.Drive("gdrive:Vault").remote == "gdrive:Vault"
    for bad in (
        "local:/tmp",
        "s3:bucket",
        "gdrive",
        "",
        "gdrive:",
        "gdrive:/root",
        "gdrive:../secret",
        "gdrive:a//b",
        "gdrive:a\\b",
        "gdrive:a:b",
    ):
        with pytest.raises(common.Problem, match="INVALID_DRIVE"):
            drive.Drive(bad)


# ----------------------------------------------------------- storage.local
def test_local_marker_requires_single_regular_file_within_limit(vault):
    local = v2("hydrolitagent.storage.local", "Local")
    common = v2("hydrolitagent.common", "Problem")
    reader = local.Local(vault.resolve())
    assert reader.marker() == "marker-id"
    # 库标记缺失必须拒绝，而不是猜一个身份。
    (vault / ".obsidian/mylibrary.id").unlink()
    with pytest.raises(common.Problem):
        reader.marker()
    (vault / ".obsidian/mylibrary.id").write_text("x" * 600, encoding="utf-8")
    with pytest.raises(common.Problem):
        reader.marker()
    # 硬链接的标记文件不是单一常规文件。
    (vault / ".obsidian/mylibrary.id").write_text("marker-id\n", encoding="utf-8")
    os.link(vault / ".obsidian/mylibrary.id", vault / ".obsidian/copy-id")
    with pytest.raises(common.Problem):
        reader.marker()


def test_local_lists_patterns_and_retrieves_into_staging(vault):
    local = v2("hydrolitagent.storage.local", "Local")
    common = v2("hydrolitagent.common", "Problem")
    reader = local.Local(vault.resolve())
    files = reader.list_files(
        [
            "/topics/*/mapping.toml",
            "/topics/*/index.md",
            "/方向/河流/mapping.toml",
            "/方向/河流/index.md",
            "/方向/河流/refs.toml",
        ]
    )
    assert set(files) == {
        "topics/rain/mapping.toml",
        "topics/rain/index.md",
        "方向/河流/mapping.toml",
        "方向/河流/index.md",
        "方向/河流/refs.toml",
    }
    # 下划线开头的目录是生成/管理目录，不在主题扫描之内。
    assert "topics/_skip/mapping.toml" not in files
    with pytest.raises(common.Problem):
        reader.list_files(["/topics/*/notes.txt"])
    with pytest.raises(common.Problem):
        reader.list_files(["/方向/河流/../../etc/passwd"])
    found = reader.list_files(["/方向/河流/materials/**"], names_only=True)
    assert set(found) == {"方向/河流/materials/资料/案例.pdf"}
    staging = vault.parent / "staging"
    wanted = {"topics/rain/mapping.toml", "方向/河流/index.md"}
    reader.retrieve(staging, files, wanted)
    assert (staging / "topics/rain/mapping.toml").read_bytes() == (
        vault / "topics/rain/mapping.toml"
    ).read_bytes()
    assert (staging / "方向/河流/index.md").read_text(encoding="utf-8") == "# 河流洪水\n"
    assert not (staging / "方向/河流/refs.toml").exists()


def test_local_serves_non_default_registered_topic_paths(vault):
    local = v2("hydrolitagent.storage.local", "Local")
    drive = v2("hydrolitagent.storage.drive", "topic_folder")
    common = v2("hydrolitagent.common", "Problem")
    reader = local.Local(vault.resolve())
    folder = drive.topic_folder("方向/河流")
    files = reader.list_files(
        ["/topics/_registry.toml", f"/{folder}/mapping.toml", f"/{folder}/index.md"]
    )
    assert "方向/河流/mapping.toml" in files and "方向/河流/index.md" in files
    staging = vault.parent / "staging2"
    reader.retrieve(staging, files, set(files))
    assert (staging / "方向/河流/mapping.toml").read_bytes() == (
        vault / "方向/河流/mapping.toml"
    ).read_bytes()
    # 拒绝把登记路径改写成主题保留目录之外的越界模式。
    with pytest.raises(common.Problem):
        reader.list_files([f"/{folder}/materials/**/evil.toml"])


def test_new_storage_modules_do_not_depend_on_scripts_or_legacy_packages():
    stdout = forbidden_subprocess(
        "import sys\n"
        "import hydrolitagent.common\n"
        "import hydrolitagent.storage.validation\n"
        "import hydrolitagent.storage.drive\n"
        "import hydrolitagent.storage.local\n"
        "bad = sorted(\n"
        "    m for m in sys.modules\n"
        "    if m == 'scripts' or m.startswith(('scripts.', 'hydrolitagent.daoyuan'))\n"
        ")\n"
        "print('OK' if not bad else 'BAD:' + ','.join(bad))\n"
    )
    assert stdout == "OK", f"新模块拖入了旧依赖：{stdout}"
