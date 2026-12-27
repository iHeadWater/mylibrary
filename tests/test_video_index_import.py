"""RED tests for scoped local video import and topic membership."""

import json
import io
from contextlib import redirect_stdout
from pathlib import Path
import os

import pytest

from hydrolitagent.literature.video_notes import __main__ as pc
from hydrolitagent.literature.video_notes import links
from hydrolitagent.topics import cli
from hydrolitagent.topics.config import load_refs


LOCAL_ID = "local-1234567890"
LOCAL_TITLE = "Synthetic local lecture"
YOUTUBE_ID = "youtube-Ab_cd-0123Z"
YOUTUBE_TITLE = "Synthetic YouTube lecture"
COLLECTED_TITLE = "My physics bookmark"
YOUTUBE_SHORT = "https://youtu.be/Ab_cd-0123Z?si=discard"
YOUTUBE_CANONICAL = "https://youtu.be/Ab_cd-0123Z"


def _vault(tmp_path: Path) -> Path:
    vault = tmp_path / "vault"
    (vault / ".obsidian").mkdir(parents=True)
    with redirect_stdout(io.StringIO()):
        assert cli.main(["config", "show", "--vault", str(vault), "--json"]) == 0
        assert cli.main(["list", "--vault", str(vault), "--json"]) == 0
    return vault


def _topic(vault: Path, slug: str, title: str) -> None:
    with redirect_stdout(io.StringIO()):
        assert cli.main([
            "new", slug, "--title", title, "--vault", str(vault), "--json",
        ]) == 0


def _brief_work(tmp_path: Path, *, html: bool = True) -> Path:
    work = tmp_path / "synthetic-work"
    brief = work / "modes" / "brief"
    brief.mkdir(parents=True)
    meta = {
        "id": LOCAL_ID,
        "source": "file",
        "title": LOCAL_TITLE,
        "date": "2026-12-27",
        "duration": 42,
        "webpage_url": None,
        "source_path": None,
    }
    work.joinpath("meta.json").write_text(json.dumps(meta), encoding="utf-8")
    brief.joinpath("meta.json").write_text(json.dumps(meta), encoding="utf-8")
    brief.joinpath("note.md").write_text(
        "---\ntitle: " + json.dumps(LOCAL_TITLE, ensure_ascii=False) + "\n"
        'source_id: "video:' + LOCAL_ID + '"\n'
        "platform: local\n---\n\n# " + LOCAL_TITLE + "\n\nSynthetic brief.\n",
        encoding="utf-8",
    )
    if html:
        brief.joinpath("note.html").write_text(
            '<html><body><video src="../media.mp4"></video></body></html>',
            encoding="utf-8",
        )
    return work


def _import_args(work: Path, vault: Path, *extra: str) -> list[str]:
    return [
        "import", "--work-dir", str(work), "--mode", "brief",
        "--vault", str(vault), "--json", *extra,
    ]


def _file_snapshot(vault: Path) -> dict[str, bytes]:
    return {
        path.relative_to(vault).as_posix(): path.read_bytes()
        for path in sorted(vault.rglob("*"))
        if path.is_file()
    }


def test_preview_match_topics_registered_path_and_selected_subset(tmp_path, capsys):
    vault = _vault(tmp_path)
    _topic(vault, "alpha", "Alpha")
    _topic(vault, "beta", "Beta")
    with redirect_stdout(io.StringIO()):
        assert cli.main([
            "new", "registered", "--title", "Registered",
            "--path", "elsewhere/registered", "--vault", str(vault), "--json",
        ]) == 0
    for slug in ("alpha", "beta", "registered"):
        with redirect_stdout(io.StringIO()):
            assert cli.main([
                "add", slug, LOCAL_ID, "--vault", str(vault), "--json",
            ]) == 0

    work = _brief_work(tmp_path)
    code = pc.main(_import_args(work, vault, "--match-topics"))
    assert code == 0
    report = json.loads(capsys.readouterr().out)
    assert report["ok"] is True
    assert report["dry_run"] is True
    assert report["matched_topics"] == ["alpha", "beta", "registered"]
    assert report["selected_topics"] == ["alpha", "beta", "registered"]
    assert not (vault / "sources" / "videos").exists()

    code = pc.main(_import_args(work, vault, "--topic", "beta"))
    assert code == 0
    report = json.loads(capsys.readouterr().out)
    assert report["dry_run"] is True
    assert report["selected_topics"] == ["beta"]


