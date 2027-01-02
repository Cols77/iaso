"""report-5efc95d7, benchmark 2027-01-01: the judge reads what the owner typed in reply to a
question, also where the reader was unsure of it; nothing is approved on such a reply."""

from __future__ import annotations

import pytest
from host.test_question_non_answer import _answers, core
from host.test_unsure_reply import SAID, SECOND, reader, reply
from understand import test_read_job

from iaso.api import open_core
from iaso.capture.capture import READ_AS_UNCLEAR, capture
from iaso.hosts.claude_code.question_answer import DECIDED
from iaso.understand import judge, premise, verdict

__all__ = ["core"]
pytestmark = pytest.mark.sr("SR-468")


def _linked(repo, hook_input, monkeypatch, option=SECOND, confidence=.4):
    """A reply iaso's reader was unsure of (or, with no ``option``, found nothing in), linked to
    SR-001 by a capture: (the reply, the capture)."""
    monkeypatch.setattr(test_read_job, "SESSION", "test-session")   # the hook's session
    request = test_read_job.log_prompt(open_core(repo), "Settle which version holds")
    reader(monkeypatch, option=option, confidence=confidence if option else .2)
    reply(repo, hook_input, SAID)
    source = list(_answers(repo))[-1]
    assert bool(source.payload.get("non_answer")) == (confidence < DECIDED)
    done = capture(open_core(repo), {"updates": [{"id": "SR-001"}], "answer_links": [
        {"source": source.digest, "target": "SR-001", "point": "which version holds"}]},
        prompt_digest=request)
    return source, done


def _entry(repo):
    got = open_core(repo)
    return judge.entries_for(got, ["SR-001"])[0]


@pytest.mark.parametrize("option", [SECOND, None])
def test_the_judge_reads_the_typed_words_as_not_clear(repo, hook_input, core, monkeypatch, option):
    before = _entry(repo)
    source, done = _linked(repo, hook_input, monkeypatch, option)
    assert READ_AS_UNCLEAR in done.lines and "SR-001" in done.answered   # so it is judged again
    given = _entry(repo)["premise"]
    (said,) = given["unclear"]
    assert (said["typed"], said["question"]) == (SAID, source.payload["question"])
    assert not given.get("answers")                     # nobody's answer
    got = open_core(repo)
    assert not premise.answer_entries(got, got.index()["SR-001"], verified_only=True)
    assert premise.input_digest(given) != premise.input_digest(before["premise"])
    given["messages"] = [{"digest": "d", "text": "Settle it"}]
    text = verdict._premise_text({"premise": given})
    assert f"(not clear): {SAID}" in text and SECOND in text
    given.pop("unclear")
    assert "not clear" not in verdict._premise_text({"premise": given})


@pytest.mark.parametrize("found", ["supported", "contradicts"])
def test_a_verdict_read_with_it_approves_nothing_and_an_alarm_stays(
        repo, hook_input, core, monkeypatch, found):
    _linked(repo, hook_input, monkeypatch)
    got = open_core(repo)
    job = judge.build(got, "test-session", records=["SR-001"])
    applied = judge.apply(got, job, {"verdicts": [{
        "id": "SR-001", "verdict": found, "beyond": [], "reason": "r", "confidence": .99,
        "contradicts": ["they typed otherwise"] if found == "contradicts" else [],
        "clear": True, "decider": {"score": .99, "verdict": "benign", "clears": True,
                                   "model_version": "m"}}], "questions": []})
    kinds = [e["kind"] for e in applied.entries]
    assert "approval" not in kinds
    (logged,) = [e["payload"] for e in applied.entries if e["kind"] == "verdict"]
    assert logged["verdict"] == ("waiting" if found == "supported" else found)
    assert logged.get("reason", judge.UNCLEAR) == judge.UNCLEAR


@pytest.mark.parametrize("found", ["supported", "contradicts"])
def test_a_reply_that_decides_is_the_owners_words_and_the_verdict_is_the_judges(
        repo, hook_input, core, monkeypatch, found):
    """EX-9: it closes its question and no more: what the words say of the record is for the
    judge to find, and what it finds against them stays."""
    _linked(repo, hook_input, monkeypatch, confidence=.6)
    got = open_core(repo)
    given = _entry(repo)["premise"]
    assert [a["answer"] for a in given["answers"]] == [SAID] and not given.get("unclear")
    assert not any(e.kind == "approval" for e in got.events())      # none by itself
    job = judge.build(got, "test-session", records=["SR-001"])
    applied = judge.apply(got, job, {"verdicts": [{
        "id": "SR-001", "verdict": found, "beyond": [], "reason": "r", "confidence": .99,
        "contradicts": ["they typed otherwise"] if found == "contradicts" else [],
        "clear": True, "decider": {"score": .99, "verdict": "benign", "clears": True,
                                   "model_version": "m"}}], "questions": []})
    (logged,) = [e["payload"] for e in applied.entries if e["kind"] == "verdict"]
    assert logged["verdict"] == found
    assert found == "supported" or "approval" not in [e["kind"] for e in applied.entries]


def test_a_clear_answer_given_since_stands_alone(repo, hook_input, core, monkeypatch):
    _linked(repo, hook_input, monkeypatch)
    got = open_core(repo)
    record = got.index()["SR-001"]
    later = [{"digest": "x", "answer": "the second", "date": "2999-01-01T00:00:00Z"}]
    assert premise.unclear_on(got, record, [])
    assert premise.unclear_on(got, record, later) == []


def test_the_intent_of_a_linked_requirement_is_judged_with_the_reply_too(
        repo, hook_input, core, monkeypatch):
    """The agent linked only the requirement, and the intent was found against the owner."""
    monkeypatch.setattr(test_read_job, "SESSION", "test-session")
    words = "Print the seat number on the ticket"
    request = test_read_job.log_prompt(open_core(repo), words)
    reader(monkeypatch, option=SECOND, confidence=.4)
    reply(repo, hook_input, SAID)
    source = list(_answers(repo))[-1]
    done = capture(open_core(repo), {
        "intent": {"quote": words, "readback": "The ticket shows the seat's row."},
        "requirements": [{"title": "Row on the ticket", "statement": "The ticket shows the row."}],
        "answer_links": [{"source": source.digest, "target": "#1", "point": "what is printed"}],
    }, prompt_digest=request)
    got = open_core(repo)
    entries = judge.entries_for(got, done.written)
    assert [e["kind"] for e in entries] == ["intent", "requirement"]
    assert all(e["premise"]["unclear"][0]["typed"] == SAID for e in entries)
