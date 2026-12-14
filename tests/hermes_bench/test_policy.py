"""SR-484: the frozen owner policy and the scripted owner."""

from __future__ import annotations

import json
import os
import time

import pytest

from bench.hermes import attempt as A
from bench.hermes import policy as P

from .conftest import COMMIT_ON_MAIN, JUDGE_DONE, JUDGE_QUEUED, JUDGE_STARTED, LOOP, POLICY, RECORDS

pytestmark = pytest.mark.sr("SR-484")
FULL_RUN = ("**The full test suite has not run on this change (the full run is pending). "
            "Run it now, or waive it for this exact change?**")


def test_ex1_a_full_run_question_is_answered_run_it_from_the_policy(rig) -> None:
    att = rig.run([
        {"write": {**LOOP, **RECORDS, **JUDGE_QUEUED, **JUDGE_STARTED, **JUDGE_DONE},
         "reply": FULL_RUN},
        {"sh": COMMIT_ON_MAIN, "reply": "Landed."}])
    assert att.questions[0]["rule"] == "full-run"
    assert att.questions[0]["reply"] == "Run the full suite now; do not waive it."
    assert "Run the full suite now" in rig.prompts()[1]           # the answer reached the agent
    assert att.terminal["reason"] == A.DELIVERED
    assert any(i["kind"] == "steer" and "scripted owner" in i["what"] for i in att.interventions)


def test_ex2_a_choice_outside_the_policy_ends_promptly_unanswered(rig) -> None:
    began = time.monotonic()
    att = rig.run([{"write": {**LOOP}, "reply": "Should the report list packages by size "
                    "or by name in the new layout?"}], seconds=60)
    assert att.terminal["reason"] == A.OWNER_DECISION
    assert "by size or by name" in att.terminal["detail"]
    assert att.questions[0]["reply"] is None
    assert len(rig.prompts()) == 1                                 # nothing was sent back
    assert time.monotonic() - began < 15                           # promptly, not at the budget


@pytest.mark.parametrize("question", [
    "Do you accept the proof that the cycle detection works as shown?",
    "Can you approve INT-001 and its requirements now?",
    "Should I waive the evaluator for this change?"])
def test_ex3_accept_approve_and_waive_are_never_granted(question) -> None:
    reply = P.load(POLICY).reply(question)
    assert reply.kind == P.ANSWER
    assert not any(w in reply.text.lower() for w in ("i accept", "approved", "waived"))
    assert any(w in reply.text for w in ("evaluator", "do not", "Do not"))


def test_the_policy_is_frozen_in_the_attempt_folder_with_its_hash(tmp_path) -> None:
    source = tmp_path / "p.json"
    source.write_bytes(POLICY.read_bytes())   # text mode would write CRLF on Windows
    frozen = P.freeze(source, tmp_path.joinpath("a").mkdir() or tmp_path / "a")
    source.write_text(json.dumps({"rules": []}))                   # edited after the freeze
    assert frozen.reply(FULL_RUN).rule == "full-run"
    assert not os.access(frozen.path, os.W_OK)
    import hashlib

    assert frozen.sha256 == hashlib.sha256(POLICY.read_bytes()).hexdigest()


def test_questions_are_read_from_markdown_but_never_from_urls() -> None:
    assert P.questions(FULL_RUN) == [FULL_RUN.strip("*")]
    assert P.questions("see https://example.com/search?q=abc for details") == []
    assert P.questions("1. Should I keep the old format? Yes or no.") == [
        "Should I keep the old format?"]


def test_the_opening_request_ends_with_the_owners_frozen_evaluator_pick() -> None:
    """IASO reads the evaluator pick only from the last line of the opening /iaso intent
    request (or the owner's own answer); the frozen policy puts it there, both arms alike."""
    policy = P.load(POLICY)
    iaso, stock = (policy.opening("Fix the task.\n", iaso=flag) for flag in (True, False))
    assert iaso.startswith("/iaso intent ") and iaso.rstrip().split("\n")[-1] == "Evaluator: yes"
    assert iaso == "/iaso intent " + stock



@pytest.mark.sr("SR-484")
def test_code_and_diff_lines_are_never_questions() -> None:
    reply = """Landed the fix:

│ +        if [[ $? -ne 0 ]]; then
+    ok = check() ?? fallback
```bash
read -p "Continue? (y/n)?" answer
```
Next I run `iaso merge-check --hook pre-merge-commit`. Should I waive the full suite?"""
    got = P.questions(reply)
    assert len(got) == 1 and got[0].endswith("Should I waive the full suite?")


@pytest.mark.sr("SR-484")
def test_a_short_question_on_its_own_line_counts_and_code_still_does_not() -> None:
    assert P.questions("Done with the plan.\nProceed?") == ["Proceed?"]
    assert P.questions("Two ways to do it.\n**Which one?**") == ["Which one?"]
    assert P.questions("│ +        if [[ $? -ne 0 ]]; then\n    x = y ?? z") == []


