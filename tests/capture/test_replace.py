"""An earlier rule is replaced in one call, on the owner's own words; the judge sees the rule
that goes beside the whole message, and nothing is approved here."""

from __future__ import annotations

import io
import json

import pytest
from host.test_question_non_answer import core  # noqa: F401
from host.test_unsure_reply import reader
from understand import test_read_job
from understand.test_judge_job import intent_text, log_prompt, requirement_text

from iaso.api import open_core
from iaso.approvals import Refused
from iaso.capture import replace as replacing
from iaso.capture.records import CaptureError
from iaso.capture.replace import replace
from iaso.hosts.claude_code import question_answer
from iaso.understand import judge

pytestmark = pytest.mark.sr("SR-724")
SESSION = "test-session"
FIRST = "We're never open Mondays, don't let anyone book one."
OLD = "The shop is never open on Mondays, and an order for a Monday is refused."
CHANGE = ("Change of plan: from now on we shut on Tuesdays instead of Mondays. "
          "And make the week list easier to read.")
UNDOES = "from now on we shut on Tuesdays instead of Mondays"
TUESDAY = {"given": "a Tuesday", "when": "someone books it", "then": "the order is refused",
           "test": "tests/test_shop.py::test_tuesday"}
NEW = {"rule": "The shop is never open on Tuesdays; Monday is an ordinary day.",
       "title": "Shut on Tuesdays", "examples": [TUESDAY]}


@pytest.fixture
def shop(repo, write_record, monkeypatch):
    """One confirmed-style rule of the owner's, its code and three tests, one of them renamed
    since."""
    monkeypatch.setenv("IASO_SESSION_ID", SESSION)
    monkeypatch.setattr(test_read_job, "SESSION", SESSION)
    (repo / "tests").mkdir(exist_ok=True)
    (repo / "shop.py").write_text("SHUT = 'tue'\n")
    (repo / "tests" / "test_shop.py").write_text(
        "def test_tuesday():\n    pass\n\n\ndef test_closed_sign():\n    pass\n\n\n"
        "def test_monday_list():\n    pass\n")
    first = log_prompt(repo, FIRST, session="earlier")
    write_record(repo, intent_text(1, FIRST, "Shut on Mondays", prompt=first))
    test = "tests/test_shop.py::test_"
    write_record(repo, requirement_text(1, "Shut on Mondays", OLD, intent=1, examples=(
        ("a Monday", "someone books it", "the order is refused"),
        ("a closed day", "the door is looked at", "the sign says closed")), links=[
        {"kind": "implemented_by", "path": "shop.py"},
        {"kind": "verified_by", "test": test + "monday", "example": "EX-1"},
        {"kind": "verified_by", "test": test + "monday_list", "example": "EX-1"},
        {"kind": "verified_by", "test": test + "closed_sign", "example": "EX-2"}]))
    return repo


def said(repo, text):
    digest = log_prompt(repo, text, session=SESSION, at="2027-01-01T10:00:00Z")
    turn = repo / ".iaso" / "session" / SESSION / "turn.json"
    turn.parent.mkdir(parents=True, exist_ok=True)
    turn.write_text(json.dumps({"turn_id": "t1", "prompt_digest": digest}))
    return digest


def ask(repo, hook_input, question, answer):
    q = {"question": question, "header": "Rule", "multiSelect": False, "options": [
        {"label": "The new one", "description": "a"}, {"label": "Keep both", "description": "b"}]}
    assert question_answer.main(stdin=io.StringIO(hook_input(
        "PostToolUse", tool_name="AskUserQuestion", tool_input={"questions": [q]},
        tool_response={"questions": [q], "answers": {question: answer}})),
        stdout=io.StringIO(), root=repo) == 0


def states(repo):
    got = open_core(repo)
    return {i: s.confirmation for i, s in got.status(list(got.index())).items()}