def test_scoped_import_registers_note_and_player_immediately_without_manual_add(tmp_path, capsys):
    vault = _vault(tmp_path)
    _topic(vault, "demo", "Demo")
    work = _brief_work(tmp_path)

    code = pc.main(_import_args(work, vault, "--topic", "demo", "--into-vault"))
    assert code == 0
    report = json.loads(capsys.readouterr().out)
    assert report["ok"] is True and report["dry_run"] is False

    refs = load_refs(vault / "topics" / "demo" / "refs.toml")[0]
    assert [ref.value for ref in refs if ref.kind == "video"] == [LOCAL_ID]
    generated = (vault / "topics" / "_generated" / "demo.md").read_text(encoding="utf-8")
    assert LOCAL_TITLE in generated
    assert "打开交互式视频笔记" in generated
    assert "https://" not in generated


def test_repeat_scoped_import_reuses_one_note_and_one_ref(tmp_path, capsys):
    vault = _vault(tmp_path)
    _topic(vault, "demo", "Demo")
    work = _brief_work(tmp_path)
    args = _import_args(work, vault, "--topic", "demo", "--into-vault")

    assert pc.main(args) == 0
    capsys.readouterr()
    log_path = vault / "log.md"
    first_log = log_path.read_bytes()
    assert pc.main(args) == 0
    capsys.readouterr()
    assert log_path.read_bytes() == first_log
    notes = list((vault / "sources" / "videos").glob("*.md"))
    assert len(notes) == 1
    refs = load_refs(vault / "topics" / "demo" / "refs.toml")[0]
    assert sum(ref.kind == "video" and ref.value == LOCAL_ID for ref in refs) == 1
    log_lines = log_path.read_text(encoding="utf-8").splitlines()
    assert sum(
        line.startswith("- 视频笔记「Synthetic local lecture」")
        for line in log_lines
    ) == 1


def test_local_note_without_url_or_player_remains_note_only(tmp_path, capsys):
    vault = _vault(tmp_path)
    _topic(vault, "demo", "Demo")
    work = _brief_work(tmp_path, html=False)
    assert pc.main(_import_args(work, vault, "--topic", "demo", "--into-vault")) == 0
    capsys.readouterr()
    notes = list((vault / "sources" / "videos").glob("*.md"))
    assert len(notes) == 1
    text = notes[0].read_text(encoding="utf-8")
    assert 'source_id: "video:' + LOCAL_ID + '"' in text
    assert "打开交互式视频笔记" not in text
    assert "https://" not in text


def test_no_html_link_retains_imported_note_but_not_player(tmp_path, capsys):
    vault = _vault(tmp_path)
    _topic(vault, "demo", "Demo")
    work = _brief_work(tmp_path)
    args = _import_args(work, vault, "--topic", "demo", "--into-vault", "--no-html-link")
    assert pc.main(args) == 0
    capsys.readouterr()
    notes = list((vault / "sources" / "videos").glob("*.md"))
    assert len(notes) == 1
    assert "打开交互式视频笔记" not in notes[0].read_text(encoding="utf-8")


def test_ambiguous_duplicate_notes_conflict_without_partial_success(tmp_path, capsys):
    vault = _vault(tmp_path)
    _topic(vault, "demo", "Demo")
    folder = vault / "sources" / "videos"
    folder.mkdir(parents=True)
    for name in ("One.md", "Two.md"):
        (folder / name).write_text(
            "---\ntitle: Duplicate\n"
            'source_id: "video:' + LOCAL_ID + '"\n'
            "platform: local\n---\n",
            encoding="utf-8",
        )
    work = _brief_work(tmp_path)
    refs_path = vault / "topics" / "demo" / "refs.toml"
    before_refs = refs_path.read_bytes()
    assert pc.main(_import_args(work, vault, "--topic", "demo", "--into-vault")) == 2
    capsys.readouterr()
    assert refs_path.read_bytes() == before_refs


