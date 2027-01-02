"""SR-302: a session takes over an open intent loop of another session or checkout."""

from __future__ import annotations

import io
import json
from collections.abc import Callable
from pathlib import Path

import pytest
from conftest import git

from iaso import stages
from iaso.hosts.claude_code import pretool
from iaso.understand import cmd_intent, files, gate
from understand.test_read_job import int_text

pytestmark = pytest.mark.sr("SR-302")

OLD, NEW = "sa", "sb"
DIGEST = "sha256:" + "b" * 64


def _adopt(repo: Path, *argv: str) -> int:
    return cmd_intent.run("intent", ["adopt", *argv, "--root", str(repo), "--session", NEW])


def _opened(repo: Path) -> Path:
    path = cmd_intent.open_loop(repo, OLD, DIGEST)
    data = files.read_json(path)
    data["intent"] = "INT-001"
    data["stages"]["clarify"] = {"state": "passed"}
    files.write_json_atomic(path, data)
    gate.close(repo, OLD, DIGEST, "your request is being checked")
    return path


def test_ex1_the_stages_carry_over_and_the_old_copy_says_handed_over(
        repo: Path, capsys: pytest.CaptureFixture) -> None:
    old = _opened(repo)
    assert _adopt(repo) == 0
    mine = files.read_json(cmd_intent.loop_path(repo, NEW, DIGEST))
    assert mine["intent"] == "INT-001" and mine["stages"]["clarify"]["state"] == "passed"
    assert mine["stages"]["plan"] == {"state": "open"}
    assert files.read_json(old)["handed_to"]["session"] == NEW
    assert not gate.is_closed(repo, OLD)
    capsys.readouterr()
    assert cmd_intent.run("intent", ["status", "--root", str(repo), "--session", OLD]) == 0
    assert "no intent loop is open" in capsys.readouterr().out


def test_ex2_a_worktree_takes_over_a_loop_opened_in_the_main_checkout(
        repo: Path, tmp_path: Path) -> None:
    old = _opened(repo)
    wt = tmp_path / "wt"
    git(repo, "worktree", "add", "-q", "-b", "impl/x", str(wt))
    assert _adopt(wt) == 0
    assert files.read_json(cmd_intent.loop_path(wt, NEW, DIGEST))["intent"] == "INT-001"
    assert files.read_json(old)["handed_to"]["session"] == NEW


def test_ex3_nothing_matches_says_so_and_changes_nothing(
        repo: Path, capsys: pytest.CaptureFixture) -> None:
    old = _opened(repo)
    before = old.read_text(encoding="utf-8")
    assert _adopt(repo, "--intent", "INT-999") == 1
    assert "nothing taken over" in capsys.readouterr().err
    assert old.read_text(encoding="utf-8") == before
    assert not cmd_intent.loop_path(repo, NEW, DIGEST).exists()


def test_ex3_two_open_loops_and_no_choice_takes_over_neither(
        repo: Path, capsys: pytest.CaptureFixture) -> None:
    """SR-302 EX-3: two sessions run loops; a take-over naming neither changes nothing."""
    old = _opened(repo)
    other = cmd_intent.open_loop(repo, "sc", "sha256:" + "c" * 64)
    before = {p: p.read_text(encoding="utf-8") for p in (old, other)}
    assert _adopt(repo) == 1
    assert "more than one open loop" in capsys.readouterr().err
    assert {p: p.read_text(encoding="utf-8") for p in (old, other)} == before
    assert gate.is_closed(repo, OLD)
    assert _adopt(repo, "--from-session", OLD) == 0


def test_ex1_tasks_and_progress_fields_carry_over_verbatim(repo: Path) -> None:
    old = _opened(repo)
    data = files.read_json(old)
    data.update({"tasks": [{"id": "T1", "state": "done"}], "progress": {"done": 1}})
    files.write_json_atomic(old, data)
    assert _adopt(repo) == 0
    mine = files.read_json(cmd_intent.loop_path(repo, NEW, DIGEST))
    assert mine["tasks"] == data["tasks"] and mine["progress"] == data["progress"]


def test_a_worktree_gate_names_the_loop_left_in_main_and_adopt_takes_an_unclaimed_one(
        repo: Path, tmp_path: Path, write_record: Callable[..., Path]) -> None:
    """A loop opened in main's checkout holds no intent yet: the worktree's gate says where it
    is and how to take it, adopt matches it by the intent, and the owner's answers follow."""
    old = cmd_intent.open_loop(repo, OLD, DIGEST)
    wt = tmp_path / "wt"
    git(repo, "worktree", "add", "-q", "-b", "impl/x", str(wt))
    with pytest.raises(LookupError, match="intent adopt --intent INT-001"):
        cmd_intent._find(wt, NEW, "INT-001")
    from iaso.api import open_core

    write_record(wt, int_text(1))
    open_core(repo).log_append("events", "question-answer", {"session": OLD, "question": "q?"})
    assert _adopt(wt, "--intent", "INT-001") == 0
    assert files.read_json(cmd_intent.loop_path(wt, NEW, DIGEST))["intent"] == "INT-001"
    assert files.read_json(old)["handed_to"]["session"] == NEW
    answers = [e.payload["session"] for e in open_core(wt).events()
               if e.kind == "question-answer"]
    assert answers == [OLD]   # read through the other checkouts, never copied under the new session


