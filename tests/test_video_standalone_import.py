"""Standalone video CLI isolation from the topics package."""

import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def test_video_main_imports_without_topics_package():
    code = """
import sys
sys.modules["hydrolitagent.topics"] = None
import hydrolitagent.literature.video_notes.__main__ as main_module
assert callable(main_module.main)
"""
    result = subprocess.run(
        [sys.executable, "-c", code],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
