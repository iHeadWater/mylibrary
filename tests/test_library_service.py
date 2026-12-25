"""P1: one explicitly bound, read-only library, no gateway or cloud required."""

import hashlib
import json
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from hydrolitagent.common import Problem
from hydrolitagent.library_service import auth
from hydrolitagent.library_service.catalog import Library
from hydrolitagent.library_service.server import create_app
from hydrolitagent.topics import cli, search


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
    from hydrolitagent.storage.drive import Drive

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

    from hydrolitagent.storage.local import Local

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
    import os
    import shutil

    from hydrolitagent.storage.drive import Drive

    if not shutil.which("rclone"):
        pytest.skip("rclone is optional on the PC")
    for key in list(os.environ):
        if key.upper().startswith("RCLONE_"):
            monkeypatch.delenv(key)
    config = vault.parent / "rclone.conf"
    config.write_text(
        "[gdrive]\ntype = local\nroot_folder_id = Zotero_Papers\n", "utf8"
    )
    monkeypatch.setenv("RCLONE_CONFIG", str(config))
    monkeypatch.chdir(vault.parent)
    original = Drive.call
    original_marker = Drive.marker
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
        return original(self, *args, **kwargs)

    def local_marker(self, *, require_id=True):
        original_marker(self, require_id=False)
        return "sample-id"

    monkeypatch.setattr(Drive, "call", guarded)
    monkeypatch.setattr(Drive, "marker", local_marker)
    remote = Library.drive("gdrive:Vault", "demo", "sample-id")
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


PC_TOKEN = "a" * 64
GW_TOKEN = "b" * 64
GW_GATEWAY = "1" * 64
DISABLED_TOKEN = "f" * 64
SUBJECT = "c" * 64
SESSION = "d" * 64
MESSAGE = "e" * 64


def _digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def _records():
    return [
        {
            "id": "pc",
            "type": "local",
            "enabled": True,
            "permissions": [
                "topics.read",
                "notes.read",
                "archive.write",
                "worker.execute",
            ],
            "token_sha256": _digest(PC_TOKEN),
        },
        {
            "id": "gw",
            "type": "gateway",
            "enabled": True,
            "permissions": [
                "topics.read",
                "notes.read",
                "archive.write",
                "worker.execute",
            ],
            "token_sha256": _digest(GW_TOKEN),
            "subject_id": SUBJECT,
            "gateway_sha256": _digest(GW_GATEWAY),
        },
        {
            "id": "off",
            "type": "local",
            "enabled": False,
            "permissions": ["topics.read"],
            "token_sha256": _digest(DISABLED_TOKEN),
        },
    ]


def test_registry_refuses_duplicate_credentials():
    records = _records()
    for duplicate in (
        dict(records[0], token_sha256=_digest("9" * 64)),
        dict(records[0], id="pc-copy"),
        dict(records[1], id="gw-copy"),
    ):
        with pytest.raises(Problem, match="INVALID_AUTH_CONFIG"):
            auth.Registry([*records, duplicate])


def _gateway_headers(message=MESSAGE, session=SESSION):
    return [
        ("X-MyLibrary-Subject", SUBJECT),
        ("X-MyLibrary-Session", session),
        ("X-MyLibrary-Message", message),
        ("X-MyLibrary-Gateway", GW_GATEWAY),
    ]


def _mcp_headers(token, extra=()):
    return [
        ("Authorization", "Bearer " + token),
        ("Accept", "application/json, text/event-stream"),
        *extra,
    ]


def _rpc(client, token, method="tools/call", *, extra=(), params=None, json_body=None, raw=None):
    request_headers = _mcp_headers(token, extra)
    if raw is not None:
        response = client.post(
            "/mcp",
            headers=request_headers + [("Content-Type", "application/json")],
            content=raw,
        )
    elif json_body is not None:
        response = client.post("/mcp", headers=request_headers, json=json_body)
    else:
        response = client.post(
            "/mcp",
            headers=request_headers,
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": method,
                "params": params or {},
            },
        )
    assert response.status_code == 200, response.text
    return response.json()["result"]


