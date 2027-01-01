"""report-7325ef5f: one plan was reviewed 13 times from the start. A review now gets all it needs
in one file, and the next one only the earlier findings and what changed."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from iaso import concepts, stages
from iaso.study import brief_check, plan_review
from iaso.understand import cmd_intent
from tests.conftest import git
from tests.understand import test_design_preview
from tests.understand.fakes import no_design
from tests.understand.test_intent_loop import SESSION, _run, intent  # noqa: F401
from tests.understand.test_judge_job import log_prompt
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
    review = {"revision": out["revision"],
              "examples": {"SR-040/EX-4": "checked: correct code passes"}, "untested": {
                  "SR-040/EX-1": "the old name is not checked", "SR-040/EX-2": "None.",
                  "SR-040/EX-3": "the count is not checked"},
        "findings": [{"level": "low", "what": "Plan, SR-040/EX-3: count them"}]}
    answer.write_text(json.dumps(review), encoding="utf-8")
    assert _run(root, *gate) != 0
    assert "SR-040/EX-1: the old name is not checked" in capsys.readouterr().err
    _, task = _again(plan, capsys, brief=BRIEF + " Really.", findings=review)
    assert task.count("- medium: ") == 1 and "- low: Plan, SR-040/EX-3" in task


def _asked(root, capsys):
    """What the reviewer's own call prints, run with no session of its own."""
    capsys.readouterr()
    code = cmd_intent.run("intent", ["review-plan", "--intent", "INT-001", "--root", str(root)])
    printed = capsys.readouterr()
    return json.loads(printed.out) if not code else printed.err


@pytest.mark.sr("SR-725")
def test_the_reviewer_fetches_its_own_task_from_the_intent_alone(plan, capsys):
    """Benchmark numer-q, 2027-01-01: the agent wrote the task in its own words eight times and
    prepared it once, so no reviewer knew the revision nor what the last one had found."""
    root, answer, body, _, _ = plan
    assert "was prepared for a review" in _asked(root, capsys)
    first, gate = _inputs(plan, BRIEF, capsys)
    got = _asked(root, capsys)
    assert set(got) == {"first", "review"}                  # nothing of the plan before the brief
    start = Path(got["review"]).read_text(encoding="utf-8")
    assert first["revision"] in start and f"save your answer in: {first['answer']}" in start
    Path(first["answer"]).write_text(json.dumps({"revision": first["revision"], "findings": [
        {"level": "medium", "what": "the old name is missing"}]}), encoding="utf-8")
    body.write_text(BRIEF + "\nIt said Save before.", encoding="utf-8")     # fixed, not prepared
    got = _asked(root, capsys)
    start, task = Path(got["review"]).read_text(encoding="utf-8"), _second(got)
    assert first["revision"] not in start and "- medium: the old name is missing" in task
    assert "+It said Save before." in task
    revision = start.split("- revision: ")[1].split()[0]
    Path(first["answer"]).write_text(json.dumps({"revision": revision, "findings": []}))
    assert _run(root, *gate[:-1], first["answer"]) == 0


@pytest.mark.sr("SR-602")
def test_the_reviewer_finds_the_plan_from_another_checkout_or_is_told_where(plan, capsys):
    root, *_ = plan
    out, _ = _inputs(plan, BRIEF, capsys)
    other = root.parent / "other"
    git(root, "worktree", "add", "-q", str(other), "-b", "other")
    assert _asked(other, capsys) == {"first": [], "review": out["review"]}


def _reviewed(plan, capsys, brief, *findings):
    """One review of ``brief`` as the reviewer gives it, then the plan gate on its answer."""
    root, _, body, _, _ = plan
    body.write_text(brief, encoding="utf-8")
    got = _asked(root, capsys)
    revision = Path(got["review"]).read_text(encoding="utf-8").split("- revision: ")[1].split()[0]
    saved = Path(got["review"]).with_suffix(".answer.json")
    saved.write_text(json.dumps({"revision": revision, "findings": [
        {"level": "medium", "what": what, **({"owner": quote} if quote else {})}
        for what, quote in findings]}), encoding="utf-8")
    code = _run(root, "gate", "plan", "--intent", "INT-001", "--plan-file",
                str(body.with_name("plan.md")), "--preview-file", str(body),
                "--findings", str(saved))
    return code, capsys.readouterr()


