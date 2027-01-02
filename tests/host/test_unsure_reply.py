"""SR-468 EX-6 to EX-9: a typed reply the reader is not sure about is shown back once, and one
click makes it the answer; a note written beside a picked option is kept with the pick."""

from __future__ import annotations

import io
import json

import pytest
from host.test_question_non_answer import ASKED, FIRST, SECOND, _answers, core
from understand.fakes import FakeDispatcher
from understand.test_judge_cascade import world as world

from iaso.api import open_core
from iaso.boundary.premerge import open_questions_on
from iaso.capture import proof
from iaso.hosts.claude_code import question_answer
from iaso.present import owner_text
from iaso.understand import evidence, judge

__all__ = ["core"]
pytestmark = pytest.mark.sr("SR-468")

SAID = "I'd go with the branch's, but keep main's title"
READING = "Take the branch's wording under main's title"


def reader(monkeypatch, *, answer="change", option=None, change=None, confidence=.4, back=False):
    """The reader found an answer and is not sure that it is one (``DECIDED``)."""
    fake = FakeDispatcher(script=lambda job: {"entries": [{
        "id": "reply", "hash": "", "answer": answer, "option": option, "asks_back": back,
        "change": change, "evidence": job.inputs["message"]["text"], "confidence": confidence}]})
    monkeypatch.setattr("iaso.understand.dispatch.configured", lambda *a, **k: fake)
    return fake


def reply(repo, hook_input, said, question=None, note=None):
    q = question or {"question": ASKED, "header": "Version", "multiSelect": False, "options": [
        {"label": FIRST, "description": "a"}, {"label": SECOND, "description": "b"}]}
    out = io.StringIO()
    assert question_answer.main(stdin=io.StringIO(hook_input(
        "PostToolUse", tool_name="AskUserQuestion", tool_input={"questions": [q]},
        tool_response={"questions": [q], "answers": {q["question"]: said}, **(
            {"annotations": {q["question"]: {"notes": note}}} if note else {})})),
        stdout=out, root=repo) == 0
    text = out.getvalue()
    return json.loads(text)["hookSpecificOutput"]["additionalContext"] if text.strip() else ""


def shown(line):
    """The question the agent is given to ask."""
    return json.loads(line[line.index('{"question"'):].split("\n")[0])


def is_open(repo):
    return bool(judge.open_questions(open_core(repo), "test-session"))


def for_the_judge(repo):
    got = open_core(repo)
    return evidence.Sources(got).linked(got.index()["SR-001"])


@pytest.mark.parametrize("option", [SECOND, None])
def test_ex6_one_click_makes_an_unsure_reading_the_answer(
        repo, hook_input, core, monkeypatch, option):
    fake = reader(monkeypatch, option=option, change=READING)
    q = shown(reply(repo, hook_input, SAID))
    assert SAID in q["question"] and ASKED in q["question"] and (option or READING) in q["question"]
    assert [o["label"] for o in q["options"]] == [owner_text.CONFIRM_YES, owner_text.CONFIRM_NO]
    assert is_open(repo) and not for_the_judge(repo)     # nothing is taken before the click
    held = open_questions_on(open_core(repo), ["SR-001"])
    assert [h["question"] for h in held] == [ASKED]      # SR-212 EX-19: a merge stays held on it
    line = reply(repo, hook_input, owner_text.CONFIRM_YES, q)
    assert not is_open(repo) and len(fake.ran()) == 1    # the click needs no reader
    assert not open_questions_on(open_core(repo), ["SR-001"])
    assert "again" not in line
    got, = for_the_judge(repo)
    assert got["question"] == ASKED                      # the judge sees the first question
    assert (got["answer"], got.get("note"), got.get("reading")) == (
        (SECOND, SAID, None) if option else (SAID, None, READING))
    logged = list(_answers(repo))[-1].payload["confirms"]  # what was shown
    assert logged["question"] == q["question"] and logged["answer"] == owner_text.CONFIRM_YES


def test_where_the_owner_is_not_asked_the_agent_decides_how_an_unsure_reply_was_meant(
        repo, hook_input, core, monkeypatch):
    """Under hints only, "Is that what you meant?" goes to nobody, and iaso's reading of the
    reply is still no answer of the owner's."""
    from iaso import levels

    levels.machine_file().parent.mkdir(parents=True, exist_ok=True)
    levels.machine_file().write_text("preset: trial\n", encoding="utf-8")
    reader(monkeypatch, option=SECOND)
    line = reply(repo, hook_input, SAID)
    assert SAID in line and SECOND in line and "Decide" in line
    assert '{"question"' not in line and "question tool" not in line
    assert not for_the_judge(repo)
    assert list(_answers(repo))[-1].payload["non_answer"] is True


def test_ex7_no_takes_nothing_and_the_first_question_comes_back(
        repo, hook_input, core, monkeypatch):
    reader(monkeypatch, option=SECOND)
    q = shown(reply(repo, hook_input, SAID))
    line = reply(repo, hook_input, owner_text.CONFIRM_NO, q)
    assert is_open(repo) and not for_the_judge(repo) and ASKED in line and "same" in line


