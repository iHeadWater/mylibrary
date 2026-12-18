"""Tests for OpenReview conference-paper metadata and sync helpers."""

from __future__ import annotations

import json

import pytest

from hydrolitagent.literature import conference_papers as cp


def _note(**content_overrides):
    content = {
        "title": {"value": "A Conference Paper on Rivers"},
        "authors": {"value": ["Alice Smith", "Bob Chen"]},
        "abstract": {"value": "An abstract from OpenReview."},
        "venue": {"value": "NeurIPS 2026 oral"},
        "venueid": {"value": "NeurIPS.cc/2026/Conference"},
        "pdf": {"value": "/pdf/abc123.pdf"},
        "_bibtex": {"value": (
            "@inproceedings{\n"
            "smith2026paper,\n"
            "title={A Conference Paper on Rivers},\n"
            "author={Alice Smith and Bob Chen},\n"
            "booktitle={The Fortieth Annual Conference on Neural Information Processing Systems},\n"
            "year={2026},\n"
            "url={https://openreview.net/forum?id=FORUM123}\n"
            "}"
        )},
    }
    for key, value in content_overrides.items():
        content[key] = {"value": value} if not isinstance(value, dict) else value
    return {"id": "FORUM123", "forum": "FORUM123", "content": content}


def test_parse_forum_id_accepts_urls_ids_and_prefix():
    assert cp.parse_forum_id("https://openreview.net/forum?id=GtXyIhzAqI") == "GtXyIhzAqI"
    assert cp.parse_forum_id("https://openreview.net/forum?id=GtXyIhzAqI&noteId=x") == "GtXyIhzAqI"
    assert cp.parse_forum_id("openreview:GtXyIhzAqI") == "GtXyIhzAqI"
    assert cp.parse_forum_id("  GtXyIhzAqI ") == "GtXyIhzAqI"
    with pytest.raises(ValueError):
        cp.parse_forum_id("https://example.org/forum?id=x")
    with pytest.raises(ValueError):
        cp.parse_forum_id("")


def test_record_from_note_cleans_title_and_reads_metadata():
    note = _note(title="From the Hill:\\\\ Closed-Form Anchors")
    rec = cp.record_from_note(note)

    assert rec.forum == "FORUM123"
    assert rec.title == "From the Hill: Closed-Form Anchors"
    assert rec.authors == ("Alice Smith", "Bob Chen")
    assert rec.abstract == "An abstract from OpenReview."
    assert rec.venue == "NeurIPS 2026 oral"
    assert rec.venueid == "NeurIPS.cc/2026/Conference"
    assert rec.pdf_url == "https://openreview.net/pdf/abc123.pdf"
    assert rec.year == "2026"
    assert rec.booktitle == "The Fortieth Annual Conference on Neural Information Processing Systems"
    assert rec.url == "https://openreview.net/forum?id=FORUM123"


def test_record_from_note_rejects_unaccepted_venue():
    with pytest.raises(ValueError, match="not an accepted venue"):
        cp.record_from_note(_note(venue="Submitted to NeurIPS 2026"))
    with pytest.raises(ValueError, match="not an accepted venue"):
        cp.record_from_note(_note(venue="Withdrawn"))


def test_profile_matches_longest_venue_prefix():
    profiles = cp.load_conference_profiles()
    prof = cp.find_profile("NeurIPS.cc/2026/Evaluations_and_Datasets_Track", profiles)
    assert prof is not None and prof.key == "NeurIPS.cc/2026"
    assert prof.proceedings_title == (
        "Advances in Neural Information Processing Systems 39 (NeurIPS 2026)")
    assert cp.find_profile("ICLR.cc/2026/Conference", profiles) is None


def test_build_conference_item_data_uses_profile_and_status_label():
    profiles = cp.load_conference_profiles()
    rec = cp.record_from_note(_note())
    prof = cp.find_profile(rec.venueid, profiles)
    data = cp.build_conference_item_data(rec, prof)

    assert data["itemType"] == "conferencePaper"
    assert data["title"] == rec.title
    assert data["date"] == "2026-12"
    assert data["proceedingsTitle"] == (
        "Advances in Neural Information Processing Systems 39 (NeurIPS 2026)")
    assert data["conferenceName"] == (
        "The 40th Annual Conference on Neural Information Processing Systems (NeurIPS 2026)")
    assert data["publisher"] == "Curran Associates"
    assert data["url"] == "https://openreview.net/forum?id=FORUM123"
    assert data["language"] == "en"
    assert data["creators"] == [
        {"creatorType": "author", "name": "Alice Smith"},
        {"creatorType": "author", "name": "Bob Chen"},
    ]
    assert data["extra"] == (
        "Published at NeurIPS 2026 (Oral)\nopenreview: FORUM123")


