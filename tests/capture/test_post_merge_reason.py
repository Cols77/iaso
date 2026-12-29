"""INT-177 SR-341 EX-4..EX-7: a post-merge proof needs a stated reason the owner agrees to, and
the DEC-620 sandbox exception is offered only once the limit is confirmed (a failed cloud VM or
Docker attempt included), then only the owner's yes lets it land.
``set_plan(..., post_reason=)``, ``propose_post_merge(core, sr, session, reason)`` (the question
tool JSON), ``confirm_sandbox_limit(core, sr, attempt)`` and
``ask_sandbox_exception(core, sr, session)``."""

# ruff: noqa: F811 - fixtures imported from the sibling test modules
from __future__ import annotations

import json
from pathlib import Path

import pytest
from capture.test_guided_check import _answer, root  # noqa: F401

from iaso.api import open_core
from iaso.capture import proof
from iaso.capture.records import CaptureError
from iaso.evaluate import proofcheck

pytestmark = pytest.mark.sr("SR-341")

REASON = "the plugin loads only from main"


def test_ex4_a_post_merge_proof_with_no_reason_is_refused(root: Path) -> None:
    with pytest.raises(CaptureError, match="reason"):
        proof.set_plan(open_core(root), "SR-001", "see it from main", "live-session", True)


def test_ex5_the_owner_agrees_the_reason_and_the_proof_is_recorded_as_after_the_merge(
        root: Path) -> None:
    asked = proof.propose_post_merge(open_core(root), "SR-001", "s", REASON)["questions"][0]
    assert REASON in asked["question"]
    assert not proof.post_merge(open_core(root).index()["SR-001"])
    _answer(root, asked, asked["options"][0]["label"])
    record = open_core(root).index()["SR-001"]
    assert proof.post_merge(record) and proof.proof_of(record)["post_merge_reason"] == REASON


def _limited(root: Path) -> None:
    def run(tree, name, subject, **kw):
        return proofcheck.Verdict(name, "could not check", "its sandbox cannot", Path(),
                                  limit=True)

    proof.set_plan(open_core(root), "SR-001", None, None, None, True)
    proofcheck.evaluate_proofs(open_core(root), ["SR-001"], run=run)


def test_ex6_the_sandbox_exception_is_refused_until_the_limit_is_confirmed(root: Path) -> None:
    _limited(root)
    with pytest.raises(CaptureError, match="confirm"):
        proof.ask_sandbox_exception(open_core(root), "SR-001", "s")
    with pytest.raises(CaptureError, match="cloud VM or Docker"):
        proof.confirm_sandbox_limit(open_core(root), "SR-001", "")   # no attempt named


def test_ex7_a_confirmed_limit_and_the_owners_yes_let_it_land_unseen(root: Path) -> None:
    _limited(root)
    proof.confirm_sandbox_limit(open_core(root), "SR-001",
                                "a Docker image ran the same check and failed the same way")
    asked = proof.ask_sandbox_exception(open_core(root), "SR-001", "s")["questions"][0]
    _answer(root, asked, asked["options"][1]["label"])           # the no keeps it held
    assert proof.unconfirmed_proofs(open_core(root), ["SR-001"])
    _answer(root, asked, asked["options"][0]["label"])
    assert proof.unconfirmed_proofs(open_core(root), ["SR-001"]) == []
    json.dumps(asked)
