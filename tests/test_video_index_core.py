"""Public topics/video index contract for MyLibrary video notes.

An original URL, an archived note, and a local player are independent pieces of
evidence.  Registration reuses the stable video identity; it never consumes or
duplicates an already collected original link.
"""

from __future__ import annotations

import json
import io
from contextlib import redirect_stdout
from pathlib import Path

import pytest

from hydrolitagent.topics import cli
from hydrolitagent.topics.config import Ref, load_refs
from hydrolitagent.topics.scan import video_paths


YOUTUBE_ID = "youtube-Ab_cd-0123Z"
SHORT = "https://youtu.be/Ab_cd-0123Z?si=fixture"
WATCH = "https://www.youtube.com/watch?v=Ab_cd-0123Z"
BV = "BV1REx46NEc4"


def _vault(tmp_path: Path) -> Path:
    vault = tmp_path / "vault"
    (vault / ".obsidian").mkdir(parents=True)
    with redirect_stdout(io.StringIO()):
        assert cli.main(["config", "show", "--vault", str(vault), "--json"]) == 0
        assert cli.main(["list", "--vault", str(vault), "--json"]) == 0
    return vault


def _new_topic(vault: Path, slug: str, title: str) -> None:
    with redirect_stdout(io.StringIO()):
        assert cli.main([
            "new", slug, "--title", title, "--vault", str(vault), "--json",
        ]) == 0


def _note(vault: Path, name: str, *, key: str, title: str,
          platform: str = "youtube", player: str | None = None) -> Path:
    path = vault / "sources" / "videos" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    line = 'source_id: "video:' + key + '"\n'
    text = "---\ntitle: " + json.dumps(title, ensure_ascii=False) + "\n" + line
    text += "platform: " + platform + "\n---\n\n# " + title + "\n"
    if player:
        text = text.replace("\n---\n\n", "\n---\n\n[▶ 打开交互式视频笔记](<" + player + ">)\n\n")
    path.write_text(text, encoding="utf-8")
    return path


def test_custom_title_and_sub_are_preserved_in_topic_refs(tmp_path, capsys):
    vault = _vault(tmp_path)
    _new_topic(vault, "demo", "Demo")
    mapping = vault / "topics" / "demo" / "mapping.toml"
    mapping.write_text(
        'topic = "demo"\n'
        'title = "Demo"\n'
        'themes = []\n'
        'videos = []\n'
        "\n[subtopics.method]\n"
        'title = "Method"\n'
        "videos = []\n",
        encoding="utf-8",
    )

    assert cli.main([
        "add", "demo", SHORT, "--title", "Original title",
        "--sub", "method", "--vault", str(vault), "--json",
    ]) == 0
    capsys.readouterr()
    refs = load_refs(vault / "topics" / "demo" / "refs.toml")[0]
    assert refs == (
        Ref("link", "https://youtu.be/Ab_cd-0123Z",
            "Original title", "method"),
    )


def test_preexisting_youtube_link_and_note_keep_one_original_and_one_video(tmp_path, capsys):
    vault = _vault(tmp_path)
    _new_topic(vault, "demo", "Demo")
    assert cli.main(["add", "demo", SHORT, "--vault", str(vault), "--json"]) == 0
    capsys.readouterr()

    note = _note(vault, "Synthetic（" + YOUTUBE_ID + "）.md",
                 key=YOUTUBE_ID, title="Original note")
    assert cli.main(["add", "demo", SHORT, "--vault", str(vault), "--json"]) == 0
    capsys.readouterr()
    assert cli.main(["add", "demo", WATCH, "--vault", str(vault), "--json"]) == 0
    capsys.readouterr()

    refs, warnings = load_refs(vault / "topics" / "demo" / "refs.toml")
    assert warnings == ()
    values = [(ref.kind, ref.value) for ref in refs]
    assert ("link", "https://youtu.be/Ab_cd-0123Z") in values
    assert values.count(("video", YOUTUBE_ID)) == 1
    assert sum(kind == "link" for kind, _ in values) == 1
    assert cli.main(["build", "--topic", "demo", "--vault", str(vault), "--json"]) == 0
    rendered = (vault / "topics" / "_generated" / "demo.md").read_text(encoding="utf-8")
    assert "Original note" in rendered
    assert rendered.count(note.name) == 1


