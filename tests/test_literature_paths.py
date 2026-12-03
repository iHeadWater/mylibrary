"""精读产物根的解析与可配置性。

分三组:
- 解析优先级(环境变量 → configs/paths.toml → 内置默认);
- 模块常量必须可 monkeypatch;
- CLI 的 ``paths`` 子命令。

解析类测试一律显式注入 ``env=`` / ``dotenv=``,不依赖进程真实环境:仓库根有活的
``.env``,读到它会让断言随开发者的机器而变。
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

from hydrolitagent import cli
from hydrolitagent._config import (
    LITERATURE_ROOT_ENV,
    ROOT_ENV,
    PathConfigError,
    read_dotenv_values,
    resolve_literature_root,
)
from hydrolitagent.literature import _paths as paths_mod


def _config(tmp_path, body: str):
    """写一份临时 paths.toml,返回它的路径。"""
    path = tmp_path / "paths.toml"
    path.write_text(body, encoding="utf-8")
    return path


# ---------------------------------------------------------------------------
# 解析优先级
# ---------------------------------------------------------------------------


def test_env_var_wins_over_committed_config(tmp_path):
    """环境变量压过仓库里的默认配置 —— 每台机器用自己的落点。"""
    config = _config(tmp_path, '[literature]\nroot = "outputs"\nexternal = false\n')
    cloud = tmp_path / "cloud"

    resolved = resolve_literature_root(
        config_path=config, env={LITERATURE_ROOT_ENV: str(cloud)}, dotenv={}
    )

    assert resolved == cloud


def test_committed_config_used_when_env_absent(tmp_path):
    """没有环境变量时用配置文件的值,相对路径相对仓库根解析。"""
    config = _config(tmp_path, '[literature]\nroot = "sync/products"\n')

    resolved = resolve_literature_root(config_path=config, env={}, dotenv={})

    assert resolved == paths_mod.PROJECT_ROOT / "sync" / "products"


def test_defaults_to_repo_outputs_when_unconfigured(tmp_path):
    """配置文件缺失时回落到内置默认 —— 裸检出必须还能跑。"""
    resolved = resolve_literature_root(
        config_path=tmp_path / "missing.toml", env={}, dotenv={}
    )

    assert resolved == paths_mod.PROJECT_ROOT / "outputs"


def test_external_root_in_config_file_requires_explicit_opt_in(tmp_path):
    """提交进仓库的配置不得指向仓库外 —— 它会改变所有用户的默认落点。"""
    # A real absolute path outside the repository on every platform: a
    # hard-coded drive letter is only absolute on Windows.
    elsewhere = tmp_path.parent / "elsewhere-external"
    config = _config(tmp_path, f'[literature]\nroot = "{elsewhere.as_posix()}"\n')

    with pytest.raises(PathConfigError, match="external"):
        resolve_literature_root(config_path=config, env={}, dotenv={})


def test_external_root_allowed_when_declared_in_config_file(tmp_path):
    """显式写了 external = true 就放行 —— 意图是写明的。"""
    elsewhere = tmp_path.parent / "elsewhere-external"
    config = _config(
        tmp_path,
        f'[literature]\nroot = "{elsewhere.as_posix()}"\nexternal = true\n',
    )

    resolved = resolve_literature_root(config_path=config, env={}, dotenv={})

    assert resolved.as_posix().endswith("elsewhere-external")


def test_external_root_via_env_var_needs_no_second_switch(tmp_path):
    """环境变量指向仓库外本身就是显式 opt-in。

    再要一个开关是自相矛盾的:那个开关写在配置文件里就不可能提交进仓库。
    """
    cloud = tmp_path / "outside" / "cloud"

    resolved = resolve_literature_root(
        config_path=tmp_path / "missing.toml",
        env={LITERATURE_ROOT_ENV: str(cloud)},
        dotenv={},
    )

    assert resolved == cloud


def test_env_var_in_env_file_is_honoured(tmp_path):
    """`.env` 里的产物根必须生效。

    回归守卫:literature/ 下的模块(download_pdf / bilibili_upload)都不调用 load_dotenv,只读 os.environ 会让写在
    .env 里的配置静默失效。
    """
    from_dotenv = tmp_path / "from-dotenv"

    resolved = resolve_literature_root(
        config_path=tmp_path / "missing.toml",
        env={},
        dotenv={LITERATURE_ROOT_ENV: str(from_dotenv)},
    )

    assert resolved == from_dotenv


def test_os_environ_beats_env_file(tmp_path):
    """同一套 override=False 语义:真实环境优先于 .env。"""
    resolved = resolve_literature_root(
        config_path=tmp_path / "missing.toml",
        env={LITERATURE_ROOT_ENV: str(tmp_path / "from-environ")},
        dotenv={LITERATURE_ROOT_ENV: str(tmp_path / "from-dotenv")},
    )

    assert resolved == tmp_path / "from-environ"


def test_explicit_argument_beats_everything(tmp_path):
    """显式参数是调用方的直接意图。"""
    resolved = resolve_literature_root(
        root=tmp_path / "explicit",
        config_path=_config(tmp_path, '[literature]\nroot = "outputs"\n'),
        env={LITERATURE_ROOT_ENV: str(tmp_path / "from-environ")},
        dotenv={},
    )

    assert resolved == tmp_path / "explicit"


def test_malformed_toml_raises_path_config_error(tmp_path):
    """畸形 TOML 要报明确的错,而不是抛裸的 TOMLDecodeError。"""
    config = _config(tmp_path, '[literature\nroot = "outputs"\n')

    with pytest.raises(PathConfigError):
        resolve_literature_root(config_path=config, env={}, dotenv={})


def test_non_string_root_raises_path_config_error(tmp_path):
    """root 写成了数字是配置错误,不是"没配置"。"""
    config = _config(tmp_path, "[literature]\nroot = 5\n")

    with pytest.raises(PathConfigError, match="root"):
        resolve_literature_root(config_path=config, env={}, dotenv={})


def test_missing_literature_table_falls_back_to_default(tmp_path):
    """有配置文件但没有 [literature] 表 —— 按未配置处理,不报错。"""
    config = _config(tmp_path, "[something_else]\nkey = 1\n")

    resolved = resolve_literature_root(config_path=config, env={}, dotenv={})

    assert resolved == paths_mod.PROJECT_ROOT / "outputs"


def test_shipped_config_resolves_to_repo_outputs():
    """仓库里那份真实配置,解析结果必须是 <repo>/outputs。

    防漂移:configs/paths.toml 被改了而代码默认值没跟上时,这条会红。
    """
    resolved = resolve_literature_root(env={}, dotenv={})

    assert resolved == paths_mod.PROJECT_ROOT / "outputs"


# ---------------------------------------------------------------------------
# read_dotenv_values:解析本身
# ---------------------------------------------------------------------------


def test_read_dotenv_values_does_not_mutate_environ(tmp_path):
    """读取 .env 不得有副作用 —— 它只返回一个 dict。"""
    env_file = tmp_path / ".env"
    env_file.write_text("SOME_ROOT=/tmp/x\n", encoding="utf-8")
    before = dict(os.environ)

    values = read_dotenv_values(env_file)

    assert values["SOME_ROOT"] == "/tmp/x"
    assert dict(os.environ) == before


def test_read_dotenv_values_strips_inline_comments(tmp_path):
    """`KEY=value  # 注释` 里注释不是值的一部分。

    cli.py 里原先那份手写解析不做这件事,会把注释一起当成路径。
    """
    env_file = tmp_path / ".env"
    env_file.write_text(
        "PLAIN=/data/out   # 这是注释\n"
        'QUOTED="/data/has # hash"\n'
        "HASHY=/data/a#b\n",
        encoding="utf-8",
    )

    values = read_dotenv_values(env_file)

    assert values["PLAIN"] == "/data/out"
    # 引号里的 # 是值的一部分
    assert values["QUOTED"] == "/data/has # hash"
    # 前面没有空白的 # 也是值的一部分 —— 路径里可以有 #
    assert values["HASHY"] == "/data/a#b"


def test_read_dotenv_values_handles_missing_file(tmp_path):
    """`.env` 是可选的,不存在就是空。"""
    assert read_dotenv_values(tmp_path / "nope.env") == {}


# ---------------------------------------------------------------------------
# 模块常量必须是 Path 且可 monkeypatch
# ---------------------------------------------------------------------------


def test_output_root_is_a_module_level_path():
    """The configured output root remains an absolute Path."""
    assert isinstance(paths_mod.OUTPUT_ROOT, type(paths_mod.PROJECT_ROOT))
    assert paths_mod.OUTPUT_ROOT.is_absolute()


def test_subdirectory_constants_derive_from_output_root():
    """子目录常量必须都挂在产物根下 —— 换根时它们一起走。"""
    for name in ("WEEKLY_REVIEW_DIR", "PAPERS_DIR", "BILIBILI_DIR", "ZOTERO_DIR"):
        path = getattr(paths_mod, name)
        assert path.parent == paths_mod.OUTPUT_ROOT, f"{name} 不在产物根下"


def test_bilibili_output_dir_is_still_patchable(monkeypatch, tmp_path):
    """bilibili_upload 同理:OUTPUT_DIR 是模块属性,不是内联字面量。"""
    from hydrolitagent.literature import bilibili_upload as bu

    monkeypatch.setattr(bu, "OUTPUT_DIR", tmp_path)

    assert bu.OUTPUT_DIR == tmp_path


def test_refresh_updates_every_constant(monkeypatch, tmp_path):
    """refresh() 要就地更新全部常量,而不是只更新根。"""
    import importlib

    monkeypatch.setenv(LITERATURE_ROOT_ENV, str(tmp_path / "refreshed"))
    importlib.reload(paths_mod)
    try:
        assert paths_mod.OUTPUT_ROOT == tmp_path / "refreshed"
        assert paths_mod.PAPERS_DIR == tmp_path / "refreshed" / "papers"
        assert paths_mod.WEEKLY_REVIEW_DIR == tmp_path / "refreshed" / "weekly-review"
    finally:
        # 归还一个干净的模块,免得污染同进程里的其他测试。
        monkeypatch.delenv(LITERATURE_ROOT_ENV, raising=False)
        importlib.reload(paths_mod)


# ---------------------------------------------------------------------------
# download_pdf 的旧名兼容
# ---------------------------------------------------------------------------


def test_mylibrary_pdf_root_still_wins_over_product_root(monkeypatch, tmp_path):
    """旧名 MYLIBRARY_PDF_ROOT 对 papers/ 的优先级仍在 —— 不要静默改掉。"""
    from hydrolitagent.literature.download_pdf import default_pdf_dir

    monkeypatch.setenv("MYLIBRARY_PDF_ROOT", str(tmp_path))

    assert default_pdf_dir(root=tmp_path / "cloud") == tmp_path


def test_default_pdf_dir_accepts_explicit_root(monkeypatch, tmp_path):
    """没有旧名变量时,显式 root 决定落点。"""
    from hydrolitagent.literature.download_pdf import default_pdf_dir

    monkeypatch.delenv("MYLIBRARY_PDF_ROOT", raising=False)

    assert default_pdf_dir(root=tmp_path / "cloud") == tmp_path / "cloud"


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# 统一基座 HYDROLITAGENT_ROOT
# ---------------------------------------------------------------------------


def test_root_env_sets_literature_root(tmp_path):
    """只设统一基座时，文献产物也落在该目录。"""
    config = _config(tmp_path, '[literature]\nroot = "outputs"\n')
    shared = tmp_path / "shared"

    resolved = resolve_literature_root(
        config_path=config, env={ROOT_ENV: str(shared)}, dotenv={}
    )

    assert resolved == shared


def test_specific_literature_env_wins_over_root_env(tmp_path):
    """专用变量比基座更具体，优先。"""
    literature = tmp_path / "literature"

    resolved = resolve_literature_root(
        config_path=tmp_path / "missing.toml",
        env={ROOT_ENV: str(tmp_path / "shared"), LITERATURE_ROOT_ENV: str(literature)},
        dotenv={},
    )

    assert resolved == literature


def test_root_env_from_dotenv_is_honored(tmp_path):
    """.env 里的基座也生效 —— literature/ 的模块不调用 load_dotenv。"""
    shared = tmp_path / "shared"

    resolved = resolve_literature_root(
        config_path=tmp_path / "missing.toml", env={}, dotenv={ROOT_ENV: str(shared)}
    )

    assert resolved == shared


def test_graph_default_follows_root_env(monkeypatch, tmp_path):
    """graph 的 --output 默认值也跟随统一基座。"""
    monkeypatch.delenv("HYDROLITAGENT_OUTPUT", raising=False)
    monkeypatch.setenv(ROOT_ENV, str(tmp_path / "shared"))

    args = cli.build_parser().parse_args(["graph", "papers"])

    assert args.output == str(tmp_path / "shared")


def test_graph_output_env_wins_over_root_env(monkeypatch):
    """graph 专用变量优先于基座。"""
    monkeypatch.setenv("HYDROLITAGENT_OUTPUT", "graph-out")
    monkeypatch.setenv(ROOT_ENV, "root-out")

    args = cli.build_parser().parse_args(["graph", "papers"])

    assert args.output == "graph-out"


def test_paths_payload_has_every_subdirectory():
    """paths 子命令要报出根 + 四个子目录 —— skill 靠它解析实际落点。"""
    payload = cli._paths_payload()

    for key in ("project_root", "literature_root", "weekly_review", "papers", "bilibili", "zotero"):
        assert key in payload, f"paths payload 缺少 {key}"


def test_paths_subcommand_emits_json(capsys):
    """--json 是机器可读的那一半,必须是合法 JSON。"""
    args = cli.build_parser().parse_args(["paths", "--json"])

    cli._print_paths(as_json=args.json)

    payload = json.loads(capsys.readouterr().out)
    assert payload["literature_root"]
    assert payload["weekly_review"].endswith("weekly-review")


def test_paths_subcommand_prints_human_readable(capsys):
    """不带 --json 时给人看。"""
    args = cli.build_parser().parse_args(["paths"])

    cli._print_paths(as_json=args.json)

    out = capsys.readouterr().out
    assert "产物根" in out
    assert "周报产物" in out


# ---------------------------------------------------------------- paths --check
from hydrolitagent import _env  # noqa: E402


def test_paths_check_writable_root(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("GDRIVE_PAPERS_PATH", raising=False)
    monkeypatch.setattr(paths_mod, "OUTPUT_ROOT", tmp_path)
    args = cli.build_parser().parse_args(["paths", "--check", "--json"])

    code = cli._print_paths(as_json=args.json, check=args.check)
    payload = json.loads(capsys.readouterr().out)

    assert code == 0
    assert payload["writable"] is True
    assert payload["diagnosis"] is None


def test_paths_check_unwritable_root_exits_3(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("GDRIVE_PAPERS_PATH", raising=False)
    monkeypatch.setattr(paths_mod, "OUTPUT_ROOT", tmp_path)
    monkeypatch.setattr(
        _env, "probe_writable",
        lambda _p: _env.WriteProbe(ok=False, error_type="PermissionError", error="[Errno 13] denied"),
    )
    args = cli.build_parser().parse_args(["paths", "--check", "--json"])

    code = cli._print_paths(as_json=args.json, check=args.check)
    payload = json.loads(capsys.readouterr().out)

    assert code == 3
    assert payload["writable"] is False
    assert payload["write_error_type"] == "PermissionError"


def test_paths_check_diagnoses_low_integrity_external_root(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("GDRIVE_PAPERS_PATH", raising=False)
    monkeypatch.setattr(paths_mod, "OUTPUT_ROOT", tmp_path / "outside")
    monkeypatch.setattr(paths_mod, "PROJECT_ROOT", tmp_path / "repo")
    monkeypatch.setattr(_env, "process_integrity_level", lambda: "low")
    monkeypatch.setattr(
        _env, "probe_writable",
        lambda _p: _env.WriteProbe(ok=False, error_type="PermissionError", error="[Errno 13] denied"),
    )
    args = cli.build_parser().parse_args(["paths", "--check", "--json"])

    code = cli._print_paths(as_json=args.json, check=args.check)
    payload = json.loads(capsys.readouterr().out)

    assert code == 3
    assert payload["integrity"] == "low"
    assert payload["diagnosis"]["code"] == "LOW_INTEGRITY_EXTERNAL_ROOT"
    assert "setintegritylevel" in payload["diagnosis"]["fix"]


def test_paths_check_no_sandbox_diagnosis_inside_repo(tmp_path, monkeypatch, capsys):
    """仓库内不可写不是沙箱问题 —— 不能误报。"""
    monkeypatch.delenv("GDRIVE_PAPERS_PATH", raising=False)
    repo = tmp_path / "repo"
    monkeypatch.setattr(paths_mod, "OUTPUT_ROOT", repo / "outputs")
    monkeypatch.setattr(paths_mod, "PROJECT_ROOT", repo)
    monkeypatch.setattr(_env, "process_integrity_level", lambda: "low")
    monkeypatch.setattr(
        _env, "probe_writable",
        lambda _p: _env.WriteProbe(ok=False, error_type="PermissionError", error="denied"),
    )
    args = cli.build_parser().parse_args(["paths", "--check", "--json"])

    cli._print_paths(as_json=args.json, check=args.check)
    payload = json.loads(capsys.readouterr().out)

    assert payload["diagnosis"] is None


def test_paths_check_human_output_shows_fix(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("GDRIVE_PAPERS_PATH", raising=False)
    monkeypatch.setattr(paths_mod, "OUTPUT_ROOT", tmp_path / "outside")
    monkeypatch.setattr(paths_mod, "PROJECT_ROOT", tmp_path / "repo")
    monkeypatch.setattr(_env, "process_integrity_level", lambda: "low")
    monkeypatch.setattr(
        _env, "probe_writable",
        lambda _p: _env.WriteProbe(ok=False, error_type="PermissionError", error="denied"),
    )
    args = cli.build_parser().parse_args(["paths", "--check"])

    cli._print_paths(as_json=args.json, check=args.check)
    out = capsys.readouterr().out

    assert "不可写" in out
    assert "setintegritylevel" in out


def test_paths_without_check_keeps_payload_shape(capsys):
    """不加 --check 时不做探测，也不新增字段 —— 保持既有契约。"""
    args = cli.build_parser().parse_args(["paths", "--json"])

    cli._print_paths(as_json=args.json, check=args.check)
    payload = json.loads(capsys.readouterr().out)

    assert "writable" not in payload
    assert args.check is False


# ---------------------------------------------------------------- 评审回归
def test_paths_check_main_exits_3(tmp_path, monkeypatch):
    """走 main() 才覆盖 sys.exit —— 只断言 _print_paths 返回值挡不住派发漂移。"""
    # main() 会 _load_dotenv()，把仓库真实 .env 重新载入并撤销 delenv；
    # 不停掉它，探针会打到真实 GDrive 上。
    monkeypatch.setattr(cli, "_load_dotenv", lambda: None)
    monkeypatch.delenv("GDRIVE_PAPERS_PATH", raising=False)
    monkeypatch.setattr(paths_mod, "OUTPUT_ROOT", tmp_path)
    monkeypatch.setattr(
        _env, "probe_writable",
        lambda _p: _env.WriteProbe(ok=False, error_type="PermissionError", error="denied"),
    )
    monkeypatch.setattr(sys, "argv", ["hydrolitagent", "paths", "--check", "--json"])

    with pytest.raises(SystemExit) as exc:
        cli.main()
    assert exc.value.code == 3


def test_paths_check_main_exits_zero_when_writable(tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "_load_dotenv", lambda: None)
    monkeypatch.delenv("GDRIVE_PAPERS_PATH", raising=False)
    monkeypatch.setattr(paths_mod, "OUTPUT_ROOT", tmp_path)
    monkeypatch.setattr(sys, "argv", ["hydrolitagent", "paths", "--check", "--json"])

    # 成功路径不 sys.exit，main 正常返回
    cli.main()


def test_paths_payload_keys_unchanged_without_check(capsys):
    """钉住完整键集，而不是只断言少一个键。"""
    expected = {
        "project_root", "literature_root", "external",
        "weekly_review", "weekly_review_exists",
        "papers", "papers_exists",
        "bilibili", "bilibili_exists",
        "zotero", "zotero_exists",
    }
    args = cli.build_parser().parse_args(["paths", "--json"])
    cli._print_paths(as_json=args.json, check=args.check)
    payload = json.loads(capsys.readouterr().out)

    assert set(payload) == expected


def test_paths_check_probes_gdrive_papers_path(tmp_path, monkeypatch, capsys):
    """产物根在仓库内、GDrive 论文目录在外时，也必须探到后者。"""
    repo = tmp_path / "repo"
    monkeypatch.setattr(paths_mod, "OUTPUT_ROOT", repo / "outputs")
    monkeypatch.setattr(paths_mod, "PROJECT_ROOT", repo)
    monkeypatch.setenv("GDRIVE_PAPERS_PATH", str(tmp_path / "gdrive"))
    monkeypatch.setattr(_env, "process_integrity_level", lambda: "low")

    real_probe = _env.probe_writable

    def probe(path):
        if Path(path).name == "gdrive":
            return _env.WriteProbe(ok=False, error_type="PermissionError", error="denied")
        return real_probe(path)

    monkeypatch.setattr(_env, "probe_writable", probe)
    args = cli.build_parser().parse_args(["paths", "--check", "--json"])

    code = cli._print_paths(as_json=args.json, check=args.check)
    payload = json.loads(capsys.readouterr().out)

    assert code == 3
    assert payload["writable"] is True          # 产物根本身可写
    assert payload["gdrive_papers_writable"] is False
    assert payload["diagnosis"]["code"] == "LOW_INTEGRITY_EXTERNAL_ROOT"
