"""report-7325ef5f: one plan was reviewed 13 times from the start. A review now gets all it needs
in one file, and the next one only the earlier findings and what changed."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest

from iaso import concepts, stages
from iaso.api import open_core
from iaso.capture import records
from iaso.contracts import Target
from iaso.study import brief_check, plan_review, quick_check
from iaso.understand import cmd_intent
from tests.conftest import git
from tests.understand import test_design_preview
from tests.understand.fakes import FakeDispatcher, no_design
from tests.understand.test_intent_loop import SESSION, _run, intent  # noqa: F401
from tests.understand.test_judge_job import log_prompt
from tests.understand.test_read_job import record_text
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
def test_a_later_review_gets_the_earlier_findings_and_only_what_changed(
        plan, capsys, monkeypatch):
    monkeypatch.setattr(plan_review, "ROUNDS", 9)       # what each one is given, not how many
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
    out = _asked(root, capsys)
    assert out["review"] is None and "Checked quickly" in out["next"]
    saved = str(plan_review.answer(cmd_intent._find(root, SESSION, "INT-001")[0]))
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


def _go_back(root):
    for stage in ("clarify", "plan", "build"):      # main's checkout has no stage of its own
        stages.set_stage(root, "INT-001", stage)
    assert _run(root, "reopen", "--intent", "INT-001", "--to", "plan", "--reason", "new") == 0


def _reword(root):
    core = open_core(root)
    records.rewrite(core, core.index()["SR-040"], {"statement": "The button says Keep."})


@pytest.mark.sr("SR-725")
def test_going_back_never_starts_the_count_again_not_even_after_a_new_answer(
        plan, capsys, monkeypatch):
    monkeypatch.setattr(cmd_intent, "_questions_open", lambda *a: [])   # "is that what you want?"
    root, *_ = plan
    _inputs(plan, BRIEF, capsys)
    path = cmd_intent._find(root, SESSION, "INT-001")[0]
    _reviewed(plan, capsys, BRIEF, ("a", ""))
    _go_back(root)                                  # numer-r: nothing had changed
    assert plan_review.rounds(path) == 1
    code, said = _reviewed(plan, capsys, BRIEF + " Free.", ("b", ""))
    assert code == 0, said.err
    _go_back(root)                                  # it had passed: a change is checked quickly
    _reword(root)
    assert _next_review(plan, capsys, BRIEF + " Another way.")["review"] is None
    _go_back(root)
    assert plan_review.rounds(path) == 2
    open_core(root).log_append("events", "question-answer", {
        "via": "question-tool", "session": SESSION, "question": "Which way?", "answer": "Both"})
    _go_back(root)
    assert _next_review(plan, capsys, BRIEF + " Both ways.")["review"] is None
    assert plan_review.rounds(path) == 2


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
    assert "names none" in said and "Start design-brief-reviewer with the one line" in said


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


# ---- the limit where the agent never goes to the gate (numer-r: ten reviews) --------------------


def _next_review(plan, capsys, brief):
    """The agent's own call after each edit."""
    root, _, body, _, _ = plan
    body.write_text(brief, encoding="utf-8")
    capsys.readouterr()
    assert _run(root, "review-plan", "--intent", "INT-001", "--plan-file",
                str(body.with_name("plan.md")), "--preview-file", str(body)) == 0
    return json.loads(capsys.readouterr().out)


def _answers(out, *findings):
    """A reviewer who followed the agent's form: a bare list, with no revision and no `owner`."""
    Path(out["answer"]).write_text(json.dumps(
        [{"level": "medium", "what": what} for what in findings]), encoding="utf-8")


