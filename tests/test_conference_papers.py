"""Tests for OpenReview conference-paper metadata and sync helpers."""

from __future__ import annotations

import json
import copy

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


def _note_2025(**content_overrides):
    note = _note(**content_overrides)
    note["content"]["_bibtex"]["value"] = note["content"]["_bibtex"]["value"].replace(
        "year={2026}", "year={2025}")
    return note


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
    iclr = cp.find_profile("ICLR.cc/2026/Conference", profiles)
    assert iclr is not None and iclr.key == "ICLR.cc/2026"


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
    assert new["creators"] == [
        {"creatorType": "author", "name": "Alice Smith"},
        {"creatorType": "author", "name": "Bob Chen"},
    ]
    assert new["abstractNote"] == "An abstract from OpenReview."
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


def test_apply_replaces_curated_title_with_official_title():
    rec = cp.record_from_note(_note(title="Fluxtrapolation: A benchmark"))
    old = _preprint_data()
    old["title"] = "FLUXtrapolation: A benchmark"
    new = cp.apply_conference_fields(old, rec, None)
    assert new["title"] == "Fluxtrapolation: A benchmark"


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
        "title": "Some Title",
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
        self.snapshot_calls = 0

    def item(self, key):
        return {"data": dict(self.existing)}

    def items(self, **kwargs):
        return []

    def top(self, **kwargs):
        self.snapshot_calls += 1
        if not self.existing:
            return []
        key = self.existing.get("key") or "EXISTKEY"
        return [{"key": key, "data": dict(self.existing)}]

    def everything(self, items):
        return list(items)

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

    assert result["ok"] and result["action"] == "created", result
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


def test_tmlr_profile_builds_journal_article_with_event_presentation():
    profiles = cp.load_conference_profiles()
    prof = cp.find_profile("TMLR/2025", profiles)
    assert prof is not None
    assert prof.item_type == "journalArticle"

    rec = cp.record_from_note(_note_2025(venue="TMLR 2025", venueid="TMLR/2025"))
    data = cp.build_conference_item_data(
        rec, prof, presentation="ICLR 2026 Journal Track Poster")

    assert data["itemType"] == "journalArticle"
    assert data["publicationTitle"] == "Transactions on Machine Learning Research"
    assert data["ISSN"] == "2835-8856"
    assert data["date"] == "2025"
    assert "proceedingsTitle" not in data
    assert "conferenceName" not in data
    assert data["extra"].splitlines() == [
        "Published at TMLR 2025",
        "presented: ICLR 2026 Journal Track Poster",
        "openreview: FORUM123",
    ]


def test_tmlr_official_venue_id_and_accepted_label_use_record_year():
    rec = cp.record_from_note(_note_2025(venue="Accepted by TMLR", venueid="TMLR"))
    prof = cp.find_profile(rec.venueid, cp.load_conference_profiles())
    assert prof is not None and prof.item_type == "journalArticle"
    data = cp.build_conference_item_data(rec, prof)
    assert data["itemType"] == "journalArticle"
    assert data["date"] == "2025"
    assert data["publicationTitle"] == "Transactions on Machine Learning Research"
    assert data["extra"].splitlines()[0] == "Published at TMLR 2025"


def test_icl_r_profile_carries_event_place_and_library_catalog():
    rec = cp.record_from_note(_note(
        venue="ICLR 2026 Oral", venueid="ICLR.cc/2026/Conference"))
    prof = cp.find_profile(rec.venueid, cp.load_conference_profiles())
    assert prof is not None
    data = cp.build_conference_item_data(rec, prof)

    assert data["itemType"] == "conferencePaper"
    assert data["date"] == "2026-04-23"
    assert data["eventPlace"] == "Rio de Janeiro, Brazil"
    assert data["libraryCatalog"] == "OpenReview"
    assert data["proceedingsTitle"] == (
        "International Conference on Learning Representations (ICLR 2026)")


def test_official_metadata_wins_but_local_organization_fields_survive():
    rec = cp.record_from_note(_note(
        title="The Official Title",
        authors=["Alice Smith", "Bob Chen", "Carol Diaz"],
        abstract="Official abstract.",
    ))
    old = _preprint_data()
    old.update({
        "title": "The Hand Edited Title",
        "itemType": "journalArticle",
        "publicationTitle": "A local journal",
        "creators": [{"creatorType": "author", "name": "Alice Smith"}],
        "abstractNote": "Old truncated abstract.",
        "tags": [{"tag": "keep-me"}],
        "collections": ["COLLECTION1"],
        "extra": "published: local\nRepository: my archive",
        "genre": "", "repository": "", "archiveID": "",
    })
    new = cp.apply_conference_fields(
        old, rec, cp.find_profile(rec.venueid, cp.load_conference_profiles()))

    assert new["title"] == "The Official Title"
    assert new["abstractNote"] == "Official abstract."
    assert [c["name"] for c in new["creators"]] == [
        "Alice Smith", "Bob Chen", "Carol Diaz"]
    assert new["tags"] == old["tags"]
    assert new["collections"] == old["collections"]
    assert new["DOI"] == old["DOI"]
    assert new["extra"] == (
        "Published at NeurIPS 2026 (Oral)\n"
        "published: local\nRepository: my archive\n"
        "openreview: FORUM123")
    assert "publicationTitle" not in new