def test_a_take_over_under_an_id_no_record_has_changes_nothing(
        repo: Path, capsys: pytest.CaptureFixture) -> None:
    """Live, 2027-01-01: the agent guessed INT-001 before its capture made INT-002, and no gate
    ran again."""
    old = cmd_intent.open_loop(repo, OLD, DIGEST)
    before = old.read_text(encoding="utf-8")
    assert _adopt(repo, "--intent", "INT-001") == 1
    assert "no record INT-001" in capsys.readouterr().err
    assert old.read_text(encoding="utf-8") == before
    assert _adopt(repo) == 0


def test_a_loop_on_an_id_no_record_has_goes_on_with_the_captured_intent(
        repo: Path, write_record: Callable[..., Path]) -> None:
    _opened(repo)     # on INT-001, which no record has
    write_record(repo, int_text(2))
    assert cmd_intent._find(repo, OLD, "INT-002")[1]["intent"] == "INT-002"
    write_record(repo, int_text(1))      # a real one: it stays the loop's
    with pytest.raises(LookupError, match="this session's loop is on INT-001"):
        cmd_intent._find(repo, OLD, "INT-002")


@pytest.mark.sr("SR-291")
def test_sr291_ex10_main_copy_keeps_step_with_the_worktree_once_it_is_gone(
        repo: Path, tmp_path: Path) -> None:
    """SR-291 EX-10 (report-abdf42aa): the loop goes on to build in the worktree it was
    handed to; when that worktree is gone the band shows main's copy, which must carry
    the step the loop reached, not its stale pre-handover clarify."""
    old = _opened(repo)
    wt = tmp_path / "wt"
    git(repo, "worktree", "add", "-q", "-b", "impl/y", str(wt))
    assert _adopt(wt) == 0
    mine_path = cmd_intent.loop_path(wt, NEW, DIGEST)
    mine = files.read_json(mine_path)
    mine["stages"]["plan"] = {"state": "passed"}
    mine["tasks"] = {"label": "building", "done": 1, "total": 3}
    cmd_intent.save(mine_path, mine)
    git(repo, "worktree", "remove", "--force", str(wt))
    main_copy = files.read_json(old)
    assert main_copy["step"] == "build"
    assert main_copy["tasks"]["label"] == "building"
    assert main_copy["handed_to"]["session"] == NEW


@pytest.mark.sr("SR-589")
def test_the_stage_goes_with_a_loop_adopted_from_main(repo: Path, tmp_path: Path) -> None:
    """Review 2026-12-22: a loop opened in main (no stage there) and adopted into a work copy
    is frozen there at its stage; main keeps no stage."""
    from iaso import stages

    _opened(repo)                                   # clarify passed: the loop is at plan
    wt = tmp_path / "wt"
    git(repo, "worktree", "add", "-q", "-b", "impl/y", str(wt))
    assert _adopt(wt) == 0
    assert stages.current(wt, "INT-001") == "plan"
    assert stages.active(repo) is None, "main got a stage"


def _in_a_sibling(repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                  running: dict | None) -> tuple[Path, Path, Path]:
    """A loop of session ``OLD`` in one work copy, another work copy to take it over from."""
    wt, taker = tmp_path / "wt", tmp_path / "taker"
    git(repo, "worktree", "add", "-q", "-b", "impl/x", str(wt))
    git(repo, "worktree", "add", "-q", "-b", "impl/y", str(taker))
    monkeypatch.setattr("iaso.understand.loops.claude_sessions", lambda: running)
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "claude"))
    transcript = tmp_path / "claude" / "projects" / "p" / f"{OLD}.jsonl"
    transcript.parent.mkdir(parents=True)
    transcript.write_text("", encoding="utf-8")
    return _opened(wt), wt, taker