@pytest.mark.parametrize("option", [SECOND, None])
def test_ex9_a_plain_decision_counts_in_the_owners_words_and_no_more(
        repo, hook_input, core, monkeypatch, option):
    """The reader is 0.5 to 0.85 sure of plain decisions: none of them is asked about again."""
    reader(monkeypatch, option=option, change=READING, confidence=.6)
    line = reply(repo, hook_input, "big ones at once, small ones in a list")
    assert not is_open(repo) and "again" not in line and owner_text.CONFIRM_YES not in line
    got, = for_the_judge(repo)
    assert got["answer"] == "big ones at once, small ones in a list"  # not the option read
    assert SECOND not in json.dumps(list(_answers(repo))[-1].payload["answer"])
    assert not got.get("note") and not got.get("reading")


@pytest.mark.parametrize(("read", "answer", "note"), [
    ({"option": owner_text.CONFIRM_YES}, SECOND, f"{SAID}\nyes, and tell me when"),
    ({"change": "x"}, "yes, and tell me when", None),        # what they meant, in new words
    ({"option": owner_text.CONFIRM_NO}, None, None),
    ({"change": "x", "confidence": .6}, None, None)])        # shown back once, not for ever
def test_words_typed_at_the_confirmation_are_read_once(
        repo, hook_input, core, monkeypatch, read, answer, note):
    reader(monkeypatch, option=SECOND)
    q = shown(reply(repo, hook_input, SAID))
    reader(monkeypatch, **{"confidence": .95, **read})
    line = reply(repo, hook_input, "yes, and tell me when", q)
    assert is_open(repo) is (answer is None)
    got = for_the_judge(repo)
    assert [(g["answer"], g.get("note")) for g in got] == ([(answer, note)] if answer else [])
    if not answer:
        assert ASKED in line and owner_text.CONFIRM_YES not in line


@pytest.mark.parametrize("route", ["asked again", "by another wording", "unsure again"])
def test_a_late_yes_never_replaces_a_later_answer(repo, hook_input, core, monkeypatch, route):
    reader(monkeypatch, option=SECOND)
    q = shown(reply(repo, hook_input, SAID))
    if route == "asked again":
        reply(repo, hook_input, FIRST)
    elif route == "by another wording":
        core.log_append_many("events", [("answer-bound", {
            "session": "test-session", "answer": "sha256:0",
            "asked": {"key": judge.question_key(ASKED), "records": []}})])
    else:
        newer = shown(reply(repo, hook_input, "no, main's after all"))
    before = [g["answer"] for g in for_the_judge(repo)]
    line = reply(repo, hook_input, owner_text.CONFIRM_YES, q)
    assert "later answer stands" in line
    assert [g["answer"] for g in for_the_judge(repo)] == before and SECOND not in before
    if route == "unsure again":
        reply(repo, hook_input, owner_text.CONFIRM_YES, newer)
        assert [g["note"] for g in for_the_judge(repo)] == ["no, main's after all"]


def test_a_question_back_is_not_shown_as_a_reading(repo, hook_input, core, monkeypatch):
    reader(monkeypatch, back=True, change="Explain pinned")
    line = reply(repo, hook_input, "what does pinned mean here?")
    assert owner_text.CONFIRM_YES not in line and "same question again" in line


def test_an_unsure_yes_to_a_proof_counts_only_once_it_is_confirmed(
        repo, hook_input, core, monkeypatch):
    proof.set_plan(core, "SR-001", "run it", "command")
    (repo / "run.txt").write_text("it ran\n", encoding="utf-8")
    proof.set_evidence(open_core(repo), "SR-001", "run.txt", "it ran", True)
    filed = proof.ask(open_core(repo), "SR-001", "test-session")["questions"][0]
    reader(monkeypatch, option=proof.YES, confidence=.85)    # EX-9 is not for iaso's own yes or no
    q = shown(reply(repo, hook_input, "looks fine", filed))
    assert not proof.owner_confirmed(open_core(repo), "SR-001")
    assert "not counted" not in reply(repo, hook_input, owner_text.CONFIRM_YES, q)
    assert proof.owner_confirmed(open_core(repo), "SR-001")


def test_a_question_that_only_looks_like_the_confirmation_confirms_nothing(
        repo, hook_input, core, monkeypatch):
    """The reading comes from the log: a wording iaso did not make from it is no confirmation."""
    reader(monkeypatch, option=SECOND)
    q = shown(reply(repo, hook_input, SAID))
    reply(repo, hook_input, owner_text.CONFIRM_YES, {
        **q, "question": q["question"].replace(SECOND, FIRST)})
    assert is_open(repo) and not for_the_judge(repo)


def test_ex8_a_note_beside_an_option_is_kept_with_the_pick(repo, hook_input, core, monkeypatch):
    fake = reader(monkeypatch)
    line = reply(repo, hook_input, SECOND, note="but keep main's title")
    assert "but keep main's title" in line and not fake.ran() and not is_open(repo)
    got, = for_the_judge(repo)
    assert (got["answer"], got["note"]) == (SECOND, "but keep main's title")
