"""INT-153: the record judge catches a guard a new path drops (SR-496), reads labelled assumptions
against the owner's words (SR-497) and wants an attempt to get past every stated guard (SR-498).
Nothing calls a model: the judge's answers are scripted and applied in process. The judge's
answer gains a ``guards`` object and an ``assumptions`` list on each verdict; see each test."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

import iaso.understand as understand
from iaso.api import open_core
from iaso.understand import judge
from understand.test_judge_cascade import world  # noqa: F401
from understand.test_judge_job import build_job, entry_of
from understand.test_judge_questions import answer, applied_on, written

SIX = ["clarify-gate", "records-per-change", "untraced-line", "judge", "proofs", "merge-hold"]
AGENTS = Path(understand.__file__).parent / "agents"


def _verdict(applied: Any) -> dict[str, Any]:
    return next(e["payload"] for e in applied.entries if e["kind"] == "verdict")


def _no_approval(applied: Any) -> bool:
    return not [e for e in applied.entries if e["kind"] == "approval"]


def _prompt() -> str:
    return " ".join((AGENTS / "judge.md").read_text(encoding="utf-8").lower().split())


# ---- SR-496 ---------------------------------------------------------------------------------


@pytest.mark.sr("SR-496")
def test_the_six_guards_are_one_list_in_one_place() -> None:
    from iaso import guards

    assert list(guards.NORMAL_GUARDS) == SIX


@pytest.mark.sr("SR-496")
def test_every_requirement_the_judge_reads_carries_the_list(world: Path) -> None:  # noqa: F811
    entry = entry_of(build_job(open_core(world), ["SR-001"]), "SR-001")
    assert entry["guards"] == SIX


@pytest.mark.sr("SR-496")
def test_the_judge_is_told_to_read_for_a_path_outside_a_normal_session() -> None:
    text = _prompt()
    assert "outside a normal session" in text
    # EX-5: the wording ("an improvement to the debug command") never hides a new path
    assert "examples" in text and "guards" in text
    # EX-3 of SR-500 too: a path that changes only records still needs the table
    assert "only records" in text or "records only" in text
    for name in ("kept", "replaced", "dropped"):
        assert name in text


@pytest.mark.sr("SR-496")
def test_the_answer_shape_has_a_guards_finding() -> None:
    guards = judge.schema["properties"]["verdicts"]["items"]["properties"]["guards"]
    assert set(guards["properties"]) >= {"unsaid", "weak", "bypassed", "dropped"}


@pytest.mark.sr("SR-496")
@pytest.mark.parametrize("kind", ["unsaid", "weak", "bypassed"])
def test_ex1_ex2_ex4_a_unsaid_or_weak_or_bypassed_guard_is_a_refusal_holding_the_gate(
        world: Path, kind: str) -> None:  # noqa: F811
    """EX-1 (guards left unsaid), EX-2 (a replacement that does not do the job), EX-4 (said kept
    but an example gets past it): not supported, nothing approved, the finding names the guards."""
    named = SIX if kind == "unsaid" else ["merge-hold"]
    given = answer(("SR-001", "supported"),
                   **{"SR-001": {"clear": True, "guards": {kind: named}}})
    applied = applied_on(world, ["SR-001"], given)
    verdict = _verdict(applied)
    assert verdict["verdict"] != "supported" and verdict["score"] == 0
    assert all(g in " ".join(verdict["beyond"]) for g in named)
    assert _no_approval(applied)


@pytest.mark.sr("SR-496")
def test_ex3_a_dropped_guard_is_one_owner_question_and_never_accepted(
        world: Path) -> None:  # noqa: F811
    given = answer(("SR-001", "supported"),
                   **{"SR-001": {"clear": True, "by": "judge",
                                 "guards": {"dropped": ["untraced-line"]}}})
    applied = applied_on(world, ["SR-001"], given)
    assert _no_approval(applied)
    (question,) = written(world)                  # the model asked nothing: the judge's own
    assert "untraced line" in json.dumps(question).lower().replace("-", " ")
    assert question["records"][0]["id"] == "SR-001"


@pytest.mark.sr("SR-496")
def test_ex3_a_drop_the_model_already_asks_about_is_not_asked_twice(
        world: Path) -> None:  # noqa: F811
    given = answer(("SR-001", "supported"),
                   **{"SR-001": {"clear": True, "by": "judge",
                                 "guards": {"dropped": ["untraced-line"]}}})
    given["questions"] = [{"question": "This new way skips the untraced line. Skip it there?",
                           "header": "Untraced", "records": ["SR-001"], "blocking": True,
                           "options": [{"label": "Keep it", "consequence": "held as usual"},
                                       {"label": "Skip it", "consequence": "you accept it"}],
                           "recommended_reason": "a normal session never skips it"}]
    applied = applied_on(world, ["SR-001"], given)
    assert _no_approval(applied)
    assert len(written(world)) == 1


@pytest.mark.sr("SR-496")
def test_a_complete_table_is_no_finding(world: Path) -> None:  # noqa: F811
    given = answer(("SR-001", "supported"), **{"SR-001": {"guards": {}}})
    applied = applied_on(world, ["SR-001"], given)
    assert _verdict(applied)["verdict"] == "supported" and written(world) == []


def _with_table(repo: Path, table: dict[str, str]) -> None:
    path = next((repo / ".iaso" / "requirements").glob("SR-001*.md"))
    rows = "".join(f"  {g}: '{t}'\n" for g, t in table.items())
    text = path.read_text(encoding="utf-8")
    path.write_text(text.replace("\nexamples:", f"\nguards:\n{rows}examples:", 1),
                    encoding="utf-8")


def _unsaid(applied: Any) -> list[str]:
    said = "a path outside a normal session leaves unsaid the guard: "
    return [b.removeprefix(said) for b in _verdict(applied)["beyond"] if b.startswith(said)]


@pytest.mark.sr("SR-496")
@pytest.mark.parametrize("reading", [["judge", "proofs"], ["merge-hold"], SIX, ["the merge"]])
def test_every_reading_of_the_same_text_names_the_same_unsaid_guards(
        world: Path, reading: list[str]) -> None:  # noqa: F811
    """report-34b64388: SR-535 was read 11 times with 2 to 6 guards named, never the same."""
    given = answer(("SR-001", "supported"), **{"SR-001": {"guards": {"unsaid": reading}}})
    assert _unsaid(applied_on(world, ["SR-001"], given)) == SIX


@pytest.mark.sr("SR-496")
def test_a_record_gone_while_it_was_judged_loses_no_other_verdict(
        world: Path) -> None:  # noqa: F811
    core = open_core(world)
    job = build_job(core, ["SR-001", "INT-001"])
    next((world / ".iaso" / "requirements").glob("SR-001*.md")).unlink()
    given = answer(("SR-001", "supported"), ("INT-001", "supported"),
                   **{"SR-001": {"guards": {"unsaid": ["judge"]}}})
    applied = judge.apply(open_core(world), job, given)
    assert "INT-001" in [e["payload"]["id"] for e in applied.entries if e["kind"] == "verdict"]


@pytest.mark.sr("SR-496")
def test_only_the_guards_the_table_lacks_are_unsaid(world: Path) -> None:  # noqa: F811
    _with_table(world, {**dict.fromkeys(SIX[:4], "kept"), "proofs": "not sure"})
    given = answer(("SR-001", "supported"), **{"SR-001": {"guards": {"unsaid": SIX}}})
    assert _unsaid(applied_on(world, ["SR-001"], given)) == ["proofs", "merge-hold"]


@pytest.mark.sr("SR-496")
def test_a_full_table_settles_unsaid_but_not_an_example_that_gets_past_it(
        world: Path) -> None:  # noqa: F811
    _with_table(world, dict.fromkeys(SIX, "kept"))
    given = answer(("SR-001", "supported"), **{"SR-001": {"guards": {"unsaid": ["judge"]}}})
    assert _verdict(applied_on(world, ["SR-001"], given))["verdict"] == "supported"
    given = answer(("SR-001", "supported"), **{"SR-001": {"guards": {"bypassed": ["judge"]}}})
    assert _verdict(applied_on(world, ["SR-001"], given))["verdict"] == "beyond"   # EX-4


@pytest.mark.sr("SR-496")
def test_the_agent_is_told_which_guards_hold_a_record_and_how_to_state_them(
        world: Path, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    from iaso.understand import worker

    told: list[str] = []
    monkeypatch.setattr(worker, "say", lambda root, session, line: told.append(line))
    given = answer(("SR-001", "supported"), **{"SR-001": {"clear": True,
                                                          "guards": {"unsaid": ["proofs"]}}})
    applied = applied_on(world, ["SR-001"], given)
    assert _no_approval(applied) and written(world) == []
    (line,) = [t for t in told if "guard check holds" in t]
    assert "SR-001" in line and "merge-hold" in line and '"guards"' in line
    assert "asked no question" not in " ".join([*told, *applied.notes])


# ---- SR-497 ---------------------------------------------------------------------------------


@pytest.mark.sr("SR-497")
def test_the_judge_reads_assumptions_against_the_owners_words() -> None:
    text = _prompt()
    assert "do not judge them as the owner's words" not in text    # SR-239's exclusion is lifted
    assert "narrow" in text and "gap" in text
    assert "will" in text and "won't" in text and "decision" in text   # EX-3: any form of it


@pytest.mark.sr("SR-497")
def test_the_answer_shape_reads_each_assumption() -> None:
    props = judge.schema["properties"]["verdicts"]["items"]["properties"]["assumptions"]
    item = props["items"]["properties"]
    assert set(item) >= {"text", "reading"}
    assert set(item["reading"]["enum"]) == {"narrows", "fills-gap"}


@pytest.mark.sr("SR-497")
def test_ex1_ex3_a_narrowing_assumption_is_one_owner_question_never_an_assumption(
        world: Path) -> None:  # noqa: F811
    narrowing = {"text": "the judge review covers every link the change moved",
                 "reading": "narrows", "form": "assumption"}
    given = answer(("INT-001", "supported"), **{"INT-001": {"clear": True,
                                                            "assumptions": [narrowing]}})
    applied = applied_on(world, ["INT-001"], given)
    assert _no_approval(applied)
    (question,) = written(world)
    assert "every link the change moved" in json.dumps(question)
    assert question["records"][0]["id"] == "INT-001"


@pytest.mark.sr("SR-497")
@pytest.mark.parametrize("form", ["wont", "decision"])
def test_ex3_a_narrowing_worded_as_a_wont_or_a_decision_is_asked_too(
        world: Path, form: str) -> None:  # noqa: F811
    narrowing = {"text": "only the links the change moved", "reading": "narrows", "form": form}
    given = answer(("INT-001", "supported"), **{"INT-001": {"assumptions": [narrowing]}})
    applied_on(world, ["INT-001"], given)
    assert len(written(world)) == 1


@pytest.mark.sr("SR-497")
def test_ex2_a_gap_filling_assumption_stays_labelled_and_asks_nothing(
        world: Path) -> None:  # noqa: F811
    filling = {"text": "the setting lives in config.yaml", "reading": "fills-gap",
               "form": "assumption"}
    given = answer(("INT-001", "supported"), **{"INT-001": {"assumptions": [filling]}})
    applied = applied_on(world, ["INT-001"], given)
    assert written(world) == [] and _verdict(applied)["verdict"] == "supported"


# ---- SR-498 ---------------------------------------------------------------------------------


@pytest.mark.sr("SR-498")
def test_the_judge_wants_an_attempt_to_get_past_every_stated_guard() -> None:
    text = _prompt()
    assert "get past" in text and "attempt" in text
    assert "normal path" in text            # EX-3: a labelled attempt that only walks it fails


@pytest.mark.sr("SR-498")
def test_the_answer_shape_names_guards_without_an_attempt() -> None:
    guards = judge.schema["properties"]["verdicts"]["items"]["properties"]["guards"]
    assert set(guards["properties"]) >= {"no_attempt", "fake_attempt"}


@pytest.mark.sr("SR-498")
@pytest.mark.parametrize("kind", ["no_attempt", "fake_attempt"])
def test_ex1_ex3_a_guard_with_no_real_attempt_example_is_refused(
        world: Path, kind: str) -> None:  # noqa: F811
    said = "the merge waits for the owner"
    given = answer(("SR-001", "supported"), **{"SR-001": {"clear": True,
                                                          "guards": {kind: [said]}}})
    applied = applied_on(world, ["SR-001"], given)
    verdict = _verdict(applied)
    assert verdict["verdict"] != "supported" and verdict["score"] == 0
    assert said in " ".join(verdict["beyond"])
    assert _no_approval(applied)


@pytest.mark.sr("SR-498")
@pytest.mark.parametrize("kind", ["no_attempt", "fake_attempt"])
def test_only_a_guard_the_requirement_speaks_of_needs_an_attempt(
        world: Path, kind: str) -> None:  # noqa: F811
    """SR-724, 2027-01-01: three readings of one rule asked for four other guards in turn."""
    given = answer(("SR-001", "supported"), **{"SR-001": {"clear": True, "guards": {kind: SIX}}})
    assert _verdict(applied_on(world, ["SR-001"], given))["verdict"] == "supported"
    path = world / ".iaso/requirements/SR-001.md"
    path.write_text(path.read_text("utf-8").replace(
        "statement: ", "statement: The merge waits for the owner. ", 1), "utf-8")
    verdict = _verdict(applied_on(world, ["SR-001"], given))
    assert verdict["verdict"] == "beyond"
    assert [line.rsplit(": ", 1)[1] for line in verdict["beyond"]] == ["merge-hold"]


@pytest.mark.sr("SR-498")
def test_ex2_a_guard_with_a_bypass_example_passes(world: Path) -> None:  # noqa: F811
    given = answer(("SR-001", "supported"), **{"SR-001": {"guards": {}}})
    assert _verdict(applied_on(world, ["SR-001"], given))["verdict"] == "supported"