def test_presentation_line_is_idempotent_and_legacy_bare_line_is_normalized():
    rec = cp.record_from_note(_note_2025(venue="TMLR 2025", venueid="TMLR/2025"))
    prof = cp.find_profile(rec.venueid, cp.load_conference_profiles())
    old = _preprint_data()
    old.update({
        "itemType": "journalArticle",
        "publicationTitle": "Transactions on Machine Learning Research",
        "date": "2025",
        "extra": (
            "Published at TMLR 2025\n"
            "ICLR 2026 Journal Track Poster\n"
            "openreview: FORUM123"),
        "genre": "", "repository": "", "archiveID": "",
    })

    new = cp.apply_conference_fields(
        old, rec, prof, presentation="ICLR 2026 Journal Track Poster")
    lines = new["extra"].splitlines()
    assert lines == [
        "Published at TMLR 2025",
        "presented: ICLR 2026 Journal Track Poster",
        "openreview: FORUM123",
    ]
    assert cp.apply_conference_fields(
        new, rec, prof, presentation="ICLR 2026 Journal Track Poster") == new

    # Without a supplied label, a managed presentation line is not deleted.
    preserved = dict(new)
    preserved["extra"] = "Published at TMLR 2025\npresented: keep this\nopenreview: FORUM123"
    assert "presented: keep this" in cp.apply_conference_fields(
        preserved, rec, prof)["extra"]


def test_official_author_names_are_html_unescaped():
    rec = cp.record_from_note(_note(
        authors=["Jane &amp; Doe", "M&#252;ller", "A &lt;B&gt;"]))
    assert rec.authors == ("Jane & Doe", "Müller", "A <B>")


def test_journal_whitelist_preserves_journal_fields_and_drops_conference_fields():
    rec = cp.record_from_note(_note_2025(venue="TMLR 2025", venueid="TMLR/2025"))
    prof = cp.find_profile(rec.venueid, cp.load_conference_profiles())
    old = _preprint_data()
    old.update({
        "itemType": "journalArticle",
        "publicationTitle": "An old title",
        "PMID": "12345",
        "PMCID": "PMC123",
        "section": "Methods",
        "seriesTitle": "A series",
        "seriesText": "A series text",
        "ISBN": "invalid-for-journal",
        "numberOfVolumes": "invalid",
        "seriesNumber": "invalid",
        "genre": "", "repository": "", "archiveID": "",
    })
    new = cp.apply_conference_fields(old, rec, prof)
    assert new["PMID"] == "12345"
    assert new["PMCID"] == "PMC123"
    assert new["section"] == "Methods"
    assert new["seriesTitle"] == "A series"
    assert new["seriesText"] == "A series text"
    assert "ISBN" not in new
    assert "numberOfVolumes" not in new
    assert "seriesNumber" not in new


class _SchemaAwareFakeZot(_FakeZot):
    def item_template(self, item_type, *args):
        if item_type not in cp.ITEM_FIELDS_BY_TYPE:
            return {"itemType": item_type}
        data = {field: "" for field in cp.ITEM_FIELDS_BY_TYPE[item_type]}
        data.update(itemType=item_type, creators=[], tags=[], collections=[], relations={})
        return data


def test_sync_create_tmlr_uses_journal_template_and_presentation(tmp_path):
    rec = cp.record_from_note(_note_2025(venue="TMLR 2025", venueid="TMLR/2025"))
    prof = cp.find_profile(rec.venueid, cp.load_conference_profiles())
    pdf = tmp_path / "paper.pdf"
    pdf.write_bytes(b"%PDF-1.7\nhello\n%%EOF\n")
    fake = _SchemaAwareFakeZot()

    result = cp.sync_openreview_record(
        rec, prof, pdf_path=pdf, zot=fake, gdrive_dir=tmp_path / "gdrive",
        presentation="ICLR 2026 Journal Track Poster")

    assert result["ok"] and result["action"] == "created", result
    created = fake.created[0]
    assert created["itemType"] == "journalArticle"
    assert created["publicationTitle"] == "Transactions on Machine Learning Research"
    assert "proceedingsTitle" not in created
    assert "conferenceName" not in created
    assert "eventPlace" not in created
    assert "presented: ICLR 2026 Journal Track Poster" in created["extra"]
    assert "proceedingsTitle" not in result["changes"]
    assert "publicationTitle" in result["changes"]


def test_snapshot_finds_existing_when_title_search_lags(tmp_path):
    rec = cp.record_from_note(_note(title="A Conference Paper on Rivers"))
    old = _preprint_data()
    old["key"] = "OLDKEY01"
    old["title"] = "a conference paper on rivers"
    fake = _FakeZot(existing=old)
    pdf = tmp_path / "paper.pdf"
    pdf.write_bytes(b"%PDF-1.7\nhello\n%%EOF\n")

    result = cp.sync_openreview_record(
        rec, cp.find_profile(rec.venueid, cp.load_conference_profiles()),
        pdf_path=pdf, zot=fake, gdrive_dir=tmp_path / "gdrive")

    assert result["ok"] and result["action"] == "updated"
    assert all(c.get("itemType") == "attachment" for c in fake.created)
    assert fake.snapshot_calls == 1


def test_snapshot_ambiguity_refuses_to_create_or_update(tmp_path):
    rec = cp.record_from_note(_note(title="A Conference Paper on Rivers"))
    first = _preprint_data()
    first["key"] = "DUPKEY01"
    first["title"] = rec.title
    second = dict(first, key="DUPKEY02")
    fake = _FakeZot(existing=first)
    fake.top = lambda **kwargs: [
        {"key": "DUPKEY01", "data": first},
        {"key": "DUPKEY02", "data": second},
    ]
    pdf = tmp_path / "paper.pdf"
    pdf.write_bytes(b"%PDF-1.7\nhello\n%%EOF\n")

    result = cp.sync_openreview_record(
        rec, cp.find_profile(rec.venueid, cp.load_conference_profiles()),
        pdf_path=pdf, zot=fake, gdrive_dir=tmp_path / "gdrive")

    assert not result["ok"]
    assert "ambiguous" in result["error"].lower()
    assert "DUPKEY01" in result["error"] and "DUPKEY02" in result["error"]
    assert fake.created == [] and fake.updated == []


