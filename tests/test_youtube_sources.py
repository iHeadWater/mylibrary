"""Shared public video identity, caption evidence, and PC import behavior."""

import json
from types import SimpleNamespace

import pytest

from hydrolitagent.archive import notes
from hydrolitagent.common import Problem
from hydrolitagent.literature.video_notes import __main__ as pc
from hydrolitagent.literature.video_notes import assemble, download, online

ID = "Ab_cd-0123Z"
KEY = "youtube-" + ID
URL = "https://www.youtube.com/watch?v=" + ID
SHORT = "https://youtu.be/" + ID + "?si=discard"
CUES = (
    "WEBVTT\n\n00:00:02.000 --> 00:00:06.000\n"
    "A synthetic public caption with enough evidence.\n\n"
    "00:00:07.000 --> 00:00:08.000\nAnother short cue.\n"
)
META = {
    "id": ID,
    "title": "Synthetic video",
    "duration": 10,
    "uploader": "Fixture",
    "subtitles": {"en": [{"ext": "vtt", "data": CUES}]},
}


@pytest.mark.parametrize("link", [
    SHORT,
    URL,
    URL + "&t=1s&list=PLtest",
    "https://m.youtube.com/watch?v=" + ID,
    "https://youtube.com/shorts/" + ID,
])
def test_video_identity_and_watch_url_are_stable(link):
    assert online.identify(link) == KEY
    assert pc.resolve_target(link) == ("youtube", None)
    assert download.video_url(KEY) == URL


@pytest.mark.parametrize("link", [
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
])
def test_reject_non_single_or_untrusted_video(link):
    with pytest.raises(online.SourceError, match="INVALID_LINK"):
        online.identify(link)
    with pytest.raises(SystemExit):
        pc.resolve_target(link)


def test_metadata_probe_is_simulation_only_and_pc_matches_shared_captions(
    tmp_path, capsys, monkeypatch
):
    calls = []
    monkeypatch.setattr(download, "youtube_runtime", lambda: "node")
    monkeypatch.setattr(download, "ejs_version", lambda: "0.8.0")
    monkeypatch.setattr(download, "_ytdlp", lambda: ["yt-dlp"])
    monkeypatch.setattr(
        download.subprocess,
        "run",
        lambda *args, **kwargs: calls.append((args, kwargs))
        or SimpleNamespace(stdout=json.dumps(META)),
    )
    got = online.capture(KEY, download.metadata)
    assert pc.main(["fetch", URL]) == 0
    assert json.loads(capsys.readouterr().out)["video"] == got
    assert got["id"] == KEY and got["webpage_url"] == URL
    assert got["cues"][0]["start"] == 2 and not got["frames"]
    args = list(calls[0][0][0])
    assert {"--simulate", "--skip-download", "--no-remote-components"} <= set(args)
    assert URL in args and "--write-subs" not in args
    meta = download.fetch_meta(KEY)
    text, _ = assemble.build_markdown(meta, [], [], [], tmp_path)
    assert "platform: youtube" in text and "video:" + KEY in text and URL in text
    assert "bilibili" not in text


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
def test_metadata_failure_has_no_media_fallback(monkeypatch, changes, code):
    loader = lambda _key: dict(META, **changes)
    with pytest.raises(online.SourceError, match=code):
        online.capture(KEY, loader)


def test_caption_track_is_scoped_to_the_same_video_and_not_retained(monkeypatch):
    class Response:
        status = 200

        def read(self, size):
            assert 0 < size < 4 * 1024**2
            return CUES.encode()

    class Connection:
        def __init__(self, host, timeout):
            assert host == "www.youtube.com"

        def request(self, method, path, **kwargs):
            assert method == "GET" and path.startswith("/api/timedtext?v=" + ID + "&")
            requests.append(path)

        def getresponse(self):
            return Response()

        def close(self):
            pass

    requests = []
    monkeypatch.setattr(online.http.client, "HTTPSConnection", Connection)
    signed = "https://www.youtube.com/api/timedtext?v=" + ID + "&signature=SECRET&fmt=vtt"

    def load(url):
        meta = dict(META, subtitles={}, automatic_captions={"en-orig": [{"ext": "vtt", "url": url}]})
        return online.capture(KEY, lambda _key: meta)

    for url in (
        signed.replace(ID, "OTHER123456"),
        signed.replace("www.youtube.com", "localhost"),
        signed.replace("timedtext", "other"),
        signed + "&v=" + ID,
    ):
        with pytest.raises(online.SourceError, match="NO_TRANSCRIPT"):
            load(url)
    assert requests == []
    got = load(signed)
    assert len(requests) == 1 and "SECRET" not in json.dumps(got)