def test_default_placeholder_is_link_only_until_deliberate_link_flag(tmp_path, capsys):
    vault = _vault(tmp_path)
    _new_topic(vault, "demo", "Demo")
    assert cli.main(["add", "demo", SHORT, "--vault", str(vault), "--json"]) == 0
    capsys.readouterr()
    refs = load_refs(vault / "topics" / "demo" / "refs.toml")[0]
    assert [(ref.kind, ref.title) for ref in refs] == [(
        "link", "YouTube · Ab_cd-0123Z"
    )]

    _note(vault, "Synthetic（" + YOUTUBE_ID + "）.md",
          key=YOUTUBE_ID, title="Existing note")
    assert cli.main([
        "add", "demo", SHORT, "--as-link", "--vault", str(vault), "--json",
    ]) == 0
    refs = load_refs(vault / "topics" / "demo" / "refs.toml")[0]
    assert [(ref.kind, ref.value) for ref in refs] == [
        ("link", "https://youtu.be/Ab_cd-0123Z")
    ]
    assert not any(ref.kind == "video" for ref in refs)


def test_bv_note_url_is_not_required_and_player_is_optional(tmp_path, capsys):
    vault = _vault(tmp_path)
    _new_topic(vault, "demo", "Demo")
    mapping = vault / "topics" / "demo" / "mapping.toml"
    mapping.write_text(
        'topic = "demo"\n'
        'title = "Demo"\n'
        'themes = []\n'
        f'videos = ["{BV}"]\n',
        encoding="utf-8",
    )
    _note(vault, "Lecture（BV1REx46NEc4）.md",
          key=BV, title="BV lecture", platform="bilibili")

    assert cli.main(["build", "--topic", "demo", "--vault", str(vault), "--json"]) == 0
    capsys.readouterr()
    rendered = (vault / "topics" / "_generated" / "demo.md").read_text(encoding="utf-8")
    assert "BV lecture" in rendered
    assert "http://" not in rendered and "https://" not in rendered
    assert "打开交互式视频笔记" not in rendered


@pytest.mark.parametrize(
    "explicit_id",
    ["local-1234567890", "BV1wP1TzXEMW"],
)
def test_explicit_source_id_does_not_match_different_bv_in_filename(
    tmp_path, explicit_id
):
    vault = _vault(tmp_path)
    folder = vault / "sources" / "videos"
    folder.mkdir(parents=True)
    note = folder / "Filename mentions（BV1REx46NEc4）.md"
    note.write_text(
        "---\n"
        'title: "Explicitly different video"\n'
        'source_id: "video:' + explicit_id + '"\n'
        "platform: bilibili\n"
        "---\n正文\n",
        encoding="utf-8",
    )

    assert video_paths(vault, BV) == []


def test_legacy_missing_source_id_falls_back_to_bv_filename(tmp_path):
    vault = _vault(tmp_path)
    folder = vault / "sources" / "videos"
    folder.mkdir(parents=True)
    note = folder / "Legacy lecture（BV1REx46NEc4）.md"
    note.write_text(
        "---\ntitle: Legacy lecture\nplatform: bilibili\n---\n正文\n",
        encoding="utf-8",
    )

    assert video_paths(vault, BV) == [note]


