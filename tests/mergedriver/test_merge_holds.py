"""SR-260 (DEC-252, DEC-255 to DEC-257): what holds a merge, and what is only listed: a proof
the owner has not confirmed holds a merge into the default branch (EX-28) and only that one
(EX-29), a question waiting for the owner holds (EX-30), records waiting on a judge are
counted and never hold (EX-31), tests, questions and proofs hold only a merge into the
default branch (EX-32, DEC-271); ``iaso proof --ask`` and the question-answer hook carry the
owner's yes."""

from __future__ import annotations

import io
import json
import sys
from pathlib import Path

import pytest

from iaso import cli
from iaso.api import open_core
from iaso.boundary import merge_report
from iaso.boundary.premerge import check, unstaged_iaso
from iaso.capture import proof
from iaso.hosts.claude_code import question_answer
from mergedriver.mdhelpers import commit_all, ex, make_repo, record, run_git, write_record

pytestmark = pytest.mark.sr("SR-260")

TITLE = "links pin both ends"


def _sr001(root: Path) -> None:
    write_record(root, record("SR-001", TITLE, statement="Both ends are pinned.",
                              examples=[ex(1)]))


def _branch(root: Path, name: str, where: Path) -> Path:
    run_git(root, "worktree", "add", "-q", "-b", name, str(where))
    return where


def _change(root: Path, rel: str, message: str) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"{message}\n", encoding="utf-8")
    commit_all(root, message)


def _reword_sr001(root: Path) -> None:
    """The branch changes SR-001's words: a changed intent, so a proof is owed."""
    write_record(root, record("SR-001", TITLE, statement="Both ends are pinned, always.",
                              examples=[ex(1)]))
    commit_all(root, "reword SR-001")


def _shown(root: Path) -> None:
    core = open_core(root)
    proof.set_plan(core, "SR-001", "run iaso show SR-001", "command")
    proof.set_evidence(open_core(root), "SR-001", "https://x.test/run", "it printed both pins",
                       passed=True)


def _answer(root: Path, hook_input, asked: dict, answer: str) -> None:
    question = asked["questions"][0]["question"]
    payload = hook_input("PostToolUse", tool_name="AskUserQuestion", tool_input=asked,
                         tool_response={"answers": {question: answer}})
    assert question_answer.main(stdin=io.StringIO(payload), stdout=io.StringIO(),
                                root=root) == 0


@pytest.fixture
def delivered(tmp_path: Path) -> tuple[Path, Path]:
    """main holds SR-001; feat-x rewords it (a changed intent) with a proof shown
    working; main moved too, so the merge records a merge commit."""
    root = make_repo(tmp_path / "main")
    _sr001(root)
    commit_all(root, "SR-001")
    feat = _branch(root, "feat-x", tmp_path / "feat")
    _reword_sr001(feat)
    _shown(feat)
    commit_all(feat, "proof shown")
    _change(root, "notes.txt", "main side")
    return root, feat


def test_unconfirmed_proof_holds_a_merge_into_main_until_the_owner_says_yes(
        delivered, hook_input) -> None:
    """EX-28: shown working, not confirmed: exit 5 naming SR-001's proof by title; after the
    owner's yes in the question tool, exit 0."""
    root, _ = delivered
    run_git(root, "merge", "--no-commit", "--no-ff", "--no-verify", "feat-x")
    report = check(open_core(root))
    assert report.exit == 5, report.lines
    assert [(r["id"], r["why"]) for r in report.proofs] == [("SR-001", "not confirmed by you")]
    text = "\n".join(report.lines)
    assert f'"{TITLE}": you have not said you saw it working' in text
    asked = proof.ask(open_core(root), "SR-001", "test-session")
    _answer(root, hook_input, asked, proof.YES)
    assert proof.owner_confirmed(open_core(root), "SR-001")
    # the hook staged the answer's log entry with the merge: nothing left unstaged holds it
    report = check(open_core(root))
    assert report.exit == 0, report.lines