def test_shared_index_remembers_a_new_item_for_the_next_record(tmp_path):
    rec = cp.record_from_note(_note(title="A Conference Paper on Rivers"))
    fake = _FakeZot()
    index = cp.ConferenceLibraryIndex.from_zotero(fake)
    pdf = tmp_path / "paper.pdf"
    pdf.write_bytes(b"%PDF-1.7\nhello\n%%EOF\n")
    profile = cp.find_profile(rec.venueid, cp.load_conference_profiles())

    first = cp.sync_openreview_record(
        rec, profile, pdf_path=pdf, zot=fake, gdrive_dir=tmp_path / "gdrive",
        library=index)
    second = cp.sync_openreview_record(
        rec, profile, zot=fake, library=index)

    assert first["ok"] and first["action"] == "created"
    assert second["ok"] and second["action"] == "unchanged"
    assert len(fake.created) == 2  # one item plus its attachment, not a second item


def test_manifest_uses_one_snapshot_for_all_rows(tmp_path, monkeypatch):
    rec_a = cp.record_from_note(_note(title="First Paper"))
    note_b = _note(title="Second Paper")
    note_b["id"] = note_b["forum"] = "FORUM456"
    rec_b = cp.record_from_note(note_b)
    old_a = dict(_preprint_data(), key="KEYAAAAA", title="First Paper")
    old_b = dict(_preprint_data(), key="KEYBBBBB", title="Second Paper")
    fake = _FakeZot()
    top_calls = []

    def top(**kwargs):
        top_calls.append(kwargs)
        return [{"key": "KEYAAAAA", "data": old_a},
                {"key": "KEYBBBBB", "data": old_b}]

    fake.top = top
    fetched = cp.OpenReviewFetchResult(
        records={"FORUM123": rec_a, "FORUM456": rec_b}, pdf_paths={})
    monkeypatch.setattr(cp, "fetch_openreview", lambda ids, **kw: fetched)
    manifest = tmp_path / "mapping.csv"
    manifest.write_text(
        "zotero_key,openreview_url\n"
        "KEYAAAAA,https://openreview.net/forum?id=FORUM123\n"
        "KEYBBBBB,https://openreview.net/forum?id=FORUM456\n",
        encoding="utf-8")

    assert cp.sync_conference_manifest(manifest, dry_run=True, zot=fake) == 0
    assert len(top_calls) == 1


class _VersionedFakeZot(_FakeZot):
    """Fake that enforces Zotero's per-update version requirement."""

    def __init__(self, existing=None, *, fail_children_once=False):
        super().__init__()
        self.store = {}
        if existing:
            row = copy.deepcopy(existing)
            self.store[row["key"]] = row
        self.fail_children_once = fail_children_once
        self.failed_children = False
        self.created_parents = 0

    def top(self, **kwargs):
        self.snapshot_calls += 1
        return [{"key": key, "data": copy.deepcopy(data)}
                for key, data in self.store.items()]

    def item(self, key):
        return {"data": copy.deepcopy(self.store[key])}

    def item_template(self, item_type, *args):
        if item_type not in cp.ITEM_FIELDS_BY_TYPE:
            return {"itemType": item_type}
        data = {field: "" for field in cp.ITEM_FIELDS_BY_TYPE[item_type]}
        data.update(itemType=item_type, creators=[], tags=[], collections=[], relations={})
        return data

    def create_items(self, items):
        payload = items[0]
        self.created.append(payload)
        if payload.get("itemType") == "attachment":
            return {"success": {"0": "ATTACH01"}}
        self.created_parents += 1
        key = f"NEW{self.created_parents:05d}"
        data = copy.deepcopy(payload)
        data.update(key=key, version=1)
        self.store[key] = data
        return {"success": {"0": key}}

    def update_item(self, data):
        self.updated.append(data)
        key = data["key"]
        old = self.store[key]
        if data.get("version") != old.get("version"):
            raise RuntimeError("Zotero version conflict")
        new = copy.deepcopy(data)
        new["version"] = old["version"] + 1
        self.store[key] = new
        return True

    def children(self, key):
        if self.fail_children_once and not self.failed_children:
            self.failed_children = True
            raise RuntimeError("simulated attachment lookup failure")
        return []


def test_same_run_updates_after_create_have_fresh_zotero_version(tmp_path):
    rec = cp.record_from_note(_note(title="A Versioned Paper"))
    profile = cp.find_profile(rec.venueid, cp.load_conference_profiles())
    fake = _VersionedFakeZot()
    index = cp.ConferenceLibraryIndex.from_zotero(fake)
    pdf = tmp_path / "paper.pdf"
    pdf.write_bytes(b"%PDF-1.7\nhello\n%%EOF\n")

    first = cp.sync_openreview_record(
        rec, profile, pdf_path=pdf, zot=fake, gdrive_dir=tmp_path / "gdrive",
        library=index)
    rec2 = cp.record_from_note(_note(title="A Versioned Paper",
                                     abstract="Second official abstract."))
    second = cp.sync_openreview_record(rec2, profile, zot=fake, library=index)
    rec3 = cp.record_from_note(_note(title="A Versioned Paper",
                                     abstract="Third official abstract."))
    third = cp.sync_openreview_record(rec3, profile, zot=fake, library=index)

    assert first["ok"] and first["action"] == "created"
    assert second["ok"] and second["action"] == "updated"
    assert third["ok"] and third["action"] == "updated"
    assert fake.created_parents == 1