def test_standalone_bv_url_and_note_are_grouped_once(tmp_path, capsys):
    vault = _vault(tmp_path)
    _new_topic(vault, "bilibili", "Bilibili")
    custom_title = "My Bilibili bookmark"
    original_url = "https://www.bilibili.com/video/" + BV
    assert cli.main([
        "add", "bilibili", original_url,
        "--title", custom_title,
        "--vault", str(vault), "--json",
    ]) == 0
    capsys.readouterr()

    mapping = vault / "topics" / "bilibili" / "mapping.toml"
    mapping.write_text(
        'topic = "bilibili"\n'
        'title = "Bilibili"\n'
        'themes = []\n'
        f'videos = ["{BV}"]\n',
        encoding="utf-8",
    )
    note = _note(
        vault,
        "Bilibili lecture（" + BV + "）.md",
        key=BV,
        title="Bilibili lecture",
        platform="bilibili",
    )
    refs_before, warnings = load_refs(vault / "topics" / "bilibili" / "refs.toml")
    assert warnings == ()
    assert [(ref.kind, ref.value, ref.title) for ref in refs_before] == [
        ("link", original_url, custom_title)
    ]

    assert cli.main([
        "build", "--topic", "bilibili", "--vault", str(vault), "--json",
    ]) == 0
    capsys.readouterr()
    rendered = (
        vault / "topics" / "_generated" / "bilibili.md"
    ).read_text(encoding="utf-8")
    video_section = rendered.split("## 视频", 1)[1].split("## ", 1)[0]
    matching = [
        line for line in video_section.splitlines()
        if original_url in line and note.name in line
    ]
    assert len(matching) == 1
    assert custom_title in matching[0]


def test_comments_and_idempotent_rendering_preserve_mapping(tmp_path, capsys):
    vault = _vault(tmp_path)
    _new_topic(vault, "demo", "Demo")
    refs = vault / "topics" / "demo" / "refs.toml"
    refs.write_text(
        "# keep this comment\n"
        "[[ref]]\n"
        'kind = "link"\n'
        'value = "https://example.org/report"\n'
        'title = "Report"\n',
        encoding="utf-8",
    )
    assert cli.main(["build", "--topic", "demo", "--vault", str(vault), "--json"]) == 0
    capsys.readouterr()
    page = vault / "topics" / "_generated" / "demo.md"
    first = page.read_bytes()
    assert cli.main(["build", "--topic", "demo", "--vault", str(vault), "--json"]) == 0
    capsys.readouterr()
    assert page.read_bytes() == first
    assert "# keep this comment" in refs.read_text(encoding="utf-8")


