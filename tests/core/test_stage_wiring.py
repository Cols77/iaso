"""INT-170 round four, plan items P6..P8: the stage lives in the loop's own work copy and the
loop's gates move it (SR-589), a judge question holds the next stage change and never an edit
(SR-594), and ``clarify --wait`` answers at once in a work copy (SR-592). Acceptance tests: they
fail until the gates call ``iaso.stages``."""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

import pytest
from conftest import git
from understand.fakes import agree_plan
from understand.test_question_scope import (  # noqa: F401  two_records is a fixture
    ASK_1,
    ASK_2,
    _asks,
    _branch_changing_sr001,
    two_records,
)
from understand.test_read_job import int_text, record_text

from iaso.api import open_core
from iaso.capture import proof
from iaso.contracts import Target
from iaso.understand import cmd_intent, files, judge

INTENT = "INT-170"
SESSION = "s1"
DIGEST = "sha256:" + "b" * 64
QUESTION = "Should SR-040 round totals up or to the nearest cent?"


def _work_copy(repo: Path, tmp_path: Path, name: str = "wt") -> Path:
    wt = tmp_path / name
    git(repo, "worktree", "add", "-q", "-b", name, str(wt))
    return wt


def _proven(root: Path, intent: str = INTENT) -> None:
    from iaso import stages

    stages.set_stage(root, intent, "clarify")
    for _ in range(3):
        stages.advance(root, intent)
    assert stages.current(root, intent) == "proven"


def _edit(root: Path, path: str) -> dict:
    from iaso.hosts.claude_code import pretool

    return pretool.decide(root, SESSION, "Edit", {"file_path": str(root / path)})


def _denied(got: dict) -> str:
    out = got.get("hookSpecificOutput", got)
    return str(out.get("permissionDecisionReason") or out.get("reason") or "")


def _run(root: Path, *argv: str) -> int:
    if argv[:2] == ("gate", "plan"):   # SR-620: the gate also needs the agreed verification plan
        agree_plan(root, SESSION)
    return cmd_intent.run("intent", [*argv, "--root", str(root), "--session", SESSION])


def _low(tmp_path: Path) -> str:
    path = tmp_path / "findings.json"
    path.write_text(json.dumps([{"level": "low", "what": "a low finding"}]), encoding="utf-8")
    return str(path)


@pytest.fixture
def loop(repo: Path, write_record: Any, tmp_path: Path) -> Path:
    """A work copy holding INT-001 with SR-040 deriving from it, and an intent loop opened there."""
    wt = _work_copy(repo, tmp_path)
    write_record(wt, int_text(1))
    write_record(wt, record_text(40))
    open_core(wt).add_link("SR-040", "derives_from", Target(record="INT-001"))
    cmd_intent.open_loop(wt, SESSION, DIGEST)
    return wt


# --------------------------------------------------------------------------- P6, SR-589


@pytest.mark.sr("SR-589")
def test_589_ex4_a_stage_never_reaches_main_or_another_work_copy(repo: Path,
                                                                tmp_path: Path) -> None:
    from iaso import stages

    wt, other = _work_copy(repo, tmp_path), _work_copy(repo, tmp_path, "other")
    stages.set_stage(wt, INTENT, "clarify")
    stages.advance(wt, INTENT)
    stages.advance(wt, INTENT)                       # wt at build: its records frozen
    stages.set_stage(other, "INT-171", "clarify")    # moved last, in another work copy
    assert stages.active(wt) == (INTENT, "build"), "the latest loop repo-wide, not this copy's"
    assert stages.active(other) == ("INT-171", "clarify")
    assert stages.active(repo) is None, "a work copy's stage reached main's checkout"
    record = ".iaso/requirements/SR-001.md"
    assert stages.frozen(wt, record)
    assert stages.frozen(repo, record) == "" and stages.frozen(other, record) == ""
    assert (repo / "README.md").stat().st_mode & 0o200          # main's files never chmodded
    cmd_intent.open_loop(repo, SESSION, DIGEST)
    assert stages.active(repo) is None, "a loop opened in main froze main"


