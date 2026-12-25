"""Neutral package, service, and Worker boundaries."""

import ast
import importlib
import importlib.util
import re
import sys
from pathlib import Path

import pytest

from hydrolitagent.common import Problem

ROOT = Path(__file__).resolve().parents[1]
RETIRED_SURFACES = (
    "hydrolitagent/daoyuan",
    "integrations/daoyuan",
    "docker/Dockerfile.daoyuan-worker",
    "docker/Dockerfile.daoyuan-worker.dockerignore",
    "docker/compose.daoyuan-mini.yml",
    "docker/compose.daoyuan-worker.yml",
    "docker/compose.daoyuan-owner.yml",
    "docker/compose.hermes-capture.yml",
    "scripts/daoyuan_library.py",
    "scripts/hermes_video_preflight.py",
    "scripts/install_daoyuan_video.py",
    "scripts/install_hermes_phone.py",
    "scripts/daoyuan_service.py",
)


def _standard_cached_pyc(path: Path) -> bool:
    return (
        not path.is_symlink()
        and path.is_file()
        and path.parent.name == "__pycache__"
        and re.fullmatch(r".+\.cpython-\d{2,3}(?:\.opt-\d+)?\.pyc", path.name)
        is not None
    )


def _under_retired_cache_only(directory: Path) -> bool:
    """Allow stale bytecode-only directories left by a source checkout."""
    if not directory.exists():
        return True
    if directory.is_symlink() or not directory.is_dir():
        return False
    entries = list(directory.iterdir())
    if not entries:
        return False
    if directory.name == "__pycache__":
        return all(_standard_cached_pyc(path) for path in entries)
    for item in entries:
        if item.is_dir() and not item.is_symlink():
            if not _under_retired_cache_only(item):
                return False
        else:
            return False
    return True


def _neutral_sources():
    roots = (
        ROOT / "hydrolitagent",
        ROOT / "integrations",
        ROOT / "docker",
        ROOT / "scripts",
    )
    migration = ROOT / "scripts/library_migration.py"
    for base in roots:
        if not base.exists():
            continue
        for path in base.rglob("*"):
            if (
                not path.is_file()
                or "__pycache__" in path.parts
                or path.suffix == ".pyc"
            ):
                continue
            if path == migration:
                continue
            # Source, shell, deployment text, Dockerfiles and ignore files are
            # all text contracts even when their filenames have no extension.
            yield path


def _retired_path_violations(root=ROOT):
    violations = []
    for base in (
        root / "hydrolitagent",
        root / "integrations",
        root / "docker",
        root / "scripts",
    ):
        if not base.exists():
            continue
        for path in base.rglob("*"):
            if not any(
                "daoyuan" in part.casefold() or "道元" in part
                for part in path.relative_to(root).parts
            ):
                continue
            if path.is_dir() and _under_retired_cache_only(path):
                continue
            if _standard_cached_pyc(path):
                continue
            violations.append(path.relative_to(root).as_posix())
    return violations


def _retired_surfaces_present(root=ROOT):
    present = []
    for name in RETIRED_SURFACES:
        path = root / name
        if path.exists() and not (path.is_dir() and _under_retired_cache_only(path)):
            present.append(name)
    present.extend(_retired_path_violations(root))
    return list(dict.fromkeys(present))