@pytest.mark.sr("SR-725")
def test_an_agent_that_only_prepares_reviews_gets_two_and_loses_nothing(plan, capsys):
    """The commands of numer-r in their order: the gate once with its own [], then review, edit,
    review-plan, and so on."""
    root, _, body, _, _ = plan
    _inputs(plan, BRIEF, capsys)
    out = _next_review(plan, capsys, BRIEF)
    assert _bare(plan) == 1
    _answers(out, "no reason is given")
    out = _next_review(plan, capsys, BRIEF + " Two.")
    assert out["review"] and "before you change the plan" in out["next"]
    _answers(out, "a tolerance is missing")
    for n in range(3, 11):
        out = _next_review(plan, capsys, f"{BRIEF} Version {n}.")
        assert out["review"] is None and "No third review" in out["next"], n
    assert _run(root, "gate", "plan", "--intent", "INT-001", "--findings", out["answer"]) == 0
    said = capsys.readouterr().out
    assert "checked quickly, not reviewed" in said and "medium: a tolerance is missing" in said
    assert f"nobody read this line: {BRIEF} Version 10." in said        # no model answers here
    assert body.read_text(encoding="utf-8") == BRIEF + " Version 10."


@pytest.mark.sr("SR-725")
def test_a_third_review_comes_only_for_the_owners_words_or_another_requirement(
        plan, capsys, write_record):
    root, *_ = plan
    words = "the button never says Draft"
    log_prompt(root, f"Keep in mind that {words} to a guest.", at="2099-01-01T00:00:00Z")
    _inputs(plan, BRIEF, capsys)
    out = _next_review(plan, capsys, BRIEF)
    assert "take these one by one" in _second(out)
    _answers(out, "a")
    out = _next_review(plan, capsys, BRIEF + " Two.")
    assert "take these one by one" in _second(out)
    Path(out["answer"]).write_text(json.dumps({"findings": [
        {"level": "high", "what": "the opposite", "owner": words}]}), encoding="utf-8")
    assert _next_review(plan, capsys, BRIEF + " It agrees.")["review"]      # the owner's words
    _answers(out, "b")
    assert _next_review(plan, capsys, BRIEF + " More.")["review"] is None
    _reword(root)       # "Maybe a review is overkill when it's just a rewording"
    out = _next_review(plan, capsys, BRIEF + " More.")
    assert out["review"] is None
    assert "SR-040 was changed" in Path(out["answer"]).read_text(encoding="utf-8")
    write_record(root, record_text(77))
    open_core(root).add_link("SR-077", "derives_from", Target(record="INT-001"))
    body = plan[2].with_name("plan.md")
    planned = body.read_text(encoding="utf-8")
    body.write_text(planned + "\n- SR-077/EX-1: a test\n", encoding="utf-8")
    assert _next_review(plan, capsys, BRIEF + " More.")["review"]
    assert plan_review.rounds(cmd_intent._find(root, SESSION, "INT-001")[0]) == 0


class _Decides:
    """A decision model that finds what ``against`` and ``misses`` name in a question."""

    def __init__(self, against="", misses="", entry=""):
        self.against, self.misses, self.entry, self.asked = against, misses, entry, []

    def yes_probability(self, question, context, *, true, false):
        self.asked.append(context)
        if question == quick_check.OWNER[0]:
            new = context.split("NEW sentence")[1]
            return 0.8 if self.against and self.against in new and self.entry in context else 0.05
        return 0.8 if self.misses and self.misses in context else 0.05


def _twice_reviewed(plan, capsys, monkeypatch, judge):
    monkeypatch.setattr(cmd_intent, "_owner_said", lambda *a: [PIVOT, CLOSE])
    monkeypatch.setattr("iaso.judgment.get_backend", lambda core, *, hook: judge)
    _inputs(plan, BRIEF, capsys)
    for n in ("", " Two."):
        _answers(_next_review(plan, capsys, BRIEF + n), "a detail")