def test_the_owners_sentence_replaces_the_rule_with_its_code_and_tests(shop):
    said(shop, CHANGE)
    kept = {"given": "a closed day", "when": "the door is looked at",
            "then": "the sign says closed"}
    new, lines = replace(open_core(shop), "SR-001",
                         {**NEW, "quote": UNDOES, "examples": [TUESDAY, kept]})
    got = open_core(shop)
    record, text = got.index()[new], "\n".join(lines)
    links = {(k.kind, k.target.record or k.target.test or k.target.path, k.example)
             for k in record.links}
    assert {("supersedes", "SR-001", None), ("implemented_by", "shop.py", None),
            ("verified_by", "tests/test_shop.py::test_tuesday", "EX-1"),
            ("verified_by", "tests/test_shop.py::test_closed_sign", "EX-2")} <= links
    # every earlier test is named: moved, still on the earlier rule, or gone
    assert f"test_closed_sign now checks {new} EX-2 (before: SR-001 EX-2)" in text
    assert "test_monday_list still checks SR-001 EX-1" in text
    assert "test_monday, which checked SR-001 EX-1, is no longer there" in text
    assert "test_monday still checks" not in text       # gone is gone: one line, one advice
    assert "closed_sign: retire" not in text
    intent = got.index()["INT-002"]
    assert ("supersedes", "INT-001") in {(k.kind, k.target.record) for k in intent.links}
    assert states(shop)[new] == states(shop)["INT-002"] == "proposed"
    assert lines[-1] == replacing.WAITS.format(new=new, old="SR-001", title="Shut on Mondays")


def test_an_intent_with_another_rule_stays(shop, write_record):
    write_record(shop, requirement_text(2, "Ring the bell", "The bell rings.", intent=1))
    said(shop, CHANGE)
    replace(open_core(shop), "SR-001", {**NEW, "quote": UNDOES})
    assert not [k for k in open_core(shop).index()["INT-002"].links if k.kind == "supersedes"]


@pytest.mark.parametrize("message, quote", [
    # it only goes against the earlier rule, without saying so: the owner is asked instead
    ("Take bookings every day of the week from now on.", "Take bookings every day of the week"),
    (CHANGE, "make the week list easier to read"),      # a sentence about something else
])
def test_words_that_do_not_undo_the_rule_reach_the_judge_whole_and_approve_nothing(
        shop, message, quote):
    from iaso.capture.autoapprove import auto_approve_state

    open_core(shop).log_append("events", "config", {"by": "owner", "auto_approve": {
        "enabled": True}})      # the owner lets iaso approve: this rule still waits
    assert auto_approve_state(open_core(shop)).effective
    said(shop, message)
    new, lines = replace(open_core(shop), "SR-001", {**NEW, "quote": quote})
    got = open_core(shop)
    entries = {e["id"]: e for e in judge.entries_for(got, ["INT-002", new])}
    assert f'will: take back the earlier rule: "{OLD}"' in entries["INT-002"]["text"]
    assert all([m["text"] for m in e["premise"]["messages"]] == [message]
               for e in entries.values())
    job = judge.build(got, SESSION, records=["INT-002", new])
    applied = judge.apply(got, job, {"verdicts": [
        {"id": i, "verdict": "beyond", "beyond": ["the earlier rule goes"], "reason": "r",
         "contradicts": [], "confidence": .95, "clear": True} for i in entries], "questions": []})
    kinds = [e["kind"] for e in applied.entries]
    assert "verdict" in kinds and "approval" not in kinds
    assert states(shop)[new] == "proposed" and "not approved" in lines[-1]


def test_without_words_of_the_owners_it_says_what_to_ask_and_writes_nothing(shop):
    said(shop, "Take bookings every day of the week from now on.")
    with pytest.raises(Refused) as refused:
        replace(open_core(shop), "SR-001", NEW)
    assert OLD in str(refused.value) and "Which one counts?" in str(refused.value)
    assert set(open_core(shop).index()) == {"INT-001", "SR-001"}


def test_the_owners_answer_is_found_and_reaches_the_judge(shop, hook_input):
    message = "Take bookings every day of the week from now on."
    said(shop, message)
    ask(shop, hook_input, "Mondays too?", "The new one")
    new, lines = replace(open_core(shop), "SR-001", NEW)
    for entry in judge.entries_for(open_core(shop), ["INT-002", new]):
        assert [a["answer"] for a in entry["premise"]["answers"]] == ["The new one"]
        assert [m["text"] for m in entry["premise"]["messages"]] == [message]
    assert any('"Mondays too?": "The new one"' in line for line in lines)


def test_the_owners_answer_given_as_the_quote_counts_as_that_answer(shop, hook_input):
    said(shop, "Take bookings every day of the week from now on.")
    ask(shop, hook_input, "Mondays too?", "The new one")
    with pytest.raises(Refused):
        replace(open_core(shop), "SR-001", {**NEW, "quote": "Keep both"})   # not what they said
    assert set(open_core(shop).index()) == {"INT-001", "SR-001"}
    new, _ = replace(open_core(shop), "SR-001", {**NEW, "quote": "The new one"})
    (entry,) = judge.entries_for(open_core(shop), [new])
    assert [a["answer"] for a in entry["premise"]["answers"]] == ["The new one"]