def test_index_is_updated_even_when_attachment_step_fails(tmp_path):
    rec = cp.record_from_note(_note(title="A Partially Created Paper"))
    profile = cp.find_profile(rec.venueid, cp.load_conference_profiles())
    fake = _VersionedFakeZot(fail_children_once=True)
    index = cp.ConferenceLibraryIndex.from_zotero(fake)
    pdf = tmp_path / "paper.pdf"
    pdf.write_bytes(b"%PDF-1.7\nhello\n%%EOF\n")

    first = cp.sync_openreview_record(
        rec, profile, pdf_path=pdf, zot=fake, gdrive_dir=tmp_path / "gdrive",
        library=index)
    second = cp.sync_openreview_record(rec, profile, zot=fake, library=index)

    assert not first["ok"]
    assert fake.created_parents == 1
    assert second["ok"] and second["action"] == "unchanged"
    assert fake.created_parents == 1


def test_title_fallback_refuses_a_different_existing_forum(tmp_path):
    rec = cp.record_from_note(_note(title="A Conflicting Identity"))
    old = _preprint_data()
    old.update(key="OLDKEY01", title=rec.title,
               extra="openreview: ANOTHERFORUM")
    fake = _VersionedFakeZot(old)
    index = cp.ConferenceLibraryIndex.from_zotero(fake)

    result = cp.sync_openreview_record(
        rec, cp.find_profile(rec.venueid, cp.load_conference_profiles()),
        zot=fake, library=index)

    assert not result["ok"]
    assert "different OpenReview forum" in result["error"]
    assert "ANOTHERFORUM" in result["error"]
    assert fake.updated == []


def test_would_update_dry_run_reports_duplicate_candidates():
    rec = cp.record_from_note(_note(title="A Duplicate Warning Paper"))
    first = _preprint_data()
    first.update(key="DUPKEY01", title=rec.title,
                 extra="openreview: FORUM123")
    second = copy.deepcopy(first)
    second.update(key="DUPKEY02", extra="openreview: OTHERFORUM")
    fake = _VersionedFakeZot(first)
    fake.store["DUPKEY02"] = second
    index = cp.ConferenceLibraryIndex.from_zotero(fake)

    result = cp.sync_openreview_record(
        rec, cp.find_profile(rec.venueid, cp.load_conference_profiles()),
        zotero_key="DUPKEY01", zot=fake, library=index, dry_run=True)

    assert result["action"] == "would_update"
    assert result["duplicate_keys"] == ["DUPKEY02"]


def test_manifest_text_output_mentions_duplicate_warning(tmp_path, monkeypatch):
    rec = cp.record_from_note(_note(title="A Duplicate Warning Paper"))
    first = _preprint_data()
    first.update(key="DUPKEY01", title=rec.title,
                 extra="openreview: FORUM123")
    second = copy.deepcopy(first)
    second.update(key="DUPKEY02", extra="openreview: OTHERFORUM")
    fake = _VersionedFakeZot(first)
    fake.store["DUPKEY02"] = second
    monkeypatch.setattr(
        cp, "fetch_openreview",
        lambda ids, **kw: cp.OpenReviewFetchResult(
            records={"FORUM123": rec}, pdf_paths={}))
    manifest = tmp_path / "mapping.csv"
    manifest.write_text(
        "zotero_key,openreview_url\n"
        "DUPKEY01,https://openreview.net/forum?id=FORUM123\n",
        encoding="utf-8")
    logs = []

    assert cp.sync_conference_manifest(
        manifest, dry_run=True, zot=fake, log=logs.append) == 0
    assert any("WARNING" in line and "DUPKEY02" in line for line in logs)


def _pdf_fixture(tmp_path, old=b"%PDF-1.7\nold body\n%%EOF\n",
                 new=b"%PDF-1.7\nnew official body\n%%EOF\n"):
    gdrive = tmp_path / "gdrive"
    gdrive.mkdir()
    old_path = gdrive / "legacy human title.pdf"
    old_path.write_bytes(old)
    child = {
        "key": "ATTACH01",
        "data": {
            "itemType": "attachment",
            "contentType": "application/pdf",
            "path": f"attachments:{old_path.name}",
            "key": "ATTACH01",
        },
    }
    new_pdf = tmp_path / "official.pdf"
    new_pdf.write_bytes(new)
    return gdrive, old_path, child, new_pdf


def test_pdf_with_matching_sha_under_any_filename_is_current(tmp_path):
    gdrive, old_path, child, _ = _pdf_fixture(tmp_path)
    fake = _FakeZot()
    fake.children = lambda key: [child]

    result = cp.ensure_pdf_attached(
        fake, "PARENT01", old_path, gdrive, forum="FORUM123")

    assert result["status"] == "current"
    assert result["action"] == "unchanged"
    assert result["attachment_key"] == "ATTACH01"
    assert result["attached_sha256"] == result["official_sha256"]
    assert fake.created == []


