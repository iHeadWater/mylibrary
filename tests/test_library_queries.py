"""Read-only topic query parity over temporary local and rclone-local storage."""

import json
import os
import shutil
from pathlib import Path

import pytest

from hydrolitagent.common import Problem
from hydrolitagent.library_service.catalog import Library
from hydrolitagent.storage.drive import Drive
from hydrolitagent.topics import cli


def snapshot(root):
    return {
        path.relative_to(root): path.read_bytes()
        for path in root.rglob("*")
        if path.is_file()
    }


@pytest.fixture
def libraries(tmp_path, monkeypatch, capsys):
    if not shutil.which("rclone"):
        pytest.skip("local rclone executable unavailable")
    base = tmp_path.resolve()
    root = base / "Vault"
    (root / ".obsidian").mkdir(parents=True)
    (root / ".obsidian/mylibrary.id").write_text("sample-id", encoding="utf-8")
    for args in (
        ["new", "rain", "--title", "Rainfall"],
        ["new", "river", "--title", "River flood", "--path", "direction/river"],
    ):
        assert cli.main([*args, "--vault", str(root), "--json"]) == 0
        capsys.readouterr()
    folder = root / "direction/river"
    (folder / "index.md").write_text(
        "# Watershed model\nPublic summary\n"
        "Source https://user:PRIVATE@example.org/doc?token=SECRET\n",
        encoding="utf-8",
    )
    (folder / "refs.toml").write_text(
        '[[ref]]\nkind = "video"\nvalue = "BV1REx46NEc4"\ntitle = "Soil retention"\n'
        '[[ref]]\nkind = "link"\nvalue = "https://example.org/path?token=PRIVATE"\ntitle = "Source"\n',
        encoding="utf-8",
    )
    material_dir = folder / "materials/reports"
    material_dir.mkdir(parents=True)
    (material_dir / "case.pdf").write_bytes(b"synthetic PDF")
    (material_dir / "native.docx").write_bytes(b"synthetic native document")
    (material_dir / ".hidden").write_bytes(b"private")
    videos = root / "sources/videos"
    videos.mkdir(parents=True)
    for index in range(3):
        path = videos / f"clip{index}.md"
        path.write_text(
            f"---\nsource_id: video:youtube-X4SyCMN4P8Y\ntitle: clip {index}\n---\n",
            encoding="utf-8",
        )
        os.utime(path, (1_700_000_000 + index, 1_700_000_000 + index))
    assert cli.build(root)["ok"]

    mirror = base / "Zotero_Papers/Vault"
    mirror.parent.mkdir(parents=True)
    shutil.copytree(root, mirror)
    config = base / "rclone.conf"
    config.write_text(
        "[gdrive]\ntype = local\nroot_folder_id = Zotero_Papers\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("RCLONE_CONFIG", str(config))
    monkeypatch.chdir(base)
    original = Drive.call
    original_marker = Drive.marker
    fetched = set()

    def guarded(self, *args, **kwargs):
        if args[0] == "copy":
            assert args[-2] == "gdrive:Vault"
            fetched.update(
                Path(args[args.index("--files-from-raw") + 1])
                .read_text(encoding="utf-8")
                .splitlines()
            )
        return original(self, *args, **kwargs)

    def local_marker(self, *, require_id=True):
        original_marker(self, require_id=False)
        return "sample-id"

    monkeypatch.setattr(Drive, "call", guarded)
    monkeypatch.setattr(Drive, "marker", local_marker)
    local = Library.local(root, "demo", "sample-id")
    remote = Library.drive("gdrive:Vault", "demo", "sample-id")
    before = snapshot(base)
    yield local, remote, fetched
    assert snapshot(base) == before
    assert all(
        Path(name).name in {"index.md", "mapping.toml", "refs.toml", "_registry.toml"}
        for name in fetched
    )


def test_query_parity_and_drive_fetches_only_metadata(libraries):
    local, remote, fetched = libraries
    for operation, args in (
        ("list", {}),
        ("show", {"slug": "river"}),
        ("route", {"slug": "river"}),
        ("search", {"query": "Watershed model"}),
    ):
        assert local.read("demo", operation, args) == remote.read("demo", operation, args)
    listing = remote.read("demo", "list", {})
    assert [row["slug"] for row in listing["topics"]] == ["rain", "river"]
    detail = remote.read("demo", "show", {"slug": "river"})
    assert detail["materials"] == ["reports/case.pdf", "reports/native.docx"]
    assert detail["videos"] == ["BV1REx46NEc4"]
    route = remote.read("demo", "route", {"slug": "river"})["markdown"]
    assert "https://example.org/doc" in route
    assert "PRIVATE" not in route and "SECRET" not in route
    assert fetched and not any("materials/" in name or "sources/" in name for name in fetched)


def test_recent_video_drive_metadata_is_paginated_without_note_download(libraries):
    _local, remote, fetched = libraries
    first = remote.read("demo", "list_recent_videos", {"limit": 2})
    assert first["time_basis"] == "drive_created"
    assert first["total"] == 3 and len(first["videos"]) == 2
    assert first["next"] == 2
    second = remote.read("demo", "list_recent_videos", {"limit": 2, "offset": first["next"]})
    assert len(second["videos"]) == 1 and second["next"] is None
    assert [row["path"] for row in first["videos"] + second["videos"]] == [
        "sources/videos/clip2.md",
        "sources/videos/clip1.md",
        "sources/videos/clip0.md",
    ]
    assert not any("sources/videos/clip" in name for name in fetched)


def test_unknown_query_and_extra_fields_are_rejected_before_drive_access(monkeypatch):
    library = Library.drive("gdrive:Vault", "demo", "sample-id")

    def no_drive(*_args, **_kwargs):
        pytest.fail("invalid query reached Drive")

    monkeypatch.setattr(Drive, "call", no_drive)
    for operation, args in (
        ("add", {}),
        ("remove", {}),
        ("build", {}),
    ):
        with pytest.raises(Problem):
            library.read("demo", operation, args)


def test_invalid_query_arguments_are_rejected_on_local_reader(libraries):
    local, _remote, _fetched = libraries
    for operation, args in (
        ("show", {"slug": "../.env"}),
        ("list", {"drive": "gdrive:other"}),
        ("list", {"limit": True}),
        ("list", {"limit": 0}),
        ("list", {"offset": -1}),
        ("route", {"slug": "a", "offset": -1}),
        ("search", {"query": ""}),
    ):
        with pytest.raises(Problem):
            local.read("demo", operation, args)
    with pytest.raises(Problem, match="VAULT_MISMATCH"):
        local.read("other", "list", {})


def test_drive_duplicate_and_missing_hash_metadata_are_refused(monkeypatch):
    drive = Drive("gdrive:Vault")
    for rows in (
        [
            {"Path": "topics/_registry.toml", "Hashes": {"md5": "a" * 32}},
            {"Path": "topics/_registry.toml", "Hashes": {"md5": "a" * 32}},
        ],
        [{"Path": "topics/_registry.toml", "Hashes": {}}],
    ):
        monkeypatch.setattr(drive, "call", lambda *_args, rows=rows, **_kwargs: json.dumps(rows).encode())
        with pytest.raises(Problem, match="AMBIGUOUS_DRIVE_FILE"):
            drive.list_files(["/topics/_registry.toml"])


def test_route_pagination_redacts_before_page_boundaries(tmp_path, monkeypatch, capsys):
    root = tmp_path / "Vault"
    (root / ".obsidian").mkdir(parents=True)
    (root / ".obsidian/mylibrary.id").write_text("sample-id", encoding="utf-8")
    assert cli.main(["new", "river", "--title", "River", "--vault", str(root), "--json"]) == 0
    capsys.readouterr()
    index = root / "topics/river/index.md"
    index.write_text(
        "# River\n" + "a" * 2500 + "\n" + "https://user:PRIVATE@example.org/doc?token=SECRET\n" + "b" * 2500,
        encoding="utf-8",
    )
    reader = Library.local(root, "demo", "sample-id")
    page = reader.read("demo", "route", {"slug": "river"})
    assert page["next"] == 4000
    pages = [page["markdown"]]
    while page["next"] is not None:
        page = reader.read("demo", "route", {"slug": "river", "offset": page["next"]})
        pages.append(page["markdown"])
    text = "".join(pages)
    assert "https://example.org/doc" in text
    assert "PRIVATE" not in text and "SECRET" not in text