@pytest.mark.parametrize("message", [[], ["-m", "Deliver the pins"]])
def test_a_merge_older_than_its_branch_is_held_saying_so_first(
        tmp_path: Path, hook_input, message: list[str]) -> None:
    """2026-12-30, a benchmark run: the proof was committed on the branch after the merge began.
    The agent finished that same merge until its answers ran out; it was always refused."""
    from iaso.present import owner_text

    root = make_repo(tmp_path / "main")
    _sr001(root)
    commit_all(root, "SR-001")
    feat = _branch(root, "feat-x", tmp_path / "feat")
    _reword_sr001(feat)
    _change(root, "notes.txt", "main side")
    merge = ("merge", "--no-commit", "--no-ff", "--no-verify", *message, "feat-x")
    run_git(root, *merge)
    report = check(open_core(root))
    assert report.exit == 5 and report.lines[-1] == owner_text.MERGE_HELD    # not older yet
    _shown(feat)
    commit_all(feat, "proof shown")
    _answer(root, hook_input, proof.ask(open_core(feat), "SR-001", "test-session"), proof.YES)
    commit_all(feat, "the owner's yes")
    report = check(open_core(root))
    assert report.exit == 5, report.lines
    assert report.lines[1] == owner_text.MERGE_OLD.format(branch="feat-x")
    assert any("its proof is not shown working yet" in line for line in report.lines)
    assert report.lines[-1] == owner_text.MERGE_OLD_HELD.format(branch="feat-x")
    run_git(root, "merge", "--abort")       # what it says to do
    run_git(root, *merge)
    report = check(open_core(root))
    assert report.exit == 0, report.lines


def test_a_merge_names_no_newer_branch_it_cannot_be_sure_of(tmp_path: Path) -> None:
    """A second branch built on the one merged is not that branch's newer work."""
    root = make_repo(tmp_path / "main")
    _sr001(root)
    commit_all(root, "SR-001")
    feat = _branch(root, "feat-x", tmp_path / "feat")
    _reword_sr001(feat)
    run_git(feat, "checkout", "-q", "-b", "next")
    _change(feat, "next.txt", "more")
    _change(root, "notes.txt", "main side")
    for message in ([], ["-m", "Deliver the pins"]):
        run_git(root, "merge", "--no-commit", "--no-ff", "--no-verify", *message, "feat-x")
        report = check(open_core(root))
        assert report.exit == 5 and report.moved == "", report.lines
        run_git(root, "merge", "--abort")


def _proof_confirmed_in(root: Path) -> list[str]:
    return [e.payload["record"] for e in open_core(root).events()
            if e.kind == "proof-confirmed"]


def test_proof_asked_in_a_worktree_is_confirmed_by_the_hook_run_in_main(
        delivered, hook_input) -> None:
    """report-89c846ed: ``iaso proof --ask`` in a worktree files the question there, in that
    worktree's own session folder; the owner's yes, heard by the hook run against main, tags
    the answer and leaves the committed outcome on the branch that delivers the record."""
    root, feat = delivered
    asked = proof.ask(open_core(feat), "SR-001", "worktree-session")
    _answer(root, hook_input, asked, proof.YES)
    assert proof.owner_confirmed(open_core(feat), "SR-001")
    assert proof.pending(feat, "worktree-session") == []
    assert _proof_confirmed_in(feat) == ["SR-001"]
    tagged = [e for e in open_core(root).events() if e.kind == "question-answer"]
    assert [e.payload["proof"]["record"] for e in tagged] == ["SR-001"]
    # recorded once: the outcome lands in the checkout that filed the question, not in main too
    assert len(list((feat / ".iaso" / "log" / "proof-confirmed").glob("*.json"))) == 1
    assert not list((root / ".iaso" / "log" / "proof-confirmed").glob("*.json"))
    assert len(list((root / ".iaso" / "log" / "question-answer").glob("*.json"))) == 1