def test_cli_show_videos_is_stable_union_across_mapping_subtopics_and_refs(tmp_path, capsys):
    vault = _vault(tmp_path)
    _new_topic(vault, "demo", "Demo")
    mapping = vault / "topics" / "demo" / "mapping.toml"
    mapping.write_text(
        'topic = "demo"\n'
        'title = "Demo"\n'
        'themes = []\n'
        'videos = ["top-video", "shared-video"]\n'
        "\n[subtopics.method]\n"
        'title = "Method"\n'
        'videos = ["sub-video", "shared-video"]\n',
        encoding="utf-8",
    )
    (vault / "topics" / "demo" / "refs.toml").write_text(
        '[[ref]]\nkind = "video"\nvalue = "shared-video"\n'
        'title = "Shared"\n'
        'sub = "method"\n'
        '\n[[ref]]\nkind = "video"\nvalue = "ref-video"\n',
        encoding="utf-8",
    )

    from hydrolitagent.topics.config import load_refs
    refs, ref_warnings = load_refs(vault / "topics" / "demo" / "refs.toml")
    assert ref_warnings == ()
    assert [ref.value for ref in refs] == ["shared-video", "ref-video"]
    assert cli.main(["show", "demo", "--vault", str(vault), "--json"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["videos"] == [
        "top-video", "shared-video", "sub-video", "ref-video"
    ]


def test_duplicate_explicit_youtube_source_id_conflicts_across_notes(tmp_path, capsys):
    vault = _vault(tmp_path)
    folder = vault / "sources" / "videos"
    folder.mkdir(parents=True)
    (folder / "First.md").write_text(
        "---\ntitle: First\n"
        'source_id: "video:' + YOUTUBE_ID + '"\n'
        "platform: youtube\n---\n",
        encoding="utf-8",
    )
    (folder / "Second.md").write_text(
        "---\ntitle: Second\n"
        'source_id: "video:' + YOUTUBE_ID + '"\n'
        "platform: youtube\n---\n",
        encoding="utf-8",
    )

    _new_topic(vault, "demo", "Demo")
    generated = vault / "topics" / "_generated" / "demo.md"
    before = generated.read_bytes()
    assert cli.main([
        "add", "demo", "https://youtu.be/Ab_cd-0123Z",
        "--vault", str(vault), "--json",
    ]) == 2
    report = json.loads(capsys.readouterr().out)
    assert report["ok"] is False
    assert report["exit_code"] == 2
    assert "DUPLICATE_VIDEO" in report["error"]
    refs = load_refs(vault / "topics" / "demo" / "refs.toml")[0]
    assert refs == ()
    assert generated.read_bytes() == before


@pytest.mark.parametrize("video_values", [
    '["First", "Second"]',
    '["First"]',
])
def test_duplicate_filename_stems_are_reported_by_direct_build(
    tmp_path, capsys, video_values
):
    vault = _vault(tmp_path)
    _new_topic(vault, "demo", "Demo")
    mapping = vault / "topics" / "demo" / "mapping.toml"
    folder = vault / "sources" / "videos"
    folder.mkdir(parents=True)
    (folder / "First.md").write_text(
        "---\ntitle: First\n"
        'source_id: "video:' + YOUTUBE_ID + '"\n'
        "platform: youtube\n---\n",
        encoding="utf-8",
    )
    (folder / "Second.md").write_text(
        "---\ntitle: Second\n"
        'source_id: "video:' + YOUTUBE_ID + '"\n'
        "platform: youtube\n---\n",
        encoding="utf-8",
    )
    mapping.write_text(
        'topic = "demo"\n'
        'title = "Demo"\n'
        'themes = []\n'
        f"videos = {video_values}\n",
        encoding="utf-8",
    )
    (vault / "topics" / "demo" / "refs.toml").write_text(
        '[[ref]]\n'
        'kind = "link"\n'
        'value = "https://youtu.be/Ab_cd-0123Z"\n',
        encoding="utf-8",
    )

    report = cli.build(vault, topic="demo")
    capsys.readouterr()
    assert any(
        conflict["code"] == "DUPLICATE_VIDEO"
        for conflict in report["conflicts"]
    )
    rendered = (
        vault / "topics" / "_generated" / "demo.md"
    ).read_text(encoding="utf-8")
    video_section = rendered.split("## 视频", 1)[1].split("\n## ", 1)[0]
    assert "https://youtu.be/Ab_cd-0123Z" not in video_section
    assert len([line for line in video_section.splitlines() if line.startswith("- ")]) <= 2
    link_section = rendered.split("## 链接", 1)[1].split("\n## ", 1)[0]
    assert "https://youtu.be/Ab_cd-0123Z" in link_section


def test_local_note_unique_filename_stem_is_a_valid_legacy_alias(tmp_path, capsys):
    vault = _vault(tmp_path)
    folder = vault / "sources" / "videos"
    folder.mkdir(parents=True)
    note = folder / "youtube-lecture.md"
    note.write_text(
        "---\ntitle: Local lecture\n"
        'source_id: "video:local-1234567890"\n'
        "platform: local\n---\n",
        encoding="utf-8",
    )
    _new_topic(vault, "demo", "Demo")
    mapping = vault / "topics" / "demo" / "mapping.toml"
    mapping.write_text(
        'topic = "demo"\n'
        'title = "Demo"\n'
        'themes = []\n'
        'videos = ["youtube-lecture"]\n',
        encoding="utf-8",
    )

    assert cli.main([
        "build", "--topic", "demo", "--vault", str(vault), "--json",
    ]) == 0
    capsys.readouterr()
    rendered = (
        vault / "topics" / "_generated" / "demo.md"
    ).read_text(encoding="utf-8")
    video_section = rendered.split("## 视频", 1)[1].split("\n## ", 1)[0]
    assert "Local lecture" in video_section
    assert note.name in video_section


def _vault_snapshot(vault: Path) -> dict[str, bytes]:
    return {
        path.relative_to(vault).as_posix(): path.read_bytes()
        for path in sorted(vault.rglob("*"))
        if path.is_file()
    }


@pytest.mark.parametrize(
    "source,extra",
    [
        ("https://example.org/article", []),
        (SHORT, ["--as-link"]),
        (BV, []),
    ],
)
def test_add_auto_build_preserves_refs_and_vault_on_protected_page(
    tmp_path, capsys, source, extra
):
    vault = _vault(tmp_path)
    _new_topic(vault, "demo", "Demo")
    generated = vault / "topics" / "_generated" / "demo.md"
    assert generated.is_file()
    generated.write_text("MANUAL-PROTECTED-PAGE\n", encoding="utf-8")
    before = _vault_snapshot(vault)
    refs_before = (vault / "topics" / "demo" / "refs.toml").read_bytes()

    code = cli.main([
        "add", "demo", source, "--title", "Deferred bookmark",
        *extra, "--vault", str(vault), "--json",
    ])
    report = json.loads(capsys.readouterr().out)

    assert code == 2
    assert report["ok"] is False
    assert generated.read_bytes() == before[
        "topics/_generated/demo.md"
    ]
    assert (vault / "topics" / "demo" / "refs.toml").read_bytes() == refs_before
    assert _vault_snapshot(vault) == before


@pytest.mark.parametrize(
    "source,extra",
    [
        ("https://example.org/deferred", []),
        (SHORT, ["--as-link"]),
        (BV, []),
    ],
)
def test_add_no_build_registers_without_touching_protected_page(
    tmp_path, capsys, source, extra
):
    vault = _vault(tmp_path)
    _new_topic(vault, "demo", "Demo")
    generated = vault / "topics" / "_generated" / "demo.md"
    assert generated.is_file()
    generated.write_text("MANUAL-PROTECTED-PAGE\n", encoding="utf-8")
    protected = generated.read_bytes()
    refs_before = (vault / "topics" / "demo" / "refs.toml").read_bytes()

    code = cli.main([
        "add", "demo", source, "--title", "Deferred bookmark",
        *extra, "--no-build", "--vault", str(vault), "--json",
    ])
    report = json.loads(capsys.readouterr().out)

    assert code == 0
    assert report["ok"] is True
    assert report["dry_run"] is False
    assert generated.read_bytes() == protected
    refs_after = (vault / "topics" / "demo" / "refs.toml").read_bytes()
    assert refs_after != refs_before


@pytest.mark.parametrize("source_kind", ["youtube-link", "pdf-move"])
def test_add_rejects_missing_manifest_hash_before_any_mutation(
    tmp_path, capsys, source_kind
):
    vault = _vault(tmp_path)
    _new_topic(vault, "demo", "Demo")
    manifest = vault / "topics" / "_generated" / ".topics-layer.json"
    data = json.loads(manifest.read_text(encoding="utf-8"))
    data["files"].pop("demo.md", None)
    manifest.write_text(
        json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    before = _vault_snapshot(vault)

    if source_kind == "youtube-link":
        args = [
            "add", "demo", "https://youtu.be/Ab_cd-0123Z",
            "--as-link", "--vault", str(vault), "--json",
        ]
        original = None
    else:
        original = tmp_path / "outside-source.pdf"
        original.write_bytes(b"%PDF-1.4\noutside source\n")
        args = [
            "add", "demo", str(original),
            "--move", "--vault", str(vault), "--json",
        ]

    code = cli.main(args)
    report = json.loads(capsys.readouterr().out)
    assert code == 2
    assert report["ok"] is False
    assert _vault_snapshot(vault) == before
    if original is not None:
        assert original.exists()
        assert original.read_bytes() == b"%PDF-1.4\noutside source\n"


def test_without_source_id_two_bv_filename_stems_report_duplicate_not_video(
    tmp_path, capsys
):
    vault = _vault(tmp_path)
    folder = vault / "sources" / "videos"
    folder.mkdir(parents=True)
    for name in ("First（BV1REx46NEc4）", "Second（BV1REx46NEc4）"):
        (folder / (name + ".md")).write_text(
            "---\ntitle: " + name.split("（", 1)[0] + "\n"
            "platform: bilibili\n---\n",
            encoding="utf-8",
        )
    _new_topic(vault, "demo", "Demo")
    mapping = vault / "topics" / "demo" / "mapping.toml"
    mapping.write_text(
        'topic = "demo"\n'
        'title = "Demo"\n'
        'themes = []\n'
        'videos = ["First（BV1REx46NEc4）"]\n',
        encoding="utf-8",
    )
    refs = vault / "topics" / "demo" / "refs.toml"
    refs.write_text(
        '[[ref]]\n'
        'kind = "link"\n'
        'value = "https://www.bilibili.com/video/BV1REx46NEc4/"\n',
        encoding="utf-8",
    )

    report = cli.build(vault, topic="demo")
    capsys.readouterr()
    assert any(
        conflict["code"] == "DUPLICATE_VIDEO"
        for conflict in report["conflicts"]
    )
    rendered = (
        vault / "topics" / "_generated" / "demo.md"
    ).read_text(encoding="utf-8")
    video_section = rendered.split("## 视频", 1)[1].split("\n## ", 1)[0]
    assert "https://www.bilibili.com/video/BV1REx46NEc4/" not in video_section
    assert "First（BV1REx46NEc4）.md" not in video_section
    assert "Second（BV1REx46NEc4）.md" not in video_section
    link_section = rendered.split("## 链接", 1)[1].split("\n## ", 1)[0]
    assert "https://www.bilibili.com/video/BV1REx46NEc4/" in link_section


def test_explicit_bv_identity_wins_over_competing_legacy_stem(
    tmp_path, capsys
):
    vault = _vault(tmp_path)
    folder = vault / "sources" / "videos"
    folder.mkdir(parents=True)
    legacy = folder / "First（BV1REx46NEc4）.md"
    legacy.write_text(
        "---\ntitle: Legacy name\nplatform: bilibili\n---\n",
        encoding="utf-8",
    )
    explicit = folder / "Second.md"
    explicit.write_text(
        "---\ntitle: Explicit BV\n"
        'source_id: "video:BV1REx46NEc4"\n'
        "platform: bilibili\n---\n",
        encoding="utf-8",
    )
    _new_topic(vault, "demo", "Demo")
    mapping = vault / "topics" / "demo" / "mapping.toml"
    mapping.write_text(
        'topic = "demo"\n'
        'title = "Demo"\n'
        'themes = []\n'
        'videos = ["First（BV1REx46NEc4）", "BV1REx46NEc4"]\n',
        encoding="utf-8",
    )

    report = cli.build(vault, topic="demo")
    capsys.readouterr()
    assert not any(
        conflict["code"] == "DUPLICATE_VIDEO"
        for conflict in report["conflicts"]
    )
    rendered = (
        vault / "topics" / "_generated" / "demo.md"
    ).read_text(encoding="utf-8")
    video_section = rendered.split("## 视频", 1)[1].split("\n## ", 1)[0]
    assert explicit.name in video_section
    assert legacy.name not in video_section