def test_track_venue_label_and_generic_fallback():
    rec = cp.record_from_note(_note(venue="NeurIPS 2026 Evaluations and Datasets Track poster"))
    prof = cp.find_profile(rec.venueid, cp.load_conference_profiles())
    assert cp.published_line(rec, prof) == (
        "Published at NeurIPS 2026 (Evaluations and Datasets Track, Poster)")

    # No profile: fall back to BibTeX booktitle/year and do not invent publisher.
    data = cp.build_conference_item_data(rec, None)
    assert data["proceedingsTitle"] == rec.booktitle
    assert data["conferenceName"] == rec.booktitle
    assert data["date"] == "2026"
    assert "publisher" not in data
    assert data["extra"] == (
        "Published at NeurIPS 2026 Evaluations and Datasets Track poster\n"
        "openreview: FORUM123")


def _preprint_data():
    return {
        "key": "ABCD1234", "version": 7, "itemType": "preprint",
        "title": "AeroChem: Short Preprint Title--Extended Version",
        "creators": [{"creatorType": "author", "firstName": "Alice", "lastName": "Smith"}],
        "abstractNote": "Existing arXiv abstract.", "date": "2026-05-09",
        "DOI": "10.48550/arXiv.2605.00001", "citationKey": "smithAeroChem2026",
        "url": "https://doi.org/10.48550/arXiv.2605.00001", "language": "en",
        "extra": "repository: arXiv\narchiveID: arXiv:2605.00001\nlibraryCatalog: arXiv.org",
        "genre": "", "repository": "arXiv", "archiveID": "arXiv:2605.00001",
        "dateAdded": "2026-12-17T07:30:51Z", "dateModified": "2026-12-17T07:30:51Z",
        "tags": [], "collections": [], "relations": {},
    }


def test_apply_conference_fields_upgrades_preprint_and_is_idempotent():
    rec = cp.record_from_note(_note(title="AeroChem: Official Conference Title"))
    prof = cp.find_profile(rec.venueid, cp.load_conference_profiles())
    old = _preprint_data()
    new = cp.apply_conference_fields(old, rec, prof)

    assert new["itemType"] == "conferencePaper"
    assert new["title"] == "AeroChem: Official Conference Title"
    # Existing bibliography fields are preserved, not overwritten by the note.
    assert new["creators"] == old["creators"]
    assert new["abstractNote"] == old["abstractNote"]
    assert new["DOI"] == old["DOI"]
    assert new["date"] == "2026-12"
    assert new["proceedingsTitle"] == (
        "Advances in Neural Information Processing Systems 39 (NeurIPS 2026)")
    assert new["conferenceName"].startswith("The 40th Annual Conference")
    assert new["publisher"] == "Curran Associates"
    assert new["url"] == "https://openreview.net/forum?id=FORUM123"
    assert all(k not in new for k in ("genre", "repository", "archiveID"))
    lines = new["extra"].splitlines()
    assert lines[0] == "Published at NeurIPS 2026 (Oral)"
    assert lines[-1] == "openreview: FORUM123"
    assert "repository: arXiv" in lines
    assert "archiveID: arXiv:2605.00001" in lines
    assert sum(1 for line in lines if line == "repository: arXiv") == 1

    # A second pass is byte-for-byte stable.
    assert cp.apply_conference_fields(new, rec, prof) == new


def test_apply_keeps_curated_title_when_only_punctuation_differs():
    rec = cp.record_from_note(_note(title="Fluxtrapolation: A benchmark"))
    old = _preprint_data()
    old["title"] = "FLUXtrapolation: A benchmark"
    new = cp.apply_conference_fields(old, rec, None)
    assert new["title"] == "FLUXtrapolation: A benchmark"


def test_apply_preserves_provenance_fields_missing_from_extra(tmp_path):
    rec = cp.record_from_note(_note())
    old = _preprint_data()
    old["extra"] = "Version Number: 2"
    old["repository"] = "arXiv"
    old["archiveID"] = "arXiv:2603.11045"
    old["genre"] = "preprint"
    new = cp.apply_conference_fields(old, rec, cp.find_profile(rec.venueid, cp.load_conference_profiles()))

    lines = new["extra"].splitlines()
    assert "Version Number: 2" in lines
    assert "repository: arXiv" in lines
    assert "archiveID: arXiv:2603.11045" in lines
    assert "genre: preprint" in lines
    # Reprocessing keeps a single copy of each provenance line.
    again = cp.apply_conference_fields(new, rec, cp.find_profile(rec.venueid, cp.load_conference_profiles()))
    assert again["extra"].splitlines().count("repository: arXiv") == 1


