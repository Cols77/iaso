"""report-7325ef5f: one plan was reviewed 13 times from the start. A review now gets all it needs
in one file, and the next one only the earlier findings and what changed."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from iaso import concepts
from iaso.study import brief_check, plan_review
from iaso.understand import cmd_intent
from tests.understand import test_design_preview
from tests.understand.test_intent_loop import SESSION, _run, intent  # noqa: F401
from tests.understand.test_reviewed_presentation import _inputs

pytest_plugins = [test_design_preview.__name__]
BRIEF = "The button says Keep Draft after the change. Nothing else moves."
GRID = "```mermaid\nflowchart LR\n  A[a grid] --> B[its points]\n  B --> C[one row each]\n```\n"


def _again(plan, capsys, *, brief=None, tests=None, findings=None):
    """review-plan once more after an edit: its output and the reviewer's task."""
    root, answer, body, _, _ = plan
    plan_file = body.with_name("plan.md")
    for file, text in ((body, brief), (plan_file, tests)):
        if text is not None:
            file.write_text(text, encoding="utf-8")
    extra = []
    if findings is not None:
        answer.write_text(json.dumps(findings), encoding="utf-8")
        extra = ["--findings", str(answer)]
    capsys.readouterr()
    code = _run(root, "review-plan", "--intent", "INT-001", "--plan-file", str(plan_file),
                "--preview-file", str(body), *extra)
    printed = capsys.readouterr()
    if code:
        return code, printed.err
    out = json.loads(printed.out)
    return out, _second(out) if out["review"] else ""


def _second(out):
    return Path(out["review"]).with_suffix(".plan.md").read_text(encoding="utf-8")


@pytest.mark.sr("SR-602")
def test_a_first_review_gets_every_example_beside_its_test(plan, capsys):
    out, _ = _inputs(plan, BRIEF, capsys)
    task = _second(out)
    assert "This is the first review" in task
    shown = task.split("### SR-040/EX-1\n")[1]
    assert "- then: " in shown and "- plan: Exercise both outcomes" in shown


@pytest.mark.sr("SR-602")
def test_the_brief_is_read_alone_before_anything_of_the_plan_is_shown(plan, capsys):
    out, _ = _inputs(plan, BRIEF, capsys)
    start = Path(out["review"]).read_text(encoding="utf-8")
    assert out["revision"] in start and str(plan[2].resolve()) in start
    assert "Read the brief alone" in start and ".plan.md" in start
    assert "SR-040" not in start and "Exercise both outcomes" not in start
    _again(plan, capsys, brief=BRIEF + " Really.",
           findings={"revision": out["revision"], "findings": []})
    assert "Read the brief alone" in Path(out["review"]).read_text(encoding="utf-8")


@pytest.mark.sr("SR-602")
def test_a_later_review_gets_the_earlier_findings_and_only_what_changed(plan, capsys):
    out, _ = _inputs(plan, BRIEF, capsys)
    found = {"revision": out["revision"], "examples": {},
             "findings": [{"level": "medium", "what": "the button's old name is missing"}]}
    later, task = _again(plan, capsys, brief=BRIEF + "\nIt said Save before.", findings=found)
    assert later["revision"] != out["revision"] and "This is a later review" in task
    assert "- medium: the button's old name is missing" in task
    assert "+It said Save before." in task and "## What changed in the plan\n\nNothing." in task
    assert "SR-040/EX-1" not in task                # neither it nor its test changed
    _, task = _again(plan, capsys, tests="Look at the button (SR-040/EX-1).",
                     findings={"revision": later["revision"], "findings": []})
    assert "### SR-040/EX-1" in task and "- plan: Look at the button" in task
    assert "old name is missing" not in task        # settled: the last answer alone counts


@pytest.mark.sr("SR-511")
def test_an_unread_or_foreign_answer_never_narrows_a_review(plan, capsys):
    out, _ = _inputs(plan, BRIEF, capsys)
    _, task = _again(plan, capsys, brief=BRIEF + " Really.")       # no answer came back
    assert "This is the first review" in task
    code, said = _again(plan, capsys, findings={"revision": out["revision"], "findings": []})
    assert code and "does not match" in said