def test_a_loop_of_a_killed_session_in_another_work_copy_is_taken_over(
        repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    old, wt, taker = _in_a_sibling(repo, tmp_path, monkeypatch, {})
    assert _adopt(taker) == 0
    assert files.read_json(cmd_intent.loop_path(taker, NEW, DIGEST))["intent"] == "INT-001"
    assert files.read_json(old)["handed_to"]["session"] == NEW
    assert not gate.is_closed(wt, OLD)


def test_a_loop_of_an_ended_session_in_another_work_copy_is_taken_over(
        repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The SessionEnd marker tells it ended, whatever the host can say."""
    old, _wt, _taker = _in_a_sibling(repo, tmp_path, monkeypatch, None)
    (old.parent.parent / "ended.json").write_text("{}", encoding="utf-8")
    assert _adopt(repo) == 0
    assert files.read_json(old)["handed_to"]["session"] == NEW


@pytest.mark.parametrize(("running", "said"), [
    ({OLD: {"status": "idle", "cwd": ""}}, f"running session {OLD} holds it"),
    (None, f"can't tell whether session {OLD}")])
def test_a_loop_in_another_work_copy_stays_with_a_session_not_known_to_be_gone(
        repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture, running: dict | None, said: str) -> None:
    old, wt, taker = _in_a_sibling(repo, tmp_path, monkeypatch, running)
    before = old.read_text(encoding="utf-8")
    assert _adopt(taker) == 1
    err = capsys.readouterr().err
    assert said in err and str(wt) in err and "nothing taken over" in err
    assert old.read_text(encoding="utf-8") == before
    assert gate.is_closed(wt, OLD)
    assert not cmd_intent.loop_path(taker, NEW, DIGEST).exists()


def test_ex6_a_takeover_before_the_clarify_gate_passed_leaves_code_locked(
        repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """SR-302 EX-6: taking a loop over is no way around its gates: the hold on the old session
    is lifted, and the new one's work copy is locked as the loop's own stage locks it."""
    from iaso import stages

    old, _wt, taker = _in_a_sibling(repo, tmp_path, monkeypatch, {})
    data = files.read_json(old)
    data["stages"]["clarify"] = {"state": "open"}
    files.write_json_atomic(old, data)
    assert not stages.frozen(taker, "src/pkg/mod.py")
    assert _adopt(taker) == 0
    mine = files.read_json(cmd_intent.loop_path(taker, NEW, DIGEST))
    assert mine["stages"]["clarify"] == {"state": "open"}
    assert stages.frozen(taker, "src/pkg/mod.py") and stages.frozen(taker, "tests/test_mod.py")


def _hook(at: Path, tool: str, **tool_input: str) -> str:
    """What the edit hook tells the agent of session OLD before a call made in ``at``."""
    out = io.StringIO()
    pretool.main(root=at, stdout=out, stdin=io.StringIO(json.dumps({
        "session_id": OLD, "cwd": str(at), "tool_name": tool, "tool_input": tool_input})))
    said = json.loads(out.getvalue() or "{}").get("hookSpecificOutput", {})
    return said.get("permissionDecisionReason") or said.get("additionalContext") or ""


def _status(at: Path, capsys: pytest.CaptureFixture) -> str:
    capsys.readouterr()
    assert cmd_intent.run("intent", ["status", "--root", str(at), "--session", OLD]) == 0
    return capsys.readouterr().out


def test_ex2_a_work_copy_names_the_loop_its_session_left_in_main(
        repo: Path, tmp_path: Path, capsys: pytest.CaptureFixture) -> None:
    """Benchmark numer-t, 2027-01-01: a second request went on in the first one's work copy. It
    said that no loop was open, and the code was changed there before the clarify gate."""
    wt = tmp_path / "wt"
    git(repo, "worktree", "add", "-q", "-b", "impl/x", str(wt))
    assert "no intent loop is open" in _status(wt, capsys)
    cmd_intent.open_loop(repo, OLD, DIGEST)
    take = f"iaso intent adopt --digest {'b' * 12}"
    assert take in _status(wt, capsys) and take not in _status(repo, capsys)
    assert cmd_intent.run("intent", ["status", "--json", "--root", str(wt), "--session", OLD]) == 0
    both = capsys.readouterr()      # the lean round, 2027-01-02: it read an empty list and guessed
    assert json.loads(both.out) == [] and take in both.err
    assert take in _hook(repo, "Bash", command=f"cd {wt} && touch src/a.py")
    assert take not in _hook(wt, "Write", file_path=str(wt / "src/a.py"), content="1")   # once
    assert cmd_intent.run("intent", ["adopt", "--digest", "b" * 12, "--root", str(wt),
                                     "--session", OLD]) == 0
    said = _status(wt, capsys)
    assert "main's checkout" not in said and "clarify open" in said
    assert stages.active(wt) == ("", "clarify")


def test_two_requests_of_one_session_keep_their_work_copies_apart(
        repo: Path, tmp_path: Path, capsys: pytest.CaptureFixture) -> None:
    wt = tmp_path / "wt"
    git(repo, "worktree", "add", "-q", "-b", "impl/x", str(wt))
    cmd_intent.open_loop(wt, OLD, "sha256:" + "a" * 64)
    stages.set_stage(wt, "", "clarify")
    cmd_intent.open_loop(repo, OLD, DIGEST)
    said = _status(wt, capsys)
    assert "a" * 12 + ": clarify open" in said and "a work copy of its own" in said
    assert cmd_intent.run("intent", ["adopt", "--digest", "b" * 12, "--root", str(wt),
                                     "--session", OLD]) == 0
    assert "was at work on " + "a" * 12 in capsys.readouterr().err