def test_retirement_scan_catches_case_unicode_slash_and_extensionless_files(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(sys.modules[__name__], "ROOT", tmp_path)
    source_dir = tmp_path / "hydrolitagent" / "retiredDaoyuan"
    source_dir.mkdir(parents=True)
    (source_dir / "entry.py").write_text("# neutral path\n", encoding="utf-8")
    docker = tmp_path / "docker"
    docker.mkdir()
    (docker / "Dockerfile.worker").write_text("# 道元 is retired\n", encoding="utf-8")
    scripts = tmp_path / "scripts"
    scripts.mkdir()
    (scripts / "check.sh").write_text("printf 'dAoYuAn'\n", encoding="utf-8")
    integrations = tmp_path / "integrations"
    integrations.mkdir()
    (integrations / "zotero.py").write_text("# standalone Hermes integration\n")
    (scripts / "library_migration.py").write_text(
        "legacy = 'daoyuan'\n", encoding="utf-8"
    )

    assert "hydrolitagent/retiredDaoyuan" in _retired_path_violations(tmp_path)
    checked = {path.relative_to(tmp_path).as_posix(): path.read_text(encoding="utf-8") for path in _neutral_sources()}
    assert "docker/Dockerfile.worker" in checked
    assert "scripts/check.sh" in checked
    assert "scripts/library_migration.py" not in checked
    assert "integrations/zotero.py" in checked
    assert re.search(r"daoyuan|道元", checked["docker/Dockerfile.worker"], re.IGNORECASE)
    assert re.search(r"daoyuan|道元", checked["scripts/check.sh"], re.IGNORECASE)
    assert not re.search(r"daoyuan|道元", checked["integrations/zotero.py"], re.IGNORECASE)


def test_retirement_scan_allows_only_bytecode_cache_residue(tmp_path):
    package = tmp_path / "daoyuan"
    cache = package / "__pycache__"
    cache.mkdir(parents=True)
    (cache / "__init__.cpython-312.pyc").write_bytes(b"synthetic cache")
    assert _under_retired_cache_only(package)
    (package / "__init__.py").write_text("", encoding="utf-8")
    assert not _under_retired_cache_only(package)
    empty = tmp_path / "empty-compat-package"
    empty.mkdir()
    assert not _under_retired_cache_only(empty)


def test_retired_path_summary_distinguishes_cache_code_and_empty_packages(tmp_path):
    cache = tmp_path / "hydrolitagent/daoyuan/worker/__pycache__"
    cache.mkdir(parents=True)
    cached_module = cache / "runner.cpython-312.pyc"
    cached_module.write_bytes(b"synthetic cache")
    assert _retired_surfaces_present(tmp_path) == []

    source = cache.parent / "runner.py"
    source.write_text("raise SystemExit(0)\n", encoding="utf-8")
    assert "hydrolitagent/daoyuan" in _retired_surfaces_present(tmp_path)
    source.unlink()

    package_init = cache.parent / "__init__.py"
    package_init.write_text("", encoding="utf-8")
    assert "hydrolitagent/daoyuan" in _retired_surfaces_present(tmp_path)
    package_init.unlink()

    arbitrary = cache / "readme.txt"
    arbitrary.write_text("not a cache artifact\n", encoding="utf-8")
    assert "hydrolitagent/daoyuan" in _retired_surfaces_present(tmp_path)
    arbitrary.unlink()

    cached_module.rename(cache / "runner.pyc")
    assert "hydrolitagent/daoyuan" in _retired_surfaces_present(tmp_path)

    empty = tmp_path / "integrations/daoyuan"
    empty.mkdir(parents=True)
    assert "integrations/daoyuan" in _retired_surfaces_present(tmp_path)


def test_retired_packages_overlays_and_installers_are_absent():
    present = _retired_surfaces_present()
    assert not present, present
    spec = importlib.util.find_spec("hydrolitagent.daoyuan")
    if spec is not None and spec.loader is None:
        locations = list(spec.submodule_search_locations or ())
        assert locations and all(
            _under_retired_cache_only(Path(location)) for location in locations
        )
    else:
        assert spec is None, spec


def test_neutral_source_does_not_reference_specific_agent_or_profile_paths():
    migration = ROOT / "scripts/library_migration.py"
    forbidden = re.compile(r"daoyuan|道元", re.IGNORECASE)
    violations = []
    for path in _neutral_sources():
        relative = path.relative_to(ROOT).as_posix()
        if forbidden.search(relative):
            violations.append((relative, "path"))
        text = path.read_text(encoding="utf-8", errors="replace")
        if forbidden.search(text):
            violations.append((relative, "content"))
    assert not violations, violations
    migration_text = migration.read_text(encoding="utf-8")
    assert not re.search(r"/opt/data/profiles/[A-Za-z0-9_-]+", migration_text)


def test_formal_python_package_has_no_scripts_namespace_imports():
    violations = []
    for path in (ROOT / "hydrolitagent").rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8-sig"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                names = [node.module]
            else:
                continue
            for name in names:
                if name == "scripts" or name.startswith("scripts."):
                    violations.append((path.relative_to(ROOT).as_posix(), name))
    assert not violations, violations


def test_neutral_package_cli_and_managed_worker_entry_import_without_starting_services(
    monkeypatch, capsys
):
    for name in (
        "hydrolitagent.worker.client",
        "hydrolitagent.worker.contract",
        "hydrolitagent.worker.delivery",
        "hydrolitagent.worker.node",
        "hydrolitagent.worker.pipeline",
        "hydrolitagent.worker.reader",
        "hydrolitagent.worker.runner",
        "hydrolitagent.worker.service",
        "hydrolitagent.worker.transport",
        "hydrolitagent.cli",
    ):
        importlib.import_module(name)
    host = importlib.import_module("scripts.worker_service")
    runner = importlib.import_module("hydrolitagent.worker.runner")
    assert callable(host.main) and callable(host.volume)
    assert host.COMPOSE.name == "compose.worker-mini.yml"
    assert callable(runner.main)
    monkeypatch.setattr(sys, "argv", ["worker_service", "--help"])
    with pytest.raises(SystemExit) as exit_info:
        host.main()
    assert exit_info.value.code == 0
    assert "up" in capsys.readouterr().out


def test_worker_preflight_checks_lf_normalized_pins_and_rejects_source_drift(
    tmp_path, monkeypatch
):
    pipeline = importlib.import_module("hydrolitagent.worker.pipeline")
    monkeypatch.setattr(pipeline, "assert_node", lambda: None)
    monkeypatch.setattr(
        pipeline,
        "find_spec",
        lambda name: None if name == "faster_whisper" else object(),
    )
    monkeypatch.setattr(pipeline.shutil, "which", lambda _name: "synthetic-tool")
    monkeypatch.setenv("DASHSCOPE_API_KEY", "synthetic-key")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "synthetic-key")
    monkeypatch.setenv(
        "DASHSCOPE_BASE_URL", "https://dashscope.aliyuncs.com/compatible-mode/v1"
    )
    source_dir = Path(pipeline.video_notes.__file__).parent
    normalized = tmp_path / "source"
    normalized.mkdir()
    for name in ("cloud", "asr", "__main__"):
        data = (source_dir / f"{name}.py").read_bytes().replace(b"\r\n", b"\n")
        (normalized / f"{name}.py").write_bytes(data)
    monkeypatch.setattr(pipeline.video_notes, "__file__", str(normalized / "__init__.py"))
    pipeline.preflight()
    cloud = normalized / "cloud.py"
    cloud.write_bytes(cloud.read_bytes() + b"\n# synthetic drift\n")
    with pytest.raises(Problem, match="PC_VERSION_MISMATCH"):
        pipeline.preflight()