@pytest.mark.sr("SR-589")
def test_589_ex6_the_gates_move_the_stage_and_verified_proofs_make_it_proven(
        loop: Path, tmp_path: Path) -> None:
    from iaso import stages

    assert stages.active(loop) is not None and stages.active(loop)[1] == "clarify", \
        "intent open set no stage"
    assert _run(loop, "gate", "clarify", "--intent", "INT-001", "--findings", _low(tmp_path)) == 0
    assert stages.active(loop) == ("INT-001", "plan")
    assert _edit(loop, "src/x.py"), "code is not frozen at plan"
    assert _run(loop, "gate", "plan", "--intent", "INT-001", "--findings", _low(tmp_path)) == 0
    assert stages.active(loop) == ("INT-001", "build")
    assert _edit(loop, "src/x.py") == {}
    (loop / "out.txt").write_text("it worked\n", encoding="utf-8")
    proof.set_evidence(open_core(loop), "SR-040", "out.txt", "the command printed it", True)
    assert _run(loop, "done", "--intent", "INT-001") == 0
    assert stages.active(loop) == ("INT-001", "proven")
    assert _denied(_edit(loop, "src/x.py")) and _denied(_edit(loop, "tests/test_x.py"))
    assert _denied(_edit(loop, ".iaso/requirements/SR-040.md"))