@pytest.mark.sr("SR-511")
def test_findings_given_to_the_gate_reach_the_next_review(plan, capsys):
    root, answer, _, _, _ = plan
    out, gate = _inputs(plan, BRIEF, capsys)
    answer.write_text(json.dumps({"revision": out["revision"], "findings": [
        {"level": "high", "what": "the cost is missing"}]}), encoding="utf-8")
    assert _run(root, *gate) != 0
    _, task = _again(plan, capsys, brief=BRIEF + " It costs nothing.")
    assert "This is a later review" in task and "- high: the cost is missing" in task


@pytest.mark.sr("SR-602")
def test_a_gap_named_only_beside_its_example_holds_and_reaches_the_next_review(plan, capsys):
    root, answer, _, _, _ = plan
    out, gate = _inputs(plan, BRIEF, capsys)
    review = {"revision": out["revision"], "examples": {
        "SR-040/EX-1": "the old name is not checked", "SR-040/EX-2": "All checked.",
        "SR-040/EX-3": "the count is not checked"},
        "findings": [{"level": "low", "what": "Plan, SR-040/EX-3: count them"}]}
    answer.write_text(json.dumps(review), encoding="utf-8")
    assert _run(root, *gate) != 0
    assert "SR-040/EX-1: the old name is not checked" in capsys.readouterr().err
    _, task = _again(plan, capsys, brief=BRIEF + " Really.", findings=review)
    assert task.count("- medium: ") == 1 and "- low: Plan, SR-040/EX-3" in task


@pytest.mark.sr("SR-603")
def test_links_and_notes_are_checked_all_at_once_before_any_review(plan, capsys):
    root, *_ = plan
    concepts.write_note(root, "laplacian", "Laplacian", "the standard grid matrix",
                        "```mermaid\nflowchart LR\n  A[term] --> B[result]\n```")
    concepts.write_note(root, "solver", "solver", "what finds x", GRID)
    out, _ = _inputs(plan, BRIEF, capsys)
    assert out["first"] == [] and out["review"]
    out, task = _again(plan, capsys, brief="The solver reads a [Laplacian](concept:laplacian) "
                       "with RCM. The [solver](concept:solver) stops.")
    assert not task and out["review"] is None and len(out["first"]) == 2
    assert "the note 'laplacian' has no diagram" in out["first"][0]
    assert "'solver' is used before its link" in out["first"][1]
    assert out["terms"] == ["RCM"]
    concepts.write_note(root, "laplacian", "Laplacian", "the standard grid matrix", GRID)
    out, task = _again(plan, capsys, brief="The [solver](concept:solver) reads a "
                       "[Laplacian](concept:laplacian).")
    assert out["first"] == out["terms"] == [] and "concepts/laplacian.md" in task


@pytest.mark.sr("SR-603")
def test_words_of_the_project_with_no_note_are_listed_from_text_and_diagrams(tmp_path):
    body = ("INT-002 reads JSON with CG (see the Jacobi step) and `SSOR`.\n\n```mermaid\n"
            "flowchart LR\n  P[CG or BiCGSTAB] --> O[\"IC(0)\"]\nclassDef new fill:#1F3D2B\n```\n")
    assert sorted(plan_review.unexplained(tmp_path, body)) == ["BiCGSTAB", "CG", "IC(0)", "Jacobi"]


@pytest.mark.sr("SR-308")
def test_a_dropped_loop_leaves_no_review_file(plan, capsys):
    root, *_ = plan
    out, _ = _inputs(plan, BRIEF, capsys)
    assert Path(out["review"]).is_file()
    assert cmd_intent.run("intent", ["drop", "--intent", "INT-001", "--session", SESSION,
                                     "--root", str(root)]) == 0
    assert not list(Path(out["review"]).parent.iterdir())


@pytest.mark.sr("SR-602")
@pytest.mark.parametrize("node, draws", [
    ("P[SSOR, IC(0)]", False), ('P["SSOR, IC(0)"]', True), ("P[(store)]", True),
    ("P([start])", True), ("P((hub))", True), ("P[plain]", True),
])
def test_a_bare_parenthesis_in_a_label_is_named_before_the_review(node, draws):
    assert brief_check._parses(f"flowchart LR\n  A --> {node}") is draws
