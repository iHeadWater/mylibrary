"""Read-only candidate search through the public topics CLI."""
import json

from hydrolitagent.topics import cli


def test_search_ranks_explains_and_never_builds(tmp_path, capsys):
    def run(*args):
        assert cli.main([*args, "--vault", str(tmp_path), "--json"]) == 0
        return json.loads(capsys.readouterr().out)

    run("new", "rain", "--title", "雷达降水", "--path", "学习/降水", "--no-build")
    run("new", "flood", "--title", "山洪预警", "--no-build")
    run("add", "flood", "https://example.org", "--title", "雷达降水", "--no-build")
    topic = tmp_path / "topics/flood"
    with (topic / "mapping.toml").open("a", encoding="utf-8") as stream:
        stream.write('\n[subtopics.nowcast]\ntitle = "临近预报"\n')
    with (topic / "index.md").open("a", encoding="utf-8") as stream:
        stream.write("\n## Flood Forecasting\n")
    before = {f: f.read_bytes() for f in tmp_path.rglob("*") if f.is_file()}
    matches = run("search", "雷达降水")["candidates"]
    assert [m["slug"] for m in matches] == ["rain", "flood"]
    assert matches[0]["exact"] and not matches[1]["exact"]
    assert "雷达降水" in str(matches[1]["matched"])
    assert len(run("search", "雷达降水", "--limit", "1")["candidates"]) == 1
    for query in ("临近预报", "FORECASTING", "ＦＬＯＯＤ"):
        assert run("search", query)["candidates"][0]["slug"] == "flood"
    assert run("search", "生物多样性")["candidates"] == []
    assert before == {f: f.read_bytes() for f in tmp_path.rglob("*") if f.is_file()}
