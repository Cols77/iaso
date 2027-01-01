"""SR-706: where checks only warn, the agreed checks, the design sketch and the opening questions
stop nothing and ask the owner nothing: the loop goes on, the agent gets a short hint and the
stage keeps the name of what it was let through with."""

# ruff: noqa: F811 - fixtures imported from the sibling test modules
from __future__ import annotations

import ast
from pathlib import Path

import pytest

from iaso import levels
from iaso.api import open_core
from iaso.capture import proof, records
from iaso.study import brief_check
from iaso.understand import cmd_clarify, cmd_intent
from understand.test_clarification_stage import (  # noqa: F401 - the fixtures of the loop
    _clarify,
    _findings,
    _loop,
    _run,
    intent,
    models,
)
from understand.test_design_sketch import _grow, loop  # noqa: F401
from understand.test_one_exploring_question import DIGEST, _ask
from understand.test_verification_plan import _verify, assumption, gate  # noqa: F401

pytestmark = pytest.mark.sr("SR-706")
ASKS_SKETCH = True


@pytest.fixture
def warns(monkeypatch: pytest.MonkeyPatch) -> None:
    """This machine's checks only warn, as in the trial."""
    monkeypatch.setattr(levels, "SESSION", "")
    monkeypatch.setattr(levels, "HINTS_A_CALL", 99)
    levels.forget()
    path = levels.machine_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("*: warn\n", encoding="utf-8")


def test_every_hint_of_these_checks_is_whole_and_short(
        intent: Path, assumption: str, warns: None, gate: list[str], capsys) -> None:
    assert _verify(intent, "--line", "SR-040", "--env") == 0
    capsys.readouterr()
    assert _run(intent, *gate) == 0
    said = [ln for ln in capsys.readouterr().err.splitlines() if "only a hint" in ln]
    for name in ("gate.verification-plan", "gate.real-environment", "gate.probe"):
        line, = [ln for ln in said if name in ln]
        assert len(line.split("): ", 1)[1]) <= levels.HINT_WIDTH
    stage = _loop(intent)["stages"]["plan"]
    assert stage["state"] == "passed" and "gate.probe" in stage["let_through"]


# what the clarify judge raised on the benchmark task of numer-r (2027-01-01), word for word
SEVEN = [
    ("For a symmetric .mtx file, should `nonzeros:` in --analyze count the entries as stored in "
     "the file (lower triangle) or the entries of the expanded matrix that iaso uses internally?",
     "count of the expanded matrix (both triangles, as used by the solver)"),
    ("A file with `general` symmetry whose values happen to be symmetric: should `symmetric:` "
     "print yes (based on the values) or no (based on the declared symmetry)?",
     "yes when the values are symmetric, whatever the header says"),
    ("In a general matrix a row may have off-diagonal entries only to the right of the diagonal, "
     "so i minus its lowest column index is negative. Should such a row count as negative, or as "
     "0 (not counted)?", "count as 0 (never negative)"),
    ("The spec says an error exits non-zero, but not what happens when the solve runs to maxiter "
     "and converged is no. Should nlsolve still exit 0 after printing the report, or exit "
     "non-zero?",
     "exit 0 after printing the full report (converged: no is a result, not an error)"),
    ("The history line says `residual = %.6e` but not whether it is the relative residual "
     "||r_k||/||b|| (the same measure as residual_norm) or the absolute ||r_k||. Which should each "
     "line show?", "relative residual ||r_k||/||b||, the same measure as the stop test"),
    ("No default is given for --solver or --rhs. If a solve is started without --solver, should "
     "nlsolve stop with an error, or default to one solver?",
     "report an error and exit non-zero for a missing --solver or --rhs"),
    ("The spec says --analyze is used instead of --solver. If --analyze is given together with "
     "--solver, --precond, --reorder or --rhs, should nlsolve refuse the combination or ignore "
     "the extra options?", "report an error and exit non-zero for the combination")]


def _raise(models, *more: dict) -> None:
    models.script["coverage"] = {"findings": [
        *({"kind": "under-specified", "what": f"gap {n}", "question": q, "options": [best, "no"]}
          for n, (q, best) in enumerate(SEVEN)), *more]}


def test_the_clarify_hint_lists_every_point_uncut_and_the_gate_passes(
        intent: Path, models, warns: None, tmp_path: Path, capsys) -> None:
    _raise(models, {"kind": "settle", "what": "the proof", "options": [],
                    "question": "Write into the records\nthat an evaluator checks it"})
    capsys.readouterr()
    assert _clarify(intent, tmp_path) == 0
    said = capsys.readouterr().err.splitlines()
    at = next(n for n, ln in enumerate(said) if "gate.coverage" in ln)
    assert "may leave out or add 8 part(s)" in said[at] and said[at].endswith("in one line:")
    assert said[at + 1:at + 8] == [f"  {n}. {q} (iaso recommends: {best})"
                                   for n, (q, best) in enumerate(SEVEN, 1)]
    assert said[at + 8] == "  8. Write into the records that an evaluator checks it"
    assert "gate.coverage" in _loop(intent)["stages"]["clarify"]["let_through"]


