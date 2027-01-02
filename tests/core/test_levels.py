"""The levels of iaso's checks (``iaso.levels``): block, warn or off, from this machine's file and
from the loop's own; and the tool-call guard that reads them."""

from __future__ import annotations

import io
import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from conftest import git
from core.test_stage_wiring import (  # noqa: F401
    DIGEST,
    QUESTION,
    _judge_question,
    _low,
    _run,
    loop,
)

from iaso import cli, levels, stages
from iaso.api import open_core
from iaso.hosts.claude_code import pretool
from iaso.understand import gate


@pytest.fixture(autouse=True)
def clean(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(levels, "SESSION", "")
    levels.forget()


def machine(*lines: str) -> None:
    path = levels.machine_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def call(root: Path, tool: str, **tool_input: object) -> tuple[str, str]:
    """(the refusal, what the agent is told with a call that goes on)"""
    out = pretool.decide(root, "s1", tool, tool_input, {"cwd": str(root)}).get(
        "hookSpecificOutput", {})
    return out.get("permissionDecisionReason", ""), out.get("additionalContext", "")


def cmd_drop(root: Path) -> int:
    return _run(root, "drop", "--intent", "INT-001")


def edit(root: Path, rel: str) -> tuple[str, str]:
    return call(root, "Edit", file_path=str(root / rel))


# ---- the settings ------------------------------------------------------------------------------


def test_without_a_file_every_check_blocks(repo: Path) -> None:
    assert {levels.level(n, repo) for n in levels.CHECKS} == {"block"}
    assert levels.stop("guard.main", "no", repo) == "no" and levels.hints(repo) == []


def test_a_name_beats_its_family_which_beats_the_preset(repo: Path) -> None:
    machine("preset: trial", "guard.*: off   # quiet", "guard.main: block")
    assert levels.level("guard.main", repo) == "block"
    assert levels.level("guard.stage", repo) == "off"
    machine("preset: trial")
    assert levels.level("guard.stage", repo) == "warn"


def test_a_loop_beats_the_machine_but_not_on_what_is_the_owners(
        loop: Path, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    repo = loop
    monkeypatch.setattr(levels, "SESSION", "s1")
    machine("guard.stage: block", "guard.main: warn")
    levels.set_loop(repo, ["trial", "guard.main=off"], models="claude-opus-5-6")
    assert levels.level("guard.stage", repo) == "warn" and levels.off("guard.main", repo)
    assert levels.level("guard.owner-words", repo) == "block"   # the preset does not reach it
    for name in ("guard.owner-words=off", "merge.*=warn"):
        with pytest.raises(ValueError):
            levels.set_loop(repo, [name])
    machine("guard.stage: block", "merge.tests: warn")
    levels.set_loop(repo, ["merge.tests=block"])        # a stricter one counts
    assert levels.level("merge.tests", repo) == "block"
    with pytest.raises(ValueError):
        levels.set_loop(repo, ["merge.tests=off"])
    path, held = levels._open_loop(repo)
    path.write_text(json.dumps({**held, "levels": {"guard.stage": "blok"}}), encoding="utf-8")
    machine("preset: trial")
    assert levels.level("guard.stage", repo) == "block"     # unreadable: nothing is relaxed
    monkeypatch.setattr(levels, "SESSION", "s2")
    assert levels.level("guard.stage", repo) == "warn"      # another session: the machine's


def test_a_loop_opened_in_main_leaves_mains_edit_guards_alone(
        repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from iaso.understand import cmd_intent

    assert cli.main(["levels", "set", "trial", "--root", str(repo)]) == 2   # no loop, no levels
    cmd_intent.open_loop(repo, "s1", DIGEST)
    monkeypatch.setattr(levels, "SESSION", "s1")
    levels.set_loop(repo, ["off"])
    assert levels.level("guard.main", repo) == "block" and levels.off("gate.critic", repo)
    for other in ("s2", ""):
        monkeypatch.setattr(levels, "SESSION", other)
        assert levels.level("gate.critic", repo) == "block"


def test_the_levels_go_with_a_loop_taken_into_a_work_copy(
        repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from iaso.understand import cmd_intent

    cmd_intent.open_loop(repo, "s1", DIGEST)
    monkeypatch.setattr(levels, "SESSION", "s1")
    levels.set_loop(repo, ["guard.stage=off"])
    copy = tmp_path / "copy"
    git(repo, "worktree", "add", "-q", "-b", "copy", str(copy))
    assert _run(copy, "adopt") == 0
    assert levels.off("guard.stage", copy) and levels.level("gate.critic", repo) == "block"


@pytest.mark.parametrize("line", ["guard.stage: of", "gaurd.stage: off", "warn", "preset: all"])
def test_a_line_it_cannot_read_relaxes_nothing_and_is_named(
        repo: Path, line: str, capsys: pytest.CaptureFixture[str]) -> None:
    machine("guard.main: off", line)
    assert levels.level("guard.main", repo) == "block"
    assert cli.main(["levels", "--root", str(repo)]) == 2 and line in capsys.readouterr().err
    assert line in levels.stop("guard.main", "iaso: not here", repo)


# ---- hints and what is counted -----------------------------------------------------------------


def test_a_hint_is_said_once_a_session_and_each_stop_is_counted(
        repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    machine("preset: trial")
    monkeypatch.setattr(levels, "SESSION", "s1")
    for _ in range(2):
        assert levels.stop("guard.main", "iaso: not here", repo) == ""
    assert levels.hints(repo) == [
        "iaso: only a hint, nothing was stopped (guard.main): not here"]
    levels.stop("guard.main", "iaso: not here", repo)
    assert levels.hints(repo) == []
    for n in range(9):
        levels.stop("guard.stage", f"file {n} is locked. " + "Then " + "more " * 90 + "end.", repo)
    said = levels.hints(repo)
    assert len(said) == levels.HINTS_A_CALL + 1 and said[0].endswith("file 0 is locked.")
    assert said[-1] == "iaso: 6 more hint(s) not shown, from: guard.stage"
    machine("preset: off")
    assert levels.stop("guard.main", "iaso: not here", repo) == "" and levels.hints(repo) == []
    assert levels.counts(repo)["guard.main"] == {"warn": 3, "different": 1}
    assert cli.main(["levels", "--json", "--root", str(repo)]) == 0
    rows = {r["check"]: r for r in json.loads(capsys.readouterr().out)}
    assert rows["guard.stage"]["caught"] == {"warn": 9, "different": 9}


def test_the_silent_level_counts_and_says_nothing(repo: Path) -> None:
    machine("*: silent", "snapshot: on")
    (repo / "new.txt").write_text("new\n", encoding="utf-8")
    assert levels.stop("guard.main", "not here", repo, about="main") == ""
    assert levels.hints(repo) == [] and not levels.off("guard.main", repo)
    (row,) = map(json.loads, levels.journal(repo).read_text(encoding="utf-8").splitlines())
    assert (row["level"], row["about"], row["why"]) == ("silent", "main", "not here")
    commit, tree = row["files"].split()     # the exact files of that moment, untracked ones too
    assert commit == git(repo, "rev-parse", "HEAD").strip()
    assert git(repo, "show", f"{tree}:new.txt") == "new\n"
    assert git(repo, "diff", "--cached", "--name-only") == ""


def test_every_work_copy_counts_in_one_journal_git_never_sees(repo: Path, tmp_path: Path) -> None:
    from iaso.understand import cmd_intent

    copy = tmp_path / "copy"
    git(repo, "worktree", "add", "-q", "-b", "copy", str(copy))
    levels.stop("guard.main", "no", copy)
    assert levels.counts(repo) == levels.counts(copy) == {"guard.main": {"block": 1,
                                                                        "different": 1}}
    assert git(copy, "status", "--porcelain") == ""
    cmd_intent.open_loop(copy, "s1", DIGEST)
    levels.set_loop(copy, ["guard.stage=off"])
    assert levels.off("guard.stage", copy)
    assert levels.level("guard.stage", repo) == "block"     # one copy's loop, not the others'


def test_the_command_gives_the_loop_its_levels(
        loop: Path, capsys: pytest.CaptureFixture[str]) -> None:  # noqa: F811
    repo = loop
    stages.set_stage(repo, "INT-001", "clarify")
    stages.advance(repo, "INT-001")
    assert cli.main(["levels", "set", "guard.stage=warn", "--models", "claude-opus-5-6",
                     "--root", str(repo)]) == 0
    assert "warn   guard.stage" in capsys.readouterr().out
    levels.stop("guard.stage", "x", repo)
    assert "claude-opus-5-6" in levels.journal(repo).read_text(encoding="utf-8")
    assert cli.main(["levels", "set", "merge.*=off", "--root", str(repo)]) == 2
    assert cli.main(["levels", "set", "--root", str(repo)]) == 0
    assert levels.level("guard.stage", repo) == "block"


# ---- the tool-call guard -----------------------------------------------------------------------


def test_the_machines_file_is_refused_to_the_agent_at_every_level(repo: Path) -> None:
    machine("preset: off")
    path = str(levels.machine_file())
    assert call(repo, "Write", file_path=path)[0]
    for command in (f"echo 'preset: off' > {path}", "cd ~/.config/iaso && rm levels",
                    "cd ~/.config && echo 'preset: off' > iaso/levels",
                    "cp /tmp/levels ~/.config/iaso/", "mv x ~/.config/iaso && ls"):
        assert call(repo, "Bash", command=command)[0], command
    assert not call(repo, "Bash", command="cat src/iaso/levels.py ~/.config/x")[0]


def test_a_command_that_only_reads_the_machines_file_goes_through(repo: Path) -> None:
    machine("preset: full")
    path = "~/.config/iaso/levels"
    for command in (f"cat {path}", f"head -n 5 {path}", "cat C:/Users/me/.config/iaso/levels",
                    f"cat {levels.machine_file().as_posix()}", f"cat {path} 2>/dev/null",
                    "ls -l $HOME/.config/iaso/levels\n"):
        assert not call(repo, "Bash", command=command)[0], command
    for command in (f"cat x > {path}", f"cat {path} > x; mv x {path}", f"sed -i d {path}",
                    f"cp x {path}", f"mv {path} x", f"rm {path}", f"tee {path}",
                    f"python3 -c 'open(\"{path}\", \"w\")'", f"python3 x.py {path}",
                    f"cat {path}; rm $_", f"cat {path} && rm {path}", f"cat {path} | sh",
                    f"cat $(rm {path})", f"rm \\\ncat {path}", f"cat\nrm {path}"):
        assert "to read it, use iaso levels" in call(repo, "Bash", command=command)[0], command


@pytest.mark.main_guard
def test_a_hint_never_says_refused_and_keeps_what_the_user_must_be_told(
        repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    machine("preset: trial")
    monkeypatch.setattr(levels, "SESSION", "s1")
    levels.stop("guard.records", "iaso: refused: a record changed by hand.", repo)
    (said,) = levels.hints(repo)
    assert said.endswith("(guard.records): a record changed by hand.")
    refused, told = edit(repo, "src/x.py")
    assert not refused and "refused" not in told
    assert "tell the user that the change is not in main yet" in told


def test_the_hint_on_the_owners_files_says_why_without_the_refusals_notes(repo: Path) -> None:
    assert "access row: log" in call(repo, "Bash", command="ls .iaso/log")[0]
    machine("preset: trial")
    refused, told = call(repo, "Bash", command="ls .iaso/log")
    assert not refused and "the agent never runs one" in told
    assert "access row" not in told and "Next:" not in told


def test_each_refusal_becomes_a_hint_and_the_next_check_still_looks(repo: Path) -> None:
    stages.set_stage(repo, "INT-001", "clarify")
    stages.advance(repo, "INT-001")
    gate.close(repo, "s1", "sha256:1", "your request is being checked")
    assert edit(repo, "src/x.py")[0]
    machine("guard.stage: warn")
    assert "on hold" in edit(repo, "src/x.py")[0]       # the check after it still refuses
    machine("preset: trial")
    refused, told = edit(repo, "src/x.py")
    assert not refused and "guard.stage" in told and "guard.request-check" in told
    assert "do not build" not in told
    assert edit(repo, "src/x.py") == ("", "")           # once a session
    assert call(repo, "Bash", command="touch .iaso/requirements/SR-001.md")[1]
    machine("preset: off")
    assert call(repo, "Bash", command="touch .iaso/requirements/SR-002.md") == ("", "")


def test_what_iaso_cannot_work_without_still_refuses(repo: Path) -> None:
    machine("preset: off")
    option = {"label": "a", "description": "b"}
    twice = [{"question": "Which?", "options": [option]}] * 2
    assert call(repo, "AskUserQuestion", questions=twice)[0]
    assert not call(repo, "AskUserQuestion", questions=[
        {"question": "Which?", "options": [{"label": "a"}]}])[0]


def test_the_owners_message_is_read_at_every_level(
        repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from iaso.understand import loops

    monkeypatch.setattr(loops, "take_inbox", lambda root, session: [{"text": "use blue"}])
    assert "use blue" in call(repo, "Read", file_path="a")[0]
    machine("preset: trial")
    refused, told = call(repo, "Read", file_path="a")
    assert not refused and "use blue" in told
    assert levels.counts(repo)["guard.message"] == {"block": 1, "warn": 1, "different": 1}
    machine("preset: off")
    refused, told = call(repo, "Read", file_path="a")
    assert not refused and "use blue" in told


@pytest.mark.skipif(sys.platform == "win32", reason="needs sh")
def test_the_shell_half_of_the_edit_hold_lets_a_warned_edit_go_on(repo: Path) -> None:
    script = Path(pretool.__file__).parent / "templates" / "gate.sh"

    def run() -> str:
        gate.close(repo, "s1", "sha256:1", "your request is being checked")
        return subprocess.run(
            ["sh", str(script)], capture_output=True, text=True, check=True,
            env={"IASO_ROOT": str(repo)},
            input=json.dumps({"tool_name": "Edit", "session_id": "s1",
                              "tool_input": {"file_path": "src/x.py"}})).stdout
    assert "deny" in run()
    machine("guard.request-check: warn")
    assert run() == "" and gate.is_closed(repo, "s1")   # iaso still checks the request


# ---- the loop's gates --------------------------------------------------------------------------


def _closed(root: Path) -> list[object]:
    return list(open_core(root).log_read("events", ["intent-closed"]))


def test_a_loop_goes_on_with_hints_and_keeps_what_it_let_through(
        loop: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:  # noqa: F811
    machine("preset: trial")
    _judge_question(loop, QUESTION)
    found = tmp_path / "found.json"
    found.write_text(json.dumps([{"level": "high", "what": "no error case"}]), encoding="utf-8")
    for stage in ("clarify", "plan"):
        assert _run(loop, "gate", stage, "--intent", "INT-001", "--findings", str(found)) == 0
    out = capsys.readouterr()
    assert "only a hint from: gate.findings, gate.questions" in out.out
    assert "no error case" in out.err and QUESTION in out.err
    assert _run(loop, "done", "--intent", "INT-001") == 0
    said = capsys.readouterr().out
    assert "gate.proof" in said and "every proof shown" not in said
    assert _closed(loop) == []      # the merge check still sees work no loop proved


def test_a_loop_waits_for_no_judge_where_its_checks_are_off(
        loop: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    from iaso.understand import cmd_intent

    def asked(*_a: object, **_k: object) -> None:
        raise AssertionError("a judge was asked")

    machine("preset: trial")
    monkeypatch.setattr(cmd_intent, "_stage_judge", asked)
    monkeypatch.setattr("iaso.awareness.early.intent_conflicts", asked)
    monkeypatch.setattr("iaso.understand.critic.review", asked, raising=False)
    for stage in ("clarify", "plan"):
        assert _run(loop, "gate", stage, "--intent", "INT-001",
                    "--findings", _low(tmp_path)) == 0


def test_a_loops_turn_checks_hold_until_the_turn_that_finished_it_is_over(
        loop: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    from iaso.capture import proof
    from iaso.understand import hooks

    monkeypatch.setattr(levels, "SESSION", "s1")
    machine("preset: trial")
    levels.set_loop(loop, ["full", "gate.proof=warn", "gate.untraced=warn"])
    for stage in ("clarify", "plan"):
        assert _run(loop, "gate", stage, "--intent", "INT-001",
                    "--findings", _low(tmp_path)) == 0
    assert levels.level("turn.tests", loop) == "block"
    assert proof.not_shown(open_core(loop), ["SR-040"])
    assert _run(loop, "done", "--intent", "INT-001") == 0
    assert levels.level("turn.tests", loop) == "block"              # the same turn goes on
    assert levels.level("gate.findings", loop) == "warn"            # the loop itself is over
    hooks.on_prompt(SimpleNamespace(root=loop, session_id=levels.SESSION), None, None)
    assert levels.level("turn.tests", loop) == "warn"


@pytest.mark.sr("SR-711")
def test_a_loops_harder_level_counts_in_mains_checkout_too(
        repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from iaso.understand import cmd_intent

    machine("preset: trial")
    cmd_intent.open_loop(repo, "s1", DIGEST)
    monkeypatch.setattr(levels, "SESSION", "s1")
    names = ("guard.main", "guard.stage", "guard.owner-words", "merge.tests")
    assert {levels.level(n, repo) for n in names} == {"warn"}
    levels.set_loop(repo, ["full"])
    assert {levels.level(n, repo) for n in names} == {"block"}
    levels.forget()
    with levels.merging("another"):     # a branch that is not this loop's work: the machine's
        assert levels.level("merge.tests", repo) == "warn"
    monkeypatch.setattr(levels, "SESSION", "s2")
    assert levels.level("guard.main", repo) == "warn"
    machine("preset: full")
    monkeypatch.setattr(levels, "SESSION", "s1")
    levels.set_loop(repo, ["trial"])
    assert levels.level("guard.main", repo) == "block"              # never the softer one


@pytest.mark.parametrize("end", ["done", "landed", "dropped"])
def test_a_loops_levels_end_with_it(loop: Path, tmp_path: Path, end: str) -> None:  # noqa: F811
    levels.set_loop(loop, ["trial"])
    for stage in ("clarify", "plan"):
        assert _run(loop, "gate", stage, "--intent", "INT-001",
                    "--findings", _low(tmp_path)) == 0
    assert levels.level("gate.proof", loop) == "warn"
    if end == "done":
        assert _run(loop, "done", "--intent", "INT-001") == 0
    elif end == "landed":       # by another session, as landings are
        with pytest.MonkeyPatch.context() as other:
            other.setattr(levels, "SESSION", "s2")
            other.setattr(levels, "LOOP_SESSION", "")
            stages.close(loop)
    else:
        assert cmd_drop(loop) == 0
    assert {levels.level(n, loop) for n in levels.CHECKS} == {"block"}


@pytest.mark.parametrize(("line", "runs"), [
    ("# none", True), ("merge.tests: warn", False), ("merge.tests: off", False),
    ("preset: trial", False)])
def test_a_push_runs_the_whole_suite_only_where_missing_tests_hold_it(
        repo: Path, monkeypatch: pytest.MonkeyPatch, line: str, runs: bool) -> None:

    from iaso.boundary import cli as boundary

    ran: list[bool] = []

    def report(*_a: object, run_full: bool, **_k: object) -> SimpleNamespace:
        ran.append(run_full)
        return SimpleNamespace(full_run={}, exit=0)

    machine(line)
    monkeypatch.setattr(boundary, "_print_report", report)
    tip = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo, capture_output=True, text=True,
                         check=True).stdout.strip()
    monkeypatch.setattr(sys, "stdin", io.StringIO(f"HEAD {tip} refs/heads/work {tip}\n"))
    assert boundary._check_push(open_core(repo), True) == 0
    assert ran == [runs]