@pytest.mark.sr("SR-725")
def test_after_its_second_review_the_plan_goes_on_with_what_is_open(plan, capsys):
    root, _, body, _, _ = plan
    _inputs(plan, BRIEF, capsys)
    for _ in range(2):      # the same answer handed in twice is one review
        code, said = _reviewed(plan, capsys, BRIEF, ("the cost is missing", ""))
        assert code and "1 finding(s) above low remain" in said.err
    code, said = _reviewed(plan, capsys, BRIEF + " It is free.",
                           ("the exit status is untested", ""), ("one more", "never said this"))
    assert code == 0 and "medium: the exit status is untested" in said.out
    assert _run(root, "status") == 0                # the builder, in a later turn or session
    assert "medium: one more" in capsys.readouterr().out
    body.write_text(BRIEF + " Changed after its review.", encoding="utf-8")
    saved = _asked(root, capsys)["review"].replace(".md", ".answer.json")
    assert _run(root, "gate", "plan", "--intent", "INT-001", "--plan-file",
                str(body.with_name("plan.md")), "--preview-file", str(body), "--findings", saved)
    assert "does not match" in capsys.readouterr().err


@pytest.mark.sr("SR-725")
def test_a_finding_that_quotes_the_owner_still_holds_after_two_reviews(plan, capsys):
    root, *_ = plan
    words = "the button never says Draft"
    log_prompt(root, f"Keep in mind that {words} to a guest.", at="2099-01-01T00:00:00Z")
    _inputs(plan, BRIEF, capsys)
    assert words in _second(_asked(root, capsys))       # what the reviewer can quote
    _reviewed(plan, capsys, BRIEF, ("the cost is missing", ""))
    code, said = _reviewed(plan, capsys, BRIEF + " Free.", ("it does the opposite", words),
                           ("the exit status is untested", ""))
    assert code and "1 finding(s) above low go against the owner's words" in said.err
    assert "it does the opposite" in said.err and "exit status" not in said.err
    code, said = _reviewed(plan, capsys, BRIEF + " Free. It agrees now.", ("a detail", ""))
    assert code == 0 and "medium: a detail" in said.out


@pytest.mark.sr("SR-725")
def test_a_plan_the_loop_went_back_to_gets_two_reviews_again(plan, capsys):
    root, *_ = plan
    _inputs(plan, BRIEF, capsys)
    _reviewed(plan, capsys, BRIEF, ("a", ""))
    assert _reviewed(plan, capsys, BRIEF + " Free.", ("b", ""))[0] == 0
    for stage in ("clarify", "plan", "build"):      # main's checkout has no stage of its own
        stages.set_stage(root, "INT-001", stage)
    assert _run(root, "reopen", "--intent", "INT-001", "--to", "plan", "--reason", "new") == 0
    assert _reviewed(plan, capsys, BRIEF + " Another way.", ("c", ""))[0] != 0


@pytest.mark.sr("SR-725")
def test_examples_without_a_test_are_named_before_the_first_review(plan, capsys):
    _inputs(plan, BRIEF, capsys)
    out, task = _again(plan, capsys, tests="Look at the button.")
    assert out["review"] is None and not task and "SR-040/EX-1" in out["first"][0]


@pytest.mark.sr("SR-511")
def test_a_broken_saved_answer_narrows_nothing_and_a_bare_list_is_named(plan, capsys):
    root, answer, body, _, _ = plan
    out, gate = _inputs(plan, BRIEF, capsys)
    Path(out["answer"]).write_text("not json", encoding="utf-8")
    body.write_text(BRIEF + " Really.", encoding="utf-8")
    assert "This is the first review" in _second(_asked(root, capsys))
    answer.write_text("[]", encoding="utf-8")
    assert _run(root, *gate) != 0
    said = capsys.readouterr().err
    assert "names none" in said and "design-brief-reviewer again" in said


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


