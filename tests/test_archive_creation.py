"""Synthetic recovery tests for the shared batched topic publisher."""

from pathlib import Path

import pytest

from hydrolitagent.archive.creation import CATALOG_MD, publish_batches
from hydrolitagent.archive import creation
from hydrolitagent.common import Problem
from hydrolitagent.storage.drive import CATALOG, MANIFEST, digest
from hydrolitagent.topics import cli


def batch_fixture(tmp_path, *, interrupted=None, collision=None):
    old = {
        CATALOG: b'{"schema_version":1,"topics":[]}',
        CATALOG_MD: b"# Previous catalog\n",
        MANIFEST: b'{"_topics.json":"old"}',
    }
    changes = {
        "topics/flood/index.md": b"# Flood\n",
        "topics/flood/mapping.toml": b'topic = "flood"\n',
        "topics/flood/refs.toml": b"# refs\n",
        "topics/_generated/flood.md": b"# Flood route\n",
        CATALOG_MD: b"# Updated catalog\n",
        MANIFEST: b'{"_topics.json":"new"}',
        CATALOG: b'{"schema_version":1,"topics":[{"slug":"flood"}]}',
    }
    expected = {name: digest(data) for name, data in old.items()}

    class Drive:
        def __init__(self):
            self.files = dict(old)
            if collision:
                self.files[collision] = b"user-edited file"
            self.upload_calls = 0
            self.batches = []
            self.interrupted = interrupted

        def upload_batch(self, _folder, todo, *, create_only):
            self.upload_calls += 1
            if create_only:
                conflicts = set(todo) & set(self.files)
                if conflicts and any(self.files[name] != todo[name] for name in conflicts):
                    raise Problem("REMOTE_CHANGED")
            batch_number = self.upload_calls
            self.batches.append((set(todo), create_only, Path(_folder).name))
            for index, (name, data) in enumerate(sorted(todo.items())):
                self.files[name] = data
                if batch_number == self.interrupted and index == 0:
                    self.interrupted = None
                    raise Problem("DRIVE_UNAVAILABLE")

        def retrieve(self, folder, _files, wanted):
            for name in wanted:
                if name not in self.files:
                    raise Problem("REMOTE_CHANGED")
                target = folder / name
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(self.files[name])

        def inventory(self):
            return {name: digest(data) for name, data in self.files.items()}

    return Drive(), old, expected, changes


@pytest.mark.parametrize("stop_batch", [1, 2, 3])
def test_creation_batch_interruption_resumes_only_unwritten_bytes(tmp_path, stop_batch):
    drive, old, expected, changes = batch_fixture(tmp_path, interrupted=stop_batch)
    result = {"topic": "flood", "created_topic": "topics/flood"}
    first_folder = tmp_path / "first-attempt"
    first_folder.mkdir()
    with pytest.raises(Problem, match="DRIVE_UNAVAILABLE"):
        publish_batches(
            drive,
            first_folder,
            result,
            dict(expected),
            changes,
            drive.inventory,
        )
    retry_expected = dict(expected)
    for name, data in changes.items():
        if drive.files.get(name) == data:
            retry_expected[name] = digest(data)
    retry_folder = tmp_path / "retry"
    retry_folder.mkdir()
    publish_batches(drive, retry_folder, result, retry_expected, changes, drive.inventory)
    assert all(drive.files[name] == data for name, data in changes.items())
    assert drive.batches[0][1] is True
    assert drive.batches[-1][0] == {CATALOG}
    assert drive.batches[-1][2] == "send-2"
    assert drive.upload_calls >= stop_batch
    calls = drive.upload_calls
    repeat_folder = tmp_path / "repeat"
    repeat_folder.mkdir()
    publish_batches(drive, repeat_folder, result, retry_expected, changes, drive.inventory)
    assert drive.upload_calls == calls
    assert drive.files[CATALOG] == changes[CATALOG]


def test_creation_batch_create_only_conflict_preserves_existing_filename(tmp_path):
    conflict_path = "topics/flood/index.md"
    drive, _old, expected, changes = batch_fixture(tmp_path, collision=conflict_path)
    existing = drive.files[conflict_path]
    folder = tmp_path / "conflict"
    folder.mkdir()
    with pytest.raises(Problem, match="REMOTE_CHANGED"):
        publish_batches(
            drive,
            folder,
            {"topic": "flood", "created_topic": "topics/flood"},
            dict(expected),
            changes,
            drive.inventory,
        )
    assert drive.files[conflict_path] == existing
    new_paths = {
        "topics/flood/index.md",
        "topics/flood/mapping.toml",
        "topics/flood/refs.toml",
        "topics/_generated/flood.md",
    }
    assert set(drive.files) & new_paths == {conflict_path}


def test_topic_catalog_preview_uses_only_verified_catalog_and_rejects_stale_manifest(
    tmp_path,
):
    vault = tmp_path / "remote-source"
    assert cli.create_topic(vault, "flood", "Flood Forecast")["ok"]
    files = {
        path.relative_to(vault).as_posix(): path.read_bytes()
        for path in vault.rglob("*")
        if path.is_file()
    }

    class PreviewDrive:
        def __init__(self, data):
            self.data = dict(data)
            self.reads = []

        def list_files(self, patterns):
            self.patterns = patterns
            return {name: digest(data) for name, data in self.data.items()}

        def retrieve(self, folder, _hashes, wanted):
            self.reads.append(set(wanted))
            assert wanted == {CATALOG, MANIFEST}
            for name in wanted:
                target = folder / name
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(self.data[name])

        def require_new_folder(self, slug):
            assert slug == "river-forecast"

    spec = creation.specification(
        {
            "slug": "river-forecast",
            "title": "River Forecast",
            "goal": "Compare flood signals",
            "steps": ["Review evidence"],
        }
    )
    drive = PreviewDrive(files)
    stage = tmp_path / "preview-stage"
    _, _similar, route, rows = creation.catalog_preview(stage, drive, spec)
    assert drive.reads == [{CATALOG, MANIFEST}]
    assert drive.patterns == ["/topics/_generated/*", "/topics/_registry.toml"]
    assert rows == ["topics/flood"]
    assert route == (stage / spec["path"] / "index.md").read_bytes()
    assert (stage / spec["path"] / "index.md").exists()

    stale_files = dict(files)
    stale_files[CATALOG] += b" "
    stale = PreviewDrive(stale_files)
    with pytest.raises(Problem, match="INDEX_CONFLICT"):
        creation.catalog_preview(tmp_path / "stale-stage", stale, spec)
    assert stale.reads == [{CATALOG, MANIFEST}]
