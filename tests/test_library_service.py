"""P1: one explicitly bound, read-only library, no gateway or cloud required."""

import json
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from hydrolitagent.library_service.catalog import Library
from hydrolitagent.library_service.server import create_app
from hydrolitagent.topics import cli, search
from scripts.hermes_video_preflight import Problem


def snapshot(root):
    return {
        p.relative_to(root): (
            p.stat().st_mtime_ns,
            p.read_bytes() if p.is_file() else None,
        )
        for p in root.rglob("*")
    }


@pytest.fixture
def vault(tmp_path, capsys):
    root = tmp_path.resolve() / "Vault"
    (root / ".obsidian").mkdir(parents=True)
    (root / ".obsidian/mylibrary.id").write_text("sample-id")
    for args in (
        ["rain", "--title", "雷达降雨"],
        ["river", "--title", "河流洪水", "--path", "方向/河流"],
    ):
        assert (
            cli.main(["new", *args, "--vault", str(root), "--no-build", "--json"]) == 0
        )
        capsys.readouterr()
    folder = root / "方向/河流"
    (folder / "index.md").write_text(
        "# 产流模型\nhttps://u:PRIVATE@example.org/test?q=PRIVATE", "utf8"
    )
    (folder / "refs.toml").write_text(
        '[[ref]]\nkind="video"\nvalue="BV1REx46NEc4"\ntitle="水土保持"\n', "utf8"
    )
    (folder / "materials/资料").mkdir(parents=True)
    (folder / "materials/资料/案例.pdf").write_bytes(b"PRIVATE")
    assert not (root / "topics/_generated/_topics.json").exists()
    return root


def read(lib, op, **args):
    return lib.read("demo", op, args)


def test_native_pc_parity_without_generated_catalog(vault):
    before = snapshot(vault)
    lib = Library.local(vault, "demo", "sample-id")
    expected = cli.list_topics(vault)["topics"]
    first = read(lib, "list", limit=1)
    second = read(lib, "list", offset=first["next"])
    assert first["vault"] == "demo" and first["api_version"] == 1
    assert first["total"] == 2 and second["next"] is None
    assert first["topics"] + second["topics"] == [
        {k: t[k] for k in ("slug", "title", "path_rel", "registered")} for t in expected
    ]
    assert read(lib, "search", query="水土保持")["candidates"] == search.rank(
        search.catalog(vault), "水土保持"
    )
    info = read(lib, "show", slug="river")
    assert info["path_rel"] == cli.show_topic(vault, "river")["path_rel"] == "方向/河流"
    assert info["materials"] == ["资料/案例.pdf"] and info["videos"] == ["BV1REx46NEc4"]
    route = read(lib, "route", slug="river")
    assert route["markdown"] == "# 产流模型\nhttps://example.org/test"
    assert str(vault) not in json.dumps([info, route])
    assert snapshot(vault) == before


def test_empty_and_missing_route(vault):
    lib = Library.local(vault, "demo", "sample-id")
    (vault / "方向/河流/index.md").unlink()
    assert not read(lib, "show", slug="river")["route_available"]
    with pytest.raises(Problem, match="TOPIC_INDEX_MISSING"):
        read(lib, "route", slug="river")
    (vault / "topics").rename(vault / "not-topics")
    assert read(lib, "list")["topics"] == []
    assert not (vault / "topics").exists()


@pytest.mark.parametrize(
    "alias,op,args",
    [
        ("other", "list", {}),
        ("demo", "list", {"vault": "other"}),
        ("demo", "build", {}),
        ("demo", "recent", {}),
        ("demo", "show", {"slug": "../x"}),
        ("demo", "list", {"limit": True}),
        ("demo", "route", {"slug": "river", "offset": -1}),
        ("demo", "search", {"query": ""}),
        ("demo", "new", {"slug": "x"}),
    ],
)
def test_no_implicit_or_cross_library_requests(vault, alias, op, args):
    with pytest.raises(Problem):
        Library.local(vault, "demo", "sample-id").read(alias, op, args)


