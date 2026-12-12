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


def _pick(part: str, choice: str) -> None:
    provider, _, model = choice.partition(":")
    (home() / "config.yaml").write_text(yaml.safe_dump(
        {"understand": {"parts": {part: {"provider": provider, "model": model}}}}), "utf-8")


def test_every_part_asks_dispatch_for_its_own_pick(
        repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Each place a part runs a model names its part, so the owner's pick reaches it."""
    from iaso.api import open_core
    from iaso.understand import dispatch, repin, verdict

    machine(tmp_path, monkeypatch, "claude", "codex")
    roles: list[str | None] = []

    def spy(core: object, *, model: str | None = None, session: str | None = None,
            role: str | None = None) -> object:
        roles.append(role)
        raise dispatch.NoModel("spy")

    monkeypatch.setattr(dispatch, "configured", spy)
    core = open_core(repo)
    repin.open_judge(core), repin.open_diagnoser(core), verdict.model_gap(core, "haiku")
    assert roles == ["repin", "diagnose", "verdict"]


def test_the_owners_pick_runs_the_part_on_that_model(
        repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from iaso.api import open_core
    from iaso.understand import dispatch

    machine(tmp_path, monkeypatch, "claude", "codex")
    _pick("repin", "claude-code:opus")
    core = open_core(repo)
    assert dispatch.configured(core, model="sonnet", role="repin").level == "opus"
    assert dispatch.configured(core, model="sonnet", role="diagnose").level == "sonnet"


def test_the_workflow_pick_runs_the_workflows_stages(
        repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from iaso.boundary.landing import _level_models

    machine(tmp_path, monkeypatch, "claude")
    _pick("workflow", "claude-code:opus")
    assert _level_models(repo)["sonnet"] == "opus"


def test_the_judges_pick_is_the_decision_model_and_the_self_fix_role_reads_the_fixer(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    machine(tmp_path, monkeypatch, "claude")
    _pick("judge", "openrouter:perplexity/pplx-decider-v1.3:free")
    assert modelmenu.pick("judge") == ("openrouter", "perplexity/pplx-decider-v1.3:free")
    _pick("fixer", "claude-code:opus")
    assert modelmenu.pick("self-fix") == ("claude-code", "opus")


def test_the_judge_offers_only_decision_models(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    machine(tmp_path, monkeypatch, "claude")
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-v1-" + "0" * 64)
    offered = catalogue.eligible("judge")["offered"]
    assert offered and all("decision" in m["model"] or "decider" in m["model"] for m in offered)
    assert offered[0]["model"] == "heygen/heygen-decision-1-turbo"
