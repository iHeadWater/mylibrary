"""Read-only phone queries agree with the PC CLI on live source files."""

import json
import os
import shutil
from pathlib import Path

import pytest

from hydrolitagent.daoyuan import query
from hydrolitagent.daoyuan.drive import Drive
from hydrolitagent.topics import cli
from scripts.hermes_video_preflight import Problem


@pytest.fixture
def library(tmp_path, monkeypatch, capsys):
    if not shutil.which("rclone"):
        pytest.skip("needs rclone local backend")
    monkeypatch.chdir(tmp_path)
    cfg = tmp_path / "rclone.conf"
    cfg.write_text("[gdrive]\ntype = local\nroot_folder_id = Zotero_Papers\n")
    monkeypatch.setenv("RCLONE_CONFIG", str(cfg))
    vault = tmp_path / "Vault"
    (vault / ".obsidian").mkdir(parents=True)

    def pc(*args):
        assert cli.main([*args, "--vault", str(vault), "--json"]) == 0
        return json.loads(capsys.readouterr().out)

    pc("new", "rain", "--title", "雷达降雨")
    pc("new", "river", "--title", "河流洪水", "--path", "方向/河流", "--no-build")
    folder = vault / "方向/河流"
    (folder / "index.md").write_text(
        "# 学习路线\n## 产流模型\n分布式水文模拟\n## [站点资料](https://user:PRIVATE@example.org/doc?token=PRIVATE#x)\n## 长链接 https://user:PRIVATE"
        + "1" * 120
        + "@example.org/test\n",
        encoding="utf8",
    )
    (folder / "refs.toml").write_text(
        '[[ref]]\nkind="video"\nvalue="BV1REx46NEc4"\ntitle="水土保持"\n'
        '[[ref]]\nkind="link"\nvalue="https://example.org/path?token=PRIVATE"\ntitle="资料"\n',
        encoding="utf8",
    )
    (folder / "materials/阅读").mkdir(parents=True)
    (folder / "materials/阅读/案例.pdf").write_bytes(b"PRIVATE PDF")
    (folder / "materials/.hidden").write_bytes(b"PRIVATE")
    videos = vault / "sources/videos"
    videos.mkdir(parents=True)
    for n in range(3):
        p = videos / f"视频{n}.md"
        p.write_bytes(b"PRIVATE VIDEO")
        os.utime(p, (1600000000 + n, 1600000000 + n))
    drive = Drive("gdrive:Vault")
    orig = drive.call
    transfers = []

    def guarded(*args):
        assert args[0] in ("lsjson", "copy", "cat")
        if args[0] == "copy":
            assert args[-2] == drive.remote
            transfers.extend(
                Path(args[args.index("--files-from-raw") + 1])
                .read_text(encoding="utf8")
                .splitlines()
            )
        elif args[0] == "cat":
            transfers.append(args[-1])
        result = orig(*args)
        if (
            args[0] == "lsjson"
            and "/方向/河流/materials/**" in args
            and getattr(ask, "native_docs", False)
        ):
            rows = json.loads(result)
            rows.append({"Path": "方向/河流/materials/调研.docx", "Hashes": None})
            return json.dumps(rows).encode()
        return result

    monkeypatch.setattr(drive, "call", guarded)

    def snap():
        return {
            f.relative_to(vault): f.read_bytes()
            for f in vault.rglob("*")
            if f.is_file()
        }

    before = snap()
    config = cfg.read_bytes()

    def ask(op, **payload):
        data = query.run(drive, op, payload)
        encoded = json.dumps(data, ensure_ascii=False)
        assert str(tmp_path) not in encoded and "PRIVATE" not in encoded
        return data

    yield ask, pc, transfers
    assert config == cfg.read_bytes() and before == snap()
    assert not any(
        "materials/" in p or "sources/" in p or "_generated/" in p for p in transfers
    )


def test_pc_list_and_search_parity(library):
    ask, pc, files = library
    expected = pc("list")["topics"]
    got = ask("list")
    assert got["total"] == 2 and got["topics"] == [
        {k: t[k] for k in ("slug", "title", "path_rel", "registered")} for t in expected
    ]
    assert not any(p.endswith(("index.md", "refs.toml")) for p in files)
    for term in ("产流模型", "水土保持", "river", "不存在"):
        assert (
            ask("search", query=term)["candidates"] == pc("search", term)["candidates"]
        )


def test_detail_and_route(library):
    ask, pc, files = library
    info = ask("show", slug="river")
    assert info["path_rel"] == pc("show", "river")["path_rel"]
    assert info["materials"] == ["阅读/案例.pdf"]
    assert info["videos"] == ["BV1REx46NEc4"]
    assert info["refs"][1]["value"] == "https://example.org/path"
    assert "分布式水文模拟" in ask("route", slug="river")["markdown"]
    with pytest.raises(Problem, match="TOPIC_NOT_FOUND"):
        ask("show", slug="missing")


