"""Minimal deployment images must have the same modes as the installed CLI."""

from pathlib import Path
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize(("image", "asset"), [
    ("library", "modes.py"),
    ("video", "assets/player.html"),
])
def test_artifacts_in_both_dockerfile_and_build_context(image, asset):
    file = ROOT / "docker" / ("Dockerfile." + image)
    path = "hydrolitagent/literature/video_notes/" + asset
    assert path in file.read_text(encoding="utf8")
    assert "!" + path in Path(str(file) + ".dockerignore").read_text(encoding="utf8").splitlines()


def test_library_cost_notice_does_not_import_worker_dependencies():
    # The shared library image deliberately contains neither the model SDKs
    # nor the image/decoder pipeline.
    code = """import sys
from hydrolitagent.literature.video_notes import modes
from hydrolitagent.library_service.jobs import consent
data = consent('test',dict(remote=dict(kind='video',id='id',modes=['brief','podcast']),
                           confirmation='c',origin='node'))
assert data['usage']['estimated_max']['candidate_frames'] == 245
assert 'hydrolitagent.literature.video_notes.frames' not in sys.modules
assert 'openai' not in sys.modules
"""
    subprocess.run([sys.executable, "-B", "-c", code], check=True, cwd=ROOT)
