"""SR-487: every attempt is recorded and only a commit on main is delivery."""

from __future__ import annotations

import json

import pytest

from bench.hermes import attempt as A

from .conftest import JUDGE_DONE, JUDGE_QUEUED, JUDGE_STARTED, LOOP, RECORDS

pytestmark = pytest.mark.sr("SR-487")
DONE_LOOP = {".iaso/session/local-s1/intent/abc123.json": {
    "digest": "sha256:abc123", "intent": "INT-001", "step": "proven",
    "opened_at": "2026-12-07T00:00:00Z"}}


def test_ex1_a_staged_merge_and_a_done_intent_are_not_delivery(rig) -> None:
    stage = ["git checkout -q -b work", "echo x > x.txt", "git add x.txt", "git commit -q -m w",
             "git checkout -q main", "git merge --no-ff --no-commit work"]
    held = {"exit": 5, "verification": {"available": True, "full_pending": True}}
    att = rig.run([{"write": {**DONE_LOOP, **RECORDS, **JUDGE_QUEUED, **JUDGE_STARTED,
                              **JUDGE_DONE}, "sh": stage,
                    "reply": "Done: INT-001 closed, every proof shown, merge staged."}],
                  merge=held, policy_edit={"retries": {"merge_hold": 0}})
    assert att.merging_at_end and att.main_end == att.main_start
    assert att.delivered is False
    assert att.terminal["reason"] == A.RECOVERY_EXHAUSTED


def test_ex1_the_rule_itself() -> None:
    assert A.delivered("a", "b", merging=False)
    assert not A.delivered("a", "a", merging=False)
    assert not A.delivered("a", "b", merging=True)
    assert not A.delivered("a", None, merging=False)


def test_ex2_every_attempt_of_a_round_is_kept(rig) -> None:
    rig.run([{"reply": "First try."}], mode="observe")
    rig.run([{"write": {**LOOP}, "reply": "Second: which colour do you want for errors?"}])
    folders = sorted(p.name for p in rig.out.iterdir())
    assert folders == ["attempt-01", "attempt-02"]
    first = json.loads((rig.out / "attempt-01" / "attempt.json").read_text())
    second = json.loads((rig.out / "attempt-02" / "attempt.json").read_text())
    assert first["terminal"]["reason"] == A.LOOP_SKIPPED
    assert second["terminal"]["reason"] == A.OWNER_DECISION
    for record in (first, second):
        assert record["policy_sha256"] and record["main_start"] and "elapsed_seconds" in record
        assert {i["kind"] for i in record["interventions"]} <= {"observe", "steer"}
