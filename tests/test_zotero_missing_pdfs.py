"""Tests for ``hydrolitagent/zotero/missing_pdfs.py`` — find items without a PDF."""

from __future__ import annotations

import json
from pathlib import Path

from hydrolitagent.zotero import missing_pdfs


def _item(key, title, added, doi=""):
    return {"data": {"key": key, "itemType": "journalArticle", "title": title,
                     "dateAdded": added, "DOI": doi, "url": ""}}


def _pdf_child(key, filename):
    return {"data": {"key": key, "itemType": "attachment", "title": filename,
                     "filename": filename, "contentType": "application/pdf"}}


def _fake_zot(items, children):
    class Z:
        def top(self, **kwargs):
            start = kwargs.get("start", 0)
            limit = kwargs.get("limit", 100)
            return items[start:start + limit]

        def items(self, **kwargs):
            start = kwargs.get("start", 0)
            limit = kwargs.get("limit", 100)
            return items[start:start + limit]

        def children(self, key):
            return children.get(key, [])

    return Z()


def _classify_one(monkeypatch, items, children):
    monkeypatch.setattr(
        missing_pdfs, "get_zotero_client", lambda: _fake_zot(items, children)
    )
    return missing_pdfs.find_missing_pdfs()


def test_find_missing_pdfs_classifies_items(monkeypatch):
    items = [
        _item("A", "with pdf", "2026-12-01", "10.1/a"),
        _item("B", "no pdf", "2026-11-30", "10.1/b"),
        _item("C", "html attachment only", "2026-11-29", "10.1/c"),
    ]
    children = {
        "A": [_pdf_child("A1", "a.pdf")],
        "B": [],
        "C": [{"data": {"key": "C1", "itemType": "attachment",
                        "title": "snapshot", "contentType": "text/html"}}],
    }

    rows = _classify_one(monkeypatch, items, children)

    assert [r["key"] for r in rows] == ["A", "B", "C"]
    assert rows[0]["status"] == "ok"
    assert rows[1]["status"] == "missing_pdf"
    assert rows[2]["status"] == "missing_pdf"
    assert rows[1]["DOI"] == "10.1/b"


def test_find_missing_pdfs_stops_at_since(monkeypatch):
    items = [
        _item("A", "new", "2026-12-01"),
        _item("B", "old", "2026-11-01"),
    ]

    monkeypatch.setattr(
        missing_pdfs, "get_zotero_client", lambda: _fake_zot(items, {})
    )

    rows = missing_pdfs.find_missing_pdfs(since="2026-11-30")

    assert [r["key"] for r in rows] == ["A"]


def test_find_missing_pdfs_respects_limit(monkeypatch):
    items = [_item(f"K{i}", f"t{i}", "2026-12-01") for i in range(5)]

    monkeypatch.setattr(
        missing_pdfs, "get_zotero_client", lambda: _fake_zot(items, {})
    )
    rows = missing_pdfs.find_missing_pdfs(limit=2)

    assert [r["key"] for r in rows] == ["K0", "K1"]


def test_verify_flags_a_bad_pdf(monkeypatch, tmp_path):
    gdrive = tmp_path / "papers"
    gdrive.mkdir()
    (gdrive / "a.pdf").write_bytes(b"not really a pdf")

    monkeypatch.setattr(
        missing_pdfs, "get_zotero_client",
        lambda: _fake_zot([_item("A", "broken", "2026-12-01")],
                          {"A": [_pdf_child("A1", "a.pdf")]}),
    )
    monkeypatch.setattr(missing_pdfs, "get_gdrive_papers_path", lambda: gdrive)

    def refuse(path):
        raise ValueError("truncated")

    monkeypatch.setattr(missing_pdfs, "verify_pdf", refuse)

    rows = missing_pdfs.find_missing_pdfs(verify=True)

    assert rows[0]["status"] == "bad_pdf"


