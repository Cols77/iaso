# ruff: noqa: F811
"""SR-655, SR-656 (INT-184): why a round failed decides the next step, the rounds run unasked on
the usual model, and the cases iaso stopped on come to the owner in one question."""

from __future__ import annotations

from pathlib import Path

import pytest
from debug.flow import Flow, commit  # noqa: F401
from debug.staged import OK, diagnosis, not_ok
from debug.test_selffix import (  # noqa: F401 - fixtures
    BRANCH,
    CASE,
    _git,
    fixes_add,
    iaso_repo,
    no_real_models,
)

from iaso import caseflow, debug, selfdebug
from iaso.api import open_core
from iaso.boundary import landing
from iaso.contracts import DispatchError
from iaso.understand import selfdebug as kind

LIMIT = "You've hit your 5-hour limit · resets 1:10pm"


def limit(wt: Path) -> None:
    raise DispatchError("run", LIMIT)


@pytest.mark.sr("SR-655")
def test_ex1_a_usage_limit_resumes_the_same_round_by_itself_and_asks_nothing(
        iaso_repo: Path) -> None:
    flow = Flow(iaso_repo, limit)
    out = flow.run()
    assert out.state == "waiting" and out.rounds == [] and out.question is None
    assert debug.state(flow.row) == "waiting" and "5-hour limit" in flow.row["waiting"]
    assert not any("pick" in key for key, _ in landing.lines(iaso_repo, session="s"))
    flow.fixer.steps = [fixes_add]
    assert flow.run().state == "fixed"
    # still round one, and neither the check nor the diagnosis was paid for twice
    assert flow.trail == [("check", 0), ("diagnosis", 1), ("fix", 1), ("fix", 1), ("review", 1)]


@pytest.mark.sr("SR-655")
@pytest.mark.parametrize("said, kind_of", [
    ("git add failed: fatal: Unable to create '/r/.git/index.lock': File exists.", "machine"),
    ("git commit failed: error: No space left on device", "machine"),
    ("git commit failed: no-commit-today", ""),
    ("the review found: No space left on device", "")])
def test_ex1_a_git_step_stopped_by_the_machine_is_a_limit_any_other_is_a_failure(
        said: str, kind_of: str) -> None:
    assert selfdebug._limit(RuntimeError(said)) == kind_of


@pytest.mark.sr("SR-655")
def test_ex2_a_partial_fix_gets_another_round_on_the_same_model_with_the_finding(
        iaso_repo: Path) -> None:
    flow = Flow(iaso_repo, fixes_add, reviews=[not_ok("it covers only whole numbers"), OK])
    out = flow.run()
    assert out.state == "fixed" and flow.fixer.models == ["sonnet", "sonnet"]
    assert flow.ran == ["check", "diagnosis", "fix", "review", "fix", "review"]
    assert "covers only whole numbers" in flow.fixer.seen[1]
    # the second review reads the whole fix, not only what the second round added
    assert "return a + b" in flow.reviewer.seen[1]


@pytest.mark.sr("SR-655")
def test_ex3_a_wrong_cause_is_diagnosed_again_before_any_fixer(iaso_repo: Path) -> None:
    def wrong(wt: Path) -> None:
        (wt / "src" / "iaso" / "wrong.py").write_text("X = 1\n", "utf-8")

    flow = Flow(iaso_repo, wrong, fixes_add, diagnoses=[diagnosis("the wrong one"), diagnosis()],
                reviews=[not_ok("add is not touched", "wrong-cause"), OK])
    out = flow.run()
    assert out.state == "fixed", out.detail
    assert flow.ran == ["check", "diagnosis", "fix", "review", "diagnosis", "fix", "review"]
    assert "add is not touched" in flow.diagnoser.seen[1]
    # the fix of the wrong cause is in the history and not in the fix
    assert "wrong.py" not in _git(iaso_repo, "ls-tree", "-r", "--name-only", BRANCH)
    assert "wrong.py" in _git(iaso_repo, "log", "--name-only", f"main..{BRANCH}")


@pytest.mark.sr("SR-655")
def test_a_defect_the_review_says_is_not_fixable_here_goes_back_to_the_verdicts(
        iaso_repo: Path) -> None:
    flow = Flow(iaso_repo, fixes_add, reviews=[not_ok("the tool is at fault", "not-here")],
                diagnoses=[diagnosis(), {"cause": "c", "path": "p", "verdict": "elsewhere",
                                         "waits_on": "git"}])
    assert flow.run().state == "aside" and flow.ran.count("fix") == 1
    assert flow.row["on"] == {"kind": "tool", "what": "git"}


@pytest.mark.sr("SR-655")
def test_ex4_the_same_failure_twice_stops_the_case(iaso_repo: Path) -> None:
    flow = Flow(iaso_repo, fixes_add, reviews=[
        not_ok("line 12 of /tmp/a1/calc.py is wrong after 0.4s"),
        not_ok("line 31 of /tmp/b2/calc.py is wrong after 1.2s"), OK])
    out = flow.run()
    assert out.state == "waiting" and flow.ran.count("fix") == 2        # no third round
    assert "the same failure twice" in out.detail and flow.row["stopped"]