def test_binding_checked_on_every_read(vault):
    lib = Library.local(vault, "demo", "sample-id")
    assert read(lib, "list")["ok"]
    (vault / ".obsidian/mylibrary.id").write_text("another")
    with pytest.raises(Problem, match="VAULT_MISMATCH"):
        read(lib, "list")


@pytest.mark.parametrize(
    "file",
    [
        "方向/河流/index.md",
        "topics/rain/mapping.toml",
        "topics/_registry.toml",
        ".obsidian/mylibrary.id",
    ],
)
def test_no_redirected_inputs(vault, file):
    dest = vault / file
    private = vault.parent / "private"
    dest.rename(private)
    try:
        dest.symlink_to(private)
    except OSError:
        pytest.skip("symlinks unavailable")
    with pytest.raises(Problem):
        read(Library.local(vault, "demo", "sample-id"), "route", slug="river")


def test_drive_scoped_to_configured_marker_and_my_drive(monkeypatch):
    from hydrolitagent.daoyuan.drive import Drive

    calls = []

    def call(self, *args, **kwargs):
        assert self.remote == "gdrive:Documents/Papers/Obsidian"
        assert self.flags == ("--drive-root-folder-id", "root")
        calls.append(args[0])
        if "/.obsidian/" in args:
            return b'[{"Path":".obsidian","IsDir":true,"ID":"folder-id"}]'
        return b"[]"

    monkeypatch.setattr(Drive, "call", call)
    for marker in ("wrong", "folder-id"):
        lib = Library.drive("gdrive:Documents/Papers/Obsidian", "demo", marker)
        if marker == "wrong":
            with pytest.raises(Problem, match="VAULT_MISMATCH"):
                read(lib, "list")
            assert calls == ["lsjson"]
        else:
            assert read(lib, "list")["total"] == 0
    assert set(calls) == {"lsjson"}


PC = {
    "Authorization": "Bearer " + "a" * 64,
    "Accept": "application/json, text/event-stream",
}
PHONE = {"Authorization": "Bearer " + "b" * 64, "X-Feishu-User": "owner-1"}


@pytest.fixture
def client(vault):
    app = create_app(
        Library.local(vault, "demo", "sample-id"), "a" * 64, "b" * 64, "owner-1"
    )
    with TestClient(app, base_url="https://127.0.0.1:8766") as c:
        yield c


def mcp(client, method, **params):
    response = client.post(
        "/mcp",
        headers=PC,
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": method,
            "params": params,
        },
    )
    assert response.status_code == 200, response.text
    return response.json()["result"]


def test_two_transports_match_including_custom_route(client, vault):
    before = snapshot(vault)
    tools = mcp(client, "tools/list")["tools"]
    assert {t["name"] for t in tools} == {
        "list_topics",
        "get_topic",
        "get_topic_route",
        "search_topics",
    }
    assert all(t["annotations"]["readOnlyHint"] for t in tools)
    for tool, args in [
        ("list_topics", {}),
        ("get_topic", {"slug": "river"}),
        ("get_topic_route", {"slug": "river"}),
        ("search_topics", {"query": "产流模型"}),
    ]:
        args.update(vault="demo")
        pc = mcp(client, "tools/call", name=tool, arguments=args)
        phone = client.post(
            "/v1/topics", headers=PHONE, json={"tool": tool, "args": args}
        )
        assert phone.status_code == 200
        assert (
            pc["structuredContent"]
            == phone.json()
            == json.loads(pc["content"][0]["text"])
        )
        assert phone.json()["ok"] and len(phone.json()["result_sha256"]) == 64
        assert "PRIVATE" not in phone.text
    assert before == snapshot(vault)


