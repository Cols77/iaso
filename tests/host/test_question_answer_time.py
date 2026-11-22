"""Case hook-question-answer-e98405d1: the question-answer hook keeps under the watchdog's
hard limit. The owner's answer is logged whatever time is left; every step that can wait
starts only with time left, in the main thread, and no git call outlasts the time left."""

from __future__ import annotations

import io
import subprocess
import threading
import time
from pathlib import Path

import pytest
from conftest import git

from iaso import timebox
from iaso.api import open_core
from iaso.hosts.claude_code import question_answer
from iaso.hosts.claude_code.hookio import HARD_LIMIT_S
from iaso.paths import state_dir
from iaso.understand import judge

pytestmark = pytest.mark.sr("SR-310")

QUESTION = "Run the slow tests now or later?"
ASKED = {"questions": [{"question": QUESTION, "header": "Tests",
                        "options": [{"label": "now", "description": ""},
                                    {"label": "later", "description": ""}],
                        "multiSelect": False}]}


def _run(repo: Path, hook_input, *, used_s: float) -> None:
    """The hook, ``used_s`` seconds into its run (the clock the watchdog shares)."""
    payload = hook_input("PostToolUse", tool_name="AskUserQuestion", tool_input=ASKED,
                         tool_response={"answers": {QUESTION: "later"}})
    assert question_answer.main(stdin=io.StringIO(payload), stdout=io.StringIO(), root=repo,
                                start=time.monotonic() - used_s) == 0


def _mid_merge_with_questions(repo: Path) -> None:
    """A branch in the middle of a merge whose session has a judge questions file: every step
    of the hook has work (``note_asked`` compares with main, ``stage_choice`` stages the log)."""
    git(repo, "checkout", "-q", "-b", "work")
    (repo / "notes.txt").write_text("work\n", encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "work")
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo, capture_output=True,
                          text=True, check=True).stdout
    (repo / ".git" / "MERGE_HEAD").write_text(head, encoding="utf-8")
    path = judge.questions_path(repo, "test-session")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("[]", encoding="utf-8")


def _answers(repo: Path) -> list:
    return list(open_core(repo).log_read("events", ["question-answer"]))


def test_with_no_time_left_the_answer_is_logged_and_no_other_step_starts(
        repo: Path, hook_input, monkeypatch: pytest.MonkeyPatch) -> None:
    _mid_merge_with_questions(repo)
    started: list[str] = []

    def spy(owner: object, name: str) -> None:
        real = getattr(owner, name)

        def run(*args: object, **kwargs: object) -> object:
            started.append(name)
            return real(*args, **kwargs)

        monkeypatch.setattr(owner, name, run)

    from iaso.mergedriver import conflicts
    from iaso.understand import gate

    for owner, name in ((judge, "note_asked"), (judge, "unanswered"),
                        (judge, "unanswered_anywhere"), (question_answer, "_pending_files"),
                        (conflicts, "stage_choice"), (gate, "state")):
        spy(owner, name)

    _run(repo, hook_input, used_s=HARD_LIMIT_S - 1.0)   # inside the reserve under the limit

    (entry,) = _answers(repo)
    assert entry.payload["answer"] == "later"
    assert started == []
    errors = (state_dir(repo) / "session" / "errors.log").read_text(encoding="utf-8")
    assert "no time left" in errors and "note-asked" in errors and "stage" in errors


@pytest.mark.work_scope
def test_every_git_call_of_the_hook_takes_no_longer_than_the_time_left(
        repo: Path, hook_input, monkeypatch: pytest.MonkeyPatch) -> None:
    _mid_merge_with_questions(repo)
    left_s = 20.0
    used_s = HARD_LIMIT_S - question_answer.HARD_RESERVE_S - left_s
    timeouts: list[tuple[str, object]] = []
    threads: set[str] = set()
    real_run = subprocess.run

    def run(argv, *args, **kwargs):  # noqa: ANN001, ANN002, ANN003, ANN202
        if isinstance(argv, list) and argv[:1] == ["git"]:
            timeouts.append((" ".join(argv[1:3]), kwargs.get("timeout")))
            threads.add(threading.current_thread().name)
        return real_run(argv, *args, **kwargs)

    monkeypatch.setattr(subprocess, "run", run)

    _run(repo, hook_input, used_s=used_s)

    assert len(_answers(repo)) == 1
    ran = {name for name, _ in timeouts}
    # note_asked's comparison with main and the staging of the log both ran
    # (``add -u``: tracked entries, plus the ones the hook wrote; never the whole directory,
    # report-5f3a5de0)
    assert {"merge-base main", "diff --relative", "add -u"} <= ran, timeouts
    assert all(t is not None and float(t) <= left_s + 0.5 for _, t in timeouts), timeouts
    assert threads == {threading.main_thread().name}
    assert timebox.left() is None      # the limit ends with the hook


def test_a_step_that_uses_up_the_time_ends_the_steps_after_it(
        repo: Path, hook_input, monkeypatch: pytest.MonkeyPatch) -> None:
    """A slow match leaves no time: the steps that rewrite pending question files do not
    start, the answer is logged, and the staging and ``note_asked`` after it are skipped."""
    _mid_merge_with_questions(repo)
    clock = {"spent": False}
    real_left = timebox.left

    def unanswered(core: object, session: str) -> list:
        clock["spent"] = True       # the match took all the time there was
        return []

    monkeypatch.setattr(judge, "unanswered", unanswered)
    monkeypatch.setattr(timebox, "left", lambda: 0.0 if clock["spent"] else real_left())
    started: list[str] = []
    monkeypatch.setattr(question_answer, "_pending_files",
                        lambda *a, **k: started.append("pending-files") or [])
    monkeypatch.setattr(judge, "note_asked", lambda *a, **k: started.append("note-asked"))
    from iaso.mergedriver import conflicts

    monkeypatch.setattr(conflicts, "stage_choice", lambda *a, **k: started.append("stage"))

    _run(repo, hook_input, used_s=0.0)

    assert clock["spent"] and len(_answers(repo)) == 1
    assert started == []


def test_git_timeouts_are_untouched_outside_a_limit() -> None:
    assert timebox.left() is None
    assert timebox.cap(None) is None and timebox.cap(30) == 30
    with timebox.until(5):
        assert 0 < timebox.cap(None) <= 5 and timebox.cap(2) == 2
        with timebox.until(60):                       # an inner limit never extends the outer
            assert timebox.left() <= 5
    with timebox.until(0):
        assert timebox.left() == 0.0 and timebox.cap(30) == timebox.MIN_S
    assert timebox.left() is None