@pytest.mark.sr("SR-589")
def test_589_ex5_landing_the_branch_closes_the_loop_and_lifts_every_lock(
        repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from iaso import stages
    from iaso.boundary import landing, premerge

    wt = _work_copy(repo, tmp_path)
    (wt / "src").mkdir()
    (wt / "src" / "a.py").write_text("a = 1\n", encoding="utf-8")
    git(wt, "add", "-A")
    git(wt, "commit", "-q", "-m", "a")
    _proven(wt)
    assert not (wt / "src" / "a.py").stat().st_mode & 0o222
    monkeypatch.setattr(landing, "spawn", lambda *a, **k: None)   # no detached landing job
    git(repo, "merge", "-q", "--no-ff", "-m", "land wt", "wt")
    premerge.run_post_merge(repo)                                  # git's post-merge hook
    assert stages.active(wt) is None, "the landing left the loop open"
    assert (wt / "src" / "a.py").stat().st_mode & 0o200, "the landing left the code locked"
    assert _edit(wt, "src/a.py") == {}


@pytest.mark.sr("SR-589")
@pytest.mark.sr("SR-592")
def test_592_dropping_a_loop_closes_it_and_lifts_every_lock(repo: Path, tmp_path: Path) -> None:
    """Every stage has a way out: a loop the owner drops leaves its work copy unlocked, as a
    landing does (no gate or reopen remains to lift a lock of a dropped loop)."""
    from iaso import stages

    wt = _work_copy(repo, tmp_path)
    (wt / "tests").mkdir()
    (wt / "tests" / "test_x.py").write_text("x = 1\n", encoding="utf-8")
    git(wt, "add", "-A")
    git(wt, "commit", "-q", "-m", "x")
    cmd_intent.open_loop(wt, SESSION, DIGEST)
    assert stages.active(wt) is not None and stages.active(wt)[1] == "clarify"
    assert not (wt / "tests" / "test_x.py").stat().st_mode & 0o222
    assert _run(wt, "drop", "--from-session", SESSION) == 0
    assert stages.active(wt) is None, "the dropped loop left its stage in the work copy"
    assert (wt / "tests" / "test_x.py").stat().st_mode & 0o200, "the drop left the tests locked"
    assert _edit(wt, "tests/test_x.py") == {}


@pytest.mark.sr("SR-589")
@pytest.mark.sr("SR-590")
def test_589_a_fix_asked_at_landing_first_reopens_build(repo: Path, tmp_path: Path) -> None:
    from iaso import stages

    wt = _work_copy(repo, tmp_path)
    _proven(wt)
    stages.reopen(wt, INTENT, to="build", reason="a fix asked at landing")
    assert stages.active(wt) == (INTENT, "build")
    assert _edit(wt, "src/a.py") == {}
    assert _denied(_edit(wt, ".iaso/requirements/SR-001.md"))


@pytest.mark.sr("SR-589")
@pytest.mark.sr("SR-591")
def test_591_a_sed_refusal_names_the_target_file_not_the_script(repo: Path) -> None:
    from iaso import stages
    from iaso.hosts.claude_code import pretool

    stages.set_stage(repo, INTENT, "clarify")
    got = pretool.decide(repo, SESSION, "Bash", {"command": "sed -i s/a/b/ tests/t.py"})
    reason = _denied(got)
    assert "tests/t.py is frozen" in reason
    assert "s/a/b" not in reason, f"the refusal names the sed script: {reason}"


@pytest.mark.sr("SR-589")
@pytest.mark.sr("SR-593")
def test_589_the_stage_and_access_sources_are_traced_to_their_requirements() -> None:
    from iaso.trace import untraced_paths

    root = Path(__file__).resolve().parents[2]
    assert untraced_paths(open_core(root), ["src/iaso/access.py", "src/iaso/stages.py"]) == []


# --------------------------------------------------------------------------- P9, SR-593


@pytest.mark.sr("SR-593")
def test_593_records_are_written_through_capture_never_by_hand(
        repo: Path, loop: Path, tmp_path: Path) -> None:
    """DEC-876: record files belong to iaso capture. With no loop open (main) and at clarify a
    direct edit or shell write of SR-040 is refused naming ``iaso capture``; capture itself
    writes it at clarify, and at build capture leaves the frozen record as it is."""
    from capture.capture_helpers import run

    from iaso import stages
    from iaso.hosts.claude_code import pretool

    record = ".iaso/requirements/SR-040.md"
    assert stages.active(repo) is None
    assert "iaso capture" in _denied(_edit(repo, record)), \
        "a direct write of a record with no loop open was allowed"
    assert stages.active(loop)[1] == "clarify"
    for got in (_edit(loop, record), pretool.decide(
            loop, SESSION, "Bash", {"command": f"echo x >> {record}"})):
        reason = _denied(got)
        assert reason, "a direct write of a record at clarify was allowed"
        assert "iaso capture" in reason, f"the refusal does not name capture: {reason}"
    doc = tmp_path / "update.json"
    doc.write_text(json.dumps({"updates": [{"id": "SR-040", "add_examples": [
        {"given": "a total of 1.005", "when": "it is rounded", "then": "it is 1.01"}]}]}),
        encoding="utf-8")
    assert run(loop, "capture", "--file", str(doc)) == 0
    assert "1.005" in (loop / record).read_text(encoding="utf-8"), "capture did not write SR-040"
    assert _run(loop, "gate", "clarify", "--intent", "INT-001", "--findings", _low(tmp_path)) == 0
    assert _run(loop, "gate", "plan", "--intent", "INT-001", "--findings", _low(tmp_path)) == 0
    before = (loop / record).read_bytes()
    doc.write_text(json.dumps({"updates": [{"id": "SR-040", "add_examples": [
        {"given": "a total of 2.005", "when": "it is rounded", "then": "it is 2.01"}]}]}),
        encoding="utf-8")
    assert run(loop, "capture", "--file", str(doc)) != 0, "capture wrote a record at build"
    assert (loop / record).read_bytes() == before


# --------------------------------------------------------------------------- P7, SR-594


@pytest.mark.sr("SR-594")
def test_594_ex1_an_open_question_holds_moving_to_proven_never_the_edit(
        loop: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    from iaso import stages

    assert _run(loop, "gate", "clarify", "--intent", "INT-001", "--findings", _low(tmp_path)) == 0
    assert _run(loop, "gate", "plan", "--intent", "INT-001", "--findings", _low(tmp_path)) == 0
    (loop / "out.txt").write_text("it worked\n", encoding="utf-8")
    proof.set_evidence(open_core(loop), "SR-040", "out.txt", "the command printed it", True)
    _judge_question(loop, QUESTION)
    assert _edit(loop, "src/x.py") == {}, "a judge question held an edit"
    capsys.readouterr()
    assert _run(loop, "done", "--intent", "INT-001") == 1, "proven with a question open"
    assert QUESTION in capsys.readouterr().err
    assert stages.active(loop) == ("INT-001", "build")


@pytest.mark.sr("SR-594")
def test_594_clarify_to_plan_waits_for_every_question_on_the_intents_records(
        loop: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    from iaso import stages

    _judge_question(loop, QUESTION)
    capsys.readouterr()
    assert _run(loop, "gate", "clarify", "--intent", "INT-001", "--findings", _low(tmp_path)) == 1
    assert QUESTION in capsys.readouterr().err
    assert stages.active(loop)[1] == "clarify"
    _answer(loop, QUESTION)
    assert _run(loop, "gate", "clarify", "--intent", "INT-001", "--findings", _low(tmp_path)) == 0
    assert stages.active(loop) == ("INT-001", "plan")


@pytest.mark.sr("SR-594")
def test_594_plan_to_build_waits_for_the_questions_on_the_plan(
        loop: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    from iaso import stages

    assert _run(loop, "gate", "clarify", "--intent", "INT-001", "--findings", _low(tmp_path)) == 0
    asked = "Should the plan build the gate wiring before the stall fix?"
    _judge_question(loop, asked, "INT-001")
    capsys.readouterr()
    assert _run(loop, "gate", "plan", "--intent", "INT-001", "--findings", _low(tmp_path)) == 1
    assert asked in capsys.readouterr().err
    assert stages.active(loop) == ("INT-001", "plan")
    assert _edit(loop, ".plan-INT-001.md") == {}, "a plan question held an edit"


@pytest.mark.sr("SR-594")
def test_594_ex2_no_judge_reachable_refuses_the_clarify_gate_at_once_naming_the_next_step(
        loop: Path, write_record: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str]) -> None:
    from iaso import stages
    from iaso.awareness import early
    from iaso.judgment import JudgmentUnavailable

    write_record(loop, record_text(41, "Intent body totals"))   # a live record to judge against

    class Down:
        name = "judge"

        def contradiction(self, *_a: Any, **_k: Any) -> Any:
            raise JudgmentUnavailable("judge", "connection refused")

    monkeypatch.setattr(early, "_backend", lambda core, backend: Down())
    capsys.readouterr()
    start = time.perf_counter()
    code = _run(loop, "gate", "clarify", "--intent", "INT-001", "--findings", _low(tmp_path))
    assert time.perf_counter() - start < 1.0, "the gate waited on the judge"
    err = capsys.readouterr().err
    assert code == 1, "the clarify gate passed with no judge reachable"
    assert "retry" in err and "/iaso go" in err
    assert stages.active(loop)[1] == "clarify"
    assert _edit(loop, ".plan-INT-001.md") == {}, "an unreachable judge held an edit"


@pytest.mark.sr("SR-594")
def test_594_the_owners_iaso_go_lets_the_clarify_gate_pass_with_no_judge_reachable(
        loop: Path, write_record: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from capture.capture_helpers import log_prompt

    from iaso import stages
    from iaso.awareness import early
    from iaso.judgment import JudgmentUnavailable

    write_record(loop, record_text(41, "Intent body totals"))

    class Down:
        name = "judge"

        def contradiction(self, *_a: Any, **_k: Any) -> Any:
            raise JudgmentUnavailable("judge", "connection refused")

    monkeypatch.setattr(early, "_backend", lambda core, backend: Down())
    findings = _low(tmp_path)
    assert _run(loop, "gate", "clarify", "--intent", "INT-001", "--findings", findings) == 1
    log_prompt(loop, "/iaso go", session=SESSION, at="2099-01-01T00:00:00Z")
    assert _run(loop, "gate", "clarify", "--intent", "INT-001", "--findings", findings) == 0, \
        "the refusal named /iaso go, but the owner's /iaso go did not let the gate pass"
    assert stages.active(loop) == ("INT-001", "plan")


def _judge_asks(root: Path, session: str, text: str, record: str) -> None:
    """A judge question filed in ``session``'s own store (the worker's file), as another
    session's judge or a landing's (``cli``) files it."""
    index = open_core(root).index()
    files.write_json_atomic(judge.questions_path(root, session), [
        {"key": judge.question_key(text), "job": "judge-0000000000000594",
         "records": [{"id": record, "hash": index[record].hash}], "question": text,
         "header": "Totals", "options": [{"label": "Up", "description": ""},
                                         {"label": "Nearest", "description": ""}]}])


@pytest.mark.sr("SR-594")
@pytest.mark.parametrize("other", ["s-other", files.CLI_SESSION])
def test_594_ex3_another_sessions_question_on_this_loops_record_holds_moving_to_proven(
        loop: Path, tmp_path: Path, other: str, capsys: pytest.CaptureFixture[str]) -> None:
    from iaso import stages

    assert _run(loop, "gate", "clarify", "--intent", "INT-001", "--findings", _low(tmp_path)) == 0
    # at plan, on a file already there: evidence written at build is SR-589 EX-6's case
    proof.set_evidence(open_core(loop), "SR-040", "README.md", "the command printed it", True)
    assert _run(loop, "gate", "plan", "--intent", "INT-001", "--findings", _low(tmp_path)) == 0
    _judge_asks(loop, other, QUESTION, "SR-040")
    capsys.readouterr()
    assert _run(loop, "done", "--intent", "INT-001") == 1, \
        f"proven with a question from session {other} open on SR-040"
    assert judge.question_key(QUESTION) in capsys.readouterr().err.lower()
    assert stages.active(loop) == ("INT-001", "build")


@pytest.mark.sr("SR-594")
@pytest.mark.parametrize("other", ["s-other", files.CLI_SESSION])
def test_594_ex4_a_question_on_another_loops_records_holds_nothing_here(
        loop: Path, write_record: Any, tmp_path: Path, other: str) -> None:
    from iaso import questions, stages

    assert _run(loop, "gate", "clarify", "--intent", "INT-001", "--findings", _low(tmp_path)) == 0
    write_record(loop, int_text(2))         # another loop's intent, after the clarify gate's
    write_record(loop, record_text(41))     # check against the live records
    open_core(loop).add_link("SR-041", "derives_from", Target(record="INT-002"))
    _judge_asks(loop, other, QUESTION, "SR-041")
    questions.raise_(loop, other, "Should SR-041 keep receipts?", ["SR-041"])
    assert _run(loop, "gate", "plan", "--intent", "INT-001", "--findings", _low(tmp_path)) == 0, \
        "a question on another loop's record held this loop's plan gate"
    assert stages.active(loop) == ("INT-001", "build")


# --------------------------------------------------------------------------- P8, SR-592


@pytest.mark.sr("SR-592")
@pytest.mark.work_scope   # the real branch rule: this work copy's work is SR-001 alone
def test_592_clarify_wait_in_a_work_copy_reads_the_statuses_once_and_answers_at_once(
        two_records: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,  # noqa: F811
        capsys: pytest.CaptureFixture[str]) -> None:
    """The stall: in a work copy with its own work, ``clarify --wait`` recomputed every record's
    status once per checkout holding landing (``cli``) questions, each a read of every
    checkout's log (over 100 s on this repository). Nothing is queued for the session."""
    from iaso import api
    from iaso.understand import cmd_clarify

    wt = _branch_changing_sr001(two_records, tmp_path)
    for root in (two_records, wt):
        index = open_core(root).index()
        files.write_json_atomic(judge.questions_path(root, files.CLI_SESSION), [
            {"key": judge.question_key(ASK_1), "job": "judge-0000000000000001",
             "records": [{"id": "SR-001", "hash": index["SR-001"].hash}], "question": ASK_1,
             "header": "Totals", "options": [{"label": "Up", "description": ""},
                                             {"label": "Nearest", "description": ""}]}])
    _asks(wt)
    calls: list[int] = []
    real = api.Core.status

    def counted(self: Any, ids: Any = None) -> Any:
        calls.append(1)
        return real(self, ids)

    monkeypatch.setattr(api.Core, "status", counted)
    start = time.perf_counter()
    argv = ["--wait", "--json", "--root", str(wt), "--session", "s-idle", "--timeout", "5"]
    assert cmd_clarify.run("clarify", argv) == 0
    assert time.perf_counter() - start < 1.0
    assert len(calls) <= 1, f"every record's status was computed {len(calls)} times"


@pytest.mark.sr("SR-592")
@pytest.mark.work_scope   # the real branch rule: SR-002 is not this work copy's work
def test_592_clarify_wait_never_opens_a_sibling_checkout_whose_questions_are_on_other_records(
        two_records: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    """A sibling work copy holding a landing (``cli``) question on SR-002 cannot add a question
    for a branch changing SR-001: ``clarify --wait`` answers within a second without opening
    that checkout's core (each open reads every log: 60-99 s measured)."""
    from iaso import api
    from iaso.understand import cmd_clarify

    wt = _branch_changing_sr001(two_records, tmp_path)
    other = tmp_path / "other"
    git(two_records, "worktree", "add", "-q", "-b", "other", str(other))
    index = open_core(other).index()
    files.write_json_atomic(judge.questions_path(other, files.CLI_SESSION), [
        {"key": judge.question_key(ASK_2), "job": "judge-0000000000000002",
         "records": [{"id": "SR-002", "hash": index["SR-002"].hash}], "question": ASK_2,
         "header": "Receipt", "options": [{"label": "Yes", "description": ""},
                                          {"label": "No", "description": ""}]}])
    opened: list[Path] = []
    real = api.open_core

    def counted(root: Any, *a: Any, **k: Any) -> Any:
        opened.append(Path(root).resolve())
        return real(root, *a, **k)

    monkeypatch.setattr(api, "open_core", counted)
    start = time.perf_counter()
    argv = ["--wait", "--json", "--root", str(wt), "--session", "s-idle", "--timeout", "5"]
    assert cmd_clarify.run("clarify", argv) == 0
    assert time.perf_counter() - start < 1.0
    assert other.resolve() not in opened, \
        "clarify --wait opened a checkout with no question on its work"


# --------------------------------------------------------------------------- round twelve


@pytest.mark.sr("SR-593")
def test_593_ex2_every_refusal_names_its_access_row_and_owner(repo: Path) -> None:
    """P10: the guards decide from the access table; a shell write into iaso's log, an edit of
    it, a hand write of a record and a frozen code file each name the row and owner that refused
    them. RECORD_REASON stays word for word at the start (INT-168 SR-595)."""
    from iaso import stages
    from iaso.guard import RECORD_REASON
    from iaso.hosts.claude_code import pretool

    def bash(command: str) -> str:
        return _denied(pretool.decide(repo, SESSION, "Bash", {"command": command}))

    for stage in (None, "clarify", "build"):
        if stage == "clarify":
            stages.set_stage(repo, INTENT, "clarify")
            for reason in (bash("echo x > src/a.py"), _denied(_edit(repo, "src/a.py"))):
                assert "access row: code" in reason, f"a frozen code refusal names no row: {reason}"
        elif stage == "build":
            stages.advance(repo, INTENT)
            stages.advance(repo, INTENT)
        for reason in (bash("echo x >> .iaso/log/note.json"), _denied(_edit(repo, ".iaso/log/n"))):
            assert "access row: log" in reason and "owner: iaso" in reason, \
                f"at {stage}, a write into iaso's log does not name its row and owner: {reason}"
        record = ".iaso/requirements/SR-040.md"
        for reason in (bash(f"echo x >> {record}"), _denied(_edit(repo, record))):
            assert reason.startswith(RECORD_REASON), f"RECORD_REASON is not kept: {reason}"
            assert "access row: record_files" in reason, f"no row named: {reason}"


@pytest.mark.sr("SR-591")
def test_591_cp_rsync_install_are_held_for_the_written_path_only(repo: Path) -> None:
    """P11: cp, rsync and install read every path but the last; only the last is written."""
    from iaso import stages
    from iaso.hosts.claude_code import pretool

    stages.set_stage(repo, INTENT, "clarify")
    for command in ("cp src/a.py /tmp/x.py", "rsync -a tests/ /tmp/t/",
                    "install -m 644 src/a.py /tmp/y.py", "cp src/a.py docs/a.md"):
        got = pretool.decide(repo, SESSION, "Bash", {"command": command})
        assert got == {}, f"`{command}` was refused for a path it only reads: {_denied(got)}"
    reason = _denied(pretool.decide(repo, SESSION, "Bash", {"command": "cp README.md src/c.py"}))
    assert "src/c.py" in reason and "README.md" not in reason, reason


@pytest.mark.sr("SR-540")
def test_540_blocks_edit_stays_importable_but_no_hook_holds_an_edit(repo: Path) -> None:
    """P12 (owner, 2026-12-14): the old import path iaso.questions.blocks_edit works again; it
    is a re-export only, and an open question on the linked record still holds no edit."""
    from iaso import questions, stages
    from iaso.questions import blocks_edit

    questions.raise_(repo, "s2", QUESTION, ["SR-001"])
    assert blocks_edit(repo, SESSION, "src/iaso/x.py", {"SR-001": ["src/iaso/x.py"]}), \
        "blocks_edit no longer names the question on the linked record"
    stages.set_stage(repo, INTENT, "clarify")
    stages.advance(repo, INTENT)
    stages.advance(repo, INTENT)   # build: code is writable
    assert _edit(repo, "src/iaso/x.py") == {}, "an open question held an edit (SR-589, SR-594)"


@pytest.mark.sr("SR-223")
@pytest.mark.sr("SR-259")
@pytest.mark.sr("SR-301")
def test_589_older_records_carry_the_owners_answers_of_2026_12_14() -> None:
    """P13: SR-223, SR-259 and SR-301 are reworded through capture to agree with the stage
    freeze, as the owner answered on 2026-12-14."""
    index = open_core(Path(__file__).resolve().parents[2]).index()
    sr223, sr259, sr301 = (index[i] for i in ("SR-223", "SR-259", "SR-301"))
    assert "freeze" in str(sr223.fields["statement"]).lower(), \
        "SR-223 does not say the stage freeze is separate from the related-edit wait"
    ex1 = next(e for e in sr259.examples if e.id == "EX-1")
    assert "refused" in str(sr259.fields["statement"]).lower() and "refused" in ex1.then.lower() \
        and "capture" in ex1.then.lower(), "SR-259 still lets a hand edit of a claimed record go"
    assert "just landed" in str(sr301.fields["statement"]).lower(), \
        "SR-301 does not allow a landing to close a just-landed work copy's loop"


# --------------------------------------------------------------------------- review 2026-12-22


@pytest.mark.sr("SR-590")
@pytest.mark.parametrize("record", ["INT-001", "INT-999"])
def test_590_a_loops_own_question_reaches_the_owner_through_to_ask(
        loop: Path, record: str) -> None:
    """A reopen or disagreement question is asked (``to_ask``), whether its record is
    confirmed, unknown, or judged again by a later judge job."""
    from types import SimpleNamespace

    from understand.test_judge_job import approve

    from iaso import stages
    from iaso.understand import judge

    core = open_core(loop)
    if record in core.index():
        approve(core, record)
        assert open_core(loop).status([record])[record].confirmation == "confirmed"
    text = f"{record} went back from build to plan because: x. Is that the change you want?"
    stages.file_question(loop, SESSION, text, record, "Reopen",
                         [("Yes, go back", "a"), ("No", "b")])
    judge._write_questions(open_core(loop), SimpleNamespace(session=SESSION), {record}, [])

    def asked() -> list[str]:
        return [str(q.get("question")) for q in judge.to_ask(open_core(loop), SESSION)]

    assert text in asked(), f"the loop's question never reaches the owner: {asked()}"


@pytest.mark.sr("SR-591")
def test_591_a_change_at_clarify_is_reported_once_then_the_gate_passes(
        loop: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """An untracked new file, a lock file a tool rewrote, or a merge of main: reported once
    at the clarify gate, never a dead end."""
    from iaso import stages

    stages.set_stage(loop, "INT-001", "clarify")
    (loop / "src").mkdir(exist_ok=True)
    (loop / "src" / "new.py").write_text("x = 1\n", encoding="utf-8")
    with pytest.raises(stages.FrozenChanged, match="reported once"):
        stages.advance(loop, "INT-001")
    assert stages.advance(loop, "INT-001") == "plan"


@pytest.mark.sr("SR-591")
def test_591_restoring_main_s_version_at_build_is_a_change(loop: Path) -> None:
    """Nothing is exempt for being like main: a built file put back as it was, or a test the
    branch added deleted, is a change by other means at build."""
    from iaso import stages

    (loop / "tests").mkdir(exist_ok=True)
    added = loop / "tests" / "test_added.py"
    added.write_text("def test_x():\n    pass\n", encoding="utf-8")
    git(loop, "add", "tests/test_added.py")
    git(loop, "commit", "-qm", "built")
    stages.set_stage(loop, "INT-001", "clarify")
    stages.advance(loop, "INT-001")
    stages.advance(loop, "INT-001")              # build
    stages.advance(loop, "INT-001")              # proven: code frozen again
    added.chmod(0o644)
    added.unlink()
    assert "tests/test_added.py" in stages.check_fingerprint(loop, "INT-001")


@pytest.mark.sr("SR-590")
def test_590_a_takeover_never_lifts_a_work_copys_lock(repo: Path, loop: Path) -> None:
    from iaso import stages

    stages.set_stage(loop, "INT-001", "clarify")
    stages.advance(loop, "INT-001")
    assert cmd_intent.run("intent", ["adopt", "--root", str(repo), "--session", "s9"]) in (0, 1)
    assert stages.active(loop) is not None, "a takeover lifted the work copy's lock"


def _judge_question(root: Path, text: str, record: str = "SR-040") -> None:
    core = open_core(root)
    judge.add_question(core, SESSION, {
        "key": judge.question_key(text), "job": f"judge-{abs(hash(text))}", "principle": "",
        "records": [{"id": record, "hash": core.index()[record].hash}],
        "question": text, "header": "Which", "options": [
            {"label": "One (Recommended)", "description": "a"},
            {"label": "Two", "description": "b"}]})


def _answer(root: Path, text: str, answer: str = "One") -> None:
    """The owner's answer as the question-answer hook logs it: matched to the asked question."""
    from iaso import questions

    [q] = [q for q in judge.open_questions(open_core(root), SESSION) if q["question"] == text]
    open_core(root).log_append("events", "question-answer", {
        "session": SESSION, "question": text, "answer": answer, "via": "question-tool",
        "asked": {"job": q.get("job"), "key": q["key"], "principle": ""},
        "options": q.get("options") or []})
    questions.answer(root, q["key"])


def _held(root: Path) -> list[str]:
    return cmd_intent._questions_open(open_core(root), "INT-001", SESSION)


@pytest.mark.sr("SR-594")
def test_594_the_gate_holds_only_on_questions_put_to_the_owner(loop: Path) -> None:
    """Review 2026-12-22: for every question the gate holds on, to_ask returns it in this or
    its own session."""
    from iaso import stages

    _judge_question(loop, QUESTION)
    stages.file_question(loop, SESSION, "INT-001 went back: is that it?", "INT-001", "Reopen",
                         [("Yes", "a"), ("No", "b")])
    held = _held(loop)
    assert held, "the gate holds on nothing"
    sessions = [p.name for p in (loop / ".iaso" / "session").glob("*")]
    asked = {str(q.get("question")) for s in sessions
             for q in judge.to_ask(open_core(loop), s)}
    assert set(held) <= asked, f"held but never asked: {set(held) - asked}"


@pytest.mark.sr("SR-594")
def test_594_an_answer_in_the_log_alone_releases_the_gate(loop: Path) -> None:
    from iaso import questions

    _judge_question(loop, QUESTION)
    assert QUESTION in _held(loop)
    [q] = [q for q in judge.open_questions(open_core(loop), SESSION)
           if q["question"] == QUESTION]
    open_core(loop).log_append("events", "question-answer", {   # in the log alone, as the
        "session": SESSION, "question": QUESTION, "answer": "One", "via": "question-tool",
        "asked": {"job": q.get("job"), "key": q["key"], "principle": ""},   # hook logs it
        "options": q.get("options")})
    assert any(x["key"] == q["key"] for x in questions.open_(loop)), "the store was closed"
    assert QUESTION not in _held(loop), "the gate held after the owner answered"


@pytest.mark.sr("SR-590")
def test_590_the_same_reopen_words_filed_again_are_asked_again(loop: Path) -> None:
    from iaso import stages

    text = "INT-001 went back from build to plan because: x. Is that the change you want?"
    stages.file_question(loop, SESSION, text, "INT-001", "Reopen", [("Yes", "a"), ("No", "b")])
    _answer(loop, text, "Yes")
    assert text not in _held(loop)
    stages.file_question(loop, SESSION, text, "INT-001", "Reopen", [("Yes", "a"), ("No", "b")])
    assert text in _held(loop)
    assert text in [str(q.get("question")) for q in judge.to_ask(open_core(loop), SESSION)]


@pytest.mark.sr("SR-609")
def test_609_a_recheck_closes_only_judge_questions_whose_every_record_was_judged(
        loop: Path, write_record: Any) -> None:
    from types import SimpleNamespace

    from iaso import questions, stages

    write_record(loop, record_text(41))
    core = open_core(loop)
    two = "Should SR-040 and SR-041 share one rule?"
    judge.add_question(core, SESSION, {
        "key": judge.question_key(two), "job": "judge-two", "principle": "",
        "records": [{"id": i, "hash": core.index()[i].hash} for i in ("SR-040", "SR-041")],
        "question": two, "header": "Rule", "options": [
            {"label": "Yes (Recommended)", "description": "a"},
            {"label": "No", "description": "b"}]})
    stages.file_question(loop, SESSION, "SR-040 went back: is that it?", "SR-040", "Reopen",
                         [("Yes", "a"), ("No", "b")])
    path = loop / ".iaso" / "requirements" / "SR-040.md"
    path.chmod(0o644)
    path.write_text(path.read_text(encoding="utf-8").replace("SR-040", "SR-040", 1) + "\nmore\n",
                    encoding="utf-8")
    idents = [questions.ident(q) for q in questions.open_(loop)]
    judge._close_rechecked(open_core(loop), SimpleNamespace(inputs={
        "records": [{"id": "SR-040"}], "recheck": idents}))
    still = sorted(str(q.get("question")) for q in questions.open_(loop))
    assert still == sorted([two, "SR-040 went back: is that it?"]), still


@pytest.mark.sr("SR-590")
def test_590_one_loop_question_filed_from_two_sessions_is_answered_once(
        loop: Path, hook_input: Any) -> None:
    """Review 2026-12-22: a disagreement left unanswered and filed again by another session is
    the one question; the owner's one answer, matched by the hook, releases the gate."""
    from host.test_answer_rejudge import answer

    from iaso import stages

    text = "The models disagree on SR-040: which one stands?"
    options = [("Model A", "a"), ("Model B", "b")]
    stages.file_question(loop, "s0", text, "SR-040", "Disagreement", options)
    stages.file_question(loop, SESSION, text, "SR-040", "Disagreement", options)
    assert _held(loop) == [text]
    answer(loop, hook_input, text, "Model A (Recommended)", options=[
        {"label": "Model A (Recommended)", "description": "a"},
        {"label": "Model B", "description": "b"}])
    assert _held(loop) == [], "the one answer left a copy holding the gate"


@pytest.mark.sr("SR-609")
def test_609_ex2_an_answer_to_an_unchecked_wording_closes_nothing_it_covers(
        loop: Path, hook_input: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """An agent's wording registered while the judge is down answers none of the questions
    it covers until the check finds it asks the same thing."""
    from host.test_answer_rejudge import answer

    from iaso.understand import rewordcheck

    _judge_question(loop, QUESTION)
    monkeypatch.setattr(rewordcheck, "check_now", lambda core, job: None)   # judge down
    worded = "Round SR-040's totals: up, or to the nearest cent?"
    shown = [{"label": "One (Recommended)", "description": "a"},
             {"label": "Two", "description": "b"}]
    judge.reword(open_core(loop), SESSION, [judge.question_key(QUESTION)], worded, "Which",
                 shown)
    answer(loop, hook_input, worded, "One (Recommended)", options=shown)
    assert QUESTION in _held(loop), "an unchecked wording's answer closed the question"
