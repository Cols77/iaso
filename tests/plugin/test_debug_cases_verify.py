"""SR-510 (INT-155): the debug-cases workflow's verify step runs the background fixer's
verification through one iaso command, ``iaso debug verify``, and its fix prompt tells the agent
to write the failing test first. A meaning change still comes back as one owner question."""

from __future__ import annotations

import re

import pytest

from .test_workflows import run

pytestmark = pytest.mark.sr("SR-510")

CASE = {"id": "c1", "kind": "hook-error", "target": "stop", "detail": "boom"}
OK = {"resolved": True, "finding": "fixed"}


def _prompts(answers: dict) -> dict[str, str]:
    ran = run("debug-cases", {"cases": [CASE], "worktree": "/w"}, answers)
    return {c["label"]: c["prompt"] for c in ran["calls"]}


def test_ex1_the_verify_step_runs_the_fixers_verification_command() -> None:
    verify = _prompts({"fix c1": [OK], "verify c1": [OK]})["verify c1"]
    assert "debug verify c1" in verify and "--worktree" in verify and "--test" in verify


def test_ex1_the_fix_prompt_tells_the_agent_to_write_the_failing_test_first() -> None:
    fix = _prompts({"fix c1": [OK], "verify c1": [OK]})["fix c1"]
    assert re.search(r"failing test first|test first", fix, re.I)


def test_ex3_a_meaning_change_comes_back_as_one_owner_question() -> None:
    asked = {"resolved": False, "finding": "the judge reads the meaning as changed",
             "question": {"question": "Which meaning?", "options": ["a", "b"]}}
    ran = run("debug-cases", {"cases": [CASE], "worktree": "/w"},
              {"fix c1": [OK], "verify c1": [asked]})
    assert ran["result"]["questions"] == [{"id": "c1", "question": "Which meaning?",
                                           "options": ["a", "b"]}]
    assert ran["result"]["resolved"] == []
