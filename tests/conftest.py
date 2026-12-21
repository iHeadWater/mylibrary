"""Keep topic CLI tests away from real user vaults, even after local setup."""
import pytest


@pytest.fixture(autouse=True)
def isolate_topic_preferences(request, monkeypatch):
    if not request.path.name.startswith("test_topics"):
        return
    from hydrolitagent import _config as cfg
    from hydrolitagent.topics import vault

    root = request.getfixturevalue("tmp_path")
    home = root / "isolated-home"
    for key in ("HOME", "USERPROFILE", "APPDATA", "XDG_CONFIG_HOME"):
        monkeypatch.setenv(key, str(home))
    for key in (vault.ENV, cfg.ROOT_ENV, cfg.LITERATURE_ROOT_ENV):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr(cfg, "PROJECT_ROOT", root)
    monkeypatch.setattr(cfg, "DEFAULT_LITERATURE_ROOT", root / "outputs")
    monkeypatch.setattr(cfg, "DEFAULT_PATHS_CONFIG", root / "paths.toml")