def test_a_yes_the_other_worktree_cannot_take_is_said(
        delivered, hook_input, monkeypatch) -> None:
    """2026-12-30: that worktree's log was busy, and its entry was left out without a word."""
    from iaso import log

    root, feat = delivered
    asked = proof.ask(open_core(feat), "SR-001", "worktree-session")
    real = log.append_many

    def busy(paths, *args, **kwargs):
        if Path(paths.root).resolve() == feat.resolve():
            raise log.LogLockTimeout("log lock busy")
        return real(paths, *args, **kwargs)

    monkeypatch.setattr(log, "append_many", busy)
    question = asked["questions"][0]["question"]
    out = io.StringIO()
    assert question_answer.main(stdin=io.StringIO(hook_input(
        "PostToolUse", tool_name="AskUserQuestion", tool_input=asked,
        tool_response={"answers": {question: proof.YES}})), stdout=out, root=root) == 0
    assert "could not be saved in" in out.getvalue() and feat.name in out.getvalue()
    assert _proof_confirmed_in(feat) == []
    assert [e for e in open_core(root).events() if e.kind == "question-answer"]


def test_a_proof_asked_past_the_log_readers_cap_still_finds_its_worktree(
        delivered, hook_input, monkeypatch) -> None:
    """report-89c846ed: every checkout of this machine, not only the ones a log read consults."""
    from iaso import log

    root, feat = delivered
    asked = proof.ask(open_core(feat), "SR-001", "worktree-session")
    monkeypatch.setattr(log, "SIBLING_MAX", 0)
    _answer(root, hook_input, asked, proof.YES)
    assert proof.pending(feat, "worktree-session") == []
    assert _proof_confirmed_in(feat) == ["SR-001"]


def test_ex28_in_the_report_form(delivered, hook_input) -> None:
    """EX-28, EX-10: the report-only form holds the same proof with 5, then passes after
    the owner's yes."""
    root, _ = delivered
    run_git(root, "merge", "--no-commit", "--no-ff", "--no-verify", "feat-x")
    report = merge_report(open_core(root), "HEAD", run_full=False)
    assert [(r["id"], r["why"]) for r in report.proofs] == [("SR-001", "not confirmed by you")]
    assert report.exit == 5 == check(open_core(root)).exit
    _answer(root, hook_input, proof.ask(open_core(root), "SR-001", "test-session"),
            proof.YES)
    report = merge_report(open_core(root), "HEAD", run_full=False)
    assert report.proofs == () and report.exit == 0 == check(open_core(root)).exit


def test_a_proof_never_shown_holds_a_merge_into_main(tmp_path: Path) -> None:
    """EX-26, EX-28: a delivered requirement with no evidence holds the merge into main, by
    title, before the owner can be asked."""
    root = make_repo(tmp_path / "main")
    _sr001(root)
    commit_all(root, "SR-001")
    feat = _branch(root, "feat-x", tmp_path / "feat")
    _reword_sr001(feat)
    _change(root, "notes.txt", "main side")
    run_git(root, "merge", "--no-commit", "--no-ff", "--no-verify", "feat-x")
    report = check(open_core(root))
    assert report.exit == 5
    assert f'"{TITLE}": its proof is not shown working yet' in "\n".join(report.lines)


def test_main_merged_into_a_feature_branch_holds_no_proof(tmp_path: Path) -> None:
    """EX-29: main's commits name SR-001, its proof unconfirmed; merging main into feat-y:
    no proof holds."""
    root = make_repo(tmp_path / "main")
    _sr001(root)
    commit_all(root, "SR-001")
    feat = _branch(root, "feat-y", tmp_path / "feat")
    _change(root, "src/x.py", "deliver on main\n\nSR: SR-001")
    _change(feat, "notes.txt", "feature side")
    run_git(feat, "merge", "--no-commit", "--no-ff", "--no-verify", "main")
    report = check(open_core(feat))
    assert report.proofs == () and report.exit == 0, report.lines