def _mcp(client, token, method="tools/call", *, extra=(), **params):
    return _rpc(client, token, method, extra=extra, params=params)


def _tool(client, token, name, arguments, *, extra=()):
    return _mcp(
        client,
        token,
        extra=extra,
        name=name,
        arguments=arguments,
    )


@pytest.fixture
def client(vault):
    app = create_app(
        Library.local(vault, "demo", "sample-id"),
        auth.Registry(_records()),
    )
    with TestClient(app, base_url="https://127.0.0.1:8766") as c:
        yield c


def test_mcp_clients_match_queries(client, vault):
    before = snapshot(vault)
    expected = {
        "list_topics",
        "get_topic",
        "get_topic_route",
        "search_topics",
    }
    pc_tools = _mcp(client, PC_TOKEN, "tools/list")
    gw_tools = _mcp(client, GW_TOKEN, "tools/list", extra=_gateway_headers())
    assert expected <= {t["name"] for t in pc_tools["tools"]}
    assert expected <= {t["name"] for t in gw_tools["tools"]}
    for tool, args in [
        ("list_topics", {}),
        ("get_topic", {"slug": "river"}),
        ("get_topic_route", {"slug": "river"}),
        ("search_topics", {"query": "river"}),
    ]:
        arguments = {**args, "vault": "demo"}
        pc = _tool(client, PC_TOKEN, tool, arguments)
        gw = _tool(client, GW_TOKEN, tool, arguments, extra=_gateway_headers())
        assert pc["structuredContent"] == gw["structuredContent"]
        assert json.loads(pc["content"][0]["text"]) == pc["structuredContent"]
        assert pc["structuredContent"]["ok"]
        assert len(pc["structuredContent"]["result_sha256"]) == 64
        assert "PRIVATE" not in json.dumps(pc, ensure_ascii=False)
        assert "PRIVATE" not in json.dumps(gw, ensure_ascii=False)
    assert before == snapshot(vault)


@pytest.mark.parametrize(
    "token,extra",
    [
        ("", []),
        ("not-a-token", []),
        ("c" * 64, []),
        (DISABLED_TOKEN, []),
        (GW_TOKEN, [("X-MyLibrary-Subject", SUBJECT)]),
        (PC_TOKEN, [("X-MyLibrary-Subject", "not-hex")]),
        (GW_TOKEN, _gateway_headers() + [("X-MyLibrary-Message", "0" * 64)]),
        (GW_TOKEN, _gateway_headers()[:-1]),
        (GW_TOKEN, [("X-MyLibrary-Subject", "0" * 64), *_gateway_headers()[1:]]),
        (GW_TOKEN, [*_gateway_headers()[:-1], ("X-MyLibrary-Gateway", "0" * 64)]),
    ],
)
def test_auth_before_catalog_access(client, monkeypatch, token, extra):
    monkeypatch.setattr(Library, "read", lambda *a: pytest.fail("accessed vault"))
    headers = _mcp_headers(token, extra) if token else [
        ("Accept", "application/json, text/event-stream")
    ]
    response = client.post(
        "/mcp",
        headers=headers,
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/list",
            "params": {},
        },
    )
    assert response.status_code in (401, 403)
    assert "demo" not in response.text and "owner" not in response.text


def test_valid_tokens_without_trusted_headers_keep_permissions(publishing):
    pc = _mcp(publishing, PC_TOKEN, "tools/list")
    gw = _mcp(publishing, GW_TOKEN, "tools/list")
    pc_tools = {tool["name"] for tool in pc["tools"]}
    gw_tools = {tool["name"] for tool in gw["tools"]}
    read_tools = {"list_topics", "get_topic", "get_topic_route", "search_topics"}
    write_or_worker = {
        "preview_change",
        "commit_change",
        "submit_job",
        "authorize_job",
    }
    assert read_tools <= pc_tools and write_or_worker <= pc_tools
    assert read_tools <= gw_tools
    assert not write_or_worker & gw_tools
    assert "upload_file" not in pc_tools and "upload_file" not in gw_tools
    for token in (PC_TOKEN, GW_TOKEN):
        result = _tool(publishing, token, "list_topics", {"vault": "demo"})
        assert not result["isError"], result