def test_pdf_stale_is_kept_by_default_and_refresh_replaces_original_file(tmp_path):
    gdrive, old_path, child, new_pdf = _pdf_fixture(tmp_path)
    fake = _FakeZot()
    fake.children = lambda key: [child]
    old_bytes = old_path.read_bytes()

    kept = cp.ensure_pdf_attached(
        fake, "PARENT01", new_pdf, gdrive, forum="FORUM123")
    assert kept["status"] == "stale"
    assert kept["action"] == "kept_existing"
    assert old_path.read_bytes() == old_bytes

    replaced = cp.ensure_pdf_attached(
        fake, "PARENT01", new_pdf, gdrive, forum="FORUM123", replace=True)
    assert replaced["status"] == "current"
    assert replaced["action"] == "replaced"
    assert replaced["attachment_key"] == "ATTACH01"
    assert old_path.read_bytes() == new_pdf.read_bytes()
    assert old_path.exists()  # kept the attachment's original filename
    assert fake.created == []


def test_pdf_multiple_nonmatching_attachments_are_ambiguous_and_never_replaced(tmp_path):
    gdrive, old_path, first, new_pdf = _pdf_fixture(tmp_path)
    second_path = gdrive / "second-copy.pdf"
    second_path.write_bytes(b"%PDF-1.7\nthird body\n%%EOF\n")
    second = copy.deepcopy(first)
    second["key"] = second["data"]["key"] = "ATTACH02"
    second["data"]["path"] = "attachments:second-copy.pdf"
    fake = _FakeZot()
    fake.children = lambda key: [first, second]
    old_bytes = old_path.read_bytes()
    second_bytes = second_path.read_bytes()

    result = cp.ensure_pdf_attached(
        fake, "PARENT01", new_pdf, gdrive, forum="FORUM123", replace=True)

    assert result["status"] == "ambiguous"
    assert result["action"] == "kept_existing"
    assert old_path.read_bytes() == old_bytes
    assert second_path.read_bytes() == second_bytes
    assert fake.created == []


def test_missing_pdf_attaches_as_current(tmp_path):
    gdrive, _, _, new_pdf = _pdf_fixture(tmp_path)
    fake = _FakeZot()

    result = cp.ensure_pdf_attached(
        fake, "PARENT01", new_pdf, gdrive, forum="FORUM123")

    assert result["status"] == "current"
    assert result["action"] == "attached"
    assert result["attachment_key"]
    assert result["attached_sha256"] == result["official_sha256"]
    assert len(fake.created) == 1


def test_fetch_openreview_forwards_refresh_pdfs_to_bypass_cache(monkeypatch, tmp_path):
    seen = {}

    async def fake_async(ids, pdf_dests, *, log, headless, timeout_s,
                         refresh_pdfs=False, continue_on_error=False):
        seen["refresh_pdfs"] = refresh_pdfs
        return cp.OpenReviewFetchResult(records={}, pdf_paths={})

    monkeypatch.setattr(cp, "_fetch_openreview_async", fake_async)
    cp.fetch_openreview(["FORUM123"], out_dir=tmp_path, refresh_pdfs=True)
    assert seen["refresh_pdfs"] is True


def test_cached_pdf_path_honours_refresh_flag(tmp_path):
    cached = tmp_path / "cached.pdf"
    cached.write_bytes(b"%PDF-1.7\ncached body\n%%EOF\n")
    assert cp._cached_pdf_path(cached, refresh_pdfs=False) == cached
    assert cp._cached_pdf_path(cached, refresh_pdfs=True) is None
    cached.write_bytes(b"not a pdf")
    assert cp._cached_pdf_path(cached, refresh_pdfs=False) is None


def test_explicit_refresh_pdf_failure_makes_sync_result_not_ok(tmp_path):
    rec = cp.record_from_note(_note(title="A Refresh Failure Paper"))
    old = _preprint_data()
    old.update(key="OLDKEY01", title=rec.title,
               extra="openreview: FORUM123")
    gdrive, old_path, first, new_pdf = _pdf_fixture(tmp_path)
    second_path = gdrive / "another.pdf"
    second_path.write_bytes(b"%PDF-1.7\nother body\n%%EOF\n")
    second = copy.deepcopy(first)
    second["key"] = second["data"]["key"] = "ATTACH02"
    second["data"]["path"] = "attachments:another.pdf"
    fake = _VersionedFakeZot(old)
    fake.children = lambda key: [first, second]
    index = cp.ConferenceLibraryIndex.from_zotero(fake)
    old_bytes = old_path.read_bytes()

    result = cp.sync_openreview_record(
        rec, cp.find_profile(rec.venueid, cp.load_conference_profiles()),
        pdf_path=new_pdf, gdrive_dir=gdrive, zot=fake, replace=True,
        library=index)

    assert not result["ok"]
    assert result["pdf"]["status"] == "ambiguous"
    assert "refusing" in result["error"]
    assert old_path.read_bytes() == old_bytes


def test_existing_item_pdf_lookup_exception_becomes_error_result(tmp_path):
    rec = cp.record_from_note(_note(title="A PDF Lookup Failure Paper"))
    old = _preprint_data()
    old.update(key="OLDKEY01", title=rec.title,
               extra="openreview: FORUM123")
    gdrive, _, _, new_pdf = _pdf_fixture(tmp_path)
    fake = _VersionedFakeZot(old)
    fake.children = lambda key: (_ for _ in ()).throw(
        RuntimeError("simulated attachment lookup failure"))
    index = cp.ConferenceLibraryIndex.from_zotero(fake)

    result = cp.sync_openreview_record(
        rec, cp.find_profile(rec.venueid, cp.load_conference_profiles()),
        pdf_path=new_pdf, gdrive_dir=gdrive, zot=fake, replace=True,
        library=index)

    assert not result["ok"]
    assert result["zotero_key"] == "OLDKEY01"
    assert "PDF" in result["error"]


