from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from hydrolitagent.cards.application import reading_layer
from hydrolitagent.cards.application.reading_layer import _link_scan_text, build_reading_layer
from hydrolitagent.cards.brief import BriefError, save_brief
from hydrolitagent.cards.cli import main


KEY = "PT44BCH3"
ATTACHMENT = "RHWCWQT3"
VALID_BODY = (
    "## 一句话\n\n"
    "这是一篇关于稀疏事件到场算子的快速阅读卡片，用来验证轻量卡片的保存、渲染和幂等行为。\n\n"
    "## 行情坐标\n\n"
    "这一节给出论文在领域中的位置和主要贡献，内容仅用于测试。\n"
)


def _paper_input(
    tmp_path: Path,
    *,
    key: str = KEY,
    venue: str = "NeurIPS 2026",
    **extra: object,
) -> Path:
    value = {
        "schema_version": 1,
        "operation": "paper_input",
        "ok": True,
        "status": "READY",
        "item": {
            "item_key": key,
            "item_type": "conferencePaper",
            "title": "Learning Event-to-Field Operators with Query-Time Aggregation",
            "creators": "Xingyusha",
            "authors_full": "Xingyu Sha",
            "date": "2026-12",
            "doi": "10.48550/arXiv.2605.26358",
            "url": "https://openreview.net/forum?id=7b41APqLRi",
            "venue": venue,
            "child_count": 1,
        },
        "pdf": {
            "attachment_key": ATTACHMENT,
            "sha256": "a" * 64,
            "file_size_bytes": 123,
            "local_path": r"C:\private\papers\secret.pdf",
        },
        **extra,
    }
    path = tmp_path / "paper-input.json"
    path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
    return path


def _body(tmp_path: Path, text: str = VALID_BODY, name: str = "body.md") -> Path:
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return path


def test_brief_saves_record_and_renders_card_brief_md(tmp_path: Path) -> None:
    root = tmp_path / "vault"
    root.mkdir()
    paper = _paper_input(tmp_path)
    body = _body(tmp_path)

    result = save_brief(paper, body, root=root)

    assert result["ok"] is True
    assert result["action"] == "created"
    assert result["parent_key"] == KEY
    assert result["card_path"] == f"cards/{KEY}/card_brief.md"
    record_path = root / "briefs" / KEY / "brief.json"
    assert record_path.is_file()
    record = json.loads(record_path.read_text(encoding="utf-8"))
    assert record["kind"] == "brief"
    assert record["parent_key"] == KEY
    assert record["source"]["attachment_key"] == ATTACHMENT
    assert record["source"]["pdf_size_bytes"] == 123
    assert record["body_sha256"]
    assert "secret.pdf" not in record_path.read_text(encoding="utf-8")

    report = build_reading_layer(root, runtime_dir=tmp_path / ".runtime")
    assert report["ok"], report
    assert report["brief_count"] == 1
    page = (root / "cards" / KEY / "card_brief.md").read_text(encoding="utf-8")
    assert page.startswith("---\n")
    assert 'title: "Learning Event-to-Field Operators with Query-Time Aggregation"' in page
    assert 'authors: "Xingyu Sha"' in page
    assert "year: 2026" in page
    assert 'venue: "NeurIPS 2026"' in page
    assert 'zotero_key: "PT44BCH3"' in page
    assert 'card_type: "brief"' in page
    assert 'source_pdf: "zotero://open-pdf/library/items/RHWCWQT3"' in page
    assert "快读卡" in page
    assert "非证据卡" in page
    assert "## 一句话" in page
    assert "## 来源" in page
    assert "zotero://select/library/items/PT44BCH3" in page
    assert "zotero://open-pdf/library/items/RHWCWQT3" in page
    assert "https://doi.org/10.48550/arXiv.2605.26358" in page
    assert "https://openreview.net/forum?id=7b41APqLRi" in page
    assert 'status: "PASS"' not in page
    assert "reading_verified" not in page
    assert not (root / "cards" / KEY / "card.md").exists()

    index = (root / "cards" / "INDEX.md").read_text(encoding="utf-8")
    assert "PT44BCH3" in index
    assert "card_brief.md" in index
    home = (root / "HOME.md").read_text(encoding="utf-8")
    assert "card_brief.md" in home
    again = build_reading_layer(root, runtime_dir=tmp_path / ".runtime")
    assert again["ok"], again
    assert again["written"] == []
    assert f"cards/{KEY}/card_brief.md" in again["unchanged"]


