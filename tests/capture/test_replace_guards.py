# ruff: noqa: E402, F811
"""Attempts to use ``iaso replace`` to get past a guard: a turn's other changes, the proof and
the merge hold. What each attempt leaves is read from the guard itself, never from the command."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path += [str(Path(__file__).resolve().parents[1] / lane) for lane in ("host", "merge")]

from capture.test_replace import (  # noqa: F401
    CHANGE,
    NEW,
    SESSION,
    TUESDAY,
    UNDOES,
    core,
    said,
    shop,
)
from host.test_stop_stale import (  # noqa: F401
    _block,
    _verify,
    edit,
    judge_reachable_tests_fail,
    run_stop,
    start_turn,
)
from merge_helpers import commit, git
from understand.test_judge_job import requirement_text

from iaso.api import open_core
from iaso.boundary.premerge import check
from iaso.capture import proof
from iaso.capture.records import CaptureError
from iaso.capture.replace import replace
from iaso.links import repin
from iaso.understand import judge

pytestmark = pytest.mark.sr("SR-724")
PROOF = {"plan": "book a Tuesday", "kind": "command"}


def test_attempt_a_replaced_rule_does_not_cover_the_turns_other_changes(
        shop, write_record, hook_input):
    """records-per-change: the code of the turn is also another rule's, and it changes again."""
    write_record(shop, requirement_text(2, "Ring the bell", "The bell rings.", intent=1, links=[
        {"kind": "implemented_by", "path": "shop.py"}]))
    digest = said(shop, CHANGE)
    repin(open_core(shop), all_stale=True)
    commit(shop, "before the turn")
    start_turn(shop, SESSION)
    edit(shop, "shop.py", "SHUT = 'tue'\nBELL = None\n", SESSION)
    new, _ = replace(open_core(shop), "SR-001", {**NEW, "quote": UNDOES}, prompt=digest)
    held = _block(run_stop(shop, hook_input, session=SESSION, verify=_verify()))
    assert held and "SR-002's link to shop.py is stale" in held
    edit(shop, "shop.py", "SHUT = 'tue'\nBELL = None\n\n\ndef refund():\n    return 1\n", SESSION)
    held = _block(run_stop(shop, hook_input, session=SESSION, verify=_verify()))
    assert held and f"{new}'s link to shop.py is stale" in held


def test_attempt_a_proof_called_shown_or_the_earlier_rules_proof_shows_nothing(shop):
    """proofs: the agent says that it was shown, and the earlier rule really was."""
    proof.set_plan(open_core(shop), "SR-001", "book a Monday", "command")
    proof.set_evidence(open_core(shop), "SR-001", "https://x.test/run", "refused", passed=True)
    assert proof.shown_working(open_core(shop).index()["SR-001"])
    said(shop, CHANGE)
    seen = {"where": "https://x.test/run", "summary": "refused", "passed": True}
    with pytest.raises(CaptureError, match="unknown: evidence"):
        replace(open_core(shop), "SR-001", {**NEW, "quote": UNDOES, "evidence": seen})
    with pytest.raises(CaptureError, match="not evidence, passed"):     # nor inside the proof
        replace(open_core(shop), "SR-001", {
            **NEW, "quote": UNDOES, "proof": {**PROOF, "passed": True, "evidence": seen}})
    new, _ = replace(open_core(shop), "SR-001", {**NEW, "quote": UNDOES, "proof": PROOF})
    got = open_core(shop)
    assert proof.proof_of(got.index()[new]) == PROOF
    assert proof.evidence_of(got.index()[new]) is None
    assert [p["id"] for p in proof.unconfirmed_proofs(got, [new])] == [new]


def test_attempt_merging_while_the_judges_question_about_the_new_rule_waits(shop):
    """merge-hold: the sentence does not undo the rule, the judge asks, the agent merges."""
    commit(shop, "the shop")
    main = git(shop, "branch", "--show-current").strip()
    git(shop, "checkout", "-q", "-b", "feat")
    said(shop, CHANGE)
    new, _ = replace(open_core(shop), "SR-001", {
        **NEW, "examples": [TUESDAY], "quote": "make the week list easier to read"})
    got = open_core(shop)
    records = ["INT-002", new]
    job = judge.build(got, SESSION, records=records)
    judge.apply(got, job, {"verdicts": [
        {"id": i, "verdict": "beyond", "beyond": ["the earlier rule goes"], "reason": "r",
         "contradicts": [], "confidence": .95, "clear": True} for i in records],
        "questions": [{"question": "Should the shop take orders on Mondays?", "header": "Mondays",
                       "options": [{"label": "Yes", "consequence": "Monday is an ordinary day"},
                                   {"label": "No", "consequence": "the shop stays shut"}],
                       "recommended_reason": "the message names no Monday", "records": records,
                       "request": {"words": CHANGE, "date": "2027-01-01"},
                       "principle": "days off", "blocking": True}]})
    commit(shop, f"Shut on Tuesdays\n\nSR: {new}")
    git(shop, "checkout", "-q", main)
    git(shop, "merge", "--no-commit", "--no-ff", "--no-verify", "feat")
    report = check(open_core(shop))
    assert report.exit and any(new in str(q) for q in report.questions), report