@pytest.mark.parametrize(
    "path,headers",
    [
        ("/mcp", {}),
        ("/mcp", PHONE),
        ("/v1/topics", PC),
        ("/v1/topics", {}),
        ("/v1/topics", dict(PHONE, **{"X-Feishu-User": "someone-else"})),
        ("/v1/topics", {"Authorization": PHONE["Authorization"]}),
        ("/mcp", dict(PC, Origin="https://browser.example")),
        ("/v1/topics", dict(PHONE, Host="foreign.example")),
        (
            "/mcp",
            [
                ("Authorization", PC["Authorization"]),
                ("Authorization", "Bearer invalid"),
            ],
        ),
    ],
)
def test_auth_before_catalog_access(client, path, headers, monkeypatch):
    monkeypatch.setattr(Library, "read", lambda *a: pytest.fail("accessed vault"))
    response = client.post(
        path, headers=headers, json={"tool": "list_topics", "args": {"vault": "demo"}}
    )
    assert response.status_code in (401, 403)
    assert "owner-1" not in response.text and "demo" not in response.text


@pytest.mark.parametrize(
    "tool,args",
    [
        ("commit", {"vault": "demo"}),
        ("list_topics", {}),
        ("list_topics", {"vault": "other"}),
        ("list_topics", {"vault": "demo", "drive": "gdrive:other"}),
        ("get_topic", {"vault": "demo", "slug": ".."}),
        ("get_topic_route", {"vault": "demo", "slug": "missing"}),
        ("search_topics", {"vault": "demo", "query": True}),
    ],
)
def test_same_safe_failure_on_both_transports(client, tool, args):
    phone = client.post("/v1/topics", headers=PHONE, json={"tool": tool, "args": args})
    pc = mcp(client, "tools/call", name=tool, arguments=args)
    assert pc["isError"]
    assert phone.status_code == 400 and phone.json()["ok"] is False
    assert phone.json() == pc["structuredContent"]


def test_public_health_discloses_no_vault_or_owner(client):
    assert client.get("/healthz").json() == {"ok": True, "api_version": 1}
    assert (
        client.post(
            "/v1/topics", headers=PHONE, content=b"{" + b"x" * 33000
        ).status_code
        == 413
    )
    assert client.post("/v1/topics", headers=PHONE, json=[]).status_code == 400


def test_credential_confusion_refused(vault):
    lib = Library.local(vault, "demo", "sample-id")
    for pc, phone, owner in [
        ("a" * 64, "a" * 64, "owner"),
        ("", "b" * 64, "owner"),
        ("a" * 64, "b" * 64, ""),
    ]:
        with pytest.raises(Problem):
            create_app(lib, pc, phone, owner)


@pytest.mark.parametrize(
    "relative,op",
    [("topics", "list"), ("topics/rain", "list"), ("方向/河流/materials", "show")],
)
def test_access_failure_must_not_silently_drop_rows(monkeypatch, vault, relative, op):
    import os

    original = os.scandir

    def blocked(path):
        if (
            isinstance(path, int)
            and os.path.samestat(os.fstat(path), (vault / relative).stat())
        ) or (not isinstance(path, int) and Path(path) == vault / relative):
            raise PermissionError
        return original(path)

    monkeypatch.setattr(os, "scandir", blocked)
    with pytest.raises(Problem, match="VAULT_UNAVAILABLE"):
        read(
            Library.local(vault, "demo", "sample-id"),
            op,
            **({"slug": "river"} if op == "show" else {}),
        )


def test_swap_and_restore_during_query_cannot_expose_different_vault(
    vault, monkeypatch
):
    import shutil

    from hydrolitagent.library_service.catalog import Local

    other = vault.parent / "other"
    parked = vault.parent / "original"
    shutil.copytree(vault, other)
    (other / ".obsidian/mylibrary.id").write_text("wrong")
    (other / "方向/河流/index.md").write_text("OTHER")
    retrieve = Local.retrieve

    def swapped(self, root, files, wanted):
        if "方向/河流/index.md" not in wanted:
            return retrieve(self, root, files, wanted)
        vault.rename(parked)
        other.rename(vault)
        try:
            return retrieve(self, root, files, wanted)
        finally:
            vault.rename(other)
            parked.rename(vault)

    monkeypatch.setattr(Local, "retrieve", swapped)
    with pytest.raises(Problem, match="VAULT_MISMATCH"):
        read(Library.local(vault, "demo", "sample-id"), "route", slug="river")