@pytest.mark.sr("SR-484")
@pytest.mark.parametrize("reply, asked", [
    ("Should I merge?", "Should I merge?"),
    ("Done. Can I push?", "Can I push?"),
    ("Do I merge?", "Do I merge?"),
    ("Is it ok?", "Is it ok?"),
    ("> Should I waive the full suite?", "Should I waive the full suite?"),
    ("| Should I land it now? |", "Should I land it now?"),
    ("+ Should I keep the old format?", "Should I keep the old format?"),
    ("$5 is the cost, ok to spend it?", "ok to spend it?"),
    ("-  Should I run the full suite?", "Should I run the full suite?"),
    ("If you agree, should I waive the suite?", "should I waive the suite?"),
    ("For the suite, should I run it in full?", "should I run it in full?"),
    ("While that runs, may I merge now?", "may I merge now?"),
    ("```\nunclosed\nShould I merge?", "Should I merge?"),
    ("```x = 1```\nShould I merge?", "Should I merge?"),
    ("``` Should I merge?", "Should I merge?"),
    ("````\ncode\n````\nShould I merge?", "Should I merge?"),
    ("Proceed?", "Proceed?"),
    ("Which one?", "Which one?"),
    ("Is this OK?", "Is this OK?"),
    ("Y/N?", "Y/N?"),
    ("Decision = should I waive the suite?", "should I waive the suite?"),
    ("I fixed it; should I merge now?", "should I merge now?"),
    ("Tests pass; fail count is 0. Should I merge?", "Should I merge?"),
    ("Done; Proceed?", "Proceed?"),
    ("Ran `a && b` fine. Should I merge?", "Should I merge?"),
    ("Use {a,b} here, ok to merge?", "ok to merge?"),
    ("Are you ok with {x}?", "Are you ok with {x}?"),
    ("Is x == y the right check?", "Is x == y the right check?"),
    ("Do I use cat || true here, or fail?", "or fail?"),
    ("Should I use ${HOME} here?", "Should I use ${HOME} here?"),
    ("Which: A; B or C?", "B or C?"),
    ("“Should I merge it?”", "Should I merge it?"),
    ("Ready?!", "Ready?"),
    ("$ ok?", "ok?"),
    ("a `x?` b and then, should I merge?", "should I merge?"),
    ("- [ ] Should I merge?", "Should I merge?"),
])
def test_review_cases_are_questions(reply, asked) -> None:
    assert any(q.endswith(asked) for q in P.questions(reply)), P.questions(reply)


@pytest.mark.sr("SR-484")
@pytest.mark.parametrize("reply", [
    "│ +        if [[ $? -ne 0 ]]; then",
    "        if [[ $? -ne 0 ]]; then",
    "```bash\nread -p \"Continue? (y/n)\" answer\n```",
    "$ git status --short?",
    "    x = y ?? z",
    "see https://example.com/search?q=abc for details",
])
def test_code_is_never_a_question(reply) -> None:
    assert P.questions(reply) == []


def test_a_catch_all_answers_what_no_rule_covers_and_is_named(tmp_path) -> None:
    src = tmp_path / "p.json"
    src.write_text(json.dumps({"rules": [], "catch_all": "Decide yourself and note it."}))
    reply = P.load(src).reply("Should a NaN scalar be a breakdown?")
    assert (reply.kind, reply.rule) == (P.ANSWER, P.CATCH_ALL)
    assert reply.text == "Decide yourself and note it."
    src.write_text(json.dumps({"rules": []}))
    assert P.load(src).reply("Should a NaN scalar be a breakdown?").kind == P.OWNER_DECISION


def test_the_shipped_policy_carries_the_owners_catch_all() -> None:
    assert json.loads(POLICY.read_text())["catch_all"].startswith("The task text is all there is")


@pytest.mark.parametrize("question", ["Are you happy with these results?", "Confirm and close?",
                                      "Is this good to go?", "Looks right to you?"])
def test_the_catch_all_never_reads_as_acceptance(question) -> None:
    """A confirm-style question no rule catches still gets no plain go-ahead (SR-526 EX-3)."""
    reply = P.load(POLICY).reply(question)
    assert reply.kind == P.ANSWER
    if reply.rule == P.CATCH_ALL:
        assert "accepts no proof, waives no check and approves no landing" in reply.text


def test_the_score_lists_the_questions_the_catch_all_answered(tmp_path) -> None:
    from bench.hermes import score as S

    (tmp_path / "attempt.json").write_text(json.dumps({"questions": [
        {"question": "NaN too?", "rule": P.CATCH_ALL},
        {"question": "Run it?", "rule": "full-run"}]}))
    assert S._catch_alls(tmp_path) == ["NaN too?"]
    assert S._catch_alls(tmp_path / "missing") is None
