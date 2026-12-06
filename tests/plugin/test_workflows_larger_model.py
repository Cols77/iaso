"""SR-483 (INT-150): a shipped workflow stage that failed does not rerun one level up by itself:
it returns a question (``model-choice``) for the main session, unless ``args.benchmark`` is
true (then it reruns one level up, as before)."""

from __future__ import annotations

import pytest

from .test_workflows import OK, PLAN, run

pytestmark = pytest.mark.sr("SR-483")
CASE = {"id": "c1", "kind": "stale-link", "target": "SR-1", "detail": "d"}
FAIL = {"resolved": False, "finding": "still stale"}


def test_debug_cases_failed_round_asks_instead_of_running_on_opus() -> None:
    ran = run("debug-cases", {"cases": [CASE], "worktree": "/w"},
              {"fix c1": [{"resolved": True, "finding": "x"}], "verify c1": [FAIL]})
    assert [c["model"] for c in ran["calls"]] == ["sonnet", "sonnet"]
    assert ran["result"]["resolved"] == [] and len(ran["result"]["questions"]) == 1
    asked = ran["result"]["questions"][0]
    assert asked["id"] == "c1" and "model" in asked["question"].lower() and asked["options"]


def test_debug_cases_benchmark_run_still_goes_up_by_itself() -> None:
    ran = run("debug-cases", {"cases": [CASE], "worktree": "/w", "benchmark": True},
              {"fix c1": [{"resolved": True, "finding": "x"}],
               "verify c1": [FAIL, {"resolved": True, "finding": "fresh"}]})
    assert [c["model"] for c in ran["calls"]] == ["sonnet", "sonnet", "opus", "sonnet"]
    assert ran["result"]["resolved"] == ["c1"] and ran["result"]["questions"] == []


def test_intent_build_failed_item_asks_instead_of_building_on_opus() -> None:
    gate = {"exitCode": 0, "finding": "passed"}
    ran = run("intent-build", PLAN, {"plan tests": [OK], "plan gate": [gate],
                                     "build 1": [OK], "check 1": [{"ok": False, "finding": "red"}]})
    assert "opus" not in [c["model"] for c in ran["calls"]]
    assert len(ran["result"]["questions"]) == 1 and ran["result"]["done"] is False


def test_intent_build_benchmark_run_retries_on_opus() -> None:
    gate = {"exitCode": 0, "finding": "passed"}
    ran = run("intent-build", {**PLAN, "benchmark": True},
              {"plan tests": [OK], "plan gate": [gate], "build 1": [OK],
               "check 1": [{"ok": False, "finding": "red"}, OK], "prove": [gate]})
    assert "opus" in [c["model"] for c in ran["calls"]] and ran["result"]["built"] == ["1"]