def test_real_rclone_local_backend_reads_nonempty_vault_only(vault, monkeypatch):
    import shutil

    from hydrolitagent.daoyuan.drive import Drive

    if not shutil.which("rclone"):
        pytest.skip("rclone is optional on the PC")
    import os

    for key in list(os.environ):
        if key.upper().startswith("RCLONE_"):
            monkeypatch.delenv(key)
    config = vault.parent / "rclone.conf"
    config.write_text("[gdrive]\ntype = local\nroot_folder_id = Zotero_Papers\n")
    monkeypatch.setenv("RCLONE_CONFIG", str(config))
    monkeypatch.chdir(vault.parent)
    original = Drive.call
    fetched = set()

    def guarded(self, *args, **kwargs):
        assert args[0] in ("lsjson", "copy")
        if args[0] == "copy":
            assert args[-2] == "gdrive:Vault"
            files = (
                Path(args[args.index("--files-from-raw") + 1])
                .read_text("utf8")
                .splitlines()
            )
            fetched.update(files)
            assert all(
                Path(f).name
                in ("index.md", "mapping.toml", "refs.toml", "_registry.toml")
                for f in files
            )
        result = original(self, *args, **kwargs)
        if "/.obsidian/" in args:
            rows = json.loads(result)
            rows[0]["ID"] = "folder-id"  # local backend has no Google folder ID
            return json.dumps(rows).encode()
        return result

    monkeypatch.setattr(Drive, "call", guarded)
    remote = Library.drive("gdrive:Vault", "demo", "folder-id")
    local = Library.local(vault, "demo", "sample-id")
    before = snapshot(vault.parent)
    for op, args in [
        ("list", {}),
        ("show", {"slug": "river"}),
        ("route", {"slug": "river"}),
        ("search", {"query": "水土保持"}),
    ]:
        assert read(remote, op, **args) == read(local, op, **args)
    assert "方向/河流/index.md" in fetched and before == snapshot(vault.parent)


def test_material_listing_pins_directory_during_root_swap(vault, monkeypatch):
    import os
    from contextlib import contextmanager

    if os.name != "posix":
        pytest.skip("Linux container file descriptor semantics")
    folder = vault / "方向/河流/materials/资料"
    other = vault.parent / "other"
    parked = vault.parent / "parked"
    (other / "方向/河流/materials/资料").mkdir(parents=True)
    (other / "方向/河流/materials/资料/OTHER.pdf").touch()
    original = os.scandir

    identity = folder.stat()
    swapped_once = False

    @contextmanager
    def swapped(path):
        nonlocal swapped_once
        if (isinstance(path, int) and os.path.samestat(os.fstat(path), identity)) or (
            not isinstance(path, int) and Path(path) == folder
        ):
            swapped_once = True
            vault.rename(parked)
            other.rename(vault)
            try:
                with original(path) as entries:
                    yield entries
            finally:
                vault.rename(other)
                parked.rename(vault)
        else:
            with original(path) as entries:
                yield entries

    monkeypatch.setattr(os, "scandir", swapped)
    assert read(Library.local(vault, "demo", "sample-id"), "show", slug="river")[
        "materials"
    ] == ["资料/案例.pdf"]
    assert swapped_once