def _ask_about_sr001(root: Path) -> None:
    """An open judge question to the owner about SR-001 as it reads in ``root`` now."""
    question = "Should links pin both ends?"
    path = root / ".iaso" / "session" / "s1" / "judge_questions.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps([{
        "key": question.lower(), "question": question, "header": "Pins", "job": "j1",
        "options": [{"label": "yes", "description": ""}],
        "records": [{"id": "SR-001", "hash": open_core(root).index()["SR-001"].hash}]}]),
        encoding="utf-8")


def test_a_question_waiting_for_the_owner_holds_with_4(tmp_path: Path, hook_input) -> None:
    """EX-30: an open judge question about SR-001, which a merge into main touches: exit 4,
    and the report says a question waits for the owner, by the record's title."""
    root = make_repo(tmp_path / "main")
    _sr001(root)
    commit_all(root, "SR-001")
    feat = _branch(root, "feat-y", tmp_path / "feat")
    _reword_sr001(feat)
    _shown(feat)  # the reworded requirement's proof is shown and confirmed below
    commit_all(feat, "proof shown")
    _change(root, "notes.txt", "main side")
    run_git(root, "merge", "--no-commit", "--no-ff", "--no-verify", "feat-y")
    _answer(root, hook_input, proof.ask(open_core(root), "SR-001", "test-session"), proof.YES)
    _ask_about_sr001(root)  # so only the question holds
    report = check(open_core(root))
    assert report.exit == 4, report.lines
    assert [q["records"] for q in report.questions] == [["SR-001"]]
    assert f'a question waits for you on "{TITLE}"' in "\n".join(report.lines)


def test_forty_records_waiting_on_a_judge_are_counted_and_do_not_hold(tmp_path: Path) -> None:
    """EX-31: the merge's only finding is 40 touched requirements waiting on a judge: they
    are in the report's data, never printed by the quick check (SR-374 EX-6), and it exits 0."""
    root = make_repo(tmp_path / "main")
    for n in range(101, 141):
        write_record(root, record(f"SR-{n}", f"rule {n}", statement=f"Rule {n} holds.",
                                  examples=[ex(1)]))
    commit_all(root, "forty")
    feat = _branch(root, "feat-y", tmp_path / "feat")
    trailer = ", ".join(f"SR-{n}" for n in range(101, 141))
    _change(root, "src/y.py", f"touch forty\n\nSR: {trailer}")
    _change(feat, "notes.txt", "feature side")
    run_git(feat, "merge", "--no-commit", "--no-ff", "--no-verify", "main")
    report = check(open_core(feat))
    assert len(report.unconfirmed) == 40
    text = "\n".join(report.lines)
    assert "wait on a judge" not in text and "+30 more" not in text
    assert report.exit == 0, report.lines


@pytest.fixture
def catching_up(repo: Path) -> Path:
    """DEC-271: main breaks confirmed SR-001's linked test (its latest run fails, no full run
    recorded) and an owner question waits on SR-001; feat merges main (no commit yet)."""
    sys.path.insert(0, str(Path(__file__).parents[1] / "merge"))  # merge_helpers' project
    from merge_helpers import commit, git, project, repin_all, write

    from iaso import approvals
    from iaso.verify import open_verify

    project(repo)
    approvals.approve(open_core(repo), ["SR-001", "SR-002", "INT-001"])
    commit(repo, "project")
    git(repo, "checkout", "-q", "-b", "feat")
    write(repo, "notes.txt", "feature side\n")
    commit(repo, "notes")
    git(repo, "checkout", "-q", "main")
    write(repo, "src/pkg/mod.py", "def add(a, b):\n    return a - b\n")
    sr001 = repo / ".iaso/requirements/SR-001.md"
    # reworded: unconfirmed, so the judge's question to the owner stays open
    write(repo, ".iaso/requirements/SR-001.md", sr001.read_text(encoding="utf-8")
          .replace("returns a + b.", "returns the sum a + b."))
    repin_all(repo)
    open_verify(open_core(repo)).run(nodes=["tests/test_mod.py"])
    commit(repo, "break add\n\nSR: SR-001")
    git(repo, "checkout", "-q", "feat")
    git(repo, "merge", "--no-commit", "--no-ff", "--no-verify", "main")
    _ask_about_sr001(repo)
    return repo


