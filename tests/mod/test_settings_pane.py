"""INT-162, SR-543..SR-548, SR-711: the settings pane's engine, ``iaso.settingspane``.

``read(root)`` answers ``{tabs, models, self_fix, default_agent, evaluator_mode}`` (the models
are INT-150's menu rows); ``save(root, tab, **change)`` saves a change in the owner's own settings
on this machine ($IASO_HOME/config.yaml; the evaluator mode in the owner's standing choice) and
answers the refusal, else None; ``iaso mod settings`` answers ``read`` to the band's pane.
The band opening the pane and the pane staying beside the chat are the post-merge live proofs."""

from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path
from typing import Any

import pytest
import yaml
from debug.test_selffix import (  # noqa: F401 - fixtures and helpers
    Fixer,
    _fix,
    fixes_add,
    fixes_nothing,
    iaso_repo,
    no_real_models,
)
from understand.providers_helpers import machine

from iaso import levels
from iaso.understand.repin import Meaning
from mod.helpers import DIGEST, KEY, OTHER_KEY, run_mod

SAME = Meaning(True, "wording only", 0.9)
TABS = ["models", "self-fix", "default agent", "evaluator mode", "checks"]


@pytest.fixture
def pane() -> Any:
    """The module, or a failure naming it missing (never a typo's ImportError)."""
    assert importlib.util.find_spec("iaso.settingspane") is not None, \
        "iaso.settingspane (the settings pane's engine, INT-162) does not exist yet"
    from iaso import settingspane

    return settingspane


def home() -> Path:
    return Path(os.environ["IASO_HOME"])


def owner_text() -> str:
    path = home() / "config.yaml"
    return path.read_text("utf-8") if path.exists() else ""


def project_text(repo: Path) -> str | None:
    path = repo / ".iaso" / "config.yaml"
    return path.read_text("utf-8") if path.exists() else None


# --- SR-543: the pane, its tabs, where changes go

@pytest.mark.sr("SR-543")
def test_sr543_ex1_the_band_gets_a_pane_with_its_tabs(
        repo: Path, pane: Any, monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str]) -> None:
    assert pane.read(repo)["tabs"] == TABS
    code, answer, _ = run_mod(monkeypatch, capsys, repo, "settings", stdin={})
    assert code == 0 and answer["tabs"] == TABS


@pytest.mark.sr("SR-543")
def test_sr543_ex2_an_evaluator_mode_change_is_shown_saved_here_and_used_next(
        repo: Path, pane: Any) -> None:
    from iaso.api import open_core
    from iaso.capture import evaluatorpref

    before = project_text(repo)
    assert pane.save(repo, "evaluator mode", value="always") is None
    assert pane.read(repo)["evaluator_mode"] == "always"
    assert evaluatorpref.always(open_core(repo))        # the next evaluator run follows it
    assert project_text(repo) == before                 # never the project's committed settings
    assert pane.save(repo, "evaluator mode", value="ask") is None
    assert pane.read(repo)["evaluator_mode"] == "ask"
    assert not evaluatorpref.always(open_core(repo))


@pytest.mark.sr("SR-543")
def test_sr543_ex3_a_press_with_the_panels_key_is_the_owners_word_and_one_without_is_refused(
        repo: Path, pane: Any, monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str]) -> None:
    from iaso.api import open_core
    from iaso.capture import evaluatorpref

    code, _, _ = run_mod(monkeypatch, capsys, repo, "hello", stdin={"key_digest": DIGEST})
    assert code == 0
    change = {"tab": "evaluator mode", "value": "always"}
    for stdin in (change, {**change, "key": OTHER_KEY}):    # no key, another session's key
        code, _, err = run_mod(monkeypatch, capsys, repo, "settings", stdin=stdin)
        assert code != 0 and "refused" in err
        assert not evaluatorpref.always(open_core(repo)) and owner_text() == ""
    code, answer, _ = run_mod(monkeypatch, capsys, repo, "settings", stdin={**change, "key": KEY})
    assert code == 0 and answer["evaluator_mode"] == "always"
    assert evaluatorpref.always(open_core(repo)) and pane.read(repo)["evaluator_mode"] == "always"
    assert answer["agents"] == ["claude-code", "codex", "hermes"]
    assert "openrouter" in answer["providers"]


@pytest.mark.sr("SR-543")
def test_sr543_a_refused_change_writes_nothing(repo: Path, pane: Any) -> None:
    before = project_text(repo)
    assert pane.save(repo, "evaluator mode", value="sometimes")
    assert pane.save(repo, "no such tab", value="x")
    assert owner_text() == "" and project_text(repo) == before


# --- SR-544, SR-547: the models tab is the model menu, the typed command shares it