def test_brief_is_idempotent_and_force_required_for_a_different_body(tmp_path: Path) -> None:
    root = tmp_path / "vault"
    root.mkdir()
    paper = _paper_input(tmp_path)
    body1 = _body(tmp_path, VALID_BODY, "body1.md")
    body2 = _body(tmp_path, VALID_BODY + "\n## 行情判断\n\n更新后的判断。\n", "body2.md")

    first = save_brief(paper, body1, root=root)
    record_path = root / "briefs" / KEY / "brief.json"
    before = record_path.read_bytes()
    second = save_brief(paper, body1, root=root)
    assert first["action"] == "created"
    assert second["action"] == "unchanged"
    assert record_path.read_bytes() == before

    with pytest.raises(BriefError) as caught:
        save_brief(paper, body2, root=root)
    assert caught.value.code == "BRIEF_EXISTS"
    assert "secret.pdf" not in record_path.read_text(encoding="utf-8")

    updated = save_brief(paper, body2, root=root, force=True)
    assert updated["action"] == "updated"
    report = build_reading_layer(root, runtime_dir=tmp_path / ".runtime")
    assert report["ok"], report
    page = (root / "cards" / KEY / "card_brief.md").read_text(encoding="utf-8")
    assert "更新后的判断" in page


@pytest.mark.parametrize(
    ("body", "code"),
    [
        ("", "BODY_EMPTY"),
        ("   \n\n", "BODY_EMPTY"),
        ("# 手写标题\n\n## 一句话\n\n" + "内容" * 80, "BODY_HAS_H1"),
        ("没有二级标题的正文。" * 20, "BODY_MISSING_H2"),
        ("## 一句话\n\n短", "BODY_TOO_SHORT"),
    ],
)
def test_brief_rejects_bad_body_shapes(tmp_path: Path, body: str, code: str) -> None:
    root = tmp_path / "vault"
    root.mkdir()
    paper = _paper_input(tmp_path)
    with pytest.raises(BriefError) as caught:
        save_brief(paper, _body(tmp_path, body), root=root)
    assert caught.value.code == code
    assert not (root / "briefs").exists()


def test_brief_links_are_rendered_and_unsafe_schemes_are_rejected(tmp_path: Path) -> None:
    root = tmp_path / "vault"
    root.mkdir()
    paper = _paper_input(tmp_path)
    body = _body(tmp_path)

    result = save_brief(
        paper,
        body,
        root=root,
        links=[
            "arXiv=https://arxiv.org/abs/2605.26358",
            "OpenReview=https://openreview.net/forum?id=7b41APqLRi",
            "code=https://github.com/example/project",
        ],
        basis="pytest 快读卡",
    )
    assert result["ok"] is True
    report = build_reading_layer(root, runtime_dir=tmp_path / ".runtime")
    assert report["ok"], report
    page = (root / "cards" / KEY / "card_brief.md").read_text(encoding="utf-8")
    assert 'arxiv: "https://arxiv.org/abs/2605.26358"' in page
    assert 'code: "https://github.com/example/project"' in page
    assert 'basis: "pytest 快读卡"' in page
    assert "https://github.com/example/project" in page
    assert "https://arxiv.org/abs/2605.26358" in page

    for bad in ("code=javascript:alert(1)", "code=file:///etc/passwd", "code=https://example.test/a b", "code"):
        with pytest.raises(BriefError) as caught:
            save_brief(paper, body, root=root, links=[bad], force=True)
        assert caught.value.code == "LINK_INVALID"


def test_brief_rejects_invalid_or_traversal_keys_before_writing(tmp_path: Path) -> None:
    root = tmp_path / "vault"
    root.mkdir()
    for bad in ("../EVIL01", "ABCD123", "ABCD12345", "abcd1234"):
        paper = _paper_input(tmp_path, key=bad)
        with pytest.raises(BriefError) as caught:
            save_brief(paper, _body(tmp_path), root=root)
        assert caught.value.code == "BRIEF_INVALID_KEY"
    assert not (root / "briefs").exists()
    assert not (tmp_path / "briefs").exists()


def test_brief_does_not_overwrite_an_untracked_user_file(tmp_path: Path) -> None:
    root = tmp_path / "vault"
    (root / "cards" / KEY).mkdir(parents=True)
    user_file = root / "cards" / KEY / "card_brief.md"
    user_file.write_text("my own notes", encoding="utf-8")

    with pytest.raises(BriefError) as caught:
        save_brief(_paper_input(tmp_path), _body(tmp_path), root=root)
    assert caught.value.code == "BRIEF_TARGET_OCCUPIED"
    assert user_file.read_text(encoding="utf-8") == "my own notes"
    assert not (root / "briefs").exists()