def test_the_questions_hint_lists_every_open_question(
        intent: Path, models, warns: None, tmp_path: Path, monkeypatch, capsys) -> None:
    """The recipe clear-task only warns here too."""
    models.script["coverage"] = {"findings": []}
    monkeypatch.setattr(cmd_intent, "_questions_open", lambda *_a: [q for q, _ in SEVEN])
    capsys.readouterr()
    assert _clarify(intent, tmp_path) == 0
    said = capsys.readouterr().err
    assert "7 question(s) on the records stay open. Settle each yourself" in said
    assert all(f"\n  {n}. {q}\n" in said for n, (q, _) in enumerate(SEVEN, 1))


def test_a_question_is_told_in_full_once_a_loop_and_a_new_one_when_it_comes(
        intent: Path, models, warns: None, tmp_path: Path, monkeypatch, capsys) -> None:
    models.script["coverage"] = {"findings": []}
    held = ['On 2026-12-28 you wrote: "Both." ' + SEVEN[0][0], *(q for q, _ in SEVEN[1:3])]
    monkeypatch.setattr(cmd_intent, "_questions_open", lambda *_a: list(held))
    assert _clarify(intent, tmp_path) == 0
    at_clarify = capsys.readouterr().err
    assert all(q in at_clarify for q in held)
    held.append(SEVEN[3][0])
    assert _run(intent, "gate", "plan", "--intent", "INT-001",
                "--findings", _findings(tmp_path)) == 0
    at_plan = capsys.readouterr().err
    assert "4 question(s) on the records stay open" in at_plan and held[3] in at_plan
    assert not any(q in at_plan for q in held[:3])
    assert ("3 told in full at the clarify gate (iaso intent questions --intent INT-001 shows "
            "them again): For a symmetric .mtx file, should") in at_plan
    assert "you wrote" not in at_plan       # the judge's opening quote says nothing of the question
    assert _run(intent, "done", "--intent", "INT-001") == 0
    at_end = capsys.readouterr().err
    assert "3 told in full at the clarify gate" in at_end and "1 told in full at the plan gate" \
        in at_end and not any(q in at_end for q in held)
    assert _run(intent, "questions", "--intent", "INT-001") == 0      # the loop is over by now
    assert capsys.readouterr().out.splitlines() == [f"{n}. {q}" for n, q in enumerate(held, 1)]


def test_no_hint_joins_its_points_itself_where_the_width_would_cut_them() -> None:
    """The rule for every check: several points go in ``points``, which is never cut. A join over
    a slice is a caller that says itself how many there are (``turn.regression``)."""
    callers, joined = 0, []
    for file in Path(levels.__file__).parent.rglob("*.py"):
        for call in ast.walk(ast.parse(file.read_text(encoding="utf-8"))):
            name = getattr(call, "func", None)
            if getattr(name, "attr", getattr(name, "id", "")) not in ("stop", "_holds"):
                continue
            hint = [k.value for k in call.keywords if k.arg == "hint"] + (
                call.args[6:7] if "_holds" in ast.unparse(name) else [])
            callers += bool(hint)
            joined += [f"{file.name}:{j.lineno}" for h in hint for j in ast.walk(h)
                       if isinstance(j, ast.Call) and getattr(j.func, "attr", "") == "join"
                       and not isinstance(getattr(j.args[0], "slice", None), ast.Slice)]
    assert callers > 15 and not joined


def test_a_reason_of_many_lines_says_how_many_the_cut_left_out(repo: Path, warns: None) -> None:
    levels.stop("merge.records", "\n".join(f"SR-{n:03d} is broken. " * 4 for n in range(9)), repo)
    said, = levels.hints(repo)
    assert said.count("is broken") == 16 and said.endswith("(5 more lines not shown)")
    assert levels.by_record(["SR-011/EX-1", "SR-011/EX-2", "INT-002/A-1"]) == [
        "SR-011: EX-1, EX-2", "INT-002: A-1"]


@pytest.mark.parametrize("profile", ["trial", "landing"])
def test_the_ready_made_sets_still_ask_no_judge_for_points(
        intent: Path, models, warns: None, tmp_path: Path, capsys, profile: str) -> None:
    levels.machine_file().write_text(f"preset: {profile}\n", encoding="utf-8")
    _raise(models)
    capsys.readouterr()
    assert _clarify(intent, tmp_path) == 0
    told = capsys.readouterr()
    assert "part(s) of the owner's words" not in told.err + told.out


