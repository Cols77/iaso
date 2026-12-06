"""SR-481 (INT-150): ``iaso models menu --json`` and ``iaso models set <part> <provider>:<model>``
save the owner's pick in $IASO_HOME/config.yaml (``understand.parts.<part>``), never in the
project's committed settings; dispatch then uses it for that part. ``iaso models`` alone still
lists the model runs (SR-467)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml

from iaso.understand import modelmenu
from iaso.understand.dispatch import catalogue
from understand.providers_helpers import machine

pytestmark = pytest.mark.sr("SR-481")


def home() -> Path:
    import os

    return Path(os.environ["IASO_HOME"])


def run_cli(repo: Path, *argv: str, capsys: pytest.CaptureFixture[str]) -> tuple[int, str]:
    from iaso import modelruns

    code = modelruns.run("models", ["--root", str(repo), *argv])
    return code, capsys.readouterr().out


def test_ex1_the_menu_lists_every_part_with_current_recommended_first_and_reasons(
        repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str]) -> None:
    machine(tmp_path, monkeypatch, "claude", "codex")
    code, out = run_cli(repo, "menu", "--json", capsys=capsys)
    rows = json.loads(out)
    assert code == 0 and {r["part"] for r in rows} >= {"judge", "evaluator", "fixer", "reader"}
    for row in rows:
        assert row["current"]["model"] and row["current"]["provider"]
        assert set(row) >= {"offered", "not_offered"}
        if row["offered"]:
            assert row["offered"][0]["recommended"] and row["offered"][0]["reason"]
    assert set(row["part"] for row in rows) == set(catalogue.PARTS)


def test_ex2_a_pick_is_saved_in_the_owners_settings_and_the_project_is_untouched(
        repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str]) -> None:
    machine(tmp_path, monkeypatch, "claude", "codex")
    (home() / "config.yaml").write_text("understand:\n  dispatch: codex\nother: 1\n", "utf-8")
    project = repo / ".iaso" / "config.yaml"
    before = project.read_text("utf-8") if project.exists() else None
    code, _ = run_cli(repo, "set", "fixer", "codex:gpt-6.2-astra", capsys=capsys)
    assert code == 0
    saved = yaml.safe_load((home() / "config.yaml").read_text("utf-8"))
    assert saved["other"] == 1 and saved["understand"]["dispatch"] == "codex"   # the rest stays
    assert "gpt-6.2-astra" in json.dumps(saved["understand"]["parts"]["fixer"])
    assert (project.read_text("utf-8") if project.exists() else None) == before
    # the next run of that part uses it, on that provider
    assert modelmenu.model_for("fixer", repo) == ("codex", "gpt-6.2-astra")
    from iaso.understand.dispatch import providers  # SR-465: naming a model names its provider

    assert providers.resolve(repo, None, "fixer")[0] == ["codex"]


def test_a_model_that_is_not_eligible_is_refused_and_nothing_is_written(
        repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str]) -> None:
    machine(tmp_path, monkeypatch, "claude")
    code, _ = run_cli(repo, "set", "fixer", "codex:gpt-6.2-astra", capsys=capsys)
    assert code != 0 and not (home() / "config.yaml").exists()


def test_ex3_a_part_the_owner_skipped_keeps_its_model(
        repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str]) -> None:
    machine(tmp_path, monkeypatch, "claude", "codex")
    reader = modelmenu.model_for("reader", repo)
    run_cli(repo, "set", "fixer", "codex:gpt-6.2-astra", capsys=capsys)
    assert modelmenu.model_for("reader", repo) == reader


def test_the_bare_models_command_still_lists_the_model_runs(
        repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code, out = run_cli(repo, capsys=capsys)
    assert code == 0 and "no model has run yet" in out
