"""report-683650f8 (SR-260, DEC-271; owner 2026-11-08): a landing holds only on new behaviour
left unproven or a real open owner decision. A branch's own check against the default branch
lists the proofs its landing will owe (the preview never holds the branch's check); only a
requirement whose behaviour the merge changes owes a proof; a question the merge holds on
travels with its options, so the landing session asks it once. A hidden-regression flag is
not such a question (report-4901add3, owner 2026-11-24): the judge cascade decides it, and one
it did not clear is work the landing does."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest
from merge_helpers import commit, git, project, repin_all, reword, write

from iaso import approvals
from iaso.api import open_core
from iaso.boundary import merge_report, render
from iaso.boundary.premerge import PremergeReport, check
from iaso.boundary.report import MergeReport, landing_holds
from iaso.present import insights, owner_text
from iaso.verify import open_verify

pytestmark = pytest.mark.sr("SR-260")


def test_a_branch_checked_against_main_previews_the_proofs_its_landing_owes(repo: Path) -> None:
    project(repo)
    approvals.approve(open_core(repo), ["SR-001", "SR-002", "INT-001"])
    commit(repo, "project")
    git(repo, "checkout", "-q", "-b", "feat")
    reword(repo)
    repin_all(repo)
    commit(repo, "reword SR-001\n\nSR: SR-001")
    bare = merge_report(open_core(repo), "main", run_full=False)
    assert [(p["id"], p["why"]) for p in bare.proofs] == [("SR-001", "not shown working")]
    assert not bare.into_default
    text = "\n".join(render(bare))
    assert owner_text.PREMERGE_PROOFS_PREVIEW_HEADER.format(into="the default branch") in text
    assert owner_text.PREMERGE_PROOFS_HEADER.format(into="the default branch") not in text
    # the preview never holds: the exit is the one the same branch had with no delivery
    git(repo, "commit", "-q", "--amend", "-m", "reword SR-001")
    assert merge_report(open_core(repo), "main", run_full=False).exit == bare.exit


def test_only_changed_behaviour_owes_a_proof(repo: Path) -> None:
    """Owner 2026-11-24: SR-001 is reworded, so it owes its proof; SR-002's code changed under
    words that stand (its tests verify it) and a commit touching only .iaso/ names it: no proof."""
    project(repo)
    approvals.approve(open_core(repo), ["SR-001", "SR-002", "INT-001"])
    commit(repo, "project")
    git(repo, "checkout", "-q", "-b", "feat")
    reword(repo)
    repin_all(repo)
    commit(repo, "reword SR-001\n\nSR: SR-001")
    write(repo, "src/pkg/other.py", "X = 1\n")
    commit(repo, "code under SR-002\n\nSR: SR-002")
    write(repo, ".iaso/log/note.json", "{}\n")
    commit(repo, "a log entry naming a requirement\n\nSR: SR-002")
    report = merge_report(open_core(repo), "main", run_full=False)
    assert [p["id"] for p in report.proofs] == ["SR-001"]


def test_a_question_the_landing_holds_on_travels_with_its_options(repo: Path) -> None:
    """A judge question an ended session filed on SR-001 reaches the merge check with its
    text and options, so the session that lands asks it once through the question tool."""
    project(repo)
    core = open_core(repo)
    approvals.approve(core, ["SR-002", "INT-001"])
    commit(repo, "project")
    git(repo, "checkout", "-q", "-b", "feat")
    write(repo, "src/pkg/mod.py", "def add(a, b):\n    return b + a\n")
    repin_all(repo)
    commit(repo, "reorder add")
    asked = {"key": "which way?", "question": "Which way?", "job": "judge-old",
             "options": [{"label": "A (Recommended)", "description": "a"},
                         {"label": "B", "description": "b"}],
             "records": [{"id": "SR-001", "hash": open_core(repo).index()["SR-001"].hash}]}
    old = repo / ".iaso" / "session" / "old"
    old.mkdir(parents=True)
    (old / "judge_questions.json").write_text(json.dumps([asked]), encoding="utf-8")
    [row] = merge_report(open_core(repo), "main", run_full=False).questions
    assert row["options"] == asked["options"] and row["session"] == "old"
    assert row["question"] == "Which way?" and row["records"] == ["SR-001"]


def test_a_flag_the_judges_did_not_clear_is_work_the_landing_does_and_no_question(
        repo: Path) -> None:
    """report-4901add3: the merge check names the work on the failing test's own row; nothing
    builds an owner question from a flag. An answer the owner gave while flags were still
    asked (report-683650f8) stands."""
    from iaso.boundary.premerge import failing_tests_of
    from iaso.merge import failing_line
    from iaso.understand import testchange
    from iaso.understand.judge import answers_by_key

    project(repo)
    core = open_core(repo)
    node, srs = "tests/test_mod.py::test_add", ["SR-001"]
    judge = {"real": False, "verdict": "to_pass", "probability": 0.9, "final": True,
             "work": testchange.WORK}
    item = {"test": "tests/test_mod.py", "masked": True, "failing": True, "regression": True,
            "hidden_nodes": [{"node": node, "requirements": srs, "judge": judge}]}
    [row] = failing_tests_of(core, {"failing": {"SR-001": [item]}})
    assert row["id"] == "SR-001"
    assert row["state"] == "regression, its test was changed just to pass: " + testchange.WORK
    line = failing_line("SR-001", item)
    assert "a judge read the test change as made just to pass; " + testchange.WORK in line
    assert "restore the original check" in testchange.WORK
    assert "requirement change" in testchange.WORK
    reading = {**item, "hidden_nodes": [{"node": node, "requirements": srs,
                                         "judge": {"real": False, "pending": True}}]}
    [row] = failing_tests_of(core, {"failing": {"SR-001": [reading]}})
    assert row["state"] == "regression"          # still being read: no work named yet
    assert testchange.WORK not in failing_line("SR-001", reading)
    # no owner question can be built from a flag any more
    assert not hasattr(testchange, "flag_questions") and not hasattr(testchange, "flag_key")
    asked = testchange.flag_question(node, srs)   # the earlier question's wording
    assert not testchange.owner_needed(answers_by_key(core), node, srs)
    core.log_append_many("events", [("question-answer", {
        "question": asked, "answer": "The change was needed", "via": "question-tool"})])
    assert testchange.owner_needed(answers_by_key(open_core(repo)), node, srs)


def _branch(repo: Path) -> None:
    """A branch of an approved project, with nothing on it yet."""
    project(repo)
    approvals.approve(open_core(repo), ["SR-001", "SR-002", "INT-001"])
    commit(repo, "project")
    git(repo, "checkout", "-q", "-b", "feat")


def _texts(repo: Path) -> tuple[MergeReport, str, str]:
    """The branch's check against main: the report, what merge-check prints, the full report."""
    core = open_core(repo)
    report = merge_report(core, "main", run_full=False)
    short = "\n".join(x.text for x in insights.lines("merge", core, {"report": report}))
    return report, short, "\n".join(render(report))


