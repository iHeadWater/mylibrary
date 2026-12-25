"""Public single video, stable identity and no media requests in caption mode."""

import json
from types import SimpleNamespace

import pytest

from hydrolitagent.daoyuan import media
from hydrolitagent.literature.video_notes import __main__ as pc
from hydrolitagent.literature.video_notes import assemble, download
from scripts.hermes_video_preflight import Problem

ID = "Ab_cd-0123Z"
KEY = "youtube-" + ID
URL = "https://www.youtube.com/watch?v=" + ID
SHORT = "https://youtu.be/" + ID + "?si=discard"
CUES = "WEBVTT\n\n00:00:02.000 --> 00:00:06.000\n第一段公开字幕样例用于验证。\n\n00:00:07.000 --> 00:00:08.000\n下一段测试。"
META = {
    "id": ID,
    "title": "样例",
    "duration": 10,
    "uploader": "测试",
    "subtitles": {"zh-Hans": [{"ext": "vtt", "data": CUES}]},
}


@pytest.mark.parametrize(
    "link",
    [
        SHORT,
        URL,
        URL + "&t=1s&list=PLtest",
        "https://m.youtube.com/watch?v=" + ID,
        "https://youtube.com/shorts/" + ID,
    ],
)
def test_same_video_source_on_both_hosts(link):
    assert media.identify(link) == KEY
    assert pc.resolve_target(link) == ("youtube", None)
    assert download.video_url(KEY) == URL


@pytest.mark.parametrize(
    "link",
    [
        "https://www.youtube.com.evil.example/watch?v=" + ID,
        "https://www.youtube.com@other.test/watch?v=" + ID,
        "http://youtu.be/" + ID,
        "https://www.youtube.com:8443/watch?v=" + ID,
        URL + "&v=other_id000",
        URL + "%0a",
        URL + "/foo",
        "https://www.youtube.com/playlist?list=PL000",
        "https://youtu.be/../../" + ID,
        "https://youtu.be/" + ID + "/more",
        "https://youtu.be/" + ID + "\n",
        "https://www.youtube.com/watch?V=" + ID,
    ],
)
def test_reject_non_single_or_untrusted(link):
    with pytest.raises(Problem, match="INVALID_LINK"):
        media.identify(link)
    with pytest.raises(SystemExit):
        pc.resolve_target(link)