def test_reading_layer_refuses_to_overwrite_untracked_card_brief(tmp_path: Path) -> None:
    root = tmp_path / "vault"
    root.mkdir()
    save_brief(_paper_input(tmp_path), _body(tmp_path), root=root)
    (root / "cards" / KEY).mkdir(parents=True)
    user_file = root / "cards" / KEY / "card_brief.md"
    user_file.write_text("my own notes", encoding="utf-8")

    report = build_reading_layer(root, runtime_dir=tmp_path / ".runtime")

    assert report["ok"] is False
    assert any("BRIEF_TARGET_OCCUPIED" in item for item in report.get("errors", []))
    assert user_file.read_text(encoding="utf-8") == "my own notes"


def test_brief_leaves_existing_evidence_card_md_untouched(tmp_path: Path) -> None:
    root = tmp_path / "vault"
    (root / "cards" / KEY).mkdir(parents=True)
    evidence = root / "cards" / KEY / "card.md"
    evidence.write_text("explicit evidence card (not generated in this test)", encoding="utf-8")

    save_brief(_paper_input(tmp_path), _body(tmp_path), root=root)
    report = build_reading_layer(root, runtime_dir=tmp_path / ".runtime")

    assert report["ok"], report
    assert evidence.read_text(encoding="utf-8") == "explicit evidence card (not generated in this test)"
    assert (root / "cards" / KEY / "card_brief.md").is_file()


def test_cli_brief_saves_refreshes_and_removes_stale_generated_page(tmp_path: Path, capsys) -> None:
    root = tmp_path / "vault"
    root.mkdir()
    paper = _paper_input(tmp_path)
    body = _body(tmp_path)

    code = main(
        [
            "brief",
            "--paper-input",
            str(paper),
            "--body",
            str(body),
            "--output-root",
            str(root),
            "--json",
        ]
    )
    payload = json.loads(capsys.readouterr().out)
    assert code == 0
    assert payload["ok"] is True
    assert payload["operation"] == "cards_brief"
    assert payload["reading_layer"]["ok"] is True
    assert (root / "cards" / KEY / "card_brief.md").is_file()

    (root / "briefs" / KEY / "brief.json").unlink()
    report = build_reading_layer(root, runtime_dir=tmp_path / ".runtime")
    assert report["ok"], report
    assert not (root / "cards" / KEY / "card_brief.md").exists()
    assert "card_brief.md" not in (root / "cards" / "INDEX.md").read_text(encoding="utf-8")
    assert f"cards/{KEY}/card_brief.md" not in (root / "HOME.md").read_text(encoding="utf-8")


def test_link_check_ignores_math_and_code_but_still_catches_real_links(tmp_path: Path) -> None:
    root = tmp_path / "vault"
    root.mkdir()
    body = _body(
        tmp_path,
        "## 一句话\n\n"
        r"$$A_\theta(\mu)(y)=\sum_i K_\theta(y,x_i)V_\theta(a_i) \quad \mathrm{SHT}[(u*\kappa)](l,m)$$"
        "\n\n"
        "行内代码 `[not a link](missing.md)` 不是链接；正文用 `$H[(u)](l,0)$` 渲染。\n",
    )
    save_brief(_paper_input(tmp_path), body, root=root)

    report = build_reading_layer(root, runtime_dir=tmp_path / ".runtime")

    assert report["ok"], report
    assert report["broken_links"] == []

    record_path = root / "briefs" / KEY / "brief.json"
    record = json.loads(record_path.read_text(encoding="utf-8"))
    record["body_markdown"] += "\n[真实的断链](missing.md)\n"
    record["body_sha256"] = hashlib.sha256(record["body_markdown"].encode("utf-8")).hexdigest()
    record_path.write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")

    broken = build_reading_layer(root, runtime_dir=tmp_path / ".runtime")
    assert broken["ok"] is False
    assert any(item["target"] == "missing.md" for item in broken["broken_links"])