def test_dirty_target_refuses_partial_scoped_import(tmp_path, capsys):
    vault = _vault(tmp_path)
    _topic(vault, "demo", "Demo")
    work = _brief_work(tmp_path)
    dest_dir = vault / "sources" / "videos"
    dest_dir.mkdir(parents=True)
    dest = dest_dir / ("2026-12-27 " + LOCAL_TITLE + ".md")
    dest.write_text("dirty user edit\n", encoding="utf-8")
    before = dest.read_bytes()

    assert pc.main(_import_args(work, vault, "--topic", "demo", "--into-vault")) == 2
    capsys.readouterr()
    assert dest.read_bytes() == before


def test_youtube_preview_and_scoped_multi_topic_import_no_manual_build(tmp_path, capsys):
    vault = _vault(tmp_path)
    _topic(vault, "alpha", "Alpha")
    _topic(vault, "beta", "Beta")
    with redirect_stdout(io.StringIO()):
        assert cli.main([
            "new", "registered", "--title", "Registered",
            "--path", "elsewhere/registered", "--vault", str(vault), "--json",
        ]) == 0
    for slug in ("alpha", "beta", "registered"):
        mapping = vault / ("elsewhere/registered" if slug == "registered" else "topics/" + slug) / "mapping.toml"
        mapping.write_text(
            'topic = "' + slug + '"\n'
            'title = "' + slug.title() + '"\n'
            'themes = []\n'
            'videos = []\n'
            "\n[subtopics.method]\n"
            'title = "Method"\n'
            'videos = []\n',
            encoding="utf-8",
        )

    work = tmp_path / "youtube-work"
    brief = work / "modes" / "brief"
    brief.mkdir(parents=True)
    meta = {
        "id": YOUTUBE_ID,
        "source": "youtube",
        "title": YOUTUBE_TITLE,
        "webpage_url": YOUTUBE_CANONICAL,
        "platform": "youtube",
        "duration": 42,
    }
    work.joinpath("meta.json").write_text(json.dumps(meta), encoding="utf-8")
    brief.joinpath("meta.json").write_text(json.dumps(meta), encoding="utf-8")
    brief.joinpath("note.md").write_text(
        "---\n"
        'title: "Synthetic YouTube lecture"\n'
        'source_id: "video:youtube-Ab_cd-0123Z"\n'
        "platform: youtube\n"
        "---\n\n# Synthetic YouTube lecture\n",
        encoding="utf-8",
    )
    brief.joinpath("note.html").write_text(
        '<html><body><video src="../media.mp4"></video></body></html>',
        encoding="utf-8",
    )

    for slug in ("alpha", "beta", "registered"):
        with redirect_stdout(io.StringIO()):
            assert cli.main([
                "add", slug, YOUTUBE_SHORT,
                "--title", COLLECTED_TITLE,
                "--sub", "method",
                "--vault", str(vault), "--json",
            ]) == 0

    preview_args = _import_args(work, vault, "--match-topics")
    assert pc.main(preview_args) == 0
    preview = json.loads(capsys.readouterr().out)
    assert preview["dry_run"] is True
    assert preview["matched_topics"] == ["alpha", "beta", "registered"]
    assert preview["selected_topics"] == ["alpha", "beta", "registered"]
    assert not (vault / "sources" / "videos").exists()

    for slug in ("alpha", "beta", "registered"):
        ref_path = (
            vault / ("elsewhere/registered" if slug == "registered" else "topics/" + slug)
            / "refs.toml"
        )
        refs, warnings = load_refs(ref_path)
        assert warnings == ()
        assert [(ref.kind, ref.value, ref.title, ref.sub) for ref in refs] == [
            ("link", YOUTUBE_CANONICAL, COLLECTED_TITLE, "method")
        ]

    unselected = vault / "topics" / "beta"
    beta_before = (unselected / "refs.toml").read_bytes()
    beta_generated_before = (
        vault / "topics" / "_generated" / "beta.md"
    ).read_bytes()

    args = _import_args(
        work, vault,
        "--topic", "alpha", "--topic", "registered", "--into-vault",
    )
    assert pc.main(args) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["ok"] is True and result["dry_run"] is False
    assert result["selected_topics"] == ["alpha", "registered"]
    first_alpha = (vault / "topics" / "_generated" / "alpha.md").read_bytes()
    first_registered = (
        vault / "topics" / "_generated" / "registered.md"
    ).read_bytes()

    name = "Synthetic YouTube lecture（youtube-Ab_cd-0123Z）"
    note = vault / "sources" / "videos" / (name + ".md")
    assert note.is_file()
    player_uri = (brief / "note.html").resolve().as_uri()
    for slug in ("alpha", "registered"):
        generated = vault / "topics" / "_generated" / (slug + ".md")
        text = generated.read_text(encoding="utf-8")
        video_section = text.split("## 视频", 1)[1].split("## ", 1)[0]
        video_lines = [
            line for line in video_section.splitlines()
            if YOUTUBE_CANONICAL in line
        ]
        assert len(video_lines) == 1
        row = video_lines[0]
        assert COLLECTED_TITLE in row
        assert YOUTUBE_TITLE not in row.split("](<", 1)[0]
        assert "Method" in row
        assert note.name in row
        assert YOUTUBE_CANONICAL in row
        assert player_uri in row
        assert text.count(YOUTUBE_CANONICAL) == 1
        if "## 链接" in text:
            link_section = text.split("## 链接", 1)[1].split("## ", 1)[0]
            assert YOUTUBE_CANONICAL not in link_section

    assert (unselected / "refs.toml").read_bytes() == beta_before
    assert (vault / "topics" / "_generated" / "beta.md").read_bytes() == beta_generated_before

    assert pc.main(args) == 0
    capsys.readouterr()
    assert (vault / "topics" / "_generated" / "alpha.md").read_bytes() == first_alpha
    assert (vault / "topics" / "_generated" / "registered.md").read_bytes() == first_registered
    for slug in ("alpha", "registered"):
        ref_path = (
            vault / ("elsewhere/registered" if slug == "registered" else "topics/" + slug)
            / "refs.toml"
        )
        refs, _ = load_refs(ref_path)
        assert sum(ref.kind == "video" and ref.value == YOUTUBE_ID for ref in refs) == 1