# ---- a plan nobody reviewed (benchmark numer-r, 2027-01-01) ------------------------------------


def _bare(plan, text="[]"):
    """The call of that round: no plan named, and a findings file the agent wrote itself."""
    root, answer, *_ = plan
    answer.write_text(text, encoding="utf-8")
    return _run(root, "gate", "plan", "--intent", "INT-001", "--findings", str(answer))


def _stage(root):
    return cmd_intent._find(root, SESSION, "INT-001")[1]["stages"]["plan"]["state"]


@pytest.mark.sr("SR-725")
def test_the_gate_without_a_plan_file_takes_the_plan_last_prepared(plan, capsys):
    root, *_ = plan
    _inputs(plan, BRIEF, capsys)
    assert _bare(plan) == 1 and _stage(root) == "open"
    said = capsys.readouterr().err
    assert "is no reviewer's answer on this plan" in said
    assert f"Review the plan of INT-001 in {root}" in said and ".answer.json" in said
    out = _asked(root, capsys)
    saved = Path(out["review"]).with_suffix(".answer.json")
    revision = Path(out["review"]).read_text(encoding="utf-8").split("- revision: ")[1].split()[0]
    answer = json.dumps({"revision": revision, "findings": []})
    plan[2].write_text(BRIEF + " Changed since.", encoding="utf-8")
    assert _bare(plan, answer) and "does not match" in capsys.readouterr().err
    plan[2].write_text(BRIEF, encoding="utf-8")
    saved.write_text(answer, encoding="utf-8")
    assert _run(root, "gate", "plan", "--intent", "INT-001", "--findings", str(saved)) == 0
    assert _stage(root) == "passed" and "no reviewer read" not in capsys.readouterr().out


@pytest.mark.sr("SR-725")
def test_a_plan_never_prepared_for_a_review_does_not_pass(plan, capsys):
    root, *_ = plan
    _inputs(plan, BRIEF, capsys)        # agrees the checks; its preparation is then undone
    plan_review.forget(cmd_intent._find(root, SESSION, "INT-001")[0])
    assert _bare(plan) == 1 and "iaso intent review-plan" in capsys.readouterr().err
    assert _bare(plan, json.dumps({"revision": "sha256:made-up", "findings": []})) != 0


@pytest.mark.sr("SR-725")
def test_a_reviewer_started_too_early_is_told_why_and_counts_as_no_review(plan, capsys):
    root, _, body, _, _ = plan
    _inputs(plan, BRIEF, capsys)
    path = cmd_intent._find(root, SESSION, "INT-001")[0]
    plan_review.forget(path)
    note = concepts.folder(root) / "keep-draft.md"
    note.parent.mkdir(parents=True, exist_ok=True)
    note.write_text("---\ntitle: Keep Draft\n---\nNo diagram yet.\n", encoding="utf-8")
    out, _ = _again(plan, capsys)
    assert out["first"] and out["review"] is None
    early = _asked(root, capsys)
    assert early["review"] is None and early["first"] == out["first"]
    assert plan_review.rounds(path) == 0
    assert _bare(plan, json.dumps({"revision": out["revision"], "findings": []})) == 1
    assert "`first` list is empty" in capsys.readouterr().err and _stage(root) == "open"


@pytest.mark.sr("SR-706")
def test_where_the_gate_only_warns_an_unread_plan_passes_and_says_so(plan, capsys):
    from core.test_levels import machine

    from iaso import levels

    root, *_ = plan
    _inputs(plan, BRIEF, capsys)
    machine("gate.findings: warn")
    levels.forget()
    assert _bare(plan) == 0 and _stage(root) == "passed"
    said = capsys.readouterr()
    assert "no reviewer read this plan" in said.out and "with only a hint" in said.out


@pytest.mark.sr("SR-607")
def test_where_no_design_page_is_made_the_gate_passes_and_says_nobody_read_the_plan(plan, capsys):
    root, *_ = plan
    _inputs(plan, BRIEF, capsys)
    no_design(root)
    assert _bare(plan) == 0 and "no reviewer read this plan" in capsys.readouterr().out