def test_manifest_accepts_optional_fields_and_official_url_without_forum(tmp_path):
    manifest = tmp_path / "mapping.csv"
    manifest.write_text(
        "Zotero Key,Title,Authors,official_url,presentation\n"
        "KEYAAAAA,Expected Paper Title,7,https://iclr.cc/virtual/2026/poster/1,"
        "ICLR 2026 Journal Track Poster\n",
        encoding="utf-8")
    rows = cp.read_conference_manifest(manifest)
    assert rows == [{
        "zotero_key": "KEYAAAAA",
        "openreview_url": "",
        "forum": "",
        "title": "Expected Paper Title",
        "authors_count": "7",
        "official_url": "https://iclr.cc/virtual/2026/poster/1",
        "presentation": "ICLR 2026 Journal Track Poster",
    }]


def test_forums_from_official_html_unescapes_and_deduplicates():
    html = (
        '<a href="https://openreview.net/forum?id=FORUM123&amp;noteId=x">one</a>'
        '<a href="https://openreview.net/forum?id=FORUM123">again</a>'
        '<a href="/forum?id=SECOND22">two</a>'
    )
    assert cp.forums_from_official_html(html) == ("FORUM123", "SECOND22")


def test_manifest_falls_back_to_official_url_and_validates_target(tmp_path, monkeypatch):
    rec = cp.record_from_note(_note(title="Expected Official Title"))
    old = _preprint_data()
    old.update(key="KEYAAAAA", title=rec.title)
    fake = _VersionedFakeZot(old)
    manifest = tmp_path / "mapping.csv"
    manifest.write_text(
        "zotero_key,openreview_url,official_url,title,authors_count,presentation\n"
        "KEYAAAAA,https://openreview.net/forum?id=BADFORUM,"
        "https://iclr.cc/virtual/2026/poster/1,Expected Official Title,2,"
        "ICLR 2026 Journal Track Poster\n",
        encoding="utf-8")
    calls = []

    def fake_fetch(ids, **kwargs):
        calls.append((list(ids), kwargs))
        if list(ids) == ["BADFORUM"]:
            return cp.OpenReviewFetchResult(
                records={}, pdf_paths={}, errors={"BADFORUM": "note not found"})
        if list(ids) == ["FORUM123"]:
            return cp.OpenReviewFetchResult(
                records={"FORUM123": rec}, pdf_paths={})
        return cp.OpenReviewFetchResult(records={}, pdf_paths={}, errors={
            forum: "unexpected" for forum in ids})

    monkeypatch.setattr(cp, "fetch_openreview", fake_fetch)
    monkeypatch.setattr(
        cp, "resolve_forums_from_official_url",
        lambda url, **kw: ("FORUM123",))

    assert cp.sync_conference_manifest(manifest, zot=fake) == 0
    assert len(fake.updated) == 1
    assert "presented: ICLR 2026 Journal Track Poster" in fake.updated[0]["extra"]
    assert any(call[0] == ["FORUM123"] for call in calls)
    assert calls[0][1]["continue_on_error"] is True


def test_manifest_rejects_title_or_author_count_mismatch_without_write(
        tmp_path, monkeypatch):
    rec = cp.record_from_note(_note(title="Official Paper Title", authors=["A", "B"]))
    old = _preprint_data()
    old.update(key="KEYAAAAA", title="Official Paper Title")
    fake = _VersionedFakeZot(old)
    manifest = tmp_path / "mapping.csv"
    manifest.write_text(
        "zotero_key,openreview_url,title,authors_count\n"
        "KEYAAAAA,https://openreview.net/forum?id=FORUM123,"
        "A Completely Different Paper,2\n",
        encoding="utf-8")
    monkeypatch.setattr(
        cp, "fetch_openreview",
        lambda ids, **kw: cp.OpenReviewFetchResult(
            records={"FORUM123": rec}, pdf_paths={}))
    logs = []

    assert cp.sync_conference_manifest(
        manifest, zot=fake, log=logs.append) == 1
    assert fake.updated == []
    assert any("title" in line.lower() and "mismatch" in line.lower()
               for line in logs)


def test_one_bad_manifest_row_does_not_block_a_good_row(tmp_path, monkeypatch):
    good = cp.record_from_note(_note(title="Good Paper Title"))
    old = _preprint_data()
    old.update(key="KEYAAAAA", title="Good Paper Title")
    fake = _VersionedFakeZot(old)
    manifest = tmp_path / "mapping.csv"
    manifest.write_text(
        "zotero_key,openreview_url,title\n"
        "KEYAAAAA,https://openreview.net/forum?id=GOODFORUM,Good Paper Title\n"
        "KEYBBBBB,https://openreview.net/forum?id=BADFORUM,Bad Paper Title\n",
        encoding="utf-8")
    monkeypatch.setattr(
        cp, "fetch_openreview",
        lambda ids, **kw: cp.OpenReviewFetchResult(
            records={"GOODFORUM": good},
            pdf_paths={}, errors={"BADFORUM": "note not found"}))

    assert cp.sync_conference_manifest(manifest, zot=fake) == 1
    assert len(fake.updated) == 1