def test_dirty_generated_target_is_not_clobbered(tmp_path, capsys):
    vault = _vault(tmp_path)
    _topic(vault, "demo", "Demo")
    work = _brief_work(tmp_path)
    args = _import_args(work, vault, "--topic", "demo", "--into-vault")

    assert pc.main(args) == 0
    capsys.readouterr()
    generated = vault / "topics" / "_generated" / "demo.md"
    assert generated.is_file()
    generated.write_text("USER-PROTECTED-GENERATED-EDIT\n", encoding="utf-8")
    before = generated.read_bytes()

    assert pc.main(args) == 2
    capsys.readouterr()
    assert generated.read_bytes() == before


def test_scoped_build_failure_is_partial_and_retry_updates_both_topics(
    tmp_path, monkeypatch, capsys
):
    vault = _vault(tmp_path)
    _topic(vault, "alpha", "Alpha")
    _topic(vault, "beta", "Beta")
    work = _brief_work(tmp_path)
    args = _import_args(
        work, vault, "--topic", "alpha", "--topic", "beta", "--into-vault",
    )

    original_build = cli.build

    def fail_beta(vault_arg, topic=None, dry_run=False, **kwargs):
        if not dry_run and topic == "beta":
            return {
                "ok": False,
                "exit_code": 2,
                "error": "SCOPED_IMPORT_BUILD_FAILED",
                "dirty": [],
                "warnings": [],
            }
        return original_build(vault_arg, topic=topic, dry_run=dry_run, **kwargs)

    monkeypatch.setattr(cli, "build", fail_beta)
    assert pc.main(args) == 2
    report = json.loads(capsys.readouterr().out)
    assert report["ok"] is False
    assert report["partial"] is True
    assert report["recoverable"] is True
    assert report["failed"][0]["slug"] == "beta"
    assert report["failed"][0]["error"]
    assert "beta" in report["remaining_topics"]
    for slug in ("alpha", "beta"):
        refs = load_refs(vault / "topics" / slug / "refs.toml")[0]
        assert sum(ref.kind == "video" and ref.value == LOCAL_ID for ref in refs) == 1
    log_after_failure = (vault / "log.md").read_bytes()
    assert len(list((vault / "sources" / "videos").glob("*.md"))) == 1

    monkeypatch.setattr(cli, "build", original_build)
    assert pc.main(args) == 0
    retry = json.loads(capsys.readouterr().out)
    assert retry["ok"] is True
    assert retry["dry_run"] is False
    assert retry["selected_topics"] == ["alpha", "beta"]
    assert set(retry["verification"]) == {"alpha", "beta"}
    assert (vault / "log.md").read_bytes() == log_after_failure
    assert len(list((vault / "sources" / "videos").glob("*.md"))) == 1
    for slug in ("alpha", "beta"):
        refs = load_refs(vault / "topics" / slug / "refs.toml")[0]
        assert sum(ref.kind == "video" and ref.value == LOCAL_ID for ref in refs) == 1
        assert (vault / "topics" / "_generated" / f"{slug}.md").is_file()
    log_lines = (vault / "log.md").read_text(encoding="utf-8").splitlines()
    assert sum(line.startswith("- 视频笔记「Synthetic local lecture」") for line in log_lines) == 1