@pytest.mark.sr("SR-544")
def test_sr544_ex1_the_tab_lists_each_part_with_current_recommended_first_and_free_marked(
        repo: Path, pane: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    machine(tmp_path, monkeypatch, "claude", "codex", key=True)
    rows = pane.read(repo)["models"]
    judge = next(r for r in rows if r["part"] == "judge")
    assert judge["current"]["model"] and judge["current"]["provider"]
    assert judge["offered"][0]["recommended"] and judge["offered"][0]["reason"]
    assert all("free" in offer for offer in judge["offered"])


@pytest.mark.sr("SR-544")
def test_sr544_ex2_a_pick_in_the_tab_is_saved_as_the_typed_command_saves_it(
        repo: Path, pane: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str]) -> None:
    from iaso import modelruns
    from iaso.understand import modelmenu

    machine(tmp_path, monkeypatch, "claude", "codex")
    before = project_text(repo)
    assert pane.save(repo, "models", part="fixer", choice="codex:gpt-6.2-astra") is None
    saved = yaml.safe_load(owner_text())
    assert saved["understand"]["parts"]["fixer"] == {"provider": "codex", "model": "gpt-6.2-astra"}
    assert modelmenu.model_for("fixer", repo) == ("codex", "gpt-6.2-astra")
    assert project_text(repo) == before
    capsys.readouterr()
    assert modelruns.run("models", ["--root", str(repo), "menu", "--json"]) == 0
    typed = next(r for r in json.loads(capsys.readouterr().out) if r["part"] == "fixer")
    assert typed["current"] == {"provider": "codex", "model": "gpt-6.2-astra"}


@pytest.mark.sr("SR-544")
def test_sr544_ex3_a_model_not_usable_here_is_not_offered_and_its_reason_is_named(
        repo: Path, pane: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    machine(tmp_path, monkeypatch, "claude")            # codex is not installed
    fixer = next(r for r in pane.read(repo)["models"] if r["part"] == "fixer")
    assert all(o["provider"] != "codex" for o in fixer["offered"])
    assert any(n["provider"] == "codex" and "not installed" in n["reason"]
               for n in fixer["not_offered"])
    assert pane.save(repo, "models", part="fixer", choice="codex:gpt-6.2-astra")   # refused
    assert owner_text() == ""


@pytest.mark.sr("SR-547")
def test_sr547_ex1_a_typed_pick_shows_as_current_in_the_tab(
        repo: Path, pane: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str]) -> None:
    from iaso import modelruns

    machine(tmp_path, monkeypatch, "claude", "codex")
    args = ["--root", str(repo), "set", "fixer", "codex:gpt-6.2-astra"]
    assert modelruns.run("models", args) == 0
    fixer = next(r for r in pane.read(repo)["models"] if r["part"] == "fixer")
    assert fixer["current"] == {"provider": "codex", "model": "gpt-6.2-astra"}


@pytest.mark.sr("SR-547")
def test_sr547_ex2_a_pane_pick_shows_as_current_in_the_typed_command(
        repo: Path, pane: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str]) -> None:
    from iaso import modelruns

    machine(tmp_path, monkeypatch, "claude", "codex")
    assert pane.save(repo, "models", part="reader", choice="claude-code:opus") is None
    capsys.readouterr()
    modelruns.run("models", ["--root", str(repo), "menu", "--json"])
    reader = next(r for r in json.loads(capsys.readouterr().out) if r["part"] == "reader")
    assert reader["current"] == {"provider": "claude-code", "model": "opus"}


# --- SR-545: the self-fix tab is the unattended pre-pick

