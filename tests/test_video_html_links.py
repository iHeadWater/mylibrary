"""A desktop player stays beside its media, with one entry point in each note."""

import json

import pytest

from hydrolitagent.archive import query
from hydrolitagent.literature.video_notes import __main__ as cli
from hydrolitagent.topics import config, render, scan

LABEL = "▶ 打开交互式视频笔记"
KEY = "BV1REx46NEc4"


def prepare(tmp_path):
    folder = tmp_path / "视频 (2026) #1" / "draft"
    folder.mkdir(parents=True)
    vault = tmp_path / "vault"
    dest = vault / "sources" / "videos" / f"Example（{KEY}）.md"
    meta = {"title": "Example", "id": KEY}
    (folder / "meta.json").write_text(json.dumps(meta), encoding="utf8")
    (folder / "note.md").write_text(
        f'---\ntitle: Example\nsource_id: "video:{KEY}"\n---\n\n# Draft\n',
        encoding="utf8",
    )
    html = folder / "note.html"
    html.write_text('<html><video src="../media.mp4"></video></html>', encoding="utf8")
    args = ["import", KEY, "--work-dir", str(folder), "--vault", str(vault)]
    return args, vault, dest, html


def test_local_import_and_topic_index_have_the_same_interactive_link(tmp_path):
    args, vault, dest, html = prepare(tmp_path)
    assert cli.main(args) == 0 and not dest.exists()
    assert cli.main(args + ["--into-vault"]) == 0
    text = dest.read_text(encoding="utf8")
    assert text.count(LABEL) == text.count(html.as_uri()) == 1
    assert text.index("---", 4) < text.index(LABEL) < text.index("# Draft")
    assert not list(vault.rglob("*.html"))
    assert not list(vault.rglob("*.mp4"))
    mapping = vault / "topics" / "test" / "mapping.toml"
    mapping.parent.mkdir(parents=True)
    mapping.write_text(f'topic="test"\ntitle="Test"\nvideos=["{KEY}"]\n', encoding="utf8")
    page = render.render_topic(config.load_mapping(mapping), scan.scan_videos(vault), {})
    assert page.video_count == 1
    (line,) = (ln for ln in page.text.splitlines() if LABEL in ln)
    assert html.as_uri() in line and "sources/videos/" in line
    assert html.as_uri() not in query.redact(text)


def test_link_only_preserves_original_and_is_idempotent(tmp_path):
    args, vault, dest, html = prepare(tmp_path)
    dest.parent.mkdir(parents=True)
    original = f'\ufeff---\r\ntitle: Personal\r\nsource_id: "video:{KEY}"\r\n---\r\n\r\n# My notes\r\n\r\n[Original](https://example.org/)\r\n'
    dest.write_bytes(original.encode())
    assert cli.main(args + ["--link-only"]) == 0
    assert dest.read_bytes() == original.encode()
    assert cli.main(args + ["--link-only", "--into-vault"]) == 0
    data = dest.read_bytes()
    assert data.startswith(original.split("#")[0].encode())
    assert data.endswith(original[original.index("#") :].encode())
    assert data.count(html.as_uri().encode()) == 1 and b"# Draft" not in data
    assert not (vault / "log.md").exists()
    assert cli.main(args + ["--link-only", "--into-vault"]) == 0
    assert dest.read_bytes() == data
    assert not (vault / "media").exists()


def test_no_link_for_worker_or_missing_player(tmp_path):
    args, vault, dest, html = prepare(tmp_path)
    assert cli.main(args + ["--into-vault", "--no-html-link"]) == 0
    assert LABEL not in dest.read_text(encoding="utf8")
    html.unlink()
    assert cli.main(args + ["--link-only", "--into-vault"]) == 2
    assert cli.main(args + ["--force", "--into-vault"]) == 0
    assert LABEL not in dest.read_text(encoding="utf8")


def test_only_attach_to_verified_existing_source(tmp_path):
    args, _, dest, _ = prepare(tmp_path)
    args.extend(["--link-only", "--into-vault"])
    assert cli.main(args) == 2 and not dest.exists()
    dest.parent.mkdir(parents=True)
    before = '---\nsource_id: "video:other"\n---\n\n# Keep\n'
    dest.write_text(before, encoding="utf8")
    assert cli.main(args) == 2
    assert dest.read_text(encoding="utf8") == before


@pytest.mark.parametrize(
    "value",
    [
        "file://server/share/note.html",
        "file:///tmp/abc.exe",
        "file:///tmp/note.html?x=one",
        "https://example.org/note.html",
    ],
)
def test_index_never_promotes_other_links(tmp_path, value):
    _, vault, dest, _ = prepare(tmp_path)
    dest.parent.mkdir(parents=True)
    dest.write_text(f"---\ntitle: Test\n---\n\n[{LABEL}](<{value}>)\n\n", encoding="utf8")
    assert not scan.scan_videos(vault)[0].player_url