def test_of_several_answers_the_agent_names_one(shop, hook_input):
    said(shop, "Take bookings every day of the week from now on.")
    ask(shop, hook_input, "Mondays too?", "The new one")
    ask(shop, hook_input, "Print it?", "Keep both")
    with pytest.raises(CaptureError) as refused:
        replace(open_core(shop), "SR-001", NEW)
    source = next(line.split(":")[1] for line in str(refused.value).splitlines()
                  if "Mondays too?" in line)
    new, _ = replace(open_core(shop), "SR-001", {**NEW, "answer": source})
    (entry,) = judge.entries_for(open_core(shop), [new])
    assert [a["question"] for a in entry["premise"]["answers"]] == ["Mondays too?"]


def test_an_unclear_reply_approves_nothing_and_says_so(shop, hook_input, monkeypatch):
    said(shop, "Take bookings every day of the week from now on.")
    reader(monkeypatch, option="The new one", confidence=.4)
    ask(shop, hook_input, "Mondays too?", "hm, probably, but ask my brother")
    new, lines = replace(open_core(shop), "SR-001", NEW)
    assert replacing.UNCLEAR.format(new=new) in lines and "not approved" in lines[-1]
    (entry,) = judge.entries_for(open_core(shop), [new])
    assert entry["premise"]["unclear"] and not entry["premise"].get("answers")


@pytest.mark.parametrize("message", [
    f'Read this. <pasted_content id="a1">My note: {UNDOES}.</pasted_content id="a1"> Ok?',
    f'<pasted_content id="a1">x</pasted_content id="b2"> {UNDOES}</pasted_content id="a1"> Ok?',
    f'Read this. <pasted_content id="a1">{UNDOES}'])
def test_pasted_words_are_not_the_owners(shop, message):
    said(shop, message)
    with pytest.raises(Refused, match="pasted text"):
        replace(open_core(shop), "SR-001", {**NEW, "quote": UNDOES})


def test_another_sessions_message_is_not_the_owners(shop):
    digest = said(shop, CHANGE)
    log = shop / ".iaso" / "session" / "prompts.jsonl"
    *rest, last = log.read_text().splitlines()
    log.write_text("\n".join([*rest, json.dumps({**json.loads(last), "origin": "peer"})]) + "\n")
    with pytest.raises(Refused, match="not the owner's words"):
        replace(open_core(shop), "SR-001", {**NEW, "quote": UNDOES}, prompt=digest)


def test_a_decision_is_replaced_by_a_decision(shop):
    from iaso.capture.capture import capture

    capture(open_core(shop), {"intent": "INT-001", "decisions": [{
        "question": "Which day is the day off?", "chosen": "Monday", "alternatives": ["none"],
        "decides": ["SR-001"]}]})
    said(shop, CHANGE)
    new, _ = replace(open_core(shop), "DEC-001", {"rule": "Tuesday", "quote": UNDOES})
    record = open_core(shop).index()[new]
    assert (record.fields["chosen"], record.fields["alternatives"]) == ("Tuesday", ["Monday"])
    assert {("supersedes", "DEC-001"), ("decides", "SR-001")} <= {
        (k.kind, k.target.record) for k in record.links}


@pytest.mark.parametrize("old, doc, why", [
    ("INT-001", NEW, "no rule"), ("SR-009", NEW, "no rule"),
    # no title: the rule is the title, and one too long stops before the first record
    ("SR-001", {"rule": "Shut on Tuesdays. " * 6, "examples": [TUESDAY]}, "over the 70 limit"),
    ("SR-001", {**NEW, "chosen": "x"}, "unknown: chosen"), ("SR-001", {"examples": []}, "rule"),
    ("SR-001", {**NEW, "examples": [{**TUESDAY, "test": "tests/test_shop.py::test_gone"}]},
     "there is no test")])
def test_a_wrong_document_is_named_and_writes_nothing(shop, old, doc, why):
    said(shop, CHANGE)
    with pytest.raises(CaptureError, match=why):
        replace(open_core(shop), old, {**doc, "quote": UNDOES})
    assert set(open_core(shop).index()) == {"INT-001", "SR-001"}


def test_the_command_reads_the_document_and_prints(shop, capsys):
    from iaso.cli import main

    said(shop, CHANGE)
    (shop / "new.json").write_text(json.dumps({**NEW, "quote": UNDOES}))
    args = ["replace", "SR-001", "--root", str(shop), "--file", str(shop / "new.json")]
    assert main(args) == 0
    assert "waits for iaso's judge" in capsys.readouterr().out
    assert main(args) == 2        # replaced already: its successor is the rule now
    assert "replaced already" in capsys.readouterr().err