def test_scoped_refs_conflict_preserves_external_edit(tmp_path, monkeypatch, capsys):
    vault = _vault(tmp_path)
    _topic(vault, "alpha", "Alpha")
    _topic(vault, "beta", "Beta")
    work = _brief_work(tmp_path)
    args = _import_args(
        work, vault, "--topic", "alpha", "--topic", "beta", "--into-vault",
    )

    beta_refs = vault / "topics" / "beta" / "refs.toml"
    original_register_ref = cli.register_ref
    hook_called = False

    def edit_then_register(path, ref, *, old=None):
        nonlocal hook_called
        if not hook_called:
            hook_called = True
            conflict_text = beta_refs.read_text(encoding="utf-8") + (
                "\n[[ref]]\n"
                'kind = "link"\n'
                'value = "https://example.org/conflicting-edit"\n'
                'title = "Surviving external edit"\n'
            )
            beta_refs.write_text(conflict_text, encoding="utf-8")
        return original_register_ref(path, ref, old=old)

    monkeypatch.setattr(cli, "register_ref", edit_then_register)
    assert pc.main(args) == 2
    report = json.loads(capsys.readouterr().out)
    assert report["ok"] is False
    assert report["partial"] is True
    assert report["failed"][0]["slug"] == "beta"
    assert set(report["remaining_topics"]) == {"alpha", "beta"}
    text = beta_refs.read_text(encoding="utf-8")
    assert "Surviving external edit" in text
    assert "https://example.org/conflicting-edit" in text
    beta_refs_values = load_refs(beta_refs)[0]
    assert not any(ref.kind == "video" and ref.value == LOCAL_ID for ref in beta_refs_values)


def test_match_topics_write_is_rejected_without_changes(tmp_path, capsys):
    vault = _vault(tmp_path)
    _topic(vault, "alpha", "Alpha")
    work = _brief_work(tmp_path)
    before = _file_snapshot(vault)

    assert pc.main(
        _import_args(work, vault, "--match-topics", "--into-vault")
    ) == 2
    report = json.loads(capsys.readouterr().out)
    assert report["ok"] is False
    assert report["dry_run"] is False
    assert report["selected_topics"] == []
    assert "MATCH_TOPICS" in report["error"] or "SELECTION" in report["error"]
    assert _file_snapshot(vault) == before


def test_plain_human_preview_and_write_print_note_path(tmp_path, capsys):
    vault = _vault(tmp_path)
    _topic(vault, "demo", "Demo")
    work = _brief_work(tmp_path)

    preview = ["import", "--work-dir", str(work), "--mode", "brief",
               "--vault", str(vault), "--topic", "demo"]
    assert pc.main(preview) == 0
    preview_text = capsys.readouterr().out
    assert "Synthetic local lecture" in preview_text

    write = preview + ["--into-vault"]
    assert pc.main(write) == 0
    write_text = capsys.readouterr().out
    assert "Synthetic local lecture" in write_text
    assert (vault / "sources" / "videos").is_dir()