def test_brief_rejects_non_ready_paper_input(tmp_path: Path) -> None:
    root = tmp_path / "vault"
    root.mkdir()
    body = _body(tmp_path)
    for field, value in (
        ("status", "WAIT"),
        ("ok", False),
        ("operation", "something_else"),
        ("schema_version", 2),
    ):
        path = _paper_input(tmp_path)
        data = json.loads(path.read_text(encoding="utf-8"))
        data[field] = value
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        with pytest.raises(BriefError) as caught:
            save_brief(path, body, root=root)
        assert caught.value.code == "PAPER_INPUT_NOT_READY"
    assert not (root / "briefs").exists()


def test_brief_body_validation_is_fence_aware_and_rejects_placeholders(tmp_path: Path) -> None:
    valid = (
        "## 一句话\n\n"
        "这是正文，包含足够多的可见内容用于通过快读卡的最小长度检查。\n\n"
        "```python\n# this is a code comment, not an H1\nprint('ok')\n```\n"
    )
    root = tmp_path / "ok"
    root.mkdir()
    result = save_brief(_paper_input(tmp_path), _body(tmp_path, valid), root=root)
    assert result["ok"] is True

    for index, (body, code) in enumerate(
        (
            ("#\tH1\n\n## 一句话\n\n" + "正文内容" * 20, "BODY_HAS_H1"),
            ("标题\n=====\n\n## 一句话\n\n" + "正文内容" * 20, "BODY_HAS_H1"),
            ("这是正文。" * 20 + "\n\n```\n## only inside a fence\n```\n", "BODY_MISSING_H2"),
            ("## 一句话\n\n" + "TODO" * 20, "BODY_PLACEHOLDER"),
        )
    ):
        case_root = tmp_path / f"bad{index}"
        case_root.mkdir()
        with pytest.raises(BriefError) as caught:
            save_brief(_paper_input(tmp_path), _body(tmp_path, body, f"bad{index}.md"), root=case_root)
        assert caught.value.code == code


def test_link_scan_handles_inline_code_escaped_dollars_and_tilde_fences() -> None:
    real_link = "[真实断链](missing.md)"
    assert real_link in _link_scan_text(
        "行内 `$$` 说明\n\n[真实断链](missing.md)\n\n$$x^2$$"
    )
    assert real_link in _link_scan_text(r"\$5 和 [真实断链](missing.md) 然后 \$10")
    assert "[hidden](missing.md)" not in _link_scan_text(
        "~~~\n[hidden](missing.md)\n~~~"
    )
    assert "[hidden](missing.md)" not in _link_scan_text("``[hidden](missing.md)``")
    assert real_link in _link_scan_text(
        "行内 `` ` `` 之后\n\n[真实断链](missing.md)\n\n~~~\n[x](hidden.md)\n~~~"
    )


@pytest.mark.skipif(sys.platform != "win32", reason="junction test uses cmd mklink /J")
def test_reading_layer_refuses_junction_on_card_dir(tmp_path: Path) -> None:
    root = tmp_path / "vault"
    root.mkdir()
    save_brief(_paper_input(tmp_path), _body(tmp_path), root=root)
    outside = tmp_path / "outside"
    outside.mkdir()
    (root / "cards").mkdir()
    link = root / "cards" / KEY
    made = subprocess.run(
        ["cmd", "/c", "mklink", "/J", str(link), str(outside)],
        capture_output=True,
        text=True,
    )
    if made.returncode != 0:
        pytest.skip(f"cannot create junction: {made.stderr}")

    report = build_reading_layer(root, runtime_dir=tmp_path / ".runtime")

    assert report["ok"] is False
    assert any(item.startswith("OUTPUT_PATH_UNSAFE:") for item in report["errors"])
    assert not (outside / "card_brief.md").exists()
    assert not (outside / "card.md").exists()


def test_brief_escapes_untrusted_metadata_and_link_labels(tmp_path: Path) -> None:
    root = tmp_path / "vault"
    root.mkdir()
    paper = _paper_input(tmp_path)
    data = json.loads(paper.read_text(encoding="utf-8"))
    data["item"]["title"] = "T <img src=https://evil.example/track.png>"
    data["item"]["doi"] = "10.1234/x) [INJECTED](https://evil.example/phish) <script>alert(1)</script>"
    paper.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

    save_brief(
        paper,
        _body(tmp_path),
        root=root,
        links=["<script>alert(1)</script>=https://example.test/a"],
    )
    report = build_reading_layer(root, runtime_dir=tmp_path / ".runtime")
    assert report["ok"], report

    page = (root / "cards" / KEY / "card_brief.md").read_text(encoding="utf-8")
    body = page.split("---", 2)[2]
    assert "evil.example/phish" not in page
    assert "<img src=" not in body
    assert "<script>" not in body
    assert "&lt;script&gt;" in body
    index = (root / "cards" / "INDEX.md").read_text(encoding="utf-8")
    home = (root / "HOME.md").read_text(encoding="utf-8")
    assert "<img src=" not in index and "&lt;img src=" in index
    assert "<img src=" not in home and "&lt;img src=" in home