def test_pc_import_reuses_one_video_note_across_topics(tmp_path, monkeypatch):
    from hydrolitagent.topics import cli
    from hydrolitagent.topics.config import load_refs

    vault = tmp_path / "vault"
    (vault / ".obsidian").mkdir(parents=True)
    monkeypatch.setattr(pc, "video_notes_root", lambda: vault / "video-notes")
    args = ["--vault", str(vault), "--json"]
    assert cli.main(["new", "demo", "--title", "Demo", *args]) == 0
    work = pc.video_notes_root() / "work"
    work.mkdir(parents=True)
    meta = {"id": KEY, "title": "Synthetic video", "webpage_url": URL, "platform": "youtube", "duration": 10}

    def make_draft():
        (work / "meta.json").write_text(json.dumps(meta), encoding="utf8")
        text, _ = assemble.build_markdown(meta, [], [], [], work)
        (work / "note.md").write_text(text, encoding="utf8")

    make_draft()
    command = ["import", SHORT, "--vault", str(vault), "--into-vault"]
    assert cli.main(["add", "demo", SHORT, *args]) == 0
    assert pc.main(command) == 0
    full = notes.source(vault, KEY)
    assert URL in full.read_text(encoding="utf8")
    for link in (SHORT, URL):
        assert cli.main(["add", "demo", link, *args]) == 0
    refs = load_refs(vault / "topics/demo/refs.toml")[0]
    # Intentional contract change: re-add keeps the original URL as a link
    # and registers the video independently, with one rendered video row.
    pairs = [(ref.kind, ref.value) for ref in refs]
    assert pairs.count(("video", KEY)) == 1
    assert pairs.count(("link", pc.online.youtube_link(KEY))) == 1
    assert pairs.count(("link", SHORT)) == 0
    assert full.name in (vault / "topics/_generated/demo.md").read_text(encoding="utf8")
    meta["title"] = "Changed title"
    make_draft()
    assert pc.main(command) == 2 and pc.main(command + ["--force"]) == 2
    assert notes.source(vault, KEY) == full


def test_public_video_link_query_redacts_credentials_and_trackers(tmp_path):
    from hydrolitagent.archive.query import redact

    assert redact("https://user:private@example.org/doc?token=secret#x") == "https://example.org/doc"
    assert online.youtube_link(KEY) == "https://youtu.be/" + ID
    assert "secret" not in redact("https://example.org/doc?token=secret")


def test_automatic_caption_parser_keeps_rolling_lines_and_milliseconds():
    automatic = """WEBVTT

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
    meta = dict(
        META,
        subtitles={"zh": [{"data": CUES.replace("00:00:06", "00:00:02")}]},
        automatic_captions={"en-orig": [{"ext": "vtt", "data": automatic}]},
    )
    cues, origin = online.captions(KEY, meta)
    assert isinstance(origin, str) and origin
    assert [(row["start"], row["text"]) for row in cues] == [
        (0.4, "A first sentence"),
        (2.003, "B second sentence"),
        (5.403, "C last sentence"),
    ]


def test_video_id_does_not_come_from_a_title_substring(tmp_path):
    from hydrolitagent.archive import notes as archive_notes
    from hydrolitagent.topics.scan import scan_videos

    folder = tmp_path / "sources/videos"
    folder.mkdir(parents=True)
    path = folder / ("title BV1REx46NEc4 " + KEY + ".md")
    path.write_text(
        '---\nsource_id: "video:' + KEY + '"\nplatform: youtube\n---\n',
        encoding="utf8",
    )
    assert archive_notes.source(tmp_path, KEY) == path
    assert archive_notes.source(tmp_path, "BV1REx46NEc4") is None
    assert "BV1REx46NEc4" not in scan_videos(tmp_path)[0].keys


@pytest.mark.parametrize("target", [SHORT, "BV1REx46NEc4"])
def test_pc_workdir_cannot_import_a_different_video(tmp_path, target):
    (tmp_path / "meta.json").write_text(
        json.dumps({"title": "other", "id": "youtube-OTHER123456"}), encoding="utf8"
    )
    (tmp_path / "note.md").write_text("sample", encoding="utf8")
    assert pc.main([
        "import", target, "--work-dir", str(tmp_path), "--vault", str(tmp_path), "--into-vault"
    ]) == 2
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
    with pytest.raises(online.SourceError, match="NO_TRANSCRIPT"):
        online.capture(KEY, lambda _key: META, subtitles="WEBVTT\n\n" + comment, title="Test")


def test_bilibili_short_urls_are_not_followed_or_fetched():
    with pytest.raises(online.SourceError, match="INVALID_LINK"):
        online.identify("https://b23.tv/abc123")


def test_invalid_ref_edit_never_replaces_existing_data(tmp_path):
    from hydrolitagent.topics import cli, config

    path = tmp_path / "refs.toml"
    original = b"# user data\n["
    path.write_bytes(original)
    with pytest.raises(config.TopicsError) as caught:
        cli.record_video_ref(path, (), cli.youtube_placeholder(KEY))
    assert caught.value.code == "REFS_TOML_INVALID"
    assert path.read_bytes() == original
