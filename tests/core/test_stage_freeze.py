"""SR-589..SR-592: the loop stage freezes files by path alone, a reopen moves it back, shell
commands and a fingerprint hold the same freeze, and no refusal leaves the agent stuck.
Acceptance tests of plan items P2..P5: they fail until ``iaso.stages`` and ``iaso.access``
exist."""

from __future__ import annotations

import time
from pathlib import Path

import pytest

INTENT = "INT-170"


def _at(repo: Path, stage: str) -> None:
    from iaso import stages

    stages.set_stage(repo, INTENT, stage)


def _edit(repo: Path, path: str) -> dict:
    from iaso.hosts.claude_code import pretool

    return pretool.decide(repo, "s1", "Edit", {"file_path": str(repo / path)})


def _denied(got: dict) -> str:
    out = got.get("hookSpecificOutput", got)
    return str(out.get("permissionDecisionReason") or out.get("reason") or "")


@pytest.mark.sr("SR-589")
def test_589_ex1_plan_stage_refuses_source_and_test_edits_naming_stage_and_reopen(
        repo: Path) -> None:
    _at(repo, "plan")
    for path in ("src/iaso/x.py", "tests/core/test_x.py"):
        reason = _denied(_edit(repo, path))
        assert "plan" in reason and "iaso intent reopen" in reason


@pytest.mark.sr("SR-589")
def test_589_ex2_build_stage_refuses_record_edits_but_allows_code(repo: Path) -> None:
    _at(repo, "build")
    assert _denied(_edit(repo, ".iaso/requirements/SR-001.md"))
    assert _edit(repo, "src/iaso/x.py") == {}


@pytest.mark.sr("SR-589")
def test_589_done_freezes_both(repo: Path) -> None:
    _at(repo, "done")
    assert _denied(_edit(repo, "src/iaso/x.py"))
    assert _denied(_edit(repo, ".iaso/requirements/SR-001.md"))


@pytest.mark.sr("SR-589")
def test_589_ex3_an_open_judge_question_never_holds_an_unfrozen_edit(repo: Path) -> None:
    from iaso import questionedit

    _at(repo, "build")
    questionedit.mark_judging(repo, "SR-001")
    assert _edit(repo, "src/iaso/x.py") == {}
    assert not hasattr(questionedit, "blocks_edit")   # the hold of SR-378/SR-541 is removed


@pytest.mark.sr("SR-589")
def test_589_the_stage_has_one_source_of_truth_moved_only_by_the_gates(repo: Path) -> None:
    from iaso import stages

    stages.set_stage(repo, INTENT, "clarify")
    assert stages.current(repo, INTENT) == "clarify"
    with pytest.raises(ValueError):
        stages.set_stage(repo, INTENT, "build")   # skipping plan: only a gate moves forward
    stages.advance(repo, INTENT)
    assert stages.current(repo, INTENT) == "plan"


@pytest.mark.sr("SR-590")
def test_590_ex1_reopen_records_reason_asks_once_keeps_built_code(repo: Path) -> None:
    from iaso import stages

    _at(repo, "build")
    (repo / "built.py").write_text("x = 1\n", encoding="utf-8")
    got = stages.reopen(repo, INTENT, to="clarify", reason="SR-589 wording is wrong")
    assert stages.current(repo, INTENT) == "clarify"
    assert got.reason == "SR-589 wording is wrong"
    assert len(got.questions) == 1                      # one owner question
    assert (repo / "built.py").read_text(encoding="utf-8") == "x = 1\n"   # nothing undone
    with pytest.raises(ValueError):
        stages.reopen(repo, INTENT, to="build", reason="forward is not a reopen")
    with pytest.raises(ValueError):
        stages.reopen(repo, INTENT, to="clarify", reason="")   # a reason is required


@pytest.mark.sr("SR-590")
def test_590_reopen_command_exists(capsys: pytest.CaptureFixture[str]) -> None:
    from iaso import cli

    try:
        code = cli.main(["intent", "reopen", "--help"])
    except SystemExit as stop:
        code = stop.code
    assert code == 0
    out = capsys.readouterr().out
    assert "--to" in out and "--reason" in out, "iaso intent reopen is not a command yet"


@pytest.mark.sr("SR-591")
def test_591_ex1_clarify_stage_refuses_a_redirect_into_a_source_file(repo: Path) -> None:
    from iaso.hosts.claude_code import pretool

    _at(repo, "clarify")
    got = pretool.decide(repo, "s1", "Bash", {"command": "echo x > src/iaso/x.py"})
    assert "clarify" in _denied(got)
    got = pretool.decide(repo, "s1", "Bash", {"command": "sed -i s/a/b/ tests/t.py"})
    assert "clarify" in _denied(got)


@pytest.mark.sr("SR-591")
def test_591_frozen_files_are_made_read_only_on_stage_change(repo: Path) -> None:
    from iaso import stages

    (repo / "src").mkdir()
    code = repo / "src" / "a.py"
    code.write_text("a = 1\n", encoding="utf-8")
    _at(repo, "clarify")
    assert not code.stat().st_mode & 0o222
    stages.advance(repo, INTENT)   # plan: still frozen
    stages.advance(repo, INTENT)   # build: code unfrozen
    assert code.stat().st_mode & 0o200


@pytest.mark.sr("SR-591")
def test_591_ex2_fingerprint_reports_a_frozen_file_changed_by_other_means(repo: Path) -> None:
    from iaso import stages

    (repo / "src").mkdir()
    code = repo / "src" / "a.py"
    code.write_text("a = 1\n", encoding="utf-8")
    _at(repo, "clarify")
    code.chmod(0o644)
    code.write_text("a = 2\n", encoding="utf-8")
    assert "src/a.py" in stages.check_fingerprint(repo, INTENT)   # at turn end
    with pytest.raises(stages.FrozenChanged) as err:
        stages.advance(repo, INTENT)                              # and at a stage change
    assert "src/a.py" in str(err.value)


@pytest.mark.sr("SR-592")
def test_592_ex1_every_refusal_names_the_one_next_step_and_runs_no_model(
        repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from iaso import access
    from iaso.understand import verdict

    def no_model(*a, **k):
        raise AssertionError("a model call ran in the hook")

    monkeypatch.setattr(verdict, "cascade", no_model)
    for stage in ("clarify", "plan", "build", "done"):
        _at(repo, stage)
        for path in ("src/iaso/x.py", ".iaso/requirements/SR-001.md",
                     ".iaso/log/approval/a.json"):
            got = access.decide(path, stage)
            if not got.allowed:
                assert got.next_step and "iaso " in got.next_step
                assert got.next_step in got.message


@pytest.mark.sr("SR-592")
def test_592_no_stage_leaves_the_agent_without_an_allowed_action() -> None:
    from iaso import access

    for stage in ("clarify", "plan", "build", "done"):
        allowed = [r.name for r in access.ROWS
                   if access.decide(r.sample, stage).allowed]
        assert allowed, f"stage {stage} allows nothing"
        assert access.decide_command("iaso intent reopen --to clarify --reason x",
                                     stage).allowed


@pytest.mark.sr("SR-592")
def test_592_the_hook_decides_in_well_under_a_second(repo: Path) -> None:
    _at(repo, "plan")
    start = time.perf_counter()
    for _ in range(50):
        _edit(repo, "src/iaso/x.py")
    assert (time.perf_counter() - start) / 50 < 0.1
