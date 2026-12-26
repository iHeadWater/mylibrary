"""Verify the distributable demo, verified lesson, and shared entry points."""

import json
import sys
from importlib import resources
from pathlib import Path

import pytest

from hydrolitagent.cli import main
from hydrolitagent.taste.case import load_case


ROOT = Path(__file__).resolve().parents[1]
LESSON = ROOT / "hydrolitagent" / "taste" / "assets" / "cases" / "case-002.json"
SKILL = ROOT / "skills" / "research-taste" / "SKILL.md"


def test_verified_lesson_is_a_package_resource():
    assert LESSON.is_file(), "The verified lesson is missing from the distributable package"
    cases = resources.files("hydrolitagent.taste").joinpath("assets", "cases")
    demo = load_case("case-001")
    lesson = load_case("case-002")

    assert demo["use"] == "demo"
    assert lesson["use"] == "lesson"
    assert lesson["verified"] is True
    assert lesson == json.loads(cases.joinpath("case-002.json").read_text(encoding="utf-8"))
    cited_ids = set(lesson["reveal"]["evidence"])
    cited_urls = {source["url"] for source in lesson["sources"] if source["id"] in cited_ids}
    assert cited_urls - {source["url"] for source in demo["sources"]}, "The lesson needs distinct public evidence"


def test_worst_trajectory_comparison_cites_the_primary_error_definition():
    lesson = load_case("case-002")
    primary = next(source for source in lesson["sources"] if source["id"] == "A")

    assert "§4.4" in primary["locator"].replace(" ", ""), "Cite the definition in arXiv v2 §4.4, p. 6"


def test_default_taste_entry_starts_the_verified_lesson(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "argv", ["hydrolitagent", "taste", "start"])
    with pytest.raises(SystemExit) as exit_status:
        main()
    assert exit_status.value.code == 0
    response = json.loads(capsys.readouterr().out)

    assert response["state"]["case_id"] == "case-002"
    assert response["state"]["stage"] == "opening"
    assert set(response["view"]) == {"background", "question"}
    assert list(tmp_path.iterdir()) == []


def test_shared_skill_describes_the_explicit_training_entry():
    assert SKILL.is_file(), "The shared teaching instructions are missing"
    skill = SKILL.read_text(encoding="utf-8")

    assert "name: research-taste" in skill
    assert "hydrolitagent taste start" in skill
    assert "hydrolitagent taste step" in skill


def test_claude_entry_links_to_the_shared_skill():
    claude = (ROOT / "CLAUDE.md").read_text(encoding="utf-8")
    target = SKILL.relative_to(ROOT).as_posix()

    assert f"]({target})" in claude


def test_user_guide_documents_lesson_and_explicit_demo():
    guide = (ROOT / "docs" / "user-guide" / "topics.md").read_text(encoding="utf-8")

    assert "hydrolitagent taste start" in guide
    assert "case-001" in guide