def test_recent_by_creation_metadata(library):
    ask, pc, files = library
    result = ask("recent", limit=2)
    assert [v["title"] for v in result["videos"]] == ["视频2", "视频1"]
    assert result["time_basis"] == "drive_created" and not files


@pytest.mark.parametrize(
    "op,payload",
    [
        ("add", {}),
        ("remove", {}),
        ("build", {}),
        ("show", {"slug": "../.env"}),
        ("list", {"vault": "another"}),
        ("search", {"query": ""}),
        ("route", {"slug": "a", "offset": -1}),
        ("recent", {"limit": True}),
        ("list", {"drive": "other:"}),
    ],
)
def test_invalid_operation_does_not_touch_remote(op, payload):
    with pytest.raises(Problem):
        query.run(None, op, payload)


def test_duplicate_names_are_rejected(monkeypatch):
    drive = Drive("gdrive:Vault")

    def duplicate(*args):
        assert "--drive-use-created-date" in args
        return json.dumps(
            [{"Path": "sources/videos/one.md", "ModTime": "2025-06-01T10:00:00Z"}] * 2
        )

    monkeypatch.setattr(drive, "call", duplicate)
    with pytest.raises(Problem, match="AMBIGUOUS_DRIVE_FILE"):
        query.run(drive, "recent", {})


def test_show_includes_native_docs_without_hash(library):
    ask, _, _ = library
    ask.native_docs = True
    assert "调研.docx" in ask("show", slug="river")["materials"]


def test_no_hash_still_refused_for_metadata(monkeypatch):
    d = Drive("gdrive:Vault")
    monkeypatch.setattr(d, "call", lambda *a: b'[{"Path":"topics/test/mapping.toml"}]')
    with pytest.raises(Problem, match="AMBIGUOUS_DRIVE_FILE"):
        query.run(d, "list", {})


def test_pagination(library):
    ask, _, _ = library
    first = ask("list", limit=1)
    second = ask("list", offset=first["next"], limit=1)
    assert second["topics"][0]["slug"] == "river" and second["next"] is None
    assert ask("show", slug="river", offset=2, limit=1)["materials"] == [
        "阅读/案例.pdf"
    ]


def test_redact_route_and_search_result(library):
    ask, _, _ = library
    assert "https://example.org/doc" in ask("route", slug="river")["markdown"]
    assert (
        "https://example.org/doc"
        in ask("search", query="站点资料")["candidates"][0]["matched"][0]
    )


def test_install_does_not_bind_empty_vault(monkeypatch, tmp_path):
    from hydrolitagent.daoyuan import entry

    monkeypatch.setattr(entry.auth, "require_owner", lambda: None)
    monkeypatch.setattr(entry.auth, "PROFILE_HOME", str(tmp_path.resolve()))
    monkeypatch.setenv("HERMES_SESSION_USER_ID", "tester")
    monkeypatch.setattr(Drive, "marker", lambda self: "test-marker")
    monkeypatch.setattr(query, "run", lambda *a: dict(total=0, topics=[]))
    monkeypatch.setattr(
        entry, "install", lambda *a, **kw: pytest.fail("unexpected binding")
    )
    with pytest.raises(Problem, match="NO_TOPICS"):
        entry.dispatch(
            ["install", "--my-drive", "--drive", "gdrive:Vault"], topics=True
        )


@pytest.mark.parametrize(
    "source,expected",
    [
        (
            "[资料](https://example.org/Study_(A)?token=PRIVATE#x)",
            "[资料](https://example.org/Study_(A))",
        ),
        (
            "https://user:p(a)ss@example.org/doc?token=PRIVATE",
            "https://example.org/doc",
        ),
        ("https://example.org/a'b?token=PRIVATE", "https://example.org/a'b"),
        ("https://user:PRIVATE", "[链接]"),
    ],
)
def test_redact_url_delimiters(source, expected):
    assert query.redact(source) == expected


def test_redact_before_truncation(library):
    ask, _, _ = library
    assert (
        "https://example.org/test"
        in ask("search", query="长链接")["candidates"][0]["matched"][0]
    )


def test_adjacent_links():
    assert (
        query.redact(
            "[甲](https://a.example/doc?token=PRIVATE)、[乙](https://user:PRIVATE@b.example/doc)"
        )
        == "[甲](https://a.example/doc)、[乙](https://b.example/doc)"
    )
    assert "PRIVATE" not in query.redact(
        "https://a.example/doc、https://user:PRIVATE@b.example/doc"
    )
