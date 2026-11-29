"""SR-468: an owner reply that asks something back, or asks to change the question, and picks
nothing is not an answer. iaso's independent reader decides by meaning (DEC-644); the question
stays open and the agent is told to answer, then ask the same question again (DEC-645)."""

from __future__ import annotations

import io
from pathlib import Path

import pytest

from iaso.api import open_core
from iaso.hosts.claude_code import question_answer
from iaso.understand import judge, read
from iaso.understand.dispatch import DispatchError
from understand.fakes import FakeDispatcher, as_worker
from understand.test_read_apply import entries_of, write_applied
from understand.test_read_job import SESSION, log_prompt, make_core, record_text

pytestmark = pytest.mark.sr("SR-468")

ASKED = "Which version of the requirement should hold?"
FIRST, SECOND = "Keep main's version", "Keep the branch's version"


def _open(core, session: str = "test-session") -> None:
    judge.add_question(core, session, {
        "key": judge.question_key(ASKED), "job": "judge-x",
        "records": [{"id": "SR-001", "hash": core.index()["SR-001"].hash}],
        "principle": "", "blocking": False, "diagram": False, "reword": False,
        "question": ASKED, "header": "Version",
        "options": [{"label": FIRST, "description": "Main's wording."},
                    {"label": SECOND, "description": "The branch's wording."}]})


def _reader(monkeypatch: pytest.MonkeyPatch, option: str | None) -> FakeDispatcher:
    """The independent reader, whatever job kind asks: it picks ``option`` (None: no option)."""
    def script(job):
        items = [q for q in (job.inputs or {}).get("questions") or () if isinstance(q, dict)]
        return {"entries": [{"id": q["id"], "hash": "", "answer": "change" if option else "open",
                             "option": option, "asks_back": option is None, "change": None, "evidence": "x",
                             "confidence": 0.95} for q in items]}
    fake = FakeDispatcher(script=script)
    monkeypatch.setattr("iaso.understand.dispatch.configured", lambda *a, **k: fake)
    return fake


def _reply(repo: Path, hook_input, said: str) -> str:
    asked = {"questions": [{"question": ASKED, "header": "Version", "multiSelect": False,
                            "options": [{"label": FIRST, "description": ""},
                                        {"label": SECOND, "description": ""}]}]}
    out = io.StringIO()
    payload = hook_input("PostToolUse", tool_name="AskUserQuestion", tool_input=asked,
                         tool_response={"questions": asked["questions"],
                                        "answers": {ASKED: said}})
    assert question_answer.main(stdin=io.StringIO(payload), stdout=out, root=repo) == 0
    return out.getvalue()


@pytest.fixture
def core(repo: Path, write_record):
    c = make_core(repo, write_record, [record_text(1)])
    _open(c)
    return c


def _answers(repo: Path) -> list:
    return open_core(repo).log_read("events", ["question-answer"])


def _not_an_answer(repo: Path, out: str, said: str) -> None:
    (entry,) = _answers(repo)
    assert entry.payload["answer"] == said              # logged as the owner's words
    assert not entry.payload.get("asked") and not entry.payload.get("free_text")
    assert [q["key"] for q in judge.open_questions(open_core(repo), "test-session")] == [
        judge.question_key(ASKED)]                       # the question stays open
    assert "again" in out.lower() and "same question" in out.lower()   # the hook line (DEC-645)


def test_ex1_a_question_back_answers_nothing(repo, hook_input, core, monkeypatch) -> None:
    fake = _reader(monkeypatch, None)
    said = "what does pinned mean here?"
    out = _reply(repo, hook_input, said)
    assert fake.ran()                                    # read by the reader, by meaning
    _not_an_answer(repo, out, said)


def test_ex2_a_request_to_reword_answers_nothing(repo, hook_input, core, monkeypatch) -> None:
    _reader(monkeypatch, None)
    said = "say it without the word premise and show me both versions"
    out = _reply(repo, hook_input, said)
    _not_an_answer(repo, out, said)
    assert "premise" in out                              # the request reaches the agent


def test_ex3_an_answer_that_also_asks_is_an_answer(repo, hook_input, core, monkeypatch) -> None:
    fake = _reader(monkeypatch, SECOND)
    said = "the second one, but why is the first even offered?"
    _reply(repo, hook_input, said)
    assert fake.ran()
    (entry,) = _answers(repo)
    assert entry.payload["answer"] == said and entry.payload.get("asked")
    assert judge.open_questions(open_core(repo), "test-session") == []


def test_a_reply_the_reader_finds_no_answer_in_answers_nothing(repo, hook_input, core,
                                                               monkeypatch) -> None:
    """SR-212 (reworded): a reply that picks nothing and is no question back still closes
    nothing; only a reply the reader finds an answer in closes its question."""
    def script(job):
        return {"entries": [{"id": q["id"], "hash": "", "answer": "open", "option": None,
                             "asks_back": False, "change": None, "evidence": "x",
                             "confidence": 0.95}
                            for q in (job.inputs or {}).get("questions") or ()
                            if isinstance(q, dict)]}
    monkeypatch.setattr("iaso.understand.dispatch.configured",
                        lambda *a, **k: FakeDispatcher(script=script))
    said = "hmm, either could work"
    out = _reply(repo, hook_input, said)
    _not_an_answer(repo, out, said)


def test_ex4_a_message_asking_about_an_option_leaves_the_question_open(core) -> None:
    _open(core, SESSION)
    said = "what would I lose with option 2?"
    job = read.build(core, SESSION, message={"digest": log_prompt(core, said), "text": said})
    (item,) = [c for c in job.inputs["questions"] if c["kind"] == "judge"]
    with as_worker(core.root, SESSION):
        applied = read.apply(core, job, {"entries": [
            {"id": item["id"], "hash": "", "answer": "open", "option": None, "change": None,
             "evidence": said, "confidence": 0.95}]})
    write_applied(core, applied)
    after = open_core(core.root)
    assert len(judge.open_questions(after, SESSION)) == 1
    assert entries_of(after, "question-answer") == []
    told = " ".join(applied.notes).lower()
    assert "again" in told and "same question" in told   # the agent asks it again


def test_ex5_no_reader_leaves_the_question_open_and_says_so(repo, hook_input, core,
                                                            monkeypatch) -> None:
    fake = FakeDispatcher().failing()
    monkeypatch.setattr("iaso.understand.dispatch.configured", lambda *a, **k: fake)
    said = "hm, not sure, let me think"
    out = _reply(repo, hook_input, said)
    assert "could not be read" in out                    # SR-214 EX-14: iaso says so
    (entry,) = _answers(repo)
    assert not entry.payload.get("asked")                # nothing taken by word rules
    assert len(judge.open_questions(open_core(repo), "test-session")) == 1