def _at_the_commit(repo: Path) -> PremergeReport:
    """What git's merge step on main says of the same branch."""
    git(repo, "checkout", "-q", "main")
    git(repo, "merge", "--no-commit", "--no-ff", "--no-verify", "feat")
    return check(open_core(repo))


def test_a_branch_whose_landing_holds_nothing_is_told_so(repo: Path) -> None:
    _branch(repo)
    write(repo, "README.md", "hello\n")
    commit(repo, "readme")
    open_verify(open_core(repo)).run(full=True)
    report, short, _ = _texts(repo)
    assert short == "iaso merge-check: main..HEAD: nothing holds the merge"
    assert report.exit == 0 == _at_the_commit(repo).exit


def test_a_failing_test_the_landing_holds_on_is_foretold(repo: Path) -> None:
    """report-63e424c3: a covering acceptance test with no passing run holds the commit into
    main, so the branch's check says it, and its own exit stays green."""
    _branch(repo)
    write(repo, "src/pkg/mod.py", "def add(a, b):\n    return b + a\n")
    repin_all(repo)
    commit(repo, "reorder add")
    report, short, full = _texts(repo)
    assert report.exit == 0 and not report.into_default
    assert short.splitlines()[0].endswith(owner_text.PREMERGE_LANDING_HELD)
    for text in (short, full):
        assert owner_text.PREMERGE_TESTS_PREVIEW_HEADER in text
        assert "unverified acceptance tests: SR-001 EX-1 tests/test_mod.py" in text
        assert "holds the landing" in text and "holds the merge:" not in text
        assert "or the owner waives it" in text   # a waiver given on the branch counts
        assert "(iaso merge-check --run runs it once)" in text
        assert "iaso merge-check runs it once" not in text      # by hand it runs nothing bare
    landing = _at_the_commit(repo)
    assert landing.exit == 5 and landing.failing_tests[0]["id"] == "SR-001"


