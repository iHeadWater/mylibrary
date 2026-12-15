"""Tests for ingesting a DOI-less local PDF (``hydrolitagent.literature.local_pdf``)."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from hydrolitagent.literature import local_pdf

_MINIMAL_PDF = (
    b"%PDF-1.7\n"
    b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n"
    b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n"
    b"3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] >>\nendobj\n"
    b"xref\n0 4\n0000000000 65535 f \n0000000009 00000 n \n0000000058 00000 n \n0000000115 00000 n \n"
    b"trailer\n<< /Size 4 /Root 1 0 R >>\nstartxref\n190\n%%EOF"
)


def _pdf_with_title(tmp_path: Path, title: str) -> Path:
    """A one-page PDF whose /Title is ``title``.

    Built with pypdf rather than hand-assembled bytes: a hand-written xref table
    with wrong offsets still "opens", but pypdf then refuses to surface
    ``/Title`` and the test would pass for the wrong reason.
    """
    from pypdf import PdfWriter

    writer = PdfWriter()
    writer.add_blank_page(width=612, height=792)
    writer.add_metadata({"/Title": title})
    path = tmp_path / "paper.pdf"
    with open(path, "wb") as fh:
        writer.write(fh)
    return path


class FakeZotero:
    """Enough of pyzotero's surface for :func:`local_pdf.add_local_pdf`."""

    def __init__(self, existing: list[dict] | None = None):
        self.existing = existing or []
        self.created: list[dict] = []
        self._key = "ABCD1234"

    def item_template(self, item_type: str, link_mode: str | None = None) -> dict:
        if link_mode is None:
            return {"itemType": item_type}
        return {"itemType": "attachment", "linkMode": link_mode}

    def items(self, **_kwargs):
        return [{"data": item} for item in self.existing]

    def create_items(self, items):
        created = {}
        for index, item in enumerate(items):
            key = self._key if item.get("itemType") != "attachment" else "ATT00001"
            item["key"] = key
            created[str(index)] = key
            self.created.append(item)
        return {"success": created, "failed": {}}


@pytest.fixture
def gdrive(tmp_path, monkeypatch):
    folder = tmp_path / "gdrive"
    folder.mkdir()
    monkeypatch.setattr(local_pdf, "get_gdrive_papers_path", lambda: folder)
    return folder


def _patch_client(monkeypatch, client):
    monkeypatch.setattr(local_pdf, "get_zotero_client", lambda: client)


# ---------------------------------------------------------------------------
# pure helpers
# ---------------------------------------------------------------------------


def test_slug_from_latin_title():
    assert local_pdf.slug_from_title("VP and VNP are different") == (
        "vp-and-vnp-are-different")


def test_slug_from_cjk_title_falls_back_to_hash():
    """A CJK title leaves no ASCII behind; the stem must still be usable."""
    slug = local_pdf.slug_from_title("非漫滩高含沙洪水异常传播机理和临界条件")
    assert slug.startswith("paper-")
    assert slug.isascii() and len(slug) > 8


def test_clean_title_strips_front_matter_label():
    assert local_pdf._clean_title("Preprint: A Study of Things") == "A Study of Things"
    assert local_pdf._clean_title("  Header  ") == "Header"


def test_extract_title_reads_pdf_metadata(tmp_path):
    pdf = _pdf_with_title(tmp_path, "GPT-6 as a Universal Foundation Model")
    assert local_pdf.extract_title(pdf) == "GPT-6 as a Universal Foundation Model"


def test_extract_title_ignores_placeholder(tmp_path):
    pdf = _pdf_with_title(tmp_path, "Microsoft Word - draft.docx")
    assert local_pdf.extract_title(pdf) == ""


def test_extract_title_without_metadata_returns_empty(tmp_path):
    """No /Title and no extractable text: caller must supply --pdf-title."""
    pdf = tmp_path / "bare.pdf"
    pdf.write_bytes(_MINIMAL_PDF)
    assert local_pdf.extract_title(pdf) == ""


def test_find_by_title_matches_exactly(monkeypatch):
    client = FakeZotero(existing=[
        {"key": "OLD11111", "title": "VP and VNP are different"},
        {"key": "OLD22222", "title": "Something else"},
    ])
    assert local_pdf.find_by_title(client, "vp and VNP are different ") == "OLD11111"
    assert local_pdf.find_by_title(client, "VP and VNP differ") is None


# ---------------------------------------------------------------------------
# add_local_pdf
# ---------------------------------------------------------------------------


def test_add_local_pdf_requires_a_title(tmp_path, gdrive, monkeypatch):
    pdf = tmp_path / "bare.pdf"
    pdf.write_bytes(_MINIMAL_PDF)
    _patch_client(monkeypatch, FakeZotero())
    with pytest.raises(ValueError, match="title"):
        local_pdf.add_local_pdf(pdf)


def test_add_local_pdf_rejects_unknown_item_type(tmp_path, gdrive, monkeypatch):
    pdf = _pdf_with_title(tmp_path, "A Study of Things")
    _patch_client(monkeypatch, FakeZotero())
    with pytest.raises(ValueError, match="item type"):
        local_pdf.add_local_pdf(pdf, item_type="notARealType")