@pytest.mark.sr("SR-545")
def test_sr545_ex1_up_set_in_the_tab_moves_an_unattended_failed_round_up_and_logs_it(
        iaso_repo: Path, pane: Any, tmp_path: Path,  # noqa: F811
        monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    from debug.test_larger_model import _pre_picked

    machine(tmp_path, monkeypatch, "claude")
    assert pane.read(iaso_repo)["self_fix"] == "wait"
    assert pane.save(iaso_repo, "self-fix", value="up") is None
    assert pane.read(iaso_repo)["self_fix"] == "up" and "up" in owner_text()
    fixer = Fixer(fixes_nothing, fixes_add)
    out, _, _ = _fix(iaso_repo, fixer, SAME, benchmark={})     # unattended, no "next" given
    assert out.state == "fixed" and fixer.models == ["sonnet", "opus"] and out.question is None
    assert "moved up" in _pre_picked(iaso_repo)[0]["by"]


@pytest.mark.sr("SR-545")
def test_sr545_ex2_stay_set_in_the_tab_runs_the_same_model_and_the_log_says_it_stayed(
        iaso_repo: Path, pane: Any, tmp_path: Path,  # noqa: F811
        monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    from debug.test_larger_model import _pre_picked

    machine(tmp_path, monkeypatch, "claude")
    assert pane.save(iaso_repo, "self-fix", value="stay") is None
    fixer = Fixer(fixes_nothing, fixes_add)
    out, _, _ = _fix(iaso_repo, fixer, SAME, benchmark={})
    assert out.state == "fixed" and fixer.models == ["sonnet", "sonnet"]
    assert "stays on sonnet" in _pre_picked(iaso_repo)[0]["by"]


@pytest.mark.sr("SR-545")
def test_sr545_ex3_wait_ends_an_unattended_failed_round_as_waiting_for_the_pick(
        iaso_repo: Path, pane: Any, tmp_path: Path,  # noqa: F811
        monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    machine(tmp_path, monkeypatch, "claude")
    assert pane.save(iaso_repo, "self-fix", value="up") is None
    assert pane.save(iaso_repo, "self-fix", value="wait") is None
    fixer = Fixer(fixes_nothing)        # SR-656: once its rounds on the usual model are used up
    out, _, _ = _fix(iaso_repo, fixer, SAME, benchmark={})
    assert out.question is not None and set(fixer.models) == {"sonnet"}


@pytest.mark.sr("SR-545")
def test_sr545_the_run_own_next_model_wins_over_the_tab_and_a_bad_value_is_refused(
        iaso_repo: Path, pane: Any, tmp_path: Path,  # noqa: F811
        monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    machine(tmp_path, monkeypatch, "claude")
    assert pane.save(iaso_repo, "self-fix", value="up") is None
    fixer = Fixer(fixes_nothing, fixes_add)
    _fix(iaso_repo, fixer, SAME, benchmark={"next": "stay"})
    assert fixer.models == ["sonnet", "sonnet"]
    assert pane.save(iaso_repo, "self-fix", value="sideways")


# --- SR-548: one default per coding agent

def _defaults(repo: Path, **names: str) -> None:
    """The owner's per-agent defaults as the tab saves them, through the engine."""
    from iaso import settingspane

    for agent, provider in names.items():
        assert settingspane.save(repo, "default agent", agent=agent.replace("_", "-"),
                                 value=provider) is None


@pytest.mark.sr("SR-548")
def test_sr548_ex1_a_claude_code_job_uses_the_claude_code_default_not_codexs(
        repo: Path, pane: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from iaso.understand.dispatch import providers

    machine(tmp_path, monkeypatch, "claude", "codex", "hermes")
    (home() / "config.yaml").write_text("understand:\n  dispatch: hermes\n", "utf-8")
    _defaults(repo, claude_code="claude-code", codex="codex")
    assert pane.read(repo)["default_agent"]["claude-code"] == "claude-code"
    monkeypatch.setenv("IASO_AGENT_SESSION", "claude-code")
    assert providers.resolve(repo, None, "judge")[0] == ["claude-code"]


@pytest.mark.sr("SR-548")
def test_sr548_ex2_a_codex_job_uses_the_codex_default(
        repo: Path, pane: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from iaso.understand.dispatch import providers

    machine(tmp_path, monkeypatch, "claude", "codex", "hermes")
    (home() / "config.yaml").write_text("understand:\n  dispatch: hermes\n", "utf-8")
    _defaults(repo, claude_code="claude-code", codex="codex")
    monkeypatch.setenv("IASO_AGENT_SESSION", "codex")
    assert providers.resolve(repo, None, "judge")[0] == ["codex"]


@pytest.mark.sr("SR-548")
def test_sr548_ex3_an_agent_with_no_default_falls_back_to_the_settings_order_and_says_so(
        repo: Path, pane: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from iaso.understand.dispatch import providers

    machine(tmp_path, monkeypatch, "claude", "codex", "hermes")
    (home() / "config.yaml").write_text("understand:\n  dispatch: codex\n", "utf-8")
    _defaults(repo, claude_code="claude-code")
    monkeypatch.setenv("IASO_AGENT_SESSION", "hermes")
    chosen, said = providers.resolve(repo, None, "judge")
    assert chosen == ["codex"]
    assert said and "hermes" in said and "default" in said


@pytest.mark.sr("SR-548")
def test_sr548_a_default_is_saved_on_this_machine_only_and_a_wrong_name_is_refused(
        repo: Path, pane: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    machine(tmp_path, monkeypatch, "claude", "codex")
    before = project_text(repo)
    assert pane.save(repo, "default agent", agent="codex", value="codex") is None
    assert "codex" in owner_text() and project_text(repo) == before
    assert pane.save(repo, "default agent", agent="emacs", value="codex")
    assert pane.save(repo, "default agent", agent="codex", value="gopher")


# --- SR-711: how strictly iaso checks this machine

def levels_file(*lines: str) -> Path:
    path = levels.machine_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    if lines:
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


@pytest.mark.sr("SR-711")
def test_sr711_ex1_the_checks_tab_names_the_profiles(repo: Path, pane: Any) -> None:
    got = pane.read(repo)["checks"]
    assert [c["label"] for c in got["choices"]] == [
        "Hints only", "Stop only at the merge", "Quick questions and stop at the merge",
        "Every check stops"]
    assert all(c["note"] for c in got["choices"])
    assert (got["now"], got["own"], got["problem"]) == ("full", 0, "")


@pytest.mark.sr("SR-711")
def test_sr711_ex2_a_press_is_saved_here_and_the_next_edit_follows(repo: Path, pane: Any) -> None:
    before = project_text(repo)
    reason = "a locked file"
    assert levels.stop("guard.stage", reason, repo) == reason
    for name, stage, merge in (("trial", "", ""), ("landing", "", reason),
                               ("clarify", "", reason),
                               ("full", reason, reason)):
        assert pane.save(repo, "checks", value=name) is None
        assert pane.read(repo)["checks"]["now"] == name
        assert levels.stop("guard.stage", reason, repo) == stage
        assert levels.stop("merge.tests", reason, repo) == merge
    assert project_text(repo) == before
    assert pane.save(repo, "checks", value="off")       # none of them
    assert pane.read(repo)["checks"]["now"] == "full"


@pytest.mark.sr("SR-711")
def test_sr711_ex3_a_check_with_its_own_level_keeps_it(repo: Path, pane: Any) -> None:
    path = levels_file("# mine", "preset: trial", "guard.main: block   # never", "snapshot: on")
    assert pane.save(repo, "checks", value="landing") is None
    assert path.read_text("utf-8").splitlines() == [
        "preset: landing", "# mine", "guard.main: block   # never", "snapshot: on"]
    assert levels.level("guard.main", repo) == "block"
    assert levels.level("guard.stage", repo) == "warn"
    got = pane.read(repo)["checks"]
    assert (got["now"], got["own"]) == ("landing", 1)


@pytest.mark.sr("SR-711")
@pytest.mark.parametrize("line", ["*: silent", "preset: off"])
def test_sr711_ex4_levels_that_fit_no_profile_mark_none(repo: Path, pane: Any, line: str) -> None:
    levels_file(line)
    assert pane.read(repo)["checks"]["now"] == ""
    assert pane.save(repo, "checks", value="full") is None
    assert pane.read(repo)["checks"]["now"] == "full"
    assert {levels.level(name, repo) for name in levels.CHECKS} == {"block"}


@pytest.mark.sr("SR-711")
def test_sr711_ex5_an_unreadable_line_is_named_and_kept(repo: Path, pane: Any) -> None:
    path = levels_file("preset: trial", "gaurd.stage: off")
    before = path.read_text("utf-8")
    got = pane.read(repo)["checks"]
    assert got["now"] == "" and "gaurd.stage: off" in got["problem"]
    assert "gaurd.stage: off" in pane.save(repo, "checks", value="trial")
    assert path.read_text("utf-8") == before


@pytest.mark.sr("SR-711")
def test_sr711_ex6_no_change_without_the_owners_press(
        repo: Path, pane: Any, monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str]) -> None:
    run_mod(monkeypatch, capsys, repo, "hello", stdin={"key_digest": DIGEST})
    change = {"tab": "checks", "value": "trial"}
    for stdin in (change, {**change, "key": OTHER_KEY}):
        code, _, err = run_mod(monkeypatch, capsys, repo, "settings", stdin=stdin)
        assert code != 0 and "refused" in err and not levels_file().exists()
    code, answer, _ = run_mod(monkeypatch, capsys, repo, "settings", stdin={**change, "key": KEY})
    assert code == 0 and answer["checks"]["now"] == "trial"


@pytest.mark.sr("SR-711")
def test_sr711_ex7_a_loop_with_a_pick_keeps_it(
        repo: Path, pane: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    loop = repo / ".iaso" / "session" / "s1" / "intent" / "a.json"
    loop.parent.mkdir(parents=True)
    loop.write_text(json.dumps({"digest": "d", "opened_at": "2026", "stages": {},
                                "profile": {"picked": "full"}, "levels": {"preset": "full"}}))
    monkeypatch.setattr(levels, "SESSION", "s1")
    assert pane.save(repo, "checks", value="trial") is None
    assert levels.level("gate.findings", repo) == "block"
    monkeypatch.setattr(levels, "SESSION", "s2")
    assert levels.level("gate.findings", repo) == "warn"     # another session: the machine's