@pytest.mark.sr("SR-725")
def test_a_changed_line_against_an_answer_holds_and_names_it(plan, capsys, monkeypatch):
    root, *_ = plan
    judge = _Decides(against="goes on without it", entry="1. Asked")
    _twice_reviewed(plan, capsys, monkeypatch, judge)
    out = _next_review(plan, capsys, BRIEF + " Two.\n\nOn a zero it goes on without it.")
    assert "against the owner's own words" in out["next"]
    assert PIVOT["words"][:40] in out["next"] and CLOSE["words"][:40] not in out["next"]
    gate = ("gate", "plan", "--intent", "INT-001", "--findings", out["answer"])
    assert _run(root, *gate) == 1 and "goes on without it" in capsys.readouterr().err
    out = _next_review(plan, capsys, BRIEF + " Two.\n\nOn a zero it stops.")
    assert "all clear" in out["next"]
    assert _run(root, *gate) == 0
    said = capsys.readouterr().out
    assert "checked quickly, not reviewed" in said and "On a zero" not in said


@pytest.mark.sr("SR-725")
def test_a_plan_line_that_names_no_example_is_held_against_the_requirements(
        plan, capsys, monkeypatch):
    """The evaluator, 2027-01-02: the plan lost its Keep button and was "all clear"."""
    judge = _Decides(misses="NEW sentence of the plan: - Leave the toolbar without a button.")
    _twice_reviewed(plan, capsys, monkeypatch, judge)
    body = plan[2].with_name("plan.md")
    body.write_text(body.read_text("utf-8") + "\n- Leave the toolbar without a button.\n", "utf-8")
    out = _next_review(plan, capsys, BRIEF + " Two.")
    assert "1 changed line(s), 1 go to the builder" in out["next"]
    asked = next(c for c in judge.asked if c.startswith("REQUIREMENTS:"))
    index = open_core(plan[0]).index()
    assert quick_check.lines_of(index["SR-040"])[0] in asked
    # a line that names its requirement is held against that one alone
    data = {"plan": "- SR-041: no button", "body": "", "records": [{"id": "SR-040"},
                                                                   {"id": "SR-041"}]}
    both = {"SR-040": index["SR-040"], "SR-041": replace(index["SR-040"], id="SR-041",
                                                         fields={"statement": "Guests read."})}
    [item, *_] = quick_check._items(both, {"plan": "", "body": "", "texts": {}}, data)
    assert item["needs"].startswith("Guests read.") and "Keep" not in item["needs"].split("\n")[0]


@pytest.mark.sr("SR-725")
def test_what_the_quick_check_cannot_tie_to_one_answer_goes_to_the_builder(
        plan, capsys, monkeypatch):
    judge = _Decides(against="720 hours", entry="1. Asked: If the factoring meets a zero, should "
                     "the tool report an error and exit non-zero, or go on without it?\n   The "
                     f"owner answered: {PIVOT['words']}\n2. Asked")       # never one answer alone
    _twice_reviewed(plan, capsys, monkeypatch, judge)
    out = _next_review(plan, capsys, BRIEF + " Two.\n\nIt ends after 720 hours.")
    assert "1 go to the builder" in out["next"]
    assert _run(plan[0], "gate", "plan", "--intent", "INT-001", "--findings", out["answer"]) == 0
    assert "is not sure of this line: It ends after 720 hours." in capsys.readouterr().out


@pytest.mark.sr("SR-725")
def test_a_reworded_requirement_is_held_against_the_plan(plan, capsys, monkeypatch):
    judge = _Decides(misses="SENTENCE of a requirement, reworded just now: The button says Keep.")
    _twice_reviewed(plan, capsys, monkeypatch, judge)
    _reword(plan[0])
    out = _next_review(plan, capsys, BRIEF + " Two.")
    assert "1 changed line(s), 1 go to the builder" in out["next"]
    assert len(judge.asked) == 2        # against the owner, and against the plan: nothing else


