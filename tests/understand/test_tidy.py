"""SR-162, SR-218: a background job reads the judge's waiting questions against the owner's
logged answers and confirmed records and closes the ones they already answer; the model is
stubbed."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from iaso.api import open_core
from iaso.understand import files, tidy, worker
from understand.test_judge_job import SESSION, requirement_text

pytestmark = pytest.mark.sr("SR-217")

SAYS = "A conflict may be answered through the agent in chat"


@pytest.fixture
def world(repo: Path, write_record, engine_standins):
    write_record(repo, requirement_text(1, "Chat answers", SAYS))
    return engine_standins


# -- SR-218: waiting questions (report-ec092f5e: the job read only the retired cards) ----------

ASKED = "Should a merged fix keep its branch?"
ANSWERED = "Does a landing delete the branch of a finished worktree?"
SAID = "remove the worktree but not the branch, remove duplicates"


def _waiting(repo: Path) -> str:
    """A judge question on SR-001 in a session, and the owner's earlier answer logged."""
    from iaso.understand import judge

    index = open_core(repo).index()
    files.write_json_atomic(judge.questions_path(repo, "cli"), [
        {"key": judge.question_key(ASKED), "job": "judge-0000000000000000", "header": "Branch",
         "records": [{"id": "SR-001", "hash": index["SR-001"].hash}], "question": ASKED,
         "options": [{"label": "Keep", "description": ""},
                     {"label": "Delete", "description": ""}]}])
    (entry,) = open_core(repo).log_append_many("events", [("question-answer", {
        "session": SESSION, "question": ANSWERED, "answer": SAID, "via": "question-tool",
        "options": []})])
    return entry.digest


def _tidy(repo: Path) -> None:
    core = open_core(repo)
    tidy.enqueue(core, SESSION)
    worker.run_once(core, SESSION)


def _left(repo: Path) -> list[str]:
    from iaso.understand import judge

    return [str(q.get("question")) for q in judge.open_anywhere(open_core(repo))]


def _close(world, digest: str, quote: str) -> None:
    from iaso.understand import judge

    world.dispatcher.script = {"tidy": {"questions": [
        {"question": judge.question_key(ASKED), "answer": digest, "quote": quote}]}}


def test_a_waiting_question_the_owners_answer_settles_closes_quoting_it(
        repo: Path, world) -> None:
    digest = _waiting(repo)
    assert _left(repo) == [ASKED]
    _close(world, digest, "remove the worktree but not the branch")
    _tidy(repo)
    assert _left(repo) == []
    (bound,) = [e for e in open_core(repo).events() if e.kind == "answer-bound"]
    assert bound.payload["by"] == "tidy" and bound.payload["answer"] == digest
    assert bound.payload["quote"] == "remove the worktree but not the branch"


def test_a_quote_not_in_the_answer_closes_nothing(repo: Path, world) -> None:
    _close(world, _waiting(repo), "delete the branch")
    _tidy(repo)
    assert _left(repo) == [ASKED]


def test_the_owner_can_reopen_a_closed_question(repo: Path, world, capsys) -> None:
    from iaso.understand import cmd_question

    _close(world, _waiting(repo), "remove the worktree but not the branch")
    _tidy(repo)
    assert _left(repo) == []
    assert cmd_question.run("question", ["--root", str(repo), "--session", SESSION,
                                         "reopen", ASKED[:20]]) == 0
    assert _left(repo) == [ASKED]


def test_the_job_reads_waiting_questions(repo: Path, world) -> None:
    _waiting(repo)
    assert tidy.build(open_core(repo), SESSION) is not None


def test_a_typed_reply_closes_the_question_and_it_is_never_asked_again(repo: Path, world) -> None:
    """SR-212 EX-14, report-307d2564: a reply in the owner's own words closes the question; no
    session is told to ask it again, before the job read the reply or after."""
    from iaso.understand import judge

    _waiting(repo)
    key = judge.question_key(ASKED)
    open_core(repo).log_append_many("events", [("question-answer", {
        "session": "cli", "question": ASKED, "answer": "I need more explanations",
        "via": "question-tool", "free_text": True, "options": [],
        "asked": {"key": key, "records": []}})])
    assert judge.open_questions(open_core(repo), "cli") == []
    assert judge.to_ask(open_core(repo), "cli") == []
    world.dispatcher.script = {"tidy": {"questions": []}}
    _tidy(repo)
    assert judge.to_ask(open_core(repo), "cli") == []