def test_reading_layer_rejects_tampered_attachment_key_and_created_at(tmp_path: Path) -> None:
    for index, (field, value) in enumerate(
        (
            ("attachment_key", "X) [EVIL](https://evil.example/phish) ![](https://evil.example/i.png)"),
            ("created_at", "2026-12-17\n\n> [INJECTED](https://evil.example)"),
        )
    ):
        root = tmp_path / f"v{index}"
        root.mkdir()
        save_brief(_paper_input(tmp_path), _body(tmp_path), root=root)
        record_path = root / "briefs" / KEY / "brief.json"
        record = json.loads(record_path.read_text(encoding="utf-8"))
        if field == "attachment_key":
            record["source"]["attachment_key"] = value
        else:
            record["created_at"] = value
        record_path.write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")

        report = build_reading_layer(root, runtime_dir=tmp_path / ".runtime")

        assert report["ok"], report
        assert any(item.startswith("BRIEF_INVALID:") for item in report["warnings"])
        page = root / "cards" / KEY / "card_brief.md"
        assert not page.exists()
        assert "evil.example" not in (root / "cards" / "INDEX.md").read_text(encoding="utf-8")


def test_scan_skips_a_brief_whose_body_hash_does_not_match(tmp_path: Path) -> None:
    root = tmp_path / "vault"
    root.mkdir()
    save_brief(_paper_input(tmp_path), _body(tmp_path), root=root)
    record_path = root / "briefs" / KEY / "brief.json"
    record = json.loads(record_path.read_text(encoding="utf-8"))
    record["body_markdown"] += "\n未同步哈希的改动。\n"
    record_path.write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")

    report = build_reading_layer(root, runtime_dir=tmp_path / ".runtime")

    assert report["ok"], report
    assert f"BRIEF_INVALID:briefs/{KEY}/brief.json" in report["warnings"]
    assert not (root / "cards" / KEY / "card_brief.md").exists()


def test_brief_force_does_not_overwrite_foreign_json_at_record_path(tmp_path: Path) -> None:
    root = tmp_path / "vault"
    root.mkdir()
    directory = root / "briefs" / KEY
    directory.mkdir(parents=True)
    record_path = directory / "brief.json"
    record_path.write_text('{"note": "user data"}\n', encoding="utf-8")

    with pytest.raises(BriefError) as caught:
        save_brief(_paper_input(tmp_path), _body(tmp_path), root=root, force=True)

    assert caught.value.code == "BRIEF_RECORD_INVALID"
    assert record_path.read_text(encoding="utf-8") == '{"note": "user data"}\n'


def test_partial_build_leaves_a_recoverable_brief_page(tmp_path: Path, monkeypatch) -> None:
    root = tmp_path / "vault"
    root.mkdir()
    save_brief(_paper_input(tmp_path), _body(tmp_path), root=root)
    real_atomic_text = reading_layer.atomic_text

    def flaky(path, text):
        if Path(path).name == "HOME.md":
            raise OSError("simulated crash before manifest update")
        return real_atomic_text(path, text)

    monkeypatch.setattr(reading_layer, "atomic_text", flaky)
    with pytest.raises(OSError):
        build_reading_layer(root, runtime_dir=tmp_path / ".runtime")
    assert (root / "cards" / KEY / "card_brief.md").is_file()
    assert not (root / ".reading-layer.json").exists()

    monkeypatch.setattr(reading_layer, "atomic_text", real_atomic_text)
    recovered = build_reading_layer(root, runtime_dir=tmp_path / ".runtime")
    assert recovered["ok"], recovered
    assert f"cards/{KEY}/card_brief.md" in recovered["unchanged"]


def test_scan_warns_when_briefs_path_is_a_file(tmp_path: Path) -> None:
    root = tmp_path / "vault"
    root.mkdir()
    (root / "briefs").write_text("not a directory", encoding="utf-8")

    report = build_reading_layer(root, runtime_dir=tmp_path / ".runtime")

    assert report["ok"], report
    assert "BRIEF_INVALID:briefs" in report["warnings"]