def test_pc_and_mobile_caption_output_identical(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(media, "metadata", lambda key: META)
    monkeypatch.setattr(download, "youtube_runtime", lambda: "node")
    monkeypatch.setattr(download, "ejs_version", lambda: "0.8.0")
    monkeypatch.setattr(download, "_ytdlp", lambda: ["yt-dlp"])
    monkeypatch.setattr(
        download.subprocess,
        "run",
        lambda *a, **kw: SimpleNamespace(stdout=json.dumps(META)),
    )
    got = media.collect(media.identify(SHORT))
    assert pc.main(["fetch", URL]) == 0
    assert json.loads(capsys.readouterr().out)["video"] == got
    assert (
        got["id"] == KEY and got["webpage_url"] == URL and got["cues"][0]["start"] == 2
    )
    assert not got["frames"]
    meta = download.fetch_meta(KEY)
    assert meta["id"] == KEY and meta["webpage_url"] == URL
    text, _ = assemble.build_markdown(meta, [], [], [], tmp_path)
    assert "platform: youtube" in text and "video:" + KEY in text and URL in text
    assert "bilibili" not in text and "B站" not in text


def test_mobile_metadata_cannot_trigger_download(monkeypatch, tmp_path):
    import hashlib
    import sys

    calls = []
    (tmp_path / "yt_dlp.whl").write_bytes(b"sample")
    monkeypatch.setattr(media, "WHEEL_SHA", hashlib.sha256(b"sample").hexdigest())
    monkeypatch.setattr(sys, "argv", [str(tmp_path / "app.zip")])
    monkeypatch.setattr(
        media,
        "command",
        lambda args, *a: calls.append(args) or json.dumps(META).encode(),
    )
    assert media.collect(KEY)["origin"] == "平台字幕"
    assert len(calls) == 1 and calls[0][-1] == URL
    assert {
        "--simulate",
        "--skip-download",
        "--no-js-runtimes",
        "--no-check-formats",
    } <= set(calls[0])
    for flag in ("frames", "transcribe"):
        with pytest.raises(Problem, match="LOCAL_PROCESSING_DISABLED"):
            media.collect(KEY, **{flag: True})


@pytest.mark.parametrize(
    "changes,code",
    [
        ({"id": "OTHER123456"}, "MULTIPART_OR_WRONG_VIDEO"),
        ({"_type": "playlist"}, "MULTIPART_OR_WRONG_VIDEO"),
        ({"is_live": True}, "MULTIPART_OR_WRONG_VIDEO"),
        ({"availability": "private"}, "MULTIPART_OR_WRONG_VIDEO"),
        ({"subtitles": {}}, "NO_TRANSCRIPT"),
        ({"duration": 100000}, "UNSUPPORTED_DURATION"),
    ],
)
def test_metadata_failure_has_no_local_fallback(monkeypatch, changes, code):
    monkeypatch.setattr(media, "metadata", lambda key: dict(META, **changes))
    monkeypatch.setattr(
        media, "command", lambda *a, **k: pytest.fail("media processing")
    )
    with pytest.raises(Problem, match=code):
        media.collect(KEY)


def test_caption_url_is_scoped_to_same_video_and_not_retained(monkeypatch):
    class Response:
        status = 200

        def read(self, n):
            assert 0 < n < 4 * 1024**2
            return CUES.encode()

    class Conn:
        def __init__(self, host, timeout):
            assert host == "www.youtube.com"

        def request(self, method, path, **kw):
            assert method == "GET" and path.startswith("/api/timedtext?v=" + ID + "&")
            calls.append(path)

        def getresponse(self):
            return Response()

        def close(self):
            pass

    calls = []
    monkeypatch.setattr(media.http.client, "HTTPSConnection", Conn)
    signed = (
        "https://www.youtube.com/api/timedtext?v=" + ID + "&signature=SECRET&fmt=vtt"
    )

    def load(url):
        tracks = {"en-orig": [{"ext": "vtt", "url": url}]}
        monkeypatch.setattr(
            media,
            "metadata",
            lambda key: dict(META, subtitles={}, automatic_captions=tracks),
        )
        return media.collect(KEY)

    for url in (
        signed.replace(ID, "OTHER123456"),
        signed.replace("www.youtube.com", "localhost"),
        signed.replace("timedtext", "other"),
        signed + "&v=" + ID,
    ):
        with pytest.raises(Problem, match="NO_TRANSCRIPT"):
            load(url)
    assert calls == []
    got = load(signed)
    assert (
        len(calls) == 1
        and "自动字幕" in got["origin"]
        and "SECRET" not in json.dumps(got)
    )


def test_pc_import_reused_by_topic_and_gateway(tmp_path, monkeypatch):
    from hydrolitagent.daoyuan import notes
    from hydrolitagent.topics import cli
    from hydrolitagent.topics.config import load_refs

    vault = tmp_path / "vault"
    (vault / ".obsidian").mkdir(parents=True)
    monkeypatch.setattr(pc, "video_notes_root", lambda: vault / "video-notes")
    args = ["--vault", str(vault), "--json"]
    assert cli.main(["new", "demo", "--title", "演示", *args]) == 0
    draft = pc.video_notes_root() / "work"
    draft.mkdir(parents=True)
    meta = dict(id=KEY, title="样例", webpage_url=URL, platform="youtube", duration=10)

    def make_draft():
        (draft / "meta.json").write_text(json.dumps(meta), encoding="utf8")
        text, _ = assemble.build_markdown(meta, [], [], [], draft)
        (draft / "note.md").write_text(text, encoding="utf8")

    make_draft()
    cmd = ["import", SHORT, "--vault", str(vault), "--into-vault"]
    assert cli.main(["add", "demo", SHORT, *args]) == 0
    assert pc.main(cmd) == 0
    full = notes.source(vault, KEY)
    assert URL in full.read_text(encoding="utf8")
    for link in (SHORT, URL):
        assert cli.main(["add", "demo", link, *args]) == 0
    refs = load_refs(vault / "topics/demo/refs.toml")[0]
    assert [(r.kind, r.value) for r in refs] == [("video", KEY)]
    assert full.name in (vault / "topics/_generated/demo.md").read_text(encoding="utf8")
    meta["title"] = "改过标题"
    make_draft()
    assert pc.main(cmd) == 2
    assert pc.main(cmd + ["--force"]) == 2
    wrong = [
        "import",
        URL.replace(ID, "OTHER123456"),
        "--work-dir",
        str(draft),
        "--vault",
        str(vault),
        "--into-vault",
        "--force",
    ]
    assert pc.main(wrong) == 2
    assert notes.source(vault, KEY) == full


def test_pc_link_visible_in_mobile_topic_view(tmp_path):
    from hydrolitagent.daoyuan.query import redact
    from hydrolitagent.topics import cli
    from hydrolitagent.topics.config import load_refs

    (tmp_path / ".obsidian").mkdir()
    args = ["--vault", str(tmp_path), "--json"]
    assert cli.main(["new", "demo", "--title", "演示", *args]) == 0
    for link in (SHORT, URL):
        assert cli.main(["add", "demo", link, *args]) == 0
    refs = load_refs(tmp_path / "topics/demo/refs.toml")[0]
    assert [(r.kind, redact(r.value)) for r in refs] == [
        ("link", "https://youtu.be/" + ID)
    ]


def test_automatic_captions_honor_rolling_lines_and_millisecond_cues(monkeypatch):
    auto = """WEBVTT

00:00.400 --> 00:02.000 align:start position:0%
A first sentence

00:02.000 --> 00:02.003
A first sentence

00:02.003 --> 00:05.400 align:start
A first sentence
B<00:00:03.000><c> second sentence</c>

00:05.400 --> 00:05.403
B second sentence

00:05.403 --> 00:09.000
B second sentence
C last sentence
"""
    monkeypatch.setattr(
        media,
        "metadata",
        lambda key: dict(
            META,
            subtitles={"zh": [{"data": CUES.replace("00:00:06", "00:00:02")}]},
            automatic_captions={"en-orig": [{"ext": "vtt", "data": auto}]},
        ),
    )
    video = media.collect(KEY)
    assert video["origin"] == "平台自动字幕"
    assert [(r["start"], r["text"]) for r in video["cues"]] == [
        (0.4, "A first sentence"),
        (2.003, "B second sentence"),
        (5.403, "C last sentence"),
    ]


def test_no_cross_platform_alias_when_title_contains_bv(tmp_path):
    from hydrolitagent.daoyuan import notes
    from hydrolitagent.topics.scan import scan_videos

    folder = tmp_path / "sources/videos"
    folder.mkdir(parents=True)
    path = folder / ("谈 BV1REx46NEc4（" + KEY + "）.md")
    path.write_text(
        '---\nsource_id: "video:' + KEY + '"\nplatform: youtube\n---\n', encoding="utf8"
    )
    assert notes.source(tmp_path, KEY) == path
    assert notes.source(tmp_path, "BV1REx46NEc4") is None
    assert "BV1REx46NEc4" not in scan_videos(tmp_path)[0].keys


@pytest.mark.parametrize("target", [SHORT, "BV1REx46NEc4"])
def test_pc_workdir_cannot_import_different_video(tmp_path, target):
    (tmp_path / "meta.json").write_text(
        json.dumps(dict(title="other", id="youtube-OTHER123456")), encoding="utf8"
    )
    (tmp_path / "note.md").write_text("sample", encoding="utf8")
    assert (
        pc.main(
            [
                "import",
                target,
                "--work-dir",
                str(tmp_path),
                "--vault",
                str(tmp_path),
                "--into-vault",
            ]
        )
        == 2
    )
    assert not (tmp_path / "sources").exists()


@pytest.mark.parametrize(
    "comment",
    [
        "NOTE\n00:00:00.400 --> 00:00:03.200\nComment, NOT cue.",
        "STYLE\n00:00:00.000 --> 00:00:03.000\nThese are VTT styles.",
        "00:00:62.400 --> 00:00:80.200\nInvalid seconds here.",
        "00:00:01.000 --> 00:00:03.0000\nInvalid fractional seconds.",
    ],
)
def test_only_timed_cues_as_evidence(comment):
    with pytest.raises(Problem, match="NO_TRANSCRIPT"):
        media.collect(KEY, subtitles="WEBVTT\n\n" + comment, title="Test")


def test_b23_redirect_cannot_switch_platform(monkeypatch):
    def redirect(*args, **kwargs):
        return SimpleNamespace(
            request=lambda *a: None,
            close=lambda: None,
            getresponse=lambda: SimpleNamespace(
                status=302, getheader=lambda *a: SHORT + "&u=bilibili.com/"
            ),
        )

    monkeypatch.setattr(media.http.client, "HTTPSConnection", redirect)
    with pytest.raises(Problem, match="INVALID_LINK"):
        media.identify("https://b23.tv/abc123")


def test_preflight_invalid_edit_never_replaces_existing_refs(tmp_path):
    from hydrolitagent.topics import cli, config

    path = tmp_path / "refs.toml"
    original = b"# user data\n["
    path.write_bytes(original)
    with pytest.raises(config.TopicsError) as caught:
        cli.record_video_ref(path, (), cli.youtube_placeholder(KEY))
    assert caught.value.code == "REFS_TOML_INVALID"
    assert path.read_bytes() == original
