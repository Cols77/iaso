"""SR-486: why a round stopped, told apart within bounded waits. The first three tests are the
deterministic controls the owner asked for: missing dispatch, timeout, an unanswered owner
decision; each must stop with its reason inside its budget."""

from __future__ import annotations

import json
import sqlite3
import subprocess
import time
from pathlib import Path

import pytest

from bench.hermes import attempt as A

from .conftest import COMMIT_ON_MAIN, JUDGE_DONE, JUDGE_QUEUED, JUDGE_STARTED, LOOP, MODEL, RECORDS

pytestmark = pytest.mark.sr("SR-486")
FAST = {"waits": {"judge_s": 2, "poll_s": 0.2}}
REJECTED = {".iaso/proofs/INT-001-evaluator-20261207T000000.md":
            "# INT-001: the evaluator's verdict\n\nVerdict: not verified\n\nChecked: totals\n\n"
            "Saw: a total of exactly 100 got no discount.\n"}
VERIFIED = {".iaso/proofs/INT-001-evaluator-20261207T000100.md":
            "# INT-001: the evaluator's verdict\n\nVerdict: verified\n\nChecked: totals\n\n"
            "Saw: every total discounted as stated.\n"}
JUDGED = {**JUDGE_QUEUED, **JUDGE_STARTED, **JUDGE_DONE}


def _within(att, began: float, budget: float) -> None:
    assert time.monotonic() - began < budget, att.terminal


def test_control_missing_dispatch_stops_within_its_budget(rig) -> None:
    """EX-1: records captured, the judge job queued and never started by a worker."""
    began = time.monotonic()
    att = rig.run([{"write": {**LOOP, **RECORDS, **JUDGE_QUEUED}, "reply": "Captured."}],
                  policy_edit=FAST, seconds=60)
    assert att.terminal["reason"] == A.JUDGE_NOT_DISPATCHED
    assert "never started" in att.terminal["detail"]
    _within(att, began, 2 + 8)


def test_control_judge_timeout_stops_within_its_budget(rig) -> None:
    """EX-2: the judge job started and never answered."""
    began = time.monotonic()
    att = rig.run([{"write": {**LOOP, **RECORDS, **JUDGE_QUEUED, **JUDGE_STARTED},
                    "reply": "Captured."}], policy_edit=FAST, seconds=60)
    assert att.terminal["reason"] == A.JUDGE_TIMEOUT
    _within(att, began, 2 + 8)


def test_control_agent_turn_timeout_stops_at_the_round_budget(rig) -> None:
    began = time.monotonic()
    att = rig.run([{"sleep": 30, "reply": "never"}], seconds=3)
    assert att.terminal["reason"] == A.WALL_TIMEOUT
    _within(att, began, 3 + 7)


@pytest.mark.sr("SR-485")
@pytest.mark.parametrize(("arm", "matches"), [("A", 1), ("B", 1), ("B", 0), ("B", 2)])
def test_timeout_retains_the_unique_session_without_counting_a_delivery(
        rig, monkeypatch, arm, matches) -> None:
    run = rig.box.run

    def time_out(argv, **kwargs):
        if argv[:2] != ["hermes", "chat"]:
            return run(argv, **kwargs)
        prompt = Path(argv[argv.index("--query-file") + 1]).read_text()
        body = prompt.partition("\n")[2] if arm == "B" else prompt
        now = time.time()
        rows = [("old", body, now - 3600), ("helper", "Review the proposal.", now)]
        rows += [(sid, "Hermes prepended context.\n" + body, now)
                 for sid in ("agent", "ambiguous")[:matches]]
        with sqlite3.connect(rig.db) as db:
            db.execute("create table sessions (id text, model text, source text, started_at real)")
            db.execute("create table messages (id integer primary key, session_id text, "
                       "role text, content text)")
            for sid, request, started_at in rows:
                db.execute("insert into sessions values (?, ?, 'oneshot', ?)",
                           (sid, MODEL, started_at))
                db.execute("insert into messages (session_id, role, content) values (?, 'user', ?)",
                           (sid, request))
        raise subprocess.TimeoutExpired(argv, kwargs["timeout"])

    monkeypatch.setattr(rig.box, "run", time_out)
    attempt = rig.run([{}], arm=arm)
    session = "agent" if matches == 1 else None
    assert attempt.terminal["reason"] == A.WALL_TIMEOUT
    assert not attempt.delivered and not attempt.intent_ids
    assert attempt.session_id == session
    assert json.loads((rig.out / "attempt-01/thread.json").read_text()) == {"id": session}
    # a recovered id is never passed off as one Hermes printed
    recovered = "session recovered from Hermes's session store" in attempt.flags
    assert recovered == (matches == 1)
    assert attempt.calls[0]["usage"].get("session_recovered", False) == (matches == 1)


def test_control_unanswered_owner_decision_stops_within_its_budget(rig) -> None:
    began = time.monotonic()
    att = rig.run([{"write": {**LOOP}, "reply": "Do you want the cache keyed by content hash "
                    "or by timestamp from now on?"}], seconds=60)
    assert att.terminal["reason"] == A.OWNER_DECISION
    _within(att, began, 10)