def test_a_question_and_an_unapproved_set_the_landing_holds_on_are_foretold(repo: Path) -> None:
    """report-abc33d46: a waiting question and an unapproved record of an escalated set hold the
    commit into main; the branch's check lists both as holding the landing."""
    project(repo)
    write(repo, ".iaso/intents/INT-002.md",
          "---\nid: INT-002\ntitle: Escalated spec\nquote: q\nreadback: r\nmode: escalated\n"
          "members: [SR-002]\n---\n")
    approvals.approve(open_core(repo), ["SR-001", "SR-002", "INT-001", "INT-002"])
    commit(repo, "project")
    git(repo, "checkout", "-q", "-b", "feat")
    reword(repo, "SR-002")
    repin_all(repo)
    commit(repo, "reword SR-002")
    asked = {"key": "which way?", "question": "Which way?", "job": "judge-old",
             "options": [{"label": "A", "description": "a"}],
             "records": [{"id": "SR-002", "hash": open_core(repo).index()["SR-002"].hash}]}
    old = repo / ".iaso" / "session" / "old"
    old.mkdir(parents=True)
    (old / "judge_questions.json").write_text(json.dumps([asked]), encoding="utf-8")
    report, short, full = _texts(repo)
    assert report.exit == 0 and not report.into_default
    assert short.splitlines()[0].endswith(owner_text.PREMERGE_LANDING_HELD)
    will = owner_text.PREMERGE_WILL_HOLD
    for text in (short, full):
        assert owner_text.PREMERGE_QUESTIONS_HEADER.format(held=f" ({will})") in text
        assert owner_text.PREMERGE_SETS_HEADER.format(held=will) in text
        assert '"Escalated spec" waits for the judge to approve: SR-002' in text
        assert owner_text.PREMERGE_HELD not in text
    landing = _at_the_commit(repo)
    assert [q["key"] for q in landing.questions] == [q["key"] for q in report.questions]
    assert landing.unapproved_sets == report.unapproved_sets


def _work_copy(repo: Path) -> Path:
    """A linked work copy whose branch rewords SR-002; no judge approved anything yet."""
    project(repo)
    commit(repo, "project")
    copy = repo.parent / "copy"
    git(repo, "worktree", "add", "-q", "-b", "feat", str(copy))
    reword(copy, "SR-002")
    repin_all(copy)
    commit(copy, "reword SR-002")
    return copy


def _ask(checkout: Path, question: str, worded_in: Path, record: str = "SR-002") -> None:
    """An ended session of ``checkout`` asked about ``record`` as it reads in ``worded_in``."""
    asked = {"key": question.lower(), "question": question, "job": "judge-old",
             "options": [{"label": "A", "description": "a"}],
             "records": [{"id": record, "hash": open_core(worded_in).index()[record].hash}]}
    path = checkout / ".iaso" / "session" / question.split()[0].lower() / "judge_questions.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps([asked]), encoding="utf-8")


def _landing_questions(repo: Path) -> list[str]:
    git(repo, "merge", "--no-commit", "--no-ff", "--no-verify", "feat")
    return [q["question"] for q in check(open_core(repo)).questions]


def test_a_work_copys_own_question_is_not_said_to_hold_the_landing(repo: Path) -> None:
    """report-abc33d46: the commit in main reads main's questions only, so one filed in the work
    copy is listed there under the plain header."""
    copy = _work_copy(repo)
    _ask(copy, "Copy asks?", copy)
    report, short, full = _texts(copy)
    assert [q["question"] for q in report.questions] == ["Copy asks?"] and report.exit == 0
    for text in (short, full):
        assert owner_text.PREMERGE_QUESTIONS_HEADER.format(held="") in text
        assert owner_text.PREMERGE_WILL_HOLD not in "\n".join(
            line for line in text.splitlines() if "question" in line)
    clear = replace(report, verification={"available": True}, failing={}, unverified={},
                    proofs=(), unapproved_sets=(), landing_untraced=())
    assert not landing_holds(clear)     # the question alone holds no landing
    assert _landing_questions(repo) == []