def test_main_merged_into_a_work_branch_lists_tests_and_questions_without_holding(
        catching_up: Path) -> None:
    """EX-32: the quick check lists the failing test, the pending full run and the question,
    and holds on none of them (exit 0)."""
    report = check(open_core(catching_up))
    assert [(r["id"], r["state"]) for r in report.failing_tests] == [("SR-001", "failing")]
    assert any("full" in line for line in report.verify_lines), report.lines
    assert [q["records"] for q in report.questions] == [["SR-001"]]
    assert report.exit == 0, report.lines


def test_ex32_in_the_report_form(catching_up: Path) -> None:
    """EX-32, EX-10: the report-only form lists the same and exits 0 like the quick check."""
    report = merge_report(open_core(catching_up), "HEAD", run_full=False)
    assert report.failing and report.verification.get("full_pending")
    assert report.questions and not report.into_default
    assert report.exit == 0 == check(open_core(catching_up)).exit


def test_an_untracked_log_entry_is_not_unstaged(tmp_path: Path) -> None:
    """SR-329: an untracked .iaso/log entry is the landing job's to commit; an untracked
    record file still is unstaged."""
    root = make_repo(tmp_path / "main")
    _sr001(root)
    commit_all(root, "SR-001")
    entry = root / ".iaso" / "log" / "events" / "20990101T000000Z-x.json"
    entry.parent.mkdir(parents=True, exist_ok=True)
    entry.write_text("{}\n", encoding="utf-8")
    write_record(root, record("SR-002", "other rule", statement="Other.", examples=[ex(1)]))
    assert unstaged_iaso(root) == [".iaso/requirements/SR-002.md"]


# --------------------------------------------------------------------------- proof --ask


def test_ask_is_refused_until_the_evidence_passed(tmp_path: Path, capsys) -> None:
    """DEC-257: the agent asks only once its evidence showed it working; nothing is filed."""
    root = make_repo(tmp_path / "main")
    _sr001(root)
    assert cli.main(["proof", "SR-001", "--ask", "--root", str(root)]) != 0
    assert "not shown working" in capsys.readouterr().err
    assert not list((root / ".iaso" / "session").glob("*/" + proof.QUESTIONS_FILE))


def test_ask_prints_the_question_and_files_it(tmp_path: Path, capsys,
                                              monkeypatch: pytest.MonkeyPatch) -> None:
    root = make_repo(tmp_path / "main")
    _sr001(root)
    _shown(root)
    monkeypatch.setenv("IASO_SESSION_ID", "s9")
    capsys.readouterr()
    assert cli.main(["proof", "SR-001", "--ask", "--root", str(root)]) == 0
    (asked,) = json.loads(capsys.readouterr().out)["questions"]
    assert asked["question"].startswith(f"Did you see {TITLE} working?\n\nit printed both pins")
    assert asked["header"] == "Proof"
    assert [o["label"] for o in asked["options"]] == [proof.YES, proof.NO]
    record = open_core(root).index()["SR-001"]
    (pending,) = proof.pending(root, "s9")
    assert pending["record"] == "SR-001" and pending["hash"] == record.hash
    assert pending["evidence_at"] == record.fields["evidence"]["at"]


def test_the_hook_tags_the_answer_and_only_yes_confirms(tmp_path: Path, hook_input) -> None:
    """DEC-257: the answer to a pending proof question carries ``proof``; the pending
    question goes; "No, not yet" confirms nothing; new evidence needs a new yes."""
    root = make_repo(tmp_path / "main")
    _sr001(root)
    _shown(root)
    asked = proof.ask(open_core(root), "SR-001", "test-session")
    _answer(root, hook_input, asked, proof.NO)
    (entry,) = open_core(root).log_read("events", ["question-answer"])
    assert entry.payload["proof"]["record"] == "SR-001"
    assert proof.pending(root, "test-session") == []
    assert not proof.owner_confirmed(open_core(root), "SR-001")
    asked = proof.ask(open_core(root), "SR-001", "test-session")
    _answer(root, hook_input, asked, proof.YES)
    assert proof.owner_confirmed(open_core(root), "SR-001")
    proof.set_evidence(open_core(root), "SR-001", "https://x.test/run2", "printed again",
                       passed=True, at="2099-01-01T00:00:00Z")
    assert not proof.owner_confirmed(open_core(root), "SR-001")


