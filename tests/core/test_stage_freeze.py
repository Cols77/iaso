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
@pytest.mark.parametrize("settings", ["", "source_dirs: [lib]\ntest_dirs: [spec]\n"])
def test_589_the_lock_finds_code_wherever_the_project_keeps_it(repo: Path, settings: str) -> None:
    """Benchmark numer-n, 2027-01-01: nlsolve.c at the root was written at clarify."""
    from iaso import stages

    if settings:
        (repo / ".iaso/config.yaml").write_text(settings, encoding="utf-8")
    code = ("lib/a.py", "spec/a.rb") if settings else (
        "nlsolve.c", "app/main.go", "tests/a.py", "Makefile", "web/package.json")
    _commit(repo, *code)
    for stage in ("clarify", "plan"):
        _at(repo, stage)
        for path in code:
            said = _denied(_edit(repo, path))
            assert "is frozen" in said and "access row: " in said, (path, stage)
            assert path in stages._state(repo, INTENT)["fingerprint"]
        for path in ("notes/idea.md", ".plan-INT-170-r3.md", "data.csv"):
            assert _edit(repo, path) == {}, (path, stage)
    _at(repo, "build")
    for path in code:
        assert _edit(repo, path) == {}


@pytest.mark.sr("SR-589")
def test_589_a_link_out_of_the_checkout_leaves_its_target_alone(repo: Path, tmp_path: Path) -> None:
    from iaso import stages

    outside = tmp_path / "shared.c"
    outside.write_text("int a;\n", encoding="utf-8")
    (repo / "shared.c").symlink_to(outside)
    _at(repo, "clarify")
    assert outside.stat().st_mode & 0o200
    outside.write_text("int b;\n", encoding="utf-8")     # not the loop's file, so no change of it
    assert stages.check_fingerprint(repo, INTENT) == []
    (repo / "shared.c").unlink()
    (repo / "shared.c").symlink_to(tmp_path / "other.c")
    assert stages.check_fingerprint(repo, INTENT) == ["shared.c"]


@pytest.mark.sr("SR-706")
def test_706_where_the_lock_only_warns_a_build_file_brings_a_hint(repo: Path) -> None:
    from core.test_levels import machine

    from iaso import levels

    _commit(repo, "Makefile")
    machine("guard.stage: warn")
    levels.forget()
    _at(repo, "clarify")
    got = _edit(repo, "Makefile")
    assert not _denied(got) and "Makefile is locked at this stage" in str(got)
    assert (repo / "Makefile").stat().st_mode & 0o200


@pytest.mark.sr("SR-589")
def test_589_ex2_build_stage_refuses_record_edits_but_allows_code(repo: Path) -> None:
    _at(repo, "build")
    assert _denied(_edit(repo, ".iaso/requirements/SR-001.md"))
    assert _edit(repo, "src/iaso/x.py") == {}


@pytest.mark.sr("SR-589")
def test_589_proven_freezes_both(repo: Path) -> None:
    _at(repo, "proven")
    assert _denied(_edit(repo, "src/iaso/x.py"))
    assert _denied(_edit(repo, ".iaso/requirements/SR-001.md"))


@pytest.mark.sr("SR-589")
def test_589_ex3_an_open_judge_question_never_holds_an_unfrozen_edit(repo: Path) -> None:
    from iaso import questionedit

    _at(repo, "build")
    questionedit.mark_judging(repo, "SR-001")
    assert _edit(repo, "src/iaso/x.py") == {}   # the hold of SR-378/SR-541 is removed
    # blocks_edit stays importable (SR-540, owner 2026-12-14); no hook calls it (test_540_...)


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


def _commit(repo: Path, *paths: str) -> None:
    import subprocess

    for rel in paths:
        (repo / rel).parent.mkdir(parents=True, exist_ok=True)
        (repo / rel).write_text(f"{rel}\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", *paths], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", "files"], check=True)


@pytest.mark.sr("SR-590")
def test_590_ex1_reopen_unfreezes_the_records_and_takes_the_new_fingerprint(
        repo: Path) -> None:
    import json

    from iaso import stages

    _commit(repo, ".iaso/requirements/SR-001.md", "src/a.py")
    record, code = repo / ".iaso/requirements/SR-001.md", repo / "src/a.py"
    _at(repo, "build")
    assert not record.stat().st_mode & 0o222                 # records frozen at build
    stages.reopen(repo, INTENT, to="clarify", reason="SR-001 wording is wrong")
    assert record.stat().st_mode & 0o200, "the records stay read-only after the reopen"
    assert not code.stat().st_mode & 0o222                   # clarify freezes the code again
    state = json.loads(stages._file(repo, INTENT).read_text(encoding="utf-8"))
    assert state["reopened"]["reason"] == "SR-001 wording is wrong"
    assert "src/a.py" in (state.get("fingerprint") or {}), "the reopen lost the fingerprint"


@pytest.mark.sr("SR-590")
def test_590_ex1_reopen_asks_the_owner_through_the_question_store(repo: Path) -> None:
    from iaso import questions, stages

    _at(repo, "build")
    got = stages.reopen(repo, INTENT, to="clarify", reason="SR-001 wording is wrong",
                        session="s1")
    from iaso.api import open_core
    from iaso.understand import judge

    asked = questions.for_session(repo, "s1")
    assert [q["key"].split("#")[0] for q in asked] == [judge.question_key(t) for t in got.questions]
    assert INTENT in questions.ids(asked[0])
    # review 2026-12-22: asked like the judge's own, so it can be answered and closed
    [mine] = judge.unanswered(open_core(repo), "s1")
    assert mine["options"] and mine["key"] == asked[0]["key"]