@pytest.mark.parametrize("broken_target", ["directory", "inline", "manifest"])
def test_selected_topic_preflight_rejects_predictable_bad_target(
    tmp_path, capsys, broken_target
):
    vault = _vault(tmp_path)
    _topic(vault, "alpha", "Alpha")
    _topic(vault, "beta", "Beta")
    work = _brief_work(tmp_path)

    for slug in ("alpha", "beta"):
        assert cli.main([
            "build", "--topic", slug, "--vault", str(vault), "--json",
        ]) == 0
    capsys.readouterr()

    beta_refs = vault / "topics" / "beta" / "refs.toml"
    if broken_target == "directory":
        beta_refs.unlink()
        beta_refs.mkdir()
    elif broken_target == "inline":
        beta_refs.write_text("ref = []\n", encoding="utf-8")
    else:
        manifest = vault / "topics" / "_generated" / ".topics-layer.json"
        data = json.loads(manifest.read_text(encoding="utf-8"))
        data["files"].pop("beta.md", None)
        manifest.write_text(
            json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )

    before = _file_snapshot(vault)
    preview = _import_args(
        work, vault, "--topic", "alpha", "--topic", "beta",
    )
    assert pc.main(preview) == 2
    preview_report = json.loads(capsys.readouterr().out)
    assert preview_report["ok"] is False
    assert preview_report["error"]
    assert _file_snapshot(vault) == before

    write = _import_args(
        work, vault, "--topic", "alpha", "--topic", "beta", "--into-vault",
    )
    assert pc.main(write) == 2
    write_report = json.loads(capsys.readouterr().out)
    assert write_report["ok"] is False
    assert write_report["error"]
    assert _file_snapshot(vault) == before


def test_hardlinked_unrelated_card_survives_scoped_import_attempt(
    tmp_path, capsys
):
    vault = _vault(tmp_path)
    _topic(vault, "demo", "Demo")
    work = _brief_work(tmp_path)
    card = tmp_path / "unrelated-card.md"
    card.write_text("CARD-ORIGINAL\n", encoding="utf-8")
    log = vault / "log.md"
    os.link(card, log)
    card_before = card.read_bytes()
    before = _file_snapshot(vault)

    code = pc.main(_import_args(
        work, vault, "--topic", "demo", "--into-vault",
    ))
    report = json.loads(capsys.readouterr().out)
    assert card.read_bytes() == card_before

    if code == 0:
        assert report["ok"] is True
        assert log.read_bytes() != card_before
    else:
        assert report["ok"] is False
        assert report["error"]
        assert _file_snapshot(vault) == before


def test_no_html_link_removes_attached_draft_marker_only_from_published_note(
    tmp_path, capsys
):
    vault = _vault(tmp_path)
    _topic(vault, "demo", "Demo")
    work = _brief_work(tmp_path)
    brief = work / "modes" / "brief"
    note = brief / "note.md"
    text = note.read_text(encoding="utf-8")
    uri = (brief / "note.html").resolve().as_uri()
    attached = links.attach(text, uri)
    assert "▶ 打开交互式视频笔记" in attached
    note.write_text(attached, encoding="utf-8")
    draft_before = note.read_bytes()

    assert pc.main(_import_args(
        work, vault, "--topic", "demo", "--into-vault", "--no-html-link",
    )) == 0
    capsys.readouterr()
    published = next((vault / "sources" / "videos").glob("*.md"))
    assert "▶ 打开交互式视频笔记" not in published.read_text(encoding="utf-8")
    generated = (vault / "topics" / "_generated" / "demo.md").read_text(
        encoding="utf-8"
    )
    assert "打开交互式视频笔记" not in generated
    assert note.read_bytes() == draft_before


def test_subtopic_inline_empty_refs_preview_write_and_repeat(tmp_path, capsys):
    vault = _vault(tmp_path)
    _topic(vault, "demo", "Demo")
    mapping = vault / "topics" / "demo" / "mapping.toml"
    mapping.write_text(
        'topic = "demo"\n'
        'title = "Demo"\n'
        'themes = []\n'
        'videos = []\n'
        "\n[subtopics.learning]\n"
        'title = "Learning"\n'
        f'videos = ["{LOCAL_ID}"]\n',
        encoding="utf-8",
    )
    refs = vault / "topics" / "demo" / "refs.toml"
    refs.write_text("ref = []\n", encoding="utf-8")
    work = _brief_work(tmp_path)

    for slug in ("demo",):
        assert cli.main([
            "build", "--topic", slug, "--vault", str(vault), "--json",
        ]) == 0
    capsys.readouterr()
    refs_before = refs.read_bytes()

    preview_args = _import_args(
        work, vault, "--match-topics",
    )
    assert pc.main(preview_args) == 0
    preview = json.loads(capsys.readouterr().out)
    assert preview["ok"] is True
    assert preview["dry_run"] is True
    assert preview["selected_topics"] == ["demo"]
    assert refs.read_bytes() == refs_before
    assert not (vault / "sources" / "videos").exists()

    write_args = _import_args(
        work, vault, "--topic", "demo", "--into-vault",
    )
    assert pc.main(write_args) == 0
    first = json.loads(capsys.readouterr().out)
    assert first["ok"] is True
    assert first["dry_run"] is False
    assert refs.read_bytes() == refs_before

    generated = vault / "topics" / "_generated" / "demo.md"
    page_before = generated.read_bytes()
    text = generated.read_text(encoding="utf-8")
    video_section = text.split("## 视频", 1)[1].split("\n## ", 1)[0]
    rows = [line for line in video_section.splitlines() if line.startswith("- ")]
    assert len(rows) == 1
    assert LOCAL_TITLE in rows[0]
    assert "Learning" in rows[0]

    assert pc.main(write_args) == 0
    repeat = json.loads(capsys.readouterr().out)
    assert repeat["ok"] is True
    assert refs.read_bytes() == refs_before
    assert generated.read_bytes() == page_before