def test_async_fetch_isolates_unexpected_note_and_pdf_errors(monkeypatch, tmp_path):
    class _Manager:
        async def __aenter__(self):
            return object()
        async def __aexit__(self, *args):
            return False

    class _Context:
        pages = [object()]
        async def close(self):
            return None

    from playwright import async_api
    from hydrolitagent.literature import download_browser
    monkeypatch.setattr(async_api, "async_playwright", lambda: _Manager())
    monkeypatch.setattr(download_browser, "launch_stealth",
                        lambda pw, downloads_dir, headless=False: _async_return(_Context()))
    monkeypatch.setattr(cp, "_wait_for_openreview", lambda *a, **k: _async_return(True))

    async def fake_note(ctx, forum, *, log):
        if forum == "BADNOTE":
            raise RuntimeError("unexpected transport timeout")
        return _note()

    async def fake_pdf(ctx, url, forum, *, log):
        if forum == "BADPDF":
            raise cp.OpenReviewError("pdf fetch failed")
        return b"%PDF-1.7\nbody\n%%EOF\n"

    monkeypatch.setattr(cp, "_get_note", fake_note)
    monkeypatch.setattr(cp, "_get_pdf", fake_pdf)
    result = cp.asyncio.run(cp._fetch_openreview_async(
        ["GOOD", "BADNOTE", "BADPDF"],
        {"GOOD": tmp_path / "good.pdf", "BADPDF": tmp_path / "bad.pdf"},
        log=lambda msg: None, headless=True, timeout_s=1,
        continue_on_error=True))

    assert set(result.records) == {"GOOD", "BADPDF"}
    assert "BADNOTE" in result.errors and "BADPDF" in result.errors
    assert set(result.pdf_paths) == {"GOOD"}


def _async_return(value):
    async def inner():
        return value
    return inner()


def test_manifest_invalid_openreview_url_can_still_use_official_url(
        tmp_path, monkeypatch):
    rec = cp.record_from_note(_note(title="Rescued Official Title"))
    old = _preprint_data()
    old.update(key="KEYAAAAA", title=rec.title)
    fake = _VersionedFakeZot(old)
    manifest = tmp_path / "mapping.csv"
    manifest.write_text(
        "zotero_key,openreview_url,official_url\n"
        "KEYAAAAA,https://iclr.cc/virtual/2026/poster/1,"
        "https://iclr.cc/virtual/2026/poster/1\n",
        encoding="utf-8")
    monkeypatch.setattr(
        cp, "resolve_forums_from_official_url", lambda url, **kw: ("FORUM123",))
    calls = []

    def fake_fetch(ids, **kwargs):
        calls.append(list(ids))
        if list(ids) == ["FORUM123"]:
            return cp.OpenReviewFetchResult(
                records={"FORUM123": rec}, pdf_paths={})
        return cp.OpenReviewFetchResult(records={}, pdf_paths={})

    monkeypatch.setattr(cp, "fetch_openreview", fake_fetch)
    rows = cp.read_conference_manifest(manifest)
    assert rows[0].get("url_error")
    assert cp.sync_conference_manifest(manifest, zot=fake) == 0
    assert ["FORUM123"] in calls


def test_forums_from_html_ignores_other_domains():
    html = (
        '<a href="https://discuss.example.com/forum?id=NOTOPENREVIEW">x</a>'
        '<a href="/forum?id=RELATIVE1">r</a>'
    )
    assert cp.forums_from_official_html(html) == ("RELATIVE1",)


def test_verify_conference_reports_official_match(capsys, tmp_path, monkeypatch):
    rec = cp.record_from_note(_note(title="A Verified Perfect Paper"))
    profile = cp.find_profile(rec.venueid, cp.load_conference_profiles())
    old = cp.apply_conference_fields(_preprint_data(), rec, profile)
    old.update(key="KEYAAAAA", version=7)
    fake = _VersionedFakeZot(old)
    manifest = tmp_path / "mapping.csv"
    manifest.write_text(
        "zotero_key,openreview_url,title,authors_count\n"
        "KEYAAAAA,https://openreview.net/forum?id=FORUM123,"
        "A Verified Perfect Paper,2\n",
        encoding="utf-8")
    monkeypatch.setattr(
        cp, "fetch_openreview",
        lambda ids, **kw: cp.OpenReviewFetchResult(
            records={"FORUM123": rec}, pdf_paths={}))

    rc = cp.verify_conference_manifest(
        manifest, json_output=True, zot=fake)
    report = json.loads(capsys.readouterr().out)

    assert rc == 0 and report["ok"] is True
    assert report["summary"]["total"] == 1
    assert report["summary"]["failed"] == 0
    assert report["items"][0]["item_type"] == "conferencePaper"
    assert report["items"][0]["authors"] == 2
    assert report["items"][0]["problems"] == []


def test_verify_conference_reports_metadata_mismatch(capsys, tmp_path, monkeypatch):
    rec = cp.record_from_note(_note(title="An Official Title"))
    old = _preprint_data()
    old.update(key="KEYAAAAA", version=7, title="A Stale Local Title")
    fake = _VersionedFakeZot(old)
    manifest = tmp_path / "mapping.csv"
    manifest.write_text(
        "zotero_key,openreview_url,title\n"
        "KEYAAAAA,https://openreview.net/forum?id=FORUM123,An Official Title\n",
        encoding="utf-8")
    monkeypatch.setattr(
        cp, "fetch_openreview",
        lambda ids, **kw: cp.OpenReviewFetchResult(
            records={"FORUM123": rec}, pdf_paths={}))

    rc = cp.verify_conference_manifest(manifest, json_output=True, zot=fake)
    report = json.loads(capsys.readouterr().out)

    assert rc == 1 and report["ok"] is False
    assert report["items"][0]["problems"]
    assert any("title" in problem.lower()
               for problem in report["items"][0]["problems"])