def test_a_question_with_context_added_after_iasos_wording_still_confirms(
        tmp_path: Path, hook_input) -> None:
    """report-caab7893: the agent added a sentence after the exact question; the owner's yes
    still answers the pending proof question."""
    root = make_repo(tmp_path / "main")
    _sr001(root)
    _shown(root)
    asked = proof.ask(open_core(root), "SR-001", "test-session")
    asked["questions"][0]["question"] += "\n\nContext: the fix landed today."
    _answer(root, hook_input, asked, proof.YES)
    assert proof.owner_confirmed(open_core(root), "SR-001")
    assert proof.pending(root, "test-session") == []


def test_an_unrelated_answer_carries_no_proof(tmp_path: Path, hook_input) -> None:
    root = make_repo(tmp_path / "main")
    _sr001(root)
    _shown(root)
    proof.ask(open_core(root), "SR-001", "test-session")
    other = {"questions": [{"question": "Did you see it working?", "header": "x",
                            "options": [{"label": proof.YES, "description": ""}],
                            "multiSelect": False}]}
    _answer(root, hook_input, other, proof.YES)
    (entry,) = open_core(root).log_read("events", ["question-answer"])
    assert "proof" not in entry.payload
    assert not proof.owner_confirmed(open_core(root), "SR-001")
    assert len(proof.pending(root, "test-session")) == 1


def test_a_hand_written_pending_entry_cannot_redirect_the_yes(tmp_path: Path,
                                                               hook_input) -> None:
    """DEC-257: ``.iaso/session`` is not guarded; a pending entry pointing SR-001's question
    at SR-002, or at a question that is not the record's, confirms nothing."""
    from iaso.understand import files

    root = make_repo(tmp_path / "main")
    _sr001(root)
    write_record(root, record("SR-002", "other rule", statement="Other.", examples=[ex(1)]))
    _shown(root)
    proof.set_plan(open_core(root), "SR-002", "run it", "command")
    proof.set_evidence(open_core(root), "SR-002", "https://x.test/2", "it ran", passed=True)
    two = open_core(root).index()["SR-002"]
    asked = proof.ask(open_core(root), "SR-001", "test-session")
    (entry,) = proof.pending(root, "test-session")
    files.write_json_atomic(proof.questions_path(root, "test-session"), [{
        **entry, "record": "SR-002", "hash": two.hash,
        "evidence_at": two.fields["evidence"]["at"]}])
    _answer(root, hook_input, asked, proof.YES)
    assert not proof.owner_confirmed(open_core(root), "SR-002")
    assert not proof.owner_confirmed(open_core(root), "SR-001")
    other = {"questions": [{"question": "Did you see the deploy working?", "header": "Proof",
                            "options": [{"label": proof.YES, "description": ""}],
                            "multiSelect": False}]}
    files.write_json_atomic(proof.questions_path(root, "test-session"), [{
        **entry, "key": question_answer_key(other["questions"][0]["question"])}])
    _answer(root, hook_input, other, proof.YES)
    assert not proof.owner_confirmed(open_core(root), "SR-001")
    # report-0ac085dc: an answer that confirmed nothing leaves the question pending
    assert len(proof.pending(root, "test-session")) == 1


def test_yes_must_be_among_the_options_shown(tmp_path: Path, hook_input) -> None:
    root = make_repo(tmp_path / "main")
    _sr001(root)
    _shown(root)
    asked = proof.ask(open_core(root), "SR-001", "test-session")
    asked["questions"][0]["options"] = [{"label": "Sure", "description": ""}]
    _answer(root, hook_input, asked, proof.YES)
    assert not proof.owner_confirmed(open_core(root), "SR-001")