@pytest.mark.sr("SR-218")
def test_an_answer_never_closes_a_question_filed_after_it(repo: Path, world) -> None:
    from iaso.understand import judge

    digest = _waiting(repo)
    path = judge.questions_path(repo, "cli")
    files.write_json_atomic(path, [{**q, "at": "2999-01-01T00:00:00Z"}
                                   for q in files.read_json(path)])
    _close(world, digest, "remove the worktree but not the branch")
    _tidy(repo)
    assert _left(repo) == [ASKED]


@pytest.mark.sr("SR-218")
def test_an_answer_a_later_answer_on_the_same_records_followed_closes_nothing(
        repo: Path, world) -> None:
    digest = _waiting(repo)
    open_core(repo).log_append_many("events", [("question-answer", {
        "session": SESSION, "question": "Which branches stay?", "answer": "Only open ones",
        "via": "question-tool", "options": [],
        "asked": {"key": "which branches stay?", "records": [{"id": "SR-001"}]}})])
    _close(world, digest, "remove the worktree but not the branch")
    _tidy(repo)
    assert _left(repo) == [ASKED]


@pytest.mark.parametrize("before,again", [("done", False), ("running", False),
                                          ("failed", True), ("worker gone", True)])
def test_the_same_questions_are_read_once_for_all_sessions(
        before: str, again: bool, repo: Path, world, monkeypatch: pytest.MonkeyPatch) -> None:
    from iaso.understand import jobs, queue

    monkeypatch.setattr(worker, "start_detached", lambda root, session: None)
    _waiting(repo)
    core = open_core(repo)
    first = tidy.build(core, "s-other")
    queue.enqueue(core, first)
    if before == "done":
        world.dispatcher.script = {"tidy": {"questions": []}}
        worker.run_once(core, "s-other")
        assert jobs.result(repo, "s-other", first.id).status == "ok"
    elif before == "failed":
        monkeypatch.setattr(jobs, "result", lambda *a, **k: SimpleNamespace(status="error"))
    token = worker.acquire(repo, "s-other") if before == "running" else ""
    tidy.enqueue(core, SESSION)
    worker.release(repo, "s-other", token)
    assert jobs.job_path(repo, SESSION, first.id).exists() is again


def test_no_model_sorts_the_questions_where_nobody_is_asked_until_the_level_is_back(
        repo: Path, world, monkeypatch: pytest.MonkeyPatch) -> None:
    """``question`` still looks at every level but off; ``tidy`` starts at block alone."""
    from iaso import levels
    from iaso.understand import jobs, question, summary

    monkeypatch.setattr(worker, "start_detached", lambda root, session: None)
    monkeypatch.setattr(question, "enqueue", lambda core, session, transcript: read.append(1))
    digest = _waiting(repo)
    levels.machine_file().parent.mkdir(parents=True, exist_ok=True)

    def turn_ends() -> tuple[bool, bool]:
        read.clear()
        summary.queue_after_stop(repo, SESSION, {"turn_start": 1.0, "prompt_digest": digest})
        summary.after_stop(open_core(repo), SESSION)
        return any(j.kind == "tidy" for j in jobs.queued(repo, SESSION)), bool(read)

    read: list[int] = []
    for level, expected in (("off", (False, False)), ("silent", (False, True)),
                            ("warn", (False, True))):
        levels.machine_file().write_text(f"ask.judge: {level}\n", encoding="utf-8")
        assert turn_ends() == expected, level
        assert _left(repo) == [ASKED], "the question still waits"
    levels.machine_file().unlink()      # back to block, as with no levels file
    assert turn_ends() == (True, True)
    _close(world, digest, "remove the worktree but not the branch")
    worker.run_once(open_core(repo), SESSION)
    assert _left(repo) == []