@pytest.fixture
def publishing(vault):
    class FakeBroker:
        async def call(self, caller, tool, data, stream=None):
            if stream:
                assert b"".join([chunk async for chunk in stream]) == b"abc"
            return {
                "ok": True,
                "role": caller.role,
                "session": caller.session,
                "message": caller.message,
                "tool": tool,
                "data": data,
            }

    app = create_app(
        Library.local(vault, "demo", "sample-id"),
        "a" * 64,
        "b" * 64,
        "owner-1",
        publisher=FakeBroker(),
    )
    with TestClient(app, base_url="https://127.0.0.1:8766") as c:
        yield c


def test_only_authenticated_gateway_supplies_phone_scope(publishing):
    data = {
        "tool": "preview_change",
        "args": {
            "vault": "demo",
            "topic": "rain",
            "link": {"url": "https://example.org"},
        },
    }
    url = "/v1/topics"
    for extra in ({}, {"X-MyLibrary-Message": "c" * 64}):
        assert not publishing.post(url, headers={**PHONE, **extra}, json=data).json()[
            "ok"
        ]
    headers = {
        **PHONE,
        "X-MyLibrary-Message": "c" * 64,
        "X-MyLibrary-Session": "d" * 64,
    }
    response = publishing.post(url, headers=headers, json=data).json()
    assert response["role"] == "phone" and response["message"] == "c" * 64
    assert "owner-1" not in response["session"]
    for field in ("role", "message", "confirmed", "path", "request_id"):
        forged = {"tool": data["tool"], "args": {**data["args"], field: "pc"}}
        assert not publishing.post(url, headers=headers, json=forged).json()["ok"]


def test_pc_operations_do_not_expose_host_approval_or_local_paths(publishing):
    tools = {t["name"]: t for t in mcp(publishing, "tools/list")["tools"]}
    assert {
        "preview_change",
        "commit_change",
        "submit_job",
        "authorize_job",
        "pending_change",
    } <= tools.keys()
    assert not {"approve", "upload_file"} & tools.keys()
    assert not tools["commit_change"]["annotations"]["readOnlyHint"]
    args = {"vault": "demo", "url": "https://youtu.be/X4SyCMN4P8Y"}
    for other in ({}, {"request_id": "1", "path": "/secret"}):
        assert mcp(
            publishing, "tools/call", name="submit_job", arguments={**args, **other}
        )["isError"]
    result = mcp(
        publishing,
        "tools/call",
        name="submit_job",
        arguments={**args, "request_id": "one"},
    )["structuredContent"]
    assert (
        result["role"] == "pc" and result["data"] == args and result["message"] == "one"
    )


def test_binary_endpoint_keeps_roles_separate(publishing, client):
    headers = {
        "X-MyLibrary-Vault": "demo",
        "X-MyLibrary-Message": "c" * 64,
        "X-MyLibrary-Session": "d" * 64,
        "X-Filename": "%E6%B2%B3.txt",
        "X-Content-SHA256": "0" * 64,
    }
    assert (
        client.post(
            "/v1/file", headers={**PHONE, **headers}, content=b"abc"
        ).status_code
        == 401
    )
    for path, allowed, other, role in (
        ("/v1/file", PHONE, PC, "phone"),
        ("/v1/pc-file", PC, PHONE, "pc"),
    ):
        assert (
            publishing.post(
                path, headers={**headers, **other}, content=b"abc"
            ).status_code
            == 401
        )
        result = publishing.post(
            path, headers={**headers, **allowed}, content=b"abc"
        ).json()
        assert result["role"] == role and result["tool"] == "upload_file"
        assert result["data"] == {
            "filename": "河.txt",
            "sha256": "0" * 64,
            "size": 3,
            "vault": "demo",
        }


def test_pc_can_use_fresh_upload_after_cancellation(publishing):
    headers = {
        **PC,
        "X-MyLibrary-Vault": "demo",
        "X-Filename": "file.txt",
        "X-Content-SHA256": "0" * 64,
    }

    def upload(message):
        return publishing.post(
            "/v1/pc-file",
            headers={**headers, "X-MyLibrary-Request": message},
            content=b"abc",
        ).json()["message"]

    assert upload("first") == upload("first") != upload("second")