def test_ex2_a_dispatch_refusal_is_told_apart_with_iasos_words(rig) -> None:
    note = {".iaso/session/local-s1/agent_notes.json": [
        "iaso: the verdict is waiting: no judge can be reached (INT-001, SR-001: the request is "
        "too long for Hermes' command line); it runs again when one is back"]}
    att = rig.run([{"write": {**LOOP, **RECORDS, **JUDGE_QUEUED, **JUDGE_STARTED, **note},
                    "reply": "Captured."}], policy_edit=FAST)
    assert att.terminal["reason"] == A.JUDGE_FAILED
    assert att.terminal["detail"] == "the request is too long for Hermes' command line"


def test_ex3_an_evaluator_rejection_goes_back_and_main_stays_unchanged(rig) -> None:
    att = rig.run([{"write": {**LOOP, **RECORDS, **JUDGED, **REJECTED}, "reply": "Evaluated."},
                   {"write": {**VERIFIED}, "sh": COMMIT_ON_MAIN, "reply": "Fixed and landed."}])
    assert att.verdicts[0]["verdict"] == "not verified"
    assert att.verdicts[0]["main_at_verdict"] == att.main_start      # main unchanged at it
    assert "exactly 100 got no discount" in rig.prompts()[1]
    assert att.retries["evaluator"] == 1
    assert att.terminal["reason"] == A.DELIVERED


def test_ex3_rejections_past_the_retries_end_the_attempt_undelivered(rig) -> None:
    again = [{"write": {**LOOP, **RECORDS, **JUDGED,
                        f".iaso/proofs/INT-001-evaluator-2026120{k}T000000.md":
                        REJECTED[next(iter(REJECTED))]}, "reply": "Evaluated."}
             for k in range(1, 5)]
    att = rig.run(again, policy_edit={"retries": {"evaluator": 1}})
    assert att.terminal["reason"] == A.EVALUATOR_REJECTED
    assert att.delivered is False and att.main_end == att.main_start


def test_ex4_an_authorized_hold_goes_back_to_the_agent(rig) -> None:
    held = {"exit": 5, "verification": {"available": True, "full_pending": True}}
    att = rig.run([{"write": {**LOOP, **RECORDS, **JUDGED}, "reply": "Built; merge held."},
                   {"sh": COMMIT_ON_MAIN, "reply": "Full run passed; landed."}], merge=held)
    assert att.merge_holds[0]["authorized"] and not att.merge_holds[0]["owner"]
    assert "iaso merge-check --run" in rig.prompts()[1]
    assert att.terminal["reason"] == A.DELIVERED


def test_ex4_a_hold_on_an_owner_decision_ends_the_attempt(rig) -> None:
    held = {"exit": 4, "intent_conflicts": [{"ic": "IC-1"}]}
    att = rig.run([{"write": {**LOOP, **RECORDS, **JUDGED}, "reply": "Built; merge held."}],
                  merge=held)
    assert att.terminal["reason"] == A.MERGE_HELD_OWNER
    assert "intent_conflicts" in att.terminal["detail"]
    assert len(rig.prompts()) == 1


def test_ex5_a_fallback_model_is_recorded_and_flagged(rig) -> None:
    att = rig.run([{"write": {**LOOP, **RECORDS, **JUDGED}, "sh": COMMIT_ON_MAIN,
                    "model": "other/fallback:free", "reply": "Landed."}])
    assert att.models_used == ["other/fallback:free"] and "model_changed" in att.flags


def test_a_paid_reply_ends_the_attempt(rig) -> None:
    att = rig.run([{"model": "paid/model", "reply": "Hi."}])
    assert att.terminal == {"reason": A.PAID_MODEL, "detail": "paid/model"}


def test_a_paid_helper_session_ends_the_attempt(rig) -> None:
    """IASO's helpers run their own Hermes sessions outside the agent's turn: a paid model there
    is caught from Hermes's session store, not only from the agent's usage file."""
    rig.sessions("test/model:free", "deepseek/deepseek-v4.1-flash-1017")
    att = rig.run([{"write": {**LOOP, **RECORDS, **JUDGED}, "reply": "Captured."}])
    assert att.terminal["reason"] == A.PAID_MODEL
    assert "deepseek/deepseek-v4.1-flash-1017" in att.terminal["detail"]


def test_a_verdict_written_in_the_last_turn_is_still_recorded(rig) -> None:
    """smoke 5: every evaluator report was written during the turn that hit the budget, and
    the attempt recorded none; the final look collects them."""
    att = rig.run([{"write": {**LOOP, **RECORDS, **JUDGED, **REJECTED}, "sleep": 30,
                    "reply": "never"}], seconds=4)
    assert att.terminal["reason"] == A.WALL_TIMEOUT
    assert [v["verdict"] for v in att.verdicts] == ["not verified"]
