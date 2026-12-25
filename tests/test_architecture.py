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


def test_retired_packages_overlays_and_installers_are_absent():
    retired = (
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
    present = [name for name in retired if (ROOT / name).exists()]
    assert not present, present
    assert importlib.util.find_spec("hydrolitagent.daoyuan") is None


def test_neutral_source_does_not_reference_specific_agent_or_profile_paths():
    migration = ROOT / "scripts/library_migration.py"
    sources = [
        path
        for base in (ROOT / "hydrolitagent", ROOT / "integrations", ROOT / "docker")
        for path in base.rglob("*")
        if path.is_file() and path.suffix in {".py", ".md", ".yml", ".yaml", ".dockerignore"}
    ]
    sources.extend(path for path in (ROOT / "scripts").glob("*.py") if path != migration)
    forbidden = (
        "hydrolitagent.daoyuan",
        "scripts.daoyuan_library",
        "scripts.hermes_video_preflight",
        "integrations.daoyuan",
        "/opt/data/profiles/daoyuan",
        "install_daoyuan_video",
        "install_hermes_phone",
        "compose.daoyuan-",
        "compose.hermes-capture",
        "hermes-daoyuan",
    )
    violations = []
    for path in sources:
        text = path.read_text(encoding="utf-8", errors="replace").lower()
        for token in forbidden:
            if token.lower() in text:
                violations.append((path.relative_to(ROOT).as_posix(), token))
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