@pytest.mark.sr("SR-591")
def test_591_ex2_reopen_reports_frozen_files_changed_by_other_means(repo: Path) -> None:
    from iaso import stages

    _commit(repo, ".iaso/requirements/SR-001.md")
    record = repo / ".iaso/requirements/SR-001.md"
    _at(repo, "build")
    record.chmod(0o644)
    record.write_text("changed\n", encoding="utf-8")
    got = stages.reopen(repo, INTENT, to="clarify", reason="x")   # the way back never stalls
    assert stages.current(repo, INTENT) == "clarify"
    assert ".iaso/requirements/SR-001.md" in got.changed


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


@pytest.mark.sr("SR-591")
@pytest.mark.sr("SR-592")
def test_591_the_loops_working_files_are_never_frozen(repo: Path) -> None:
    from iaso import stages

    _commit(repo, ".iaso/studies/tracked.md")
    plan, study = repo / ".plan-INT-170-r2.md", repo / ".iaso/studies/who-may-write.md"
    plan.write_text("plan\n", encoding="utf-8")      # untracked, not ignored
    study.write_text("study\n", encoding="utf-8")
    _at(repo, "clarify")
    stages.advance(repo, INTENT)
    stages.advance(repo, INTENT)                     # build: records frozen, studies not
    for path in (study, repo / ".iaso/studies/tracked.md"):
        assert path.stat().st_mode & 0o200, f"{path.name} frozen at build: study propose stalls"
    stages.reopen(repo, INTENT, to="plan", reason="revise the plan")
    assert plan.stat().st_mode & 0o200, "the plan file frozen after a reopen to plan: a stall"
    fingerprint = stages._state(repo, INTENT).get("fingerprint") or {}
    assert ".plan-INT-170-r2.md" not in fingerprint


@pytest.mark.sr("SR-592")
def test_592_the_loops_working_files_have_a_row_writable_at_every_stage() -> None:
    from iaso import access

    for path in (".plan-INT-170-r2.md", ".brief-INT-170-r2.md", ".review-plan-INT-170-r2.txt",
                 ".iaso/studies/who-may-write.md", ".iaso/concepts/pane.md"):
        assert access.row_for(path).owner == "loop", path
        for stage in ("clarify", "plan", "build", "proven"):
            assert access.decide(path, stage).allowed, (path, stage)


@pytest.mark.sr("SR-592")
def test_592_ex1_every_refusal_names_the_one_next_step_and_runs_no_model(
        repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from iaso import access
    from iaso.understand import verdict

    def no_model(*a, **k):
        raise AssertionError("a model call ran in the hook")

    monkeypatch.setattr(verdict, "cascade", no_model)
    for stage in ("clarify", "plan", "build", "proven"):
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

    for stage in ("clarify", "plan", "build", "proven"):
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


@pytest.mark.sr("SR-591")
def test_591_a_merge_of_main_at_clarify_is_reported_once(repo: Path) -> None:
    """Review 2026-12-22: frozen files changed at clarify (a merge of main, a rewritten lock
    file) are reported once, then the fingerprint is taken again: never a dead end."""
    import subprocess

    from iaso import stages

    _commit(repo, "src/a.py")
    _at(repo, "clarify")
    (repo / "src/a.py").chmod(0o644)
    (repo / "src/a.py").write_text("from main\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "commit", "-qam", "main moved"], check=True)
    with pytest.raises(stages.FrozenChanged, match="src/a.py"):
        stages.advance(repo, INTENT)
    assert stages.check_fingerprint(repo, INTENT) == []
    assert stages.advance(repo, INTENT) == "plan"


@pytest.mark.sr("SR-589")
def test_589_a_second_loop_in_the_work_copy_is_not_named_after_the_first(repo: Path) -> None:
    from iaso import stages

    _at(repo, "build")
    stages.set_stage(repo, "", "clarify")          # the next loop opens, its intent not named
    assert stages.current(repo, "INT-171") == "clarify"
    assert stages.advance(repo, "INT-171") == "plan"
    assert stages.current(repo, "INT-171") == "plan"


@pytest.mark.sr("SR-591")
def test_591_a_cd_moves_where_a_shell_write_lands(repo: Path) -> None:
    from iaso.hosts.claude_code import pretool

    record = ".iaso/requirements/SR-001.md"
    assert pretool.shell_targets(repo, f"cd /tmp/elsewhere && rm {record}") == [""]
    assert pretool.shell_targets(repo, f"rm {record}") == [record]
    assert pretool.shell_targets(repo, "cd src && echo x > ../tests/t.py") == ["tests/t.py"]


@pytest.mark.sr("SR-591")
def test_591_the_evaluators_report_is_iasos_own_write(repo: Path) -> None:
    from iaso import stages
    from iaso.evaluate import proofcheck

    _at(repo, "proven")
    folder = repo / ".iaso" / "proofs"
    proofcheck._report(folder, "20261222T000000", proofcheck.Verdict(
        "SR-001", "verified", "seen", folder / "x.md", "checked"))
    assert stages.check_fingerprint(repo, INTENT) == [], "its report reads as changed"