def test_a_question_filed_in_main_on_the_branchs_wording_is_foretold(repo: Path) -> None:
    """report-abc33d46: main's questions are read against the records the landing brings: the
    branch's wording of SR-002, not main's, and main's later wording of a record the branch
    left alone."""
    copy = _work_copy(repo)
    write(copy, "src/pkg/mod.py", "def add(a, b):\n    return b + a\n")
    repin_all(copy)     # SR-001's file changes on both sides, its words in main only
    commit(copy, "reorder add")
    _ask(repo, "Old wording?", repo)
    reword(repo, "SR-001")
    commit(repo, "main rewords SR-001")
    _ask(repo, "Branch wording?", copy)
    _ask(repo, "Main moved?", repo, "SR-001")
    _ask(copy, "Copy asks?", copy)
    for checkout in (repo, copy):
        _ask(checkout, "Both ask?", copy)
    report, short, _ = _texts(copy)
    foretold = ["Both ask?", "Branch wording?", "Main moved?"]
    assert [q["question"] for q in report.questions] == [*foretold, "Copy asks?"]
    assert [q["question"] for q in report.questions if q["in_main"]] == foretold
    lines = short.splitlines()
    will = lines.index(owner_text.PREMERGE_QUESTIONS_HEADER.format(
        held=f" ({owner_text.PREMERGE_WILL_HOLD})"))
    plain = lines.index(owner_text.PREMERGE_QUESTIONS_HEADER.format(held=""))
    assert [q in x for q, x in zip(foretold, lines[will + 1:plain], strict=True)] == [True] * 3
    assert "Copy asks?" in lines[plain + 1]
    assert report.exit == 0 and landing_holds(report)
    assert _landing_questions(repo) == foretold


def test_a_question_on_mains_later_wording_is_foretold_though_the_branch_reads_it_approved(
        repo: Path) -> None:
    project(repo)
    approvals.approve(open_core(repo), ["SR-001"])
    commit(repo, "project, SR-001 approved")
    copy = repo.parent / "copy"
    git(repo, "worktree", "add", "-q", "-b", "feat", str(copy))
    write(copy, "src/pkg/mod.py", "def add(a, b):\n    return b + a\n")
    repin_all(copy)
    commit(copy, "reorder add")
    assert open_core(copy).status(["SR-001"])["SR-001"].confirmation == "confirmed"
    reword(repo, "SR-001")
    commit(repo, "main rewords SR-001")
    _ask(repo, "Main moved?", repo, "SR-001")
    assert [q["question"] for q in _texts(copy)[0].questions] == ["Main moved?"]
    assert _landing_questions(repo) == ["Main moved?"]


def test_a_question_the_branchs_approval_settles_is_not_foretold(repo: Path) -> None:
    copy = _work_copy(repo)
    _ask(repo, "Branch wording?", copy)
    approvals.approve(open_core(copy), ["SR-002"])
    commit(copy, "approval")
    assert _texts(copy)[0].questions == ()
    assert _landing_questions(repo) == []


def test_source_no_requirement_owns_is_foretold(repo: Path) -> None:
    """report-153f8f69: a changed source file no requirement owns holds the commit into main
    unless a loop closed the branch (SR-200 EX-13); the branch's check names it."""
    _branch(repo)
    write(repo, "src/pkg/loose.py", "Y = 1\n")
    commit(repo, "loose source")
    report, short, full = _texts(repo)
    assert report.exit == 0 and report.integrity == ()
    assert short.splitlines()[0].endswith(owner_text.PREMERGE_LANDING_HELD)
    for text in (short, full):
        assert owner_text.PREMERGE_UNTRACED_PREVIEW_HEADER in text
        assert "  untraced source src/pkg/loose.py: no requirement owns it" in text
    assert "untraced src/pkg/loose.py: no read-back" not in full   # never "none of this holds"
    landing = _at_the_commit(repo)
    assert landing.exit == 1 and landing.untraced == ("src/pkg/loose.py",)
    git(repo, "merge", "--abort")
    git(repo, "checkout", "-q", "feat")
    open_core(repo).log_append("events", "intent-closed", {
        "intent": "INT-001", "head": git(repo, "rev-parse", "HEAD").strip()})
    report, short, full = _texts(repo)      # EX-14: listed, and foretold as no hold
    assert report.landing_untraced == () and "loose.py" not in short and "loose.py" in full


def test_what_only_warns_is_not_foretold_as_a_hold(repo: Path) -> None:
    from iaso import levels

    _branch(repo)
    write(repo, "src/pkg/mod.py", "def add(a, b):\n    return b + a\n")
    repin_all(repo)
    commit(repo, "reorder add")
    levels.machine_file().parent.mkdir(parents=True, exist_ok=True)
    levels.machine_file().write_text("preset: trial\n", encoding="utf-8")
    report = merge_report(open_core(repo), "main", run_full=False)
    assert not landing_holds(report) and "merge.tests" in report.soft