def test_the_plan_is_shown_without_a_question(intent: Path, warns: None, capsys) -> None:
    assert _verify(intent, "--show") == 0
    out = capsys.readouterr().out
    assert "SR-040" in out and '"questions"' not in out and "the owner is not asked" in out
    assert _verify(intent, "--line", "SR-040", "--ask-skip", "--reason", "slow", "--cost",
                   "an hour", "--unchecked", "the colours") == 0
    assert '"questions"' not in capsys.readouterr().out


def test_a_due_sketch_holds_nothing_and_a_drawn_one_asks_nothing(
        loop, write_record, warns: None, capsys) -> None:
    _grow(loop.root, write_record)
    assert loop.draw("## Which loop\n\nNo diagram and no status.\n") == 0
    told = capsys.readouterr()
    assert "ask the owner" not in told.out and "gate.form" in told.err
    assert loop.gate() == 0
    assert "gate.sketch" in capsys.readouterr().err
    assert "gate.sketch" in _loop(loop.root)["stages"]["clarify"]["let_through"]


def test_a_sketch_switched_off_is_not_looked_for(loop, write_record, warns: None, capsys) -> None:
    levels.machine_file().write_text("*: off\n", encoding="utf-8")
    _grow(loop.root, write_record)
    assert loop.gate() == 0 and "sketch" not in capsys.readouterr().err


def test_done_names_an_unchecked_assumption_and_goes_on(
        intent: Path, assumption: str, warns: None, gate: list[str], capsys) -> None:
    assert _run(intent, *gate) == 0
    capsys.readouterr()
    assert _run(intent, "done", "--intent", "INT-001") == 0
    assert f"{assumption}: assumption unchecked" in capsys.readouterr().err


def test_the_opening_questions_become_the_agents_own_work(repo: Path, warns: None) -> None:
    cmd_intent.open_loop(repo, "s1", DIGEST)
    ready = cmd_clarify.Outcome(state="ready", digest=DIGEST, lines=[cmd_clarify.READY])
    told = " ".join(cmd_intent.ready_in_loop(repo, "s1", ready).lines)
    assert "The owner is not asked" in told and "who it is for" in told
    assert "through the question tool" not in told
    assert "permissionDecisionReason" not in _ask(repo, 2)


def test_a_long_title_is_kept_whole(repo: Path, warns: None, monkeypatch) -> None:
    monkeypatch.chdir(repo)
    title = "multiply returns the product of two whole numbers and " * 2
    assert records.short_title(title) == " ".join(title.split())
    levels.machine_file().unlink()
    with pytest.raises(records.CaptureError, match="shorter"):
        records.short_title(title)


def test_a_design_page_with_a_missing_part_is_published(repo: Path, warns: None) -> None:
    body = "## Which loop\n\nThe pane loop.\n"
    brief_check.check(repo, body)
    assert "gate.form" in " ".join(levels.hints(repo))
    levels.machine_file().unlink()
    with pytest.raises(ValueError, match="missing"):
        brief_check.check(repo, body)


def test_a_proof_put_off_asks_nothing_and_never_reads_as_agreed(
        intent: Path, warns: None, capsys) -> None:
    capsys.readouterr()
    assert proof.run("proof", ["SR-040", "--root", str(intent), "--plan", "watch it", "--kind",
                               "command", "--post-merge", "--post-reason",
                               "only main loads it"]) == 0
    out = capsys.readouterr().out
    assert '"questions"' not in out and "gate.live-proof" in out
    held = open_core(intent).index()["SR-040"]
    assert proof.proof_of(held)["plan"] == "watch it" and not proof.post_merge(held)


def test_without_a_settings_file_two_opening_questions_are_still_refused(repo: Path) -> None:
    cmd_intent.open_loop(repo, "s1", DIGEST)
    assert "one per call" in _ask(repo, 2)


@pytest.mark.parametrize("profile, stops", [("full", True), ("landing", False), ("trial", False)])
def test_these_checks_follow_the_three_profiles(
        intent: Path, assumption: str, warns: None, gate: list[str], capsys, profile: str,
        stops: bool) -> None:
    levels.machine_file().write_text(f"preset: {profile}\n", encoding="utf-8")
    assert _verify(intent, "--line", "SR-040", "--env") == 0
    capsys.readouterr()
    assert (_run(intent, *gate) != 0) is stops
    assert ("only a hint" in capsys.readouterr().err) is not stops
    ours = ["gate.verification-plan", "gate.real-environment", "gate.probe", "gate.sketch",
            "gate.form", "gate.live-proof", "gate.assumptions", "gate.fix-scope", "ask.problem",
            "ask.one-at-a-time", "ask.defects"]
    assert {levels.level(n, intent) for n in ours} == {"block" if stops else "warn"}
    # a proof put off is not agreed at a hint, so the merge's own check still finds it
    assert levels.level("merge.proof", intent) == ("warn" if profile == "trial" else "block")