def test_main_json_reports_counts(monkeypatch, capsys):
    monkeypatch.setattr(
        missing_pdfs, "get_zotero_client",
        lambda: _fake_zot([_item("A", "ok", "2026-12-01"),
                           _item("B", "missing", "2026-11-30", "10.1/b")],
                          {"A": [_pdf_child("A1", "a.pdf")]}),
    )

    rc = missing_pdfs.main(["--json"])

    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["scanned"] == 2
    assert payload["missing"] == 1
    assert payload["items"][0]["key"] == "B"


def test_fix_downloads_only_items_with_a_doi(monkeypatch, capsys):
    monkeypatch.setattr(
        missing_pdfs, "get_zotero_client",
        lambda: _fake_zot([_item("A", "no doi", "2026-12-01"),
                           _item("B", "has doi", "2026-11-30", "10.1/b")], {}),
    )
    seen = []

    def fake_download(*, doi, sync, **kwargs):
        seen.append((doi, sync, kwargs.get("replace")))
        return 0

    monkeypatch.setattr(missing_pdfs, "download_paper", fake_download)

    rc = missing_pdfs.main(["--fix"])

    assert rc == 0
    assert seen == [("10.1/b", True, True)]


def test_fix_skips_items_marked_pdf_unavailable(monkeypatch, capsys):
    """A diagnosed paywall is not retried: it only feeds the publisher's WAF."""
    blocked = _item("C", "paywalled", "2026-12-01", "10.1/c")
    blocked["data"]["extra"] = "citationKey: X2026\nPDF: 不可用（AMS 需购买）"
    monkeypatch.setattr(
        missing_pdfs, "get_zotero_client",
        lambda: _fake_zot([blocked], {}),
    )
    called = []
    monkeypatch.setattr(
        missing_pdfs, "download_paper",
        lambda **kw: called.append(kw) or 0,
    )

    rc = missing_pdfs.main(["--fix"])

    assert rc == 0
    assert called == []
    assert "PDF: 不可用" in capsys.readouterr().err


def test_download_paper_cli_dispatches_missing_pdf(monkeypatch):
    """``--missing-pdf`` stays one entry point, not a second script."""
    import importlib.util
    from pathlib import Path

    script = (Path(__file__).resolve().parents[1]
              / "scripts" / "download_paper.py")
    spec = importlib.util.spec_from_file_location("download_paper_cli", script)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    captured = {}

    def fake_main(argv=None):
        captured["argv"] = list(argv)
        return 0

    monkeypatch.setattr(
        "hydrolitagent.zotero.missing_pdfs.main", fake_main
    )

    rc = module.main(["--missing-pdf", "--since", "2026-11-25", "--json"])

    assert rc == 0
    assert captured["argv"] == ["--since", "2026-11-25", "--json",
                                "--out", ".playwright-mcp"]


def test_find_missing_pdfs_skips_top_level_notes(monkeypatch):
    """Reading notes are top-level items with no children, not missing PDFs."""
    items = [
        {"data": {"key": "N1", "itemType": "note", "title": "",
                  "dateAdded": "2026-12-01"}},
        _item("A", "paper", "2026-11-30"),
    ]
    monkeypatch.setattr(
        missing_pdfs, "get_zotero_client", lambda: _fake_zot(items, {})
    )

    rows = missing_pdfs.find_missing_pdfs()

    assert [r["key"] for r in rows] == ["A"]


def test_fix_forwards_out_dir_and_cnki(monkeypatch, capsys):
    monkeypatch.setattr(
        missing_pdfs, "get_zotero_client",
        lambda: _fake_zot([_item("B", "has doi", "2026-11-30", "10.1/b")], {}),
    )
    seen = {}

    def fake_download(**kwargs):
        seen.update(kwargs)
        return 0

    monkeypatch.setattr(missing_pdfs, "download_paper", fake_download)

    assert missing_pdfs.main(["--fix", "--out", "D:/tmp/pdfs", "--cnki"]) == 0
    assert Path(seen["out_dir"]) == Path("D:/tmp/pdfs")
    assert seen["cnki"] is True
    assert seen["replace"] is True