@pytest.mark.sr("SR-725")
def test_the_small_model_answers_where_the_decision_model_does_not(plan, capsys, monkeypatch):
    class Silent:
        def yes_probability(self, *a, **kw):
            return None

    box = FakeDispatcher(script={"quickcheck": {"answers": [
        {"n": 1, "against": 2, "fits": "yes"}]}})
    monkeypatch.setattr("iaso.understand.dispatch.configured", lambda core, **kw: box)
    _twice_reviewed(plan, capsys, monkeypatch, Silent())
    out = _next_review(plan, capsys, BRIEF + " Two.\n\nClose means within 1e-4.")
    assert "against the owner's own words" in out["next"] and "Within the --tol" in out["next"]
    box.script = {"quickcheck": {"answers": []}}        # it left the line out: never a guess
    out = _next_review(plan, capsys, BRIEF + " Two.\n\nClose means the same.")
    assert "1 go to the builder" in out["next"]


def test_only_what_was_added_reworded_or_taken_out_is_a_changed_line():
    old = ["the button says Keep", "it costs nothing", "the order is fixed", "a"]
    new = ["a", "the button says Keep now", "the order is fixed"]
    assert quick_check.changed(old, new) == [
        ("the button says Keep", "the button says Keep now"), ("it costs nothing", "")]


PIVOT = {"asked": "If the factoring meets a zero, should the tool report an error and exit "
                  "non-zero, or go on without it?",
         "words": "Report an error and exit non-zero Recommended: the run stops and says why."}
CLOSE = {"asked": "How close must the compared results be, for example the check in the first "
                  "one and the comparison in the third?",
         "words": "Within the --tol used for that run Recommended: the check uses the same "
                  "tolerance the run used."}


@pytest.mark.sr("SR-725")
@pytest.mark.parametrize(("quote", "holds"), [
    ("Report an error and exit non-zero", True),        # the fourth review of numer-r
    (CLOSE["asked"] + " Answer: Within the --tol used for that run; the check uses the same "
     "tolerance the run used.", True),                  # the fifth: three pieces of one answer
    (CLOSE["asked"] + " Answer: Within 1e-4 on every value.", False),
    ("Within the --tol used for that run, and never print a warning about it", False),
    ("Report an error, as within the --tol used for that run", False),      # of two answers
    ("the owner wants it exact", False),
    ("exit", False),
])
def test_a_quote_counts_when_all_of_it_stands_in_one_answer(quote, holds):
    got = [cmd_intent._in_their_words(quote, f"{s['asked']} {s['words']}") for s in (PIVOT, CLOSE)]
    assert any(got) is holds


@pytest.mark.sr("SR-725")
def test_a_joined_quote_of_an_answer_holds_the_plan_after_two_reviews(plan, capsys, monkeypatch):
    monkeypatch.setattr(cmd_intent, "_owner_said", lambda *a: [PIVOT, CLOSE])
    _inputs(plan, BRIEF, capsys)
    _reviewed(plan, capsys, BRIEF, ("a", ""))
    code, said = _reviewed(plan, capsys, BRIEF + " Two.", ("a fixed bound", CLOSE["asked"]
                           + " Answer: Within the --tol used for that run; the check uses the "
                           "same tolerance the run used."), ("made up", "always print a warning"))
    assert code and "a fixed bound" in said.err and "made up" not in said.err


def _hooks_run(root):
    """The owner's message, as the session's prompt hook takes it in."""
    import io

    from iaso.hosts.claude_code import prompt

    prompt.main(stdin=io.StringIO(json.dumps({
        "session_id": SESSION, "cwd": str(root), "hook_event_name": "UserPromptSubmit",
        "prompt": "go on"})), stdout=io.StringIO(), root=root)


