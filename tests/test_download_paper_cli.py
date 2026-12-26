"""Tests for ``scripts/download_paper.py`` dispatch: --attach and --batch."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest


def _load_cli():
    script = Path(__file__).resolve().parents[1] / "scripts" / "download_paper.py"
    spec = importlib.util.spec_from_file_location("download_paper_cli", script)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize(
    "option, target",
    [
        ("--dry-run", ["--doi", "10.1234/test", "--sync"]),
        ("--dry-run", ["--openreview", "TEST123", "--sync"]),
        ("--dry-run", ["--batch", "papers.txt", "--sync"]),
        ("--dry-run", ["--doi", "10.1234/test", "--attach", "draft.pdf"]),
        ("--dry-run", ["--missing-pdf", "--fix"]),
        ("--resolve-only", ["--arxiv", "2501.08086", "--sync"]),
        ("--resolve-only", ["--batch", "papers.txt"]),
        ("--resolve-only", ["--doi", "10.1234/test", "--attach", "draft.pdf"]),
        ("--resolve-only", ["--sync-conference", "papers.csv"]),
        ("--check-pdf", ["--sync-conference", "papers.csv"]),
    ],
)
def test_invalid_preview_options_stop_before_dispatch(monkeypatch, capsys, option, target):
    cli = _load_cli()

    def unexpected(*args, **kwargs):
        pytest.fail("preview request reached a write-capable command")

    monkeypatch.setattr(cli, "download_paper", unexpected)
    monkeypatch.setattr(cli, "_run_batch", unexpected)
    monkeypatch.setattr("hydrolitagent.literature.zotero_sync.sync_pdf", unexpected)
    monkeypatch.setattr("hydrolitagent.literature.conference_papers.sync_conference_manifest", unexpected)
    monkeypatch.setattr("hydrolitagent.zotero.missing_pdfs.main", unexpected)
    with pytest.raises(SystemExit) as err:
        cli.main([*target, option])
    assert err.value.code == 2
    assert option in capsys.readouterr().err


@pytest.mark.parametrize("target", ["--doi", "--title", "--openreview"])
def test_metadata_lookup_still_dispatches_without_pdf(monkeypatch, target):
    cli = _load_cli()
    seen = {}
    monkeypatch.setattr(cli, "download_paper", lambda **kw: seen.update(kw) or 0)
    assert cli.main([target, "example", "--resolve-only"]) == 0
    assert seen["resolve_only"] is True


def test_local_pdf_preview_keeps_dry_run(monkeypatch, tmp_path):
    cli = _load_cli()
    seen = {}

    def preview(path, **kwargs):
        seen.update(path=path, **kwargs)
        return {"action": "dry-run"}

    monkeypatch.setattr("hydrolitagent.literature.local_pdf.add_local_pdf", preview)
    pdf = tmp_path / "report.pdf"
    assert cli.main(["--add-from-pdf", str(pdf), "--dry-run", "--json"]) == 0
    assert seen["path"] == pdf and seen["dry_run"] is True


def test_attach_calls_sync_pdf_in_process(monkeypatch, tmp_path):
    cli = _load_cli()
    calls = {}

    def fake_sync_pdf(pdf, doi, **kwargs):
        calls.update(pdf=pdf, doi=doi, **kwargs)
        return 0

    monkeypatch.setattr(
        "hydrolitagent.literature.zotero_sync.sync_pdf", fake_sync_pdf
    )
    pdf = tmp_path / "p.pdf"
    pdf.write_bytes(b"%PDF-1.7\n")

    assert cli.main(["--attach", str(pdf), "--doi", "10.1/x"]) == 0
    assert calls["doi"] == "10.1/x"
    assert str(calls["pdf"]) == str(pdf)


def test_attach_sync_failure_returns_3(monkeypatch, tmp_path, capsys):
    cli = _load_cli()
    monkeypatch.setattr(
        "hydrolitagent.literature.zotero_sync.sync_pdf",
        lambda *a, **k: 2,
    )
    pdf = tmp_path / "p.pdf"
    pdf.write_bytes(b"%PDF-1.7\n")

    assert cli.main(["--attach", str(pdf), "--doi", "10.1/x"]) == 3
    assert "failed" in capsys.readouterr().err.lower()


def test_batch_classifies_each_line(monkeypatch, tmp_path):
    cli = _load_cli()
    seen = []

    def fake_download(**kwargs):
        seen.append(kwargs)
        return 0

    monkeypatch.setattr(cli, "download_paper", fake_download)
    batch = tmp_path / "list.txt"
    batch.write_text(
        "# comment\n\n10.1234/abc\n2608.18495\nSome Paper Title\n", encoding="utf-8"
    )

    assert cli.main(["--batch", str(batch)]) == 0
    assert [entry.get("doi") for entry in seen] == ["10.1234/abc", None, None]
    assert seen[1]["arxiv"] == "2608.18495"
    assert seen[2]["title"] == "Some Paper Title"


def test_batch_returns_1_when_any_entry_fails(monkeypatch, tmp_path):
    cli = _load_cli()
    monkeypatch.setattr(cli, "download_paper", lambda **kwargs: 1)
    batch = tmp_path / "list.txt"
    batch.write_text("10.1234/abc\n", encoding="utf-8")

    assert cli.main(["--batch", str(batch)]) == 1

def test_batch_reads_bom_and_gbk_lists(monkeypatch, tmp_path):
    cli = _load_cli()
    seen = []
    monkeypatch.setattr(cli, "download_paper",
                        lambda **kw: (seen.append(kw) or 0))

    bom = tmp_path / "bom.txt"
    bom.write_text("10.1234/abc\n", encoding="utf-8-sig")
    assert cli.main(["--batch", str(bom)]) == 0
    assert seen[0]["doi"] == "10.1234/abc"

    gbk = tmp_path / "gbk.txt"
    gbk.write_text("中文标题投稿\n", encoding="gbk")
    assert cli.main(["--batch", str(gbk)]) == 0
    assert seen[1]["title"] == "中文标题投稿"


def test_batch_normalizes_doi_urls_and_arxiv_versions(monkeypatch, tmp_path):
    cli = _load_cli()
    seen = []
    monkeypatch.setattr(cli, "download_paper",
                        lambda **kw: (seen.append(kw) or 0))
    batch = tmp_path / "list.txt"
    batch.write_text(
        "https://doi.org/10.1234/abc\n"
        "doi: 10.1234/def.\n"
        "arXiv:2608.18495v2\n",
        encoding="utf-8",
    )

    assert cli.main(["--batch", str(batch)]) == 0
    assert seen[0]["doi"] == "10.1234/abc"
    assert seen[1]["doi"] == "10.1234/def"
    assert seen[2]["arxiv"] == "2608.18495"


def test_attach_forces_utf8_stdio(monkeypatch, tmp_path):
    cli = _load_cli()
    called = {}
    from hydrolitagent.literature import download_pdf

    monkeypatch.setattr(download_pdf, "_ensure_utf8_stdio",
                        lambda: called.setdefault("yes", True))
    monkeypatch.setattr("hydrolitagent.literature.zotero_sync.sync_pdf",
                        lambda *a, **k: 0)
    pdf = tmp_path / "p.pdf"
    pdf.write_bytes(b"%PDF-1.7\n")

    assert cli.main(["--attach", str(pdf), "--doi", "10.1/x"]) == 0
    assert called.get("yes") is True


def test_classify_target_recognizes_openreview_urls_and_prefix():
    cli = _load_cli()
    assert cli._classify_target(
        "https://openreview.net/forum?id=GtXyIhzAqI"
    ) == {"openreview": "GtXyIhzAqI"}
    assert cli._classify_target("openreview:GtXyIhzAqI") == {"openreview": "GtXyIhzAqI"}


def test_batch_prefetches_openreview_and_reuses_result(monkeypatch, tmp_path):
    cli = _load_cli()
    from hydrolitagent.literature import conference_papers as cp

    sentinel = object()
    fetch_calls = []
    ingest_calls = []

    def fake_fetch(ids, **kwargs):
        fetch_calls.append((ids, kwargs))
        return sentinel

    def fake_ingest(value, **kwargs):
        ingest_calls.append((value, kwargs))
        return 0

    monkeypatch.setattr(cp, "fetch_openreview", fake_fetch)
    monkeypatch.setattr(cp, "ingest_openreview", fake_ingest)
    from hydrolitagent.literature import zotero_sync
    shared_library = object()
    snapshot_calls = []
    monkeypatch.setattr(zotero_sync, "get_zotero_client", lambda: object())
    monkeypatch.setattr(
        cp.ConferenceLibraryIndex, "from_zotero",
        classmethod(lambda cls, zot: (snapshot_calls.append(zot) or shared_library)))
    batch = tmp_path / "list.txt"
    batch.write_text(
        "https://openreview.net/forum?id=GtXyIhzAqI\n"
        "openreview:AAAAAAAAAA\n",
        encoding="utf-8",
    )

    assert cli.main(["--batch", str(batch), "--sync"]) == 0
    assert fetch_calls[0][0] == ["GtXyIhzAqI", "AAAAAAAAAA"]
    assert len(ingest_calls) == 2
    assert ingest_calls[0][1]["fetched"] is sentinel
    assert ingest_calls[0][1]["sync"] is True
    assert ingest_calls[0][1]["library"] is shared_library
    assert ingest_calls[1][1]["library"] is shared_library
    assert len(snapshot_calls) == 1


def test_openreview_option_dispatches_to_download_paper(monkeypatch):
    cli = _load_cli()
    seen = {}
    monkeypatch.setattr(cli, "download_paper",
                        lambda **kw: (seen.update(kw) or 0))

    assert cli.main(["--openreview", "https://openreview.net/forum?id=GtXyIhzAqI",
                     "--sync"]) == 0
    assert seen["openreview"] == "https://openreview.net/forum?id=GtXyIhzAqI"
    assert seen["sync"] is True


def test_openreview_refresh_pdf_flag_reaches_download_paper(monkeypatch):
    cli = _load_cli()
    seen = {}
    monkeypatch.setattr(cli, "download_paper",
                        lambda **kw: (seen.update(kw) or 0))

    assert cli.main(["--openreview", "openreview:FORUM123", "--sync",
                     "--refresh-pdf"]) == 0
    assert seen["refresh_pdf"] is True


def test_sync_conference_option_dispatches_to_manifest_reader(monkeypatch, tmp_path):
    cli = _load_cli()
    from hydrolitagent.literature import conference_papers as cp

    seen = {}
    manifest = tmp_path / "mapping.csv"
    monkeypatch.setattr(
        cp, "sync_conference_manifest",
        lambda path, **kw: (seen.update(path=path, **kw) or 0),
    )
    assert cli.main(["--sync-conference", str(manifest), "--dry-run", "--json"]) == 0
    assert seen["path"] == manifest
    assert seen["dry_run"] is True
    assert seen["json_output"] is True


def test_verify_conference_option_dispatches_with_pdf_check(monkeypatch, tmp_path):
    cli = _load_cli()
    from hydrolitagent.literature import conference_papers as cp

    seen = {}
    manifest = tmp_path / "mapping.csv"
    monkeypatch.setattr(
        cp, "verify_conference_manifest",
        lambda path, **kw: (seen.update(path=path, **kw) or 0))
    assert cli.main(["--verify-conference", str(manifest), "--check-pdf",
                     "--json"]) == 0
    assert seen == {
        "path": manifest, "check_pdf": True, "json_output": True}


def test_sync_conference_passes_refresh_flag(monkeypatch, tmp_path):
    cli = _load_cli()
    from hydrolitagent.literature import conference_papers as cp

    seen = {}
    manifest = tmp_path / "mapping.csv"
    monkeypatch.setattr(
        cp, "sync_conference_manifest",
        lambda path, **kw: (seen.update(path=path, **kw) or 0))
    assert cli.main(["--sync-conference", str(manifest), "--refresh-pdf"]) == 0
    assert seen["refresh_pdf"] is True