def test_read_conference_manifest_accepts_mapping_headers(tmp_path):
    manifest = tmp_path / "mapping.csv"
    manifest.write_text(
        "清单编号,Zotero Key,来源,条目类型,Zotero标题,OpenReview\n"
        "#414,65B8WSGE,arXiv+OpenReview,会议论文,Some Title,"
        "https://openreview.net/forum?id=GtXyIhzAqI\n",
        encoding="utf-8-sig",
    )
    rows = cp.read_conference_manifest(manifest)
    assert rows == [{
        "zotero_key": "65B8WSGE",
        "openreview_url": "https://openreview.net/forum?id=GtXyIhzAqI",
        "forum": "GtXyIhzAqI",
    }]


def test_read_conference_manifest_rejects_missing_columns(tmp_path):
    manifest = tmp_path / "bad.csv"
    manifest.write_text("foo,bar\n1,2\n", encoding="utf-8")
    with pytest.raises(ValueError, match="zotero_key and openreview_url"):
        cp.read_conference_manifest(manifest)


class _FakeZot:
    def __init__(self, existing=None):
        self.existing = existing
        self.created = []
        self.updated = []

    def item(self, key):
        return {"data": dict(self.existing)}

    def items(self, **kwargs):
        return []

    def children(self, key):
        return []

    def item_template(self, item_type, *args):
        return {"itemType": item_type}

    def create_items(self, items):
        self.created.append(items[0])
        return {"success": {"0": "NEWKEY01" if len(self.created) == 1 else "NEWATT01"}}

    def update_item(self, data):
        self.updated.append(data)
        return True


def test_sync_creates_conference_item_with_linked_pdf(tmp_path):
    rec = cp.record_from_note(_note())
    prof = cp.find_profile(rec.venueid, cp.load_conference_profiles())
    pdf = tmp_path / "paper.pdf"
    pdf.write_bytes(b"%PDF-1.7\nhello\n%%EOF\n")
    gdrive = tmp_path / "gdrive"
    fake = _FakeZot()

    result = cp.sync_openreview_record(
        rec, prof, pdf_path=pdf, zot=fake, gdrive_dir=gdrive)

    assert result["ok"] and result["action"] == "created"
    assert result["zotero_key"] == "NEWKEY01"
    assert (gdrive / "openreview.FORUM123.pdf").read_bytes() == pdf.read_bytes()
    assert fake.created[0]["itemType"] == "conferencePaper"
    assert fake.created[0]["extra"] == "Published at NeurIPS 2026 (Oral)\nopenreview: FORUM123"
    assert fake.created[1]["parentItem"] == "NEWKEY01"
    assert fake.created[1]["path"] == "attachments:openreview.FORUM123.pdf"
    assert result["pdf"]["action"] == "attached"


def test_sync_updates_existing_and_dry_run_writes_nothing(tmp_path):
    rec = cp.record_from_note(_note())
    prof = cp.find_profile(rec.venueid, cp.load_conference_profiles())
    old = _preprint_data()
    old["key"] = "EXISTKEY"
    fake = _FakeZot(existing=old)

    dry = cp.sync_openreview_record(rec, prof, zotero_key="EXISTKEY",
                                    dry_run=True, zot=fake)
    assert dry["ok"] and dry["action"] == "would_update"
    assert "itemType" in dry["changes"]
    assert fake.updated == []

    result = cp.sync_openreview_record(rec, prof, zotero_key="EXISTKEY", zot=fake)
    assert result["ok"] and result["action"] == "updated"
    assert fake.updated[0]["itemType"] == "conferencePaper"
    assert fake.updated[0]["title"] == rec.title


def test_sync_manifest_dry_run_with_stubbed_fetch(tmp_path, monkeypatch):
    manifest = tmp_path / "m.csv"
    manifest.write_text(
        "zotero_key,openreview_url\nEXISTKEY,https://openreview.net/forum?id=FORUM123\n",
        encoding="utf-8",
    )
    rec = cp.record_from_note(_note())
    fetched = cp.OpenReviewFetchResult(records={"FORUM123": rec}, pdf_paths={})
    monkeypatch.setattr(cp, "fetch_openreview", lambda ids, **kw: fetched)
    old = _preprint_data()
    old["key"] = "EXISTKEY"
    fake = _FakeZot(existing=old)

    assert cp.sync_conference_manifest(manifest, dry_run=True, zot=fake) == 0
    assert fake.updated == []
    # Now apply for real: exactly one write.
    assert cp.sync_conference_manifest(manifest, zot=fake) == 0
    assert len(fake.updated) == 1


def test_download_paper_dispatches_openreview(monkeypatch, tmp_path):
    from hydrolitagent.literature import conference_papers as cp
    from hydrolitagent.literature.download_pdf import download_paper

    seen = {}

    def fake_ingest(value, **kwargs):
        seen.update(value=value, **kwargs)
        return 0

    monkeypatch.setattr(cp, "ingest_openreview", fake_ingest)
    assert download_paper(openreview="GtXyIhzAqI", out_dir=tmp_path, sync=True) == 0
    assert seen["value"] == "GtXyIhzAqI"
    assert seen["out_dir"] == tmp_path
    assert seen["sync"] is True
