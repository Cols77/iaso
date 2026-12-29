"""H0: the two config keys the hooks-first lanes read."""

from __future__ import annotations

from pathlib import Path

import pytest

from iaso.config import load_config

pytestmark = pytest.mark.sr("SR-198", "SR-255")


def test_defaults(tmp_path: Path) -> None:
    config = load_config(tmp_path)
    assert config.hooks.stale_holds_max == 3
    assert config.verify.coverage == "auto"


def test_config_yaml_overrides_each_key(tmp_path: Path) -> None:
    (tmp_path / ".iaso").mkdir()
    (tmp_path / ".iaso" / "config.yaml").write_text(
        "hooks:\n  stale_holds_max: 1\nverify:\n  coverage: 'off'\n", encoding="utf-8")
    config = load_config(tmp_path)
    assert config.hooks.stale_holds_max == 1
    assert config.verify.coverage == "off"
    assert config.verify.sample_size == 10
    assert config.hooks.brief_lines == 30


def test_a_config_that_cannot_be_read_is_said(tmp_path: Path, capsys) -> None:
    """report-39f53dd5: a broken file silently gave the defaults, and the cache kept it quiet."""
    (tmp_path / ".iaso").mkdir()
    path = tmp_path / ".iaso" / "config.yaml"
    path.write_text("hooks: [1\n", encoding="utf-8")
    assert load_config(tmp_path) == load_config(tmp_path / "none")
    load_config(tmp_path)
    said = capsys.readouterr().err
    assert said.count("cannot be read") == 1 and str(path) in said
    assert not (tmp_path / ".iaso" / "cache" / "config.json").exists()