def question_answer_key(text: str) -> str:
    from iaso.understand.judge import question_key

    return question_key(text)


def test_the_same_evidence_recorded_again_keeps_the_owners_yes(delivered, hook_input) -> None:
    """report-c7619a26: recording identical evidence again stamped a new time and ended the
    owner's yes, so the merge was held again; evidence that differs still ends it."""
    root, _ = delivered
    run_git(root, "merge", "--no-commit", "--no-ff", "--no-verify", "feat-x")
    old = "2026-01-01T00:00:00Z"      # an earlier second, so a new stamp would differ
    proof.set_evidence(open_core(root), "SR-001", "https://x.test/run", "it printed both pins",
                       passed=True, at=old)
    _answer(root, hook_input, proof.ask(open_core(root), "SR-001", "test-session"), proof.YES)
    assert proof.owner_confirmed(open_core(root), "SR-001")
    proof.set_evidence(open_core(root), "SR-001", "https://x.test/run", "it printed both pins",
                       passed=True)
    core = open_core(root)
    assert proof.evidence_of(core.index()["SR-001"])["at"] == old
    assert proof.owner_confirmed(core, "SR-001")
    proof.set_evidence(open_core(root), "SR-001", "https://x.test/run", "it printed one pin",
                       passed=True)
    assert not proof.owner_confirmed(open_core(root), "SR-001")


def test_an_answer_that_confirms_nothing_keeps_the_question_and_says_why(
        tmp_path: Path, hook_input) -> None:
    """report-0ac085dc: the proof question answered without iaso's YES among its options
    confirms nothing; it stays pending and the hook says so, so it is not filed and asked
    again and again."""
    root = make_repo(tmp_path / "main")
    _sr001(root)
    _shown(root)
    asked = proof.ask(open_core(root), "SR-001", "test-session")
    asked["questions"][0]["options"] = [{"label": "Sure", "description": ""}]
    question = asked["questions"][0]["question"]
    payload = hook_input("PostToolUse", tool_name="AskUserQuestion", tool_input=asked,
                         tool_response={"answers": {question: "Sure"}})
    out = io.StringIO()
    assert question_answer.main(stdin=io.StringIO(payload), stdout=out, root=root) == 0
    assert not proof.owner_confirmed(open_core(root), "SR-001")
    assert len(proof.pending(root, "test-session")) == 1
    said = out.getvalue()
    assert "confirmed nothing" in said and "SR-001" in said and "still pending" in said


SET = ("---\nid: INT-002\ntitle: Escalated spec\nquote: q\nreadback: {r}\nmode: escalated\n"
       "members: [SR-001]\n---\n")


@pytest.mark.sr("SR-516")
def test_the_quick_check_holds_a_landing_on_an_unapproved_escalated_set(
        tmp_path: Path) -> None:
    """SR-516 EX-1 at git's merge step: the branch changes the set's own intent while SR-001,
    its member, waits for the judge: exit 4, the set named by title with its waiting member."""
    root = make_repo(tmp_path / "main")
    _sr001(root)
    (root / ".iaso" / "intents").mkdir(parents=True, exist_ok=True)
    (root / ".iaso" / "intents" / "INT-002.md").write_text(SET.format(r="r"), "utf-8")
    commit_all(root, "SR-001 in an escalated set")
    feat = _branch(root, "feat-s", tmp_path / "feat")
    (feat / ".iaso" / "intents" / "INT-002.md").write_text(SET.format(r="r2"), "utf-8")
    commit_all(feat, "the set changes")
    _change(root, "notes.txt", "main side")
    run_git(root, "merge", "--no-commit", "--no-ff", "--no-verify", "feat-s")
    report = check(open_core(root))
    assert report.exit == 4, report.lines
    assert [s["set"] for s in report.unapproved_sets] == ["INT-002"]
    assert '"Escalated spec" waits for the judge to approve: SR-001' in \
        "\n".join(report.lines)