def test_bilibili_legacy_stem_discovery_does_not_rebind_demo(tmp_path, capsys):
    bv = "BV1REx46NEc4"
    vault = _vault(tmp_path)
    _topic(vault, "a", "A")
    _topic(vault, "b", "B")

    work = tmp_path / "bilibili-work"
    brief = work / "modes" / "brief"
    brief.mkdir(parents=True)
    meta = {
        "id": bv,
        "source": "bilibili",
        "title": "Demo",
        "date": "2026-12-27",
        "duration": 42,
        "webpage_url": "https://www.bilibili.com/video/" + bv,
    }
    work.joinpath("meta.json").write_text(
        json.dumps(meta, ensure_ascii=False), encoding="utf-8",
    )
    brief.joinpath("meta.json").write_text(
        json.dumps(meta, ensure_ascii=False), encoding="utf-8",
    )
    brief.joinpath("note.md").write_text(
        "---\ntitle: Demo\n"
        'source_id: "video:' + bv + '"\n'
        "platform: bilibili\n"
        "duration_s: 42\n"
        "---\n\n# Demo\n",
        encoding="utf-8",
    )
    brief.joinpath("note.html").write_text(
        '<html><body><video src="../media.mp4"></video></body></html>',
        encoding="utf-8",
    )

    assert pc.main(_import_args(
        work, vault, "--topic", "b", "--into-vault",
    )) == 0
    capsys.readouterr()

    folder = vault / "sources" / "videos"
    legacy = folder / "First（BV1REx46NEc4）.md"
    legacy.write_text(
        "---\ntitle: First\nplatform: bilibili\n---\n",
        encoding="utf-8",
    )
    mapping_a = vault / "topics" / "a" / "mapping.toml"
    mapping_a.write_text(
        'topic = "a"\n'
        'title = "A"\n'
        'themes = []\n'
        'videos = ["First（BV1REx46NEc4）"]\n',
        encoding="utf-8",
    )

    assert cli.main([
        "build", "--topic", "a", "--vault", str(vault), "--json",
    ]) == 0
    capsys.readouterr()
    page_a = (vault / "topics" / "_generated" / "a.md").read_text(
        encoding="utf-8",
    )
    assert "Demo" in page_a

    refs_a = vault / "topics" / "a" / "refs.toml"
    refs_before = refs_a.read_bytes()

    preview = _import_args(work, vault, "--match-topics")
    assert pc.main(preview) == 0
    preview_report = json.loads(capsys.readouterr().out)
    assert preview_report["matched_topics"] == ["a", "b"]
    assert refs_a.read_bytes() == refs_before

    assert pc.main(_import_args(
        work, vault, "--topic", "a", "--into-vault",
    )) == 0
    write_report = json.loads(capsys.readouterr().out)
    assert write_report["ok"] is True
    assert refs_a.read_bytes() == refs_before

    show = cli.show_topic(vault, "a")
    assert show["videos"] == ["First（BV1REx46NEc4）"]
    page_after = (vault / "topics" / "_generated" / "a.md").read_text(
        encoding="utf-8",
    )
    video_section = page_after.split("## 视频", 1)[1].split("\n## ", 1)[0]
    rows = [line for line in video_section.splitlines() if line.startswith("- ")]
    assert len(rows) == 1
    assert "Demo" in rows[0]