def test_disallowed_origin_host_and_duplicate_auth_are_refused(client):
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}
    for headers in [
        [("Authorization", "Bearer " + PC_TOKEN), ("Origin", "https://browser.example")],
        [("Authorization", "Bearer " + PC_TOKEN), ("Host", "foreign.example")],
        [
            ("Authorization", "Bearer " + PC_TOKEN),
            ("Authorization", "Bearer invalid"),
        ],
    ]:
        response = client.post("/mcp", headers=headers, json=body)
        assert response.status_code in (401, 403)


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
def test_same_safe_failure_on_both_mcp_clients(client, tool, args):
    pc = _tool(client, PC_TOKEN, tool, args)
    gw = _tool(client, GW_TOKEN, tool, args, extra=_gateway_headers())
    assert pc["isError"] and gw["isError"]
    assert pc["structuredContent"] == gw["structuredContent"]


def test_public_health_discloses_no_vault_or_owner(client):
    assert client.get("/healthz").json() == {"ok": True, "api_version": 1}
    assert client.post("/v1/topics", json=[]).status_code >= 400


@pytest.fixture
def publishing(vault):
    class FakePublisher:
        def __init__(self):
            self.calls = []

        async def call(self, caller, tool, data, stream=None):
            body = None
            if stream is not None:
                body = b"".join([chunk async for chunk in stream])
            self.calls.append((caller, tool, data, body))
            return {
                "ok": True,
                "role": caller.client_type,
                "client_id": caller.client_id,
                "session": caller.session_id,
                "message": caller.message_id,
                "tool": tool,
                "data": data,
            }

    publisher = FakePublisher()
    app = create_app(
        Library.local(vault, "demo", "sample-id"),
        auth.Registry(_records()),
        publisher=publisher,
        worker=True,
    )
    with TestClient(app, base_url="https://127.0.0.1:8766") as c:
        c.publisher = publisher
        yield c


def test_publish_tools_hide_internal_tools_and_bind_local_request_id(publishing):
    tools = {
        t["name"]: t for t in _mcp(publishing, PC_TOKEN, "tools/list")["tools"]
    }
    assert {
        "preview_change",
        "commit_change",
        "submit_job",
        "authorize_job",
        "pending_change",
    } <= tools.keys()
    assert not {"approve", "record_approval", "upload_file"} & tools.keys()
    assert not tools["commit_change"]["annotations"]["readOnlyHint"]
    args = {"vault": "demo", "url": "https://youtu.be/X4SyCMN4P8Y"}
    for other in ({}, {"request_id": "1", "path": "/secret"}):
        result = _tool(publishing, PC_TOKEN, "submit_job", {**args, **other})
        assert result["isError"]
    assert publishing.publisher.calls == []
    result = _tool(
        publishing,
        PC_TOKEN,
        "submit_job",
        {**args, "request_id": "one"},
    )
    assert not result["isError"], result
    data = result["structuredContent"]
    assert data["role"] == "local" and data["client_id"] == "pc"
    assert data["message"] == "one" and data["data"] == args
    assert publishing.publisher.calls[-1][0].message_id == "one"


def test_gateway_publish_uses_trusted_headers_not_model_identity(publishing):
    args = {"vault": "demo", "url": "https://youtu.be/X4SyCMN4P8Y"}
    without = _tool(publishing, GW_TOKEN, "submit_job", args)
    assert without["isError"]
    result = _tool(
        publishing,
        GW_TOKEN,
        "submit_job",
        args,
        extra=_gateway_headers(),
    )
    assert not result["isError"], result
    data = result["structuredContent"]
    assert data["role"] == "gateway" and data["client_id"] == "gw"
    assert data["message"] == MESSAGE and data["session"] == SESSION
    assert data["data"] == args
    assert len(publishing.publisher.calls) == 1
    for field in ("request_id", "role", "session", "message", "subject", "path"):
        forged = {**args, field: "forged"}
        result = _tool(
            publishing,
            GW_TOKEN,
            "submit_job",
            forged,
            extra=_gateway_headers(),
        )
        assert result["isError"], (field, result)
    assert len(publishing.publisher.calls) == 1
