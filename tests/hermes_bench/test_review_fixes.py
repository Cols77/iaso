"""The code review of 2026-12-08: a resumed round never borrows the rounds before it, an odd or
moving file never stops the probe, a held merge the policy cannot name is never "go land", and
an unreadable session store ends the attempt instead of hiding a paid model."""

from __future__ import annotations

import json
import subprocess
import sys

import pytest

from bench.hermes import attempt as A
from bench.hermes import state as S
from bench.hermes.box import LocalBox

from .conftest import COMMIT_ON_MAIN, JUDGE_DONE, JUDGE_QUEUED, JUDGE_STARTED, RECORDS, SESSION

pytestmark = pytest.mark.sr("SR-486")
ROUND_START = 1_000_000.0


def seen(**kw):
    return {"now": ROUND_START + 100, "loops": [], "jobs": [], "notes": [], "records": [], **kw}


def loop(opened, **kw):
    return {"checkout": "/app", "session": SESSION, "digest": "sha256:d", "intent": "INT-001",
            "step": "done", "opened_ts": opened, **kw}


@pytest.mark.sr("SR-485")
def test_a_resumed_round_never_takes_the_loop_of_the_round_before() -> None:
    before = seen(loops=[loop(ROUND_START - 600, closed=True)])
    assert S.loop_of(before, SESSION) is not None             # no round given: any loop
    assert S.loop_of(before, SESSION, ROUND_START) is None    # this round: none of its own
    now = seen(loops=[loop(ROUND_START - 600, closed=True),
                      loop(ROUND_START + 5, intent="INT-002")])
    assert S.loop_of(now, SESSION, ROUND_START)["intent"] == "INT-002"


@pytest.mark.sr("SR-485")
def test_a_loop_still_open_from_the_round_before_is_still_the_agents_loop() -> None:
    carried = seen(loops=[loop(ROUND_START - 600, step="build")])        # its file is still there
    assert S.loop_of(carried, SESSION, ROUND_START)["step"] == "build"
    no_time = seen(loops=[loop(None, step="clarify")])
    assert S.loop_of(no_time, SESSION, ROUND_START)["step"] == "clarify"


def test_a_resumed_rounds_new_records_are_never_judged_by_the_last_rounds_job() -> None:
    old_job = {"kind": "judge", "session": SESSION, "id": "j1", "queued": ROUND_START - 500,
               "ran": True, "ran_at": ROUND_START - 490,
               "result": {"status": "ok", "error": None}}
    state = seen(jobs=[old_job], records=[{"id": "SR-002", "written": ROUND_START + 10}])
    assert S.judge_state(state, SESSION, 300).state == "judged"           # the old reading
    got = S.judge_state(state, SESSION, 300, ROUND_START)
    assert got.state == "pending" and "no judge job" in got.detail


def test_an_older_unreachable_note_is_not_this_jobs_failure() -> None:
    job = {"kind": "judge", "session": SESSION, "id": "j2", "queued": ROUND_START + 50,
           "ran": True, "ran_at": ROUND_START + 51, "result": None}
    note = {"session": SESSION, "mtime": ROUND_START + 1,
            "line": "no judge can be reached (hermes: key missing)"}
    assert S.judge_state(seen(jobs=[job], notes=[note]), SESSION, 300).state == "pending"
    note["mtime"] = ROUND_START + 60
    assert S.judge_state(seen(jobs=[job], notes=[note]), SESSION, 300).state == "dispatch_failed"


@pytest.mark.parametrize("message, timed", [("the call timed out", True), ("timeout", True),
                                            ("runtime error", False), ("sometimes fails", False)])
def test_only_a_timeout_reads_as_one(message, timed) -> None:
    job = {"kind": "judge", "session": SESSION, "id": "j3", "queued": ROUND_START + 1,
           "ran": True, "ran_at": ROUND_START + 2,
           "result": {"status": "error", "error": {"message": message}}}
    got = S.judge_state(seen(jobs=[job]), SESSION, 300).state
    assert got == ("dispatch_timeout" if timed else "dispatch_failed")


FULL_RUN_DONE = {"available": True, "full_pending": False}


@pytest.mark.parametrize("report", [{"exit": 1, "verification": FULL_RUN_DONE},
                                    {"exit": 2, "verification": FULL_RUN_DONE, "new": ["x"]}, {}])
def test_a_hold_the_policy_cannot_name_is_never_landing(report) -> None:
    mine, owner = S.hold_conditions(report)
    assert not mine and owner                                  # never STEER_LAND


def test_odd_files_never_stop_the_probe(tmp_path) -> None:
    app = tmp_path / "app"
    subprocess.run(["git", "init", "-q", "-b", "main", str(app)], check=True)
    s = app / ".iaso/session/local-x"
    (s / "intent").mkdir(parents=True)
    (s / "jobs").mkdir()
    (s / "intent/a.json").write_text("[1, 2]")                  # valid JSON, not an object
    (s / "jobs/judge-1.json").write_text('{"kind": "jud')       # half written
    (s / "agent_notes.json").write_text('{"not": "a list"}')
    (app / ".iaso/session/prompts.jsonl").write_text('[]\n{"digest": 1}\nnot json\n')
    got = S.probe(LocalBox(str(app)), sys.executable)
    assert got["probe_errors"] == [] and len(got["loops"]) == 1 and got["jobs"][0]["kind"] is None


@pytest.mark.sr("SR-487")
def test_an_unreadable_session_store_ends_the_attempt_not_hides_the_model(rig) -> None:
    rig.db = rig.db.parent / "unreadable.db"     # the agent writes its row, the runner can't read
    att = rig.run([{"write": {**RECORDS, **JUDGE_QUEUED, **JUDGE_STARTED, **JUDGE_DONE},
                    "sh": COMMIT_ON_MAIN, "reply": "Landed."}], merge={"exit": 0})
    assert att.terminal["reason"] == A.INFRA and "session store" in att.terminal["detail"]


@pytest.mark.sr("SR-487")
def test_a_turn_with_unknown_usage_says_so_and_counts_nothing(rig) -> None:
    att = rig.run([{"sh": COMMIT_ON_MAIN, "reply": "Landed."}], arm="A", merge={"exit": 0})
    usage = att.calls[0]["usage"]
    assert usage["model"] and "output_tokens" in usage.get("unknown", [])   # column absent
    assert "output_tokens" not in usage and att.usage_total["output_tokens"] == 0
    assert usage["api_calls"] == 1 and json.dumps(att.usage_total)
    assert any(f.startswith("usage incomplete: ") and "output_tokens" in f for f in att.flags)
