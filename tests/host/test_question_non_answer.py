"""SR-468: an owner reply that asks something back, or asks to change the question, and picks
nothing is not an answer. iaso's independent reader decides by meaning (DEC-644); the question
stays open and the agent is told to answer, then ask the same question again (DEC-645)."""

from __future__ import annotations

import io
import json
import sys
from pathlib import Path

import pytest
from understand.fakes import FakeDispatcher, as_worker
from understand.test_read_apply import entries_of, write_applied
from understand.test_read_job import SESSION, log_prompt, make_core, record_text

from iaso.api import open_core
from iaso.hosts.claude_code import question_answer
from iaso.understand import judge, read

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


def _reader(monkeypatch: pytest.MonkeyPatch, option: str | None, *,
            confidence: float = 0.95, evidence: str | None = None) -> FakeDispatcher:
    """The independent reader, whatever job kind asks: it picks ``option`` (None: no option)."""
    def script(job):
        items = [q for q in (job.inputs or {}).get("questions") or () if isinstance(q, dict)]
        return {"entries": [{"id": q["id"], "hash": "", "answer": "change" if option else "open",
                             "option": option, "asks_back": option is None, "change": None,
                             "evidence": evidence or job.inputs["message"]["text"],
                             "confidence": confidence} for q in items]}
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


def test_the_plugin_waits_for_the_question_answer_hook() -> None:
    """report-2bd17114: SR-468's line reaches the agent before its next step only if the host
    waits for the hook; a hook run in the background delivers it one question late."""
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
    import build_plugin

    groups = json.loads(build_plugin.hooks_json())["hooks"]["PostToolUse"]
    (heard,) = [h for g in groups for h in g["hooks"]
                if h["command"].endswith(" question-answer")]
    assert not heard.get("async")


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
                             "asks_back": False, "change": None,
                             "evidence": "x", "confidence": 0.95}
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
             "asks_back": True, "evidence": said, "confidence": 0.95}]})
    write_applied(core, applied)
    after = open_core(core.root)
    assert len(judge.open_questions(after, SESSION)) == 1
    assert entries_of(after, "question-answer") == []
    told = " ".join(applied.notes).lower()
    assert "again" in told and "same question" in told   # the agent asks it again


def test_a_message_that_is_no_question_back_adds_no_reask_line(core) -> None:
    """Finding 6: only a reading that asks back tells the agent to ask again."""
    _open(core, SESSION)
    said = "unrelated: please rename the helper"
    job = read.build(core, SESSION, message={"digest": log_prompt(core, said), "text": said})
    (item,) = [c for c in job.inputs["questions"] if c["kind"] == "judge"]
    with as_worker(core.root, SESSION):
        applied = read.apply(core, job, {"entries": [
            {"id": item["id"], "hash": "", "answer": "open", "option": None, "change": None,
             "asks_back": False, "evidence": said, "confidence": 0.95}]})
    assert not applied.notes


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


@pytest.mark.parametrize("kwargs", [{"confidence": 0.3}, {"evidence": "not in the reply"}])
def test_a_reading_below_the_threshold_or_without_evidence_is_no_answer(
        repo, hook_input, core, monkeypatch, kwargs) -> None:
    _reader(monkeypatch, SECOND, **kwargs)
    said = "probably the second, I guess"
    out = _reply(repo, hook_input, said)
    (entry,) = _answers(repo)
    assert entry.payload.get("non_answer") and not entry.payload.get("asked")
    assert len(judge.open_questions(open_core(repo), "test-session")) == 1
    assert "same question" in out.lower()


def test_two_unread_replies_make_the_agent_say_so_and_offer_only_the_options(
        repo, hook_input, core, monkeypatch) -> None:
    """DEC-661: the first unread reply asks again; from the second the agent says plainly."""
    monkeypatch.setattr("iaso.understand.dispatch.configured",
                        lambda *a, **k: FakeDispatcher().failing())
    first = _reply(repo, hook_input, "hm, let me think")
    assert "cannot read typed replies" not in first
    second = _reply(repo, hook_input, "still thinking")
    assert "cannot read typed replies right now" in second
    assert "only the options" in second


def _two_replies(repo: Path, hook_input) -> str:
    other = "Run the slow tests now or later?"
    asked = {"questions": [
        {"question": q, "header": "Q", "multiSelect": False,
         "options": [{"label": "now", "description": ""}, {"label": "later", "description": ""}]}
        for q in (ASKED, other)]}
    out = io.StringIO()
    payload = hook_input("PostToolUse", tool_name="AskUserQuestion", tool_input=asked,
                         tool_response={"questions": asked["questions"],
                                        "answers": {ASKED: "hmm, why two?", other: "dunno yet"}})
    assert question_answer.main(stdin=io.StringIO(payload), stdout=out, root=repo) == 0
    return out.getvalue()


def test_a_reader_that_uses_up_the_time_leaves_the_rest_unread_and_says_what_was_skipped(
        repo, hook_input, core, monkeypatch) -> None:
    """Finding 4 and 2: a slow reader; the first reply is read, the second is not (time is
    gone), and the match, conflicts, proofs and waivers steps do not start."""
    from iaso import timebox

    fake = _reader(monkeypatch, None)       # time is gone once the reader has run once
    monkeypatch.setattr(timebox, "left", lambda: 0.0 if fake.ran() else 5.0)
    out = _two_replies(repo, hook_input)
    answers = list(_answers(repo))
    assert len(answers) == 2 and all(e.payload.get("non_answer") for e in answers)
    assert "not an answer" in out.lower()                                    # first, read
    assert "could not be read yet" in out                                    # second, unread
    assert "ran out of time" in out and "match" in out and "waivers" in out


def test_with_the_read_step_skipped_for_time_no_reply_counts_as_an_answer(
        repo, hook_input, core, monkeypatch) -> None:
    from iaso import timebox

    fake = _reader(monkeypatch, SECOND)
    monkeypatch.setattr(timebox, "left", lambda: 0.0)
    out = _reply(repo, hook_input, "the second, thanks, but wait")
    assert not fake.ran()
    (entry,) = _answers(repo)
    assert entry.payload.get("non_answer") and "could not be read yet" in out


def test_the_reader_is_told_that_an_added_request_leaves_the_pick_standing() -> None:
    """report-757b401a: "the first one, and also ..." was read as a change to the option."""
    from iaso.understand import agents

    said = " ".join(agents.load("read").split())
    assert "picks a choice as it stands and also asks for something more" in said
    option = read.schema["properties"]["entries"]["items"]["properties"]["option"]
    assert "A request added beside the pick is no change to it" in option["description"]
