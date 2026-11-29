"""report-251bc353 (owner 2026-11-24, DEC-518): the landing's proof question. (1) Only a
requirement that is new or reworded on the branch owes a proof; changed code or tests under
words that stand owe none (the tests verify it). (2) The question shows the proof
itself (where to watch it, or what the run printed) or is not asked, and an evaluator's "not
verified" is not turned into an owner yes/no by hand-recorded passing evidence. (3) An
evaluator run leaves no host session folder, and a finished case's work copy goes once its
attempt is committed on its branch."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest
from merge_helpers import commit, git, project, repin_all, reword, write

from iaso import approvals
from iaso.api import open_core
from iaso.boundary import merge_report
from iaso.capture import proof
from iaso.capture.records import CaptureError
from iaso.contracts import Target

pytestmark = pytest.mark.sr("SR-260")



def _feat(repo: Path) -> None:
    project(repo)
    approvals.approve(open_core(repo), ["SR-001", "SR-002", "INT-001"])
    commit(repo, "project")
    git(repo, "checkout", "-q", "-b", "feat")


def _owed(repo: Path) -> list[str]:
    return [p["id"] for p in merge_report(open_core(repo), "main", run_full=False).proofs]


def test_only_a_new_or_reworded_requirement_owes_a_proof(repo: Path) -> None:
    _feat(repo)
    # changed code under a requirement whose words stand: its tests verify it, no proof owed
    write(repo, "src/pkg/mod.py", "def add(a, b):\n    return b + a + 0\n")
    repin_all(repo)
    commit(repo, "really change add\n\nSR: SR-001")
    assert _owed(repo) == []
    # its words changed: the intent changed, and the proof exercises it
    reword(repo)
    repin_all(repo)
    commit(repo, "reword SR-001\n\nSR: SR-001")
    assert _owed(repo) == ["SR-001"]


def _repo_with_proof(repo: Path, where: str) -> None:
    project(repo)
    write(repo, "proof/run.txt", "$ iaso show SR-001\nSR-001 add returns the sum: 3\n")
    core = open_core(repo)
    proof.set_plan(core, "SR-001", "run iaso show SR-001", "command")
    proof.set_evidence(open_core(repo), "SR-001", where, "it printed the sum", passed=True)


def test_the_question_shows_what_the_run_printed(repo: Path) -> None:
    _repo_with_proof(repo, "proof/run.txt")
    asked = proof.ask(open_core(repo), "SR-001", "s1")["questions"][0]["question"]
    assert "SR-001 add returns the sum: 3" in asked and "What it printed" in asked


@pytest.mark.parametrize("where", ["src/pkg/mod.py", "tests/test_mod.py"])
def test_no_question_when_the_evidence_is_the_requirements_own_text(repo: Path,
                                                                    where: str) -> None:
    _repo_with_proof(repo, where)
    with pytest.raises(CaptureError, match="nothing to look at"):
        proof.ask(open_core(repo), "SR-001", "s1")
    assert proof.pending(repo, "s1") == []


def test_an_evaluator_no_is_not_turned_into_an_owner_question(repo: Path) -> None:
    project(repo)
    write(repo, "proof/run.txt", "it failed\n")
    core = open_core(repo)
    proof.set_plan(core, "SR-001", "run it", "command")
    proof.record_verdict(open_core(repo), "SR-001", "not verified", "it failed", "proof/run.txt")
    with pytest.raises(CaptureError, match="evaluator said not verified"):
        proof.set_evidence(open_core(repo), "SR-001", "proof/run.txt", "tests pass", passed=True)
    with pytest.raises(CaptureError, match="evaluator said not verified"):
        proof.ask(open_core(repo), "SR-001", "s1")
    assert [r["why"] for r in proof.unconfirmed_proofs(open_core(repo), ["SR-001"])] == [
        "not shown working"]
    # another evaluator run opens it again
    proof.record_verdict(open_core(repo), "SR-001", "verified", "it works", "proof/run.txt")
    assert proof.unconfirmed_proofs(open_core(repo), ["SR-001"]) == []


def test_an_evaluator_run_leaves_no_host_session_folder(repo: Path, tmp_path: Path,
                                                         monkeypatch: pytest.MonkeyPatch) -> None:
    from iaso.evaluate import proofcheck
    from iaso.understand.recover import project_dir_name

    project(repo)
    commit(repo, "project")
    sessions = tmp_path / "projects"
    sessions.mkdir()
    monkeypatch.setenv("IASO_TRANSCRIPTS_DIR", str(sessions))
    seen: list[Path] = []

    def claude(binary, workspace, message, **kw):
        seen.append(Path(workspace))
        (sessions / project_dir_name(workspace)).mkdir()
        (Path(workspace) / "verdict.json").write_text(
            json.dumps({"verdict": "verified", "summary": "seen"}), encoding="utf-8")
        return {}

    other = sessions / "-home-someone-else"
    other.mkdir()
    v = proofcheck.evaluate(repo, "SR-001", "check it", claude=claude, binary="claude")
    assert v.verdict == "verified"
    assert not seen[0].exists()
    assert [p.name for p in sessions.iterdir()] == [other.name]


def test_a_finished_case_copy_is_removed_once_its_branch_keeps_it(
        repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from iaso import selfdebug
    from iaso.paths import state_dir
    from iaso.understand.recover import project_dir_name

    sessions = tmp_path / "projects"
    sessions.mkdir()
    monkeypatch.setenv("IASO_TRANSCRIPTS_DIR", str(sessions))
    project(repo)
    commit(repo, "project")
    wt = state_dir(repo) / "wt" / "debug-x"
    git(repo, "worktree", "add", "-q", "-b", "debug/x", str(wt))
    write(wt, "src/pkg/mod.py", "def add(a, b):\n    return a + b  # fixed\n")
    assert not selfdebug.drop_copy(repo, wt, "debug/x")     # uncommitted: kept
    assert wt.is_dir()
    git(wt, "add", "-A")
    git(wt, "commit", "-q", "-m", "fix")
    (sessions / project_dir_name(wt)).mkdir()      # the fixer's host session folder
    assert selfdebug.drop_copy(repo, wt, "debug/x")
    assert not wt.exists() and list(sessions.iterdir()) == []
    assert "fixed" in git(repo, "show", "debug/x:src/pkg/mod.py")
    # the evaluator's check of the fix still sees the branch, on a copy made for it alone
    from iaso.evaluate import proofcheck

    trees: list[Path] = []

    def run(tree, name, text, **kw):
        trees.append(Path(tree))
        assert "fixed" in (Path(tree) / "src/pkg/mod.py").read_text(encoding="utf-8")
        return proofcheck.Verdict(name, "verified", "gone", Path())

    assert proofcheck.check_fix(repo, {"id": "x", "detail": "d"}, "debug/x", run=run) == ""
    assert not trees[0].exists()
    listed = subprocess.run(["git", "worktree", "list"], cwd=repo, capture_output=True,
                            text=True).stdout
    assert str(trees[0]) not in listed


def _decide(repo: Path) -> None:
    write(repo, ".iaso/decisions/DEC-001.md", "---\nid: DEC-001\ntitle: Sum?\nquestion: Sum?\n"
          "chosen: Say sum\nalternatives:\n- Say total\n---\n")
    open_core(repo).add_link("DEC-001", "decides", Target(record="SR-001"))


@pytest.mark.parametrize("decided, verdict, owed", [
    (True, (True, 0.97), []),
    (True, (True, 0.5), ["SR-001"]),        # unsure
    (True, (False, 0.97), ["SR-001"]),
    (True, (None, 0.0), ["SR-001"]),        # no usable answer
    (True, None, ["SR-001"]),               # the judge crashes
    (False, (True, 0.99), ["SR-001"]),      # no decision made it: nothing to be aligned with
])
def test_only_a_reword_surely_aligned_with_a_decision_owes_no_proof(
        repo: Path, monkeypatch: pytest.MonkeyPatch, decided: bool,
        verdict: tuple[bool | None, float] | None, owed: list[str]) -> None:
    """DEC-628: only a change of behaviour owes an evaluator run; any doubt owes it. The judge
    is asked its own question, with the deciding decisions, not the repin one."""
    from iaso.understand import repin

    asked: list[tuple[str, str]] = []

    class Dispatcher:
        def run(self, job, *, system, user, schema, on_step):
            asked.append((system, user))
            if verdict is None:
                raise RuntimeError("boom")
            if verdict[0] is None:
                return {}
            return {"verdict": "unchanged" if verdict[0] else "changed",
                    "reason": "stub", "confidence": verdict[1]}

    monkeypatch.setattr(repin, "open_judge", lambda core: repin.ModelMeaningJudge(Dispatcher()))
    _feat(repo)
    if decided:
        _decide(repo)
    reword(repo)
    repin_all(repo)
    commit(repo, "reword SR-001\n\nSR: SR-001")
    asked.clear()
    assert _owed(repo) == owed
    mine = [(s, u) for s, u in asked if "decisions" in u and "beyond" in s]
    if decided:
        assert mine and "DEC-001: Sum? Chosen: Say sum" in mine[0][1]
        assert "Adding behaviour" in mine[0][0]
    else:
        assert not mine
