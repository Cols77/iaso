"""SR-485: an attempt counts as a full-loop run only with the loop's real IDs, and says who
started it."""

from __future__ import annotations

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