def test_manifest_author_count_mismatch_is_rejected_without_write(
        tmp_path, monkeypatch):
    rec = cp.record_from_note(_note(title="Official Author Count Paper",
                                    authors=["A", "B"]))
    old = _preprint_data()
    old.update(key="KEYAAAAA", title="Official Author Count Paper")
    fake = _VersionedFakeZot(old)
    manifest = tmp_path / "mapping.csv"
    manifest.write_text(
        "zotero_key,openreview_url,title,authors_count\n"
        "KEYAAAAA,https://openreview.net/forum?id=FORUM123,"
        "Official Author Count Paper,3\n",
        encoding="utf-8")
    monkeypatch.setattr(
        cp, "fetch_openreview",
        lambda ids, **kw: cp.OpenReviewFetchResult(
            records={"FORUM123": rec}, pdf_paths={}))
    logs = []

    assert cp.sync_conference_manifest(manifest, zot=fake, log=logs.append) == 1
    assert fake.updated == []
    assert any("author count mismatch" in line.lower() for line in logs)


def test_official_page_multiple_candidates_requires_unique_match(monkeypatch):
    rec_a = cp.record_from_note(_note(title="Same Target Title"))
    note_b = _note(title="Same Target Title")
    note_b["id"] = note_b["forum"] = "SECOND22"
    rec_b = cp.record_from_note(note_b)
    row = {"zotero_key": "KEYAAAAA", "title": "Same Target Title",
           "authors_count": "2", "forum": "", "official_url": "https://official.example/page"}
    monkeypatch.setattr(cp, "resolve_forums_from_official_url",
                        lambda url, **kw: ("FORUM123", "SECOND22"))
    monkeypatch.setattr(
        cp, "fetch_openreview",
        lambda ids, **kw: cp.OpenReviewFetchResult(
            records={"FORUM123": rec_a, "SECOND22": rec_b}, pdf_paths={}))

    record, problem = cp._resolve_manifest_record(
        row, cp.OpenReviewFetchResult(records={}, pdf_paths={}), lambda _: None)
    assert record is None
    assert "multiple matching" in problem


def test_noninteger_authors_count_is_a_row_error_not_a_manifest_crash(tmp_path):
    manifest = tmp_path / "mapping.csv"
    manifest.write_text(
        "zotero_key,openreview_url,authors_count\n"
        "KEYAAAAA,https://openreview.net/forum?id=FORUM123,not-a-number\n",
        encoding="utf-8")
    rows = cp.read_conference_manifest(manifest)
    assert "authors_count" in rows[0]["input_error"]


def test_verify_json_keeps_machine_output_valid_on_early_failure(
        capsys, tmp_path, monkeypatch):
    manifest = tmp_path / "mapping.csv"
    manifest.write_text(
        "zotero_key,openreview_url\n"
        "KEYAAAAA,https://openreview.net/forum?id=FORUM123\n",
        encoding="utf-8")

    def fail_fetch(*args, **kwargs):
        raise cp.OpenReviewError("browser challenge did not clear")

    monkeypatch.setattr(cp, "fetch_openreview", fail_fetch)
    assert cp.verify_conference_manifest(
        manifest, json_output=True) == 1
    report = json.loads(capsys.readouterr().out)
    assert report["ok"] is False
    assert "challenge" in report["error"]


def test_resolve_only_tmlr_emits_journal_type_and_expanded_year(capsys):
    rec = cp.record_from_note(_note_2025(
        venue="Accepted by TMLR", venueid="TMLR"))
    fetched = cp.OpenReviewFetchResult(records={rec.forum: rec}, pdf_paths={})
    rc = cp.ingest_openreview(
        rec.forum, out_dir=".", resolve_only=True, fetched=fetched,
        log=lambda _: None)
    data = json.loads(capsys.readouterr().out)
    assert rc == 0
    assert data["itemType"] == "journalArticle"
    assert data["date"] == "2025"
    assert data["publicationTitle"] == "Transactions on Machine Learning Research"
    assert data["ISSN"] == "2835-8856"
    assert not data.get("proceedingsTitle")
    assert not data.get("conferenceName")


def test_verify_missing_manifest_returns_json_error(capsys, tmp_path):
    rc = cp.verify_conference_manifest(
        tmp_path / "missing.csv", json_output=True)
    report = json.loads(capsys.readouterr().out)
    assert rc == 1
    assert report["ok"] is False
    assert "No such file" in report["error"]


def test_verify_profile_warning_goes_to_stderr_not_json_stdout(
        capsys, tmp_path, monkeypatch):
    rec = cp.record_from_note(_note(title="A Profile Warning Paper"))
    old = _preprint_data()
    old.update(key="KEYAAAAA", version=7, title=rec.title)
    fake = _VersionedFakeZot(old)
    manifest = tmp_path / "mapping.csv"
    manifest.write_text(
        "zotero_key,openreview_url,title\n"
        "KEYAAAAA,https://openreview.net/forum?id=FORUM123,"
        "A Profile Warning Paper\n",
        encoding="utf-8")
    monkeypatch.setattr(
        cp, "fetch_openreview",
        lambda ids, **kw: cp.OpenReviewFetchResult(
            records={"FORUM123": rec}, pdf_paths={}))

    def broken_profiles(*args, **kwargs):
        raise RuntimeError("bad profile file")

    monkeypatch.setattr(cp, "load_conference_profiles", broken_profiles)
    cp.verify_conference_manifest(manifest, json_output=True, zot=fake)
    captured = capsys.readouterr()
    json.loads(captured.out)  # stdout remains pure JSON
    assert "could not load conference profiles" in captured.err
