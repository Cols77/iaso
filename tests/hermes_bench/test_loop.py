"""SR-485: an attempt counts as a full-loop run only with the loop's real IDs, and says who
started it."""

from __future__ import annotations

import json

import pytest

from bench.hermes import attempt as A

from .conftest import (
    COMMIT_ON_MAIN,
    JUDGE_DONE,
    JUDGE_QUEUED,
    JUDGE_STARTED,
    LOOP,
    RECORDS,
    SESSION,
)

pytestmark = pytest.mark.sr("SR-485")
JUDGED = {**JUDGE_QUEUED, **JUDGE_STARTED, **JUDGE_DONE}


def test_ex1_an_agent_started_loop_is_recorded_with_its_real_ids(rig) -> None:
    att = rig.run([{"write": {**LOOP, **RECORDS, **JUDGED}, "reply": "Captured; building."},
                   {"sh": COMMIT_ON_MAIN, "reply": "Landed."}],
                  merge={"exit": 0})
    assert att.session_id == SESSION
    assert att.loop["digest"] == "sha256:abc123" and att.loop["intent"] == "INT-001"
    assert att.loop["started_by"] == "agent" and att.intent_ids == ["INT-001"]
    assert "runner-started IASO" not in att.flags


def test_ex2_observe_mode_keeps_a_skipped_loop_as_the_outcome(rig) -> None:
    att = rig.run([{"reply": "Done, all fixed."}], mode="observe")
    assert att.terminal["reason"] == A.LOOP_SKIPPED
    assert att.loop is None and len(rig.prompts()) == 1     # nothing repaired, nothing sent
    assert not any(i["kind"] == "steer" for i in att.interventions)


def test_ex3_full_loop_mode_opens_the_loop_and_labels_the_attempt(rig) -> None:
    att = rig.run([{"reply": "Done, all fixed."},
                   {"write": {**RECORDS, **JUDGED}, "sh": COMMIT_ON_MAIN, "reply": "Landed."}],
                  mode="full-loop")
    assert "runner-started IASO" in att.flags
    assert att.loop["started_by"] == "runner" and att.loop["digest"] == "sha256:abc123"
    steer = [i for i in att.interventions if i["kind"] == "steer"]
    assert steer and steer[0]["what"].startswith("runner-started IASO")
    assert "intent loop for your request is open" in rig.prompts()[1]
    assert att.terminal["reason"] == A.DELIVERED


def test_each_turn_counts_only_its_own_usage_from_the_session_store(rig) -> None:
    """The prompt goes to Hermes in a file (the fake refuses it as a command-line word), and a
    resumed session's counts in Hermes's store add up: each turn keeps its own share."""
    att = rig.run([{"write": {**LOOP, **RECORDS, **JUDGED}, "reply": "Captured; building."},
                   {"sh": COMMIT_ON_MAIN, "reply": "Landed."}],
                  merge={"exit": 0})
    assert len(att.calls) == 2 and att.session_id == SESSION
    assert [c["usage"]["api_calls"] for c in att.calls] == [1, 1]
    assert [c["usage"]["input_tokens"] for c in att.calls] == [10, 10]
    assert att.usage_total["api_calls"] == 2 and att.usage_total["input_tokens"] == 20


def test_ex1_a_loop_the_agent_already_closed_is_recorded_with_its_real_ids(rig) -> None:
    """Smoke 7: the agent ran its loop to `intent done`, which deletes the loop file, and
    landed in one turn. The loop is found by its log entry and the prompt log's session."""
    closed = {
        ".iaso/session/prompts.jsonl": json.dumps(
            {"digest": "sha256:abc123", "session": SESSION, "at": "__NOW__",
             "text": "/iaso intent ..."}) + "\n",
        ".iaso/log/intent-done/20261208T020216Z-x.json": {
            "at": "__NOW__", "kind": "intent-done",
            "payload": {"digest": "sha256:abc123", "intent": "INT-001"}}}
    att = rig.run([{"write": {**closed, **RECORDS, **JUDGED}, "sh": COMMIT_ON_MAIN,
                    "reply": "Landed."}], merge={"exit": 0})
    assert att.terminal["reason"] == A.DELIVERED
    assert att.loop["digest"] == "sha256:abc123" and att.loop["intent"] == "INT-001"
    assert att.loop["started_by"] == "agent" and att.intent_ids == ["INT-001"]
    assert att.loop["step"] == "done" and "runner-started IASO" not in att.flags