@pytest.mark.sr("SR-655")
def test_two_tests_that_differ_by_their_number_are_two_failures() -> None:
    assert not caseflow.same_failure("round 1: tests/test_a.py::test_ex1 failed",
                                     "round 2: tests/test_a.py::test_ex2 failed")


@pytest.mark.sr("SR-655")
def test_ex5_a_round_that_changed_nothing_is_not_reviewed_and_counts(iaso_repo: Path) -> None:
    flow = Flow(iaso_repo, fixes_add)
    real, turns = flow.fixer, []

    def idle_first(**kw):
        turns.append(1)
        return {"test": "tests/test_calc.py::test_add"} if len(turns) == 1 else real(**kw)

    flow.fixer = idle_first
    out = flow.run()
    assert out.state == "fixed" and out.rounds == ["round 1: the fixer changed no file"]
    assert flow.ran.count("review") == 1


# --- the one question (SR-656) ----------------------------------------------------------


def _used_up(repo: Path, *ids: str) -> list[Flow]:
    out = []
    for case_id in ids:
        if case_id != CASE:
            debug.open_case(repo, id=case_id, kind="hook-error", target=case_id,
                            detail=f"KeyError: {case_id} is wrong")
        flow = Flow(repo, fixes_add, case=case_id, reviews=[
            not_ok("the first way misses"), not_ok("the second one too"), not_ok("so does this")])
        assert flow.run().state == "waiting" and flow.ran.count("fix") == 3
        out.append(flow)
    return out


def _question(repo: Path, session: str = "s") -> list[str]:
    return [text for key, text in landing.lines(repo, session=session)
            if key.startswith("model-pick")]


def _answer(repo: Path, label: str) -> list[str]:
    core = open_core(repo)
    ask = next(c for c in debug.open_cases(repo) if c.get("question"))["question"]
    core.log_append_many("events", [("question-answer", {
        "session": "s", "question": ask["question"], "options": ask["options"],
        "answer": label, "via": "question-tool"})])
    return kind.resume_picked(core, "s")


@pytest.mark.sr("SR-656")
def test_ex1_four_stopped_cases_are_one_question_and_nothing_ran_on_a_larger_model(
        iaso_repo: Path) -> None:
    flows = _used_up(iaso_repo, CASE, "hook-alpha", "hook-beta", "hook-gamma")
    assert {m for f in flows for m in f.fixer.models} == {"sonnet"}
    (text,) = _question(iaso_repo)
    for name in ("add is wrong", "alpha", "beta", "gamma"):
        assert name in text
    assert text.count("so does this") == 4              # what the last round found, for each
    assert _question(iaso_repo) == [text]               # the same words until it is answered
    (iaso_repo / ".iaso" / "session" / "s").mkdir(parents=True, exist_ok=True)
    assert _question(iaso_repo, "another") == []        # one session asks, not each of them
    label = flows[0].row["question"]["options"][0]["label"]
    assert "opus" in label and len(_answer(iaso_repo, label)) == 4      # one answer, four runs
    assert _question(iaso_repo) == []


@pytest.mark.sr("SR-656")
def test_ex2_a_parked_case_stays_listed_and_is_not_asked_about_again(iaso_repo: Path) -> None:
    (flow,) = _used_up(iaso_repo, CASE)
    assert _question(iaso_repo) and _answer(iaso_repo, caseflow.PARK) == []
    debug.landed(iaso_repo, "HEAD")
    assert _question(iaso_repo) == [] and flow.run().state == "aside"
    assert CASE in {c["id"] for c in debug.open_cases(iaso_repo)}
    assert debug.state(flow.row) == "waiting" and "parked" in debug.casestate.waits_on(flow.row)


@pytest.mark.sr("SR-656")
def test_ex3_a_failed_first_round_is_followed_by_the_next_with_no_question(
        iaso_repo: Path) -> None:
    flow = Flow(iaso_repo, fixes_add, reviews=[not_ok("not yet"), OK])
    assert flow.run().state == "fixed" and len(flow.fixer.models) == 2
    assert _question(iaso_repo) == [] and not flow.row.get("question")


@pytest.mark.sr("SR-656")
def test_ex4_a_parked_case_seen_again_comes_back_saying_so(iaso_repo: Path) -> None:
    (flow,) = _used_up(iaso_repo, CASE)
    _question(iaso_repo)
    _answer(iaso_repo, caseflow.PARK)
    debug.open_case(iaso_repo, id=CASE, kind="hook-error", target="stop",
                    detail="ValueError: add is wrong (SR-001)")
    (text,) = _question(iaso_repo)
    assert "it happened again" in text and flow.fixer.models == ["sonnet"] * 3
    # the earlier "leave it parked" does not answer the new question
    assert debug.state(flow.row) == "needs the owner"
