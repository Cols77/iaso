"""SR-514 (INT-150): a shipped workflow stage that failed does not rerun one level up by itself:
it returns a question (``model-choice``) for the main session, in a benchmark run too;
``args.free_only`` says the chooser lists free models only."""

from __future__ import annotations

import pytest

from .test_workflows import OK, PLAN, run

pytestmark = pytest.mark.sr("SR-514")
CASE = {"id": "c1", "kind": "stale-link", "target": "SR-1", "detail": "d"}
FAIL = {"resolved": False, "finding": "still stale"}
ROUNDS = ["haiku", *["sonnet", "sonnet"] * 3]      # the facts, then three times fix and check


def test_debug_cases_failed_round_asks_instead_of_running_on_opus() -> None:
    ran = run("debug-cases", {"cases": [CASE], "worktree": "/w"},
              {"fix c1": [{"resolved": True, "finding": "x"}], "verify c1": [FAIL]})
    assert [c["model"] for c in ran["calls"]] == ROUNDS
    assert ran["result"]["resolved"] == [] and len(ran["result"]["questions"]) == 1
    asked = ran["result"]["questions"][0]
    assert asked["id"] == "c1" and "model" in asked["question"].lower() and asked["options"]


def test_debug_cases_benchmark_run_asks_too_and_names_free_only() -> None:
    ran = run("debug-cases", {"cases": [CASE], "worktree": "/w", "benchmark": True,
                              "free_only": True},
              {"fix c1": [{"resolved": True, "finding": "x"}], "verify c1": [FAIL]})
    assert [c["model"] for c in ran["calls"]] == ROUNDS
    assert ran["result"]["resolved"] == [] and len(ran["result"]["questions"]) == 1
    assert "free models only" in ran["result"]["questions"][0]["question"]


def test_intent_build_failed_item_asks_instead_of_building_on_opus() -> None:
    gate = {"exitCode": 0, "finding": "passed"}
    ran = run("intent-build", PLAN, {"plan tests": [OK], "plan gate": [gate],
                                     "acceptance tests": [OK], "build 1": [OK],
                                     "check 1": [{"ok": False, "finding": "red"}]})
    assert "opus" not in [c["model"] for c in ran["calls"]]
    assert len(ran["result"]["questions"]) == 1 and ran["result"]["done"] is False


def test_intent_build_benchmark_run_asks_instead_of_retrying_on_opus() -> None:
    gate = {"exitCode": 0, "finding": "passed"}
    ran = run("intent-build", {**PLAN, "benchmark": True},
              {"plan tests": [OK], "plan gate": [gate], "acceptance tests": [OK], "build 1": [OK],
               "check 1": [{"ok": False, "finding": "red"}, OK], "prove": [gate]})
    assert "opus" not in [c["model"] for c in ran["calls"]]
    assert len(ran["result"]["questions"]) == 1 and ran["result"]["built"] == []