def test_add_local_pdf_dry_run_writes_nothing(tmp_path, gdrive, monkeypatch):
    pdf = _pdf_with_title(tmp_path, "A Study of Things")
    client = FakeZotero()
    _patch_client(monkeypatch, client)

    result = local_pdf.add_local_pdf(pdf, authors=["A One", "B Two"], dry_run=True)

    assert result["action"] == "dry-run"
    assert result["creators"] == 2
    assert client.created == []
    assert list(gdrive.iterdir()) == []


def test_add_local_pdf_creates_item_and_linked_file(tmp_path, gdrive, monkeypatch):
    pdf = _pdf_with_title(tmp_path, "GPT-6 as a Universal Foundation Model")
    client = FakeZotero()
    _patch_client(monkeypatch, client)

    result = local_pdf.add_local_pdf(
        pdf,
        authors=["Masatoshi Uehara"],
        date="2026-11-24",
        item_type="report",
        institution="OpenAI",
        report_number="AGL-TR-2026-04",
        tags=["protein", "foundation model"],
        abstract="An abstract.",
    )

    assert result["action"] == "created"
    assert result["zotero_key"] == "ABCD1234"
    assert result["attachment_key"] == "ATT00001"

    item = client.created[0]
    assert item["itemType"] == "report"
    assert item["title"] == "GPT-6 as a Universal Foundation Model"
    assert item["creators"] == [{"creatorType": "author", "name": "Masatoshi Uehara"}]
    assert item["institution"] == "OpenAI"
    assert item["reportNumber"] == "AGL-TR-2026-04"
    assert item["date"] == "2026-11-24"
    assert item["abstractNote"] == "An abstract."
    assert [t["tag"] for t in item["tags"]] == ["protein", "foundation model"]

    attachment = client.created[1]
    assert attachment["parentItem"] == "ABCD1234"
    assert attachment["path"] == (
        "attachments:gpt-6-as-a-universal-foundation-model.pdf")
    assert attachment["contentType"] == "application/pdf"

    copied = gdrive / "gpt-6-as-a-universal-foundation-model.pdf"
    assert copied.exists() and copied.read_bytes() == pdf.read_bytes()


def test_add_local_pdf_dedupes_by_title(tmp_path, gdrive, monkeypatch):
    pdf = _pdf_with_title(tmp_path, "VP and VNP are different")
    client = FakeZotero(existing=[
        {"key": "OLD11111", "title": "VP and VNP are different"},
    ])
    _patch_client(monkeypatch, client)

    result = local_pdf.add_local_pdf(pdf)

    assert result["action"] == "existing"
    assert result["zotero_key"] == "OLD11111"
    assert client.created == []
    assert list(gdrive.iterdir()) == []


def test_add_local_pdf_allow_duplicate_creates_second_record(tmp_path, gdrive,
                                                             monkeypatch):
    """A blogPost saved from the project page shares the paper's title.

    Storing the PDF on that record is wrong (its itemType is blogPost and it has
    no authors), so ``allow_duplicate`` must create the real record instead.
    """
    pdf = _pdf_with_title(tmp_path, "Monitoring the Paper Machine")
    client = FakeZotero(existing=[
        {"key": "BLOG0001", "title": "Monitoring the Paper Machine",
         "itemType": "blogPost"},
    ])
    _patch_client(monkeypatch, client)

    result = local_pdf.add_local_pdf(
        pdf, authors=["Takashi Ishida"], item_type="preprint",
        allow_duplicate=True)

    assert result["action"] == "created"
    assert result["zotero_key"] == "ABCD1234"
    assert client.created[0]["itemType"] == "preprint"
    assert (gdrive / "monitoring-the-paper-machine.pdf").exists()


def test_add_local_pdf_tags_cjk_item_as_chinese(tmp_path, gdrive, monkeypatch):
    """A CJK title sets language, which Zotero uses for sorting/citation."""
    pdf = _pdf_with_title(tmp_path, "A Study of Things")
    client = FakeZotero()
    _patch_client(monkeypatch, client)

    local_pdf.add_local_pdf(pdf, title="非漫滩高含沙洪水异常传播机理")

    assert client.created[0]["language"] == "zh-CN"


def test_add_local_pdf_filename_override(tmp_path, gdrive, monkeypatch):
    pdf = _pdf_with_title(tmp_path, "A Study of Things")
    client = FakeZotero()
    _patch_client(monkeypatch, client)

    result = local_pdf.add_local_pdf(pdf, filename="custom-name.pdf")

    assert result["gdrive_path"].endswith("custom-name.pdf")
    assert (gdrive / "custom-name.pdf").exists()


def test_add_local_pdf_rejects_non_pdf(tmp_path, gdrive, monkeypatch):
    not_a_pdf = tmp_path / "notes.pdf"
    not_a_pdf.write_bytes(b"<html>not a pdf</html>")
    _patch_client(monkeypatch, FakeZotero())
    with pytest.raises(ValueError):
        local_pdf.add_local_pdf(not_a_pdf, title="Whatever")