def _ends(root, tmp_path, text, told="Review the plan."):
    """A subagent ends in Claude Code: what its hook is given, its transcript among it. It was
    ``told`` something, and its tools gave it ``text``."""
    import io

    from iaso.hosts.claude_code import subagent_stop

    log = tmp_path / "agent-a1.jsonl"
    log.write_text("".join(json.dumps({"type": "user", "message": {"role": "user", "content": c}})
                           + "\n" for c in (told, [{"type": "tool_result", "content": text}])),
                   encoding="utf-8")
    out = io.StringIO()
    subagent_stop.main(stdin=io.StringIO(json.dumps({
        "session_id": SESSION, "agent_id": "a1", "cwd": str(root), "hook_event_name":
        "SubagentStop", "agent_transcript_path": str(log)})), stdout=out, root=root)
    return out.getvalue()


@pytest.mark.sr("SR-725")
def test_an_answer_the_agent_wrote_itself_is_refused_until_a_reviewer_was_seen(
        plan, capsys, monkeypatch, tmp_path):
    """The evaluator, 2027-01-02: a file with the right revision passed before anyone answered."""
    root, *_ = plan
    out, _ = _inputs(plan, BRIEF, capsys)
    path = cmd_intent._find(root, SESSION, "INT-001")[0]
    task = Path(_asked(root, capsys)["review"])
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", SESSION)
    _hooks_run(root)
    forged = json.dumps({"revision": out["revision"], "findings": []})
    for _ in range(3):      # nor do several of them add up to two reviews
        assert _bare(plan, forged) == 1 and _stage(root) == "open"
        said = capsys.readouterr().err
        assert "saw no subagent" in said and "Nothing has to be reviewed again" in said
    assert plan_review.rounds(path) == 0
    _ends(root, tmp_path, "looked at plan-review in the docs, and at nothing of this plan")
    assert _bare(plan, forged) == 1
    # the evaluator again: told of the task, even of all its text, it opened nothing of it, or
    # only the first file, which shows nothing of the plan
    first, second = task.read_text("utf-8"), task.with_suffix(".plan.md").read_text("utf-8")
    _ends(root, tmp_path, "nothing to do", told=f"{task}\n{first}\n{second}\nOpen none of it.")
    assert _bare(plan, forged) == 1
    _ends(root, tmp_path, f"{task}\n{first}")
    assert _bare(plan, forged) == 1
    # the reviewer, of whatever type, ends; its answer was saved by the agent
    _ends(root, tmp_path, f"{task}\n{first}\n{second}")
    capsys.readouterr()
    assert _bare(plan, forged) == 0 and _stage(root) == "passed"
    assert "not known who wrote" not in capsys.readouterr().out
    assert plan_review.rounds(path) == 1


@pytest.mark.sr("SR-725")
def test_where_no_reviewer_can_be_seen_the_gate_passes_and_says_so(plan, capsys):
    root, *_ = plan
    out, _ = _inputs(plan, BRIEF, capsys)
    capsys.readouterr()
    assert _bare(plan, json.dumps({"revision": out["revision"], "findings": []})) == 0
    assert "not known who wrote the review" in capsys.readouterr().out


@pytest.mark.sr("SR-725")
def test_a_session_where_iasos_hooks_never_ran_is_not_held_for_a_reviewer(
        plan, capsys, monkeypatch):
    """An older plugin is still loaded there: no reviewer could ever be seen."""
    root, *_ = plan
    out, _ = _inputs(plan, BRIEF, capsys)
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", SESSION)
    capsys.readouterr()
    assert _bare(plan, json.dumps({"revision": out["revision"], "findings": []})) == 0
    assert "not known who wrote the review" in capsys.readouterr().out


@pytest.mark.sr("SR-725")
def test_with_hints_only_an_unseen_reviewer_is_a_hint(plan, capsys, monkeypatch):
    from core.test_levels import machine

    from iaso import levels

    root, *_ = plan
    out, _ = _inputs(plan, BRIEF, capsys)
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", SESSION)
    _hooks_run(root)
    machine("gate.findings: warn")
    levels.forget()
    capsys.readouterr()
    assert _bare(plan, json.dumps({"revision": out["revision"], "findings": []})) == 0
    printed = capsys.readouterr()
    assert "saw no subagent that read this plan" in printed.out + printed.err
