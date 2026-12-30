"""SR-662: the coordinator lands a reviewed defect fix without asking the owner, and only that."""

from __future__ import annotations

from pathlib import Path

import pytest
from debug.flow import FINDS, Flow, commit, owner_asked
from debug.test_selffix import CASE, _git, fixes_add, iaso_repo  # noqa: F401

from iaso import casestate, coordinator, debug
from iaso.boundary import premerge

pytestmark = pytest.mark.sr("SR-662")
BRANCH = f"debug/{CASE}"
LEAD = "lead"


RUNS: set[str] = set()


def _full_run(flow: Flow) -> None:
    """The full test run of the fix's branch, as the coordinator does it in its work copy."""
    RUNS.add(_git(flow.repo, "rev-parse", BRANCH))


def _tests_of(core, *_args, **_kw) -> dict:
    """The recorded tests the merge check reads: this project is named iaso like the real one,
    so no pytest run can start in it. The rest of the merge check is the real one."""
    merging = _git(Path(core.root), "rev-parse", "MERGE_HEAD")
    return {"available": True, "full_pending": merging not in RUNS,
            "full_pending_reasons": ["no full run recorded"]}


@pytest.fixture
def flow(iaso_repo: Path, write_record, monkeypatch) -> Flow:  # noqa: F811
    """A case whose reviewed fix is ready, and the session the owner named coordinator."""
    monkeypatch.setattr(coordinator, "named", lambda root: LEAD)
    monkeypatch.setenv("IASO_SESSION_ID", LEAD)
    monkeypatch.setattr("iaso.merge._verification", _tests_of)
    write_record(iaso_repo, "---\nid: FEAT-001\ntitle: Sums\n---\n")
    _git(iaso_repo, "add", ".iaso/features")
    _git(iaso_repo, "commit", "-qm", "the feature")
    flow = Flow(iaso_repo, fixes_add, check=FINDS)
    assert flow.run().state == "fixed" and debug.state(flow.row) == casestate.READY
    _full_run(flow)
    return flow


def _land(repo: Path, case: str = CASE) -> int:
    return debug.run("debug", ["--root", str(repo), "land", case])


def _head(repo: Path) -> str:
    return _git(repo, "rev-parse", "HEAD").strip()


def _untouched(repo: Path, head: str) -> bool:
    """Main is where it was, with no merge left half done and nothing staged."""
    return _head(repo) == head and not (repo / ".git" / "MERGE_HEAD").exists() \
        and _git(repo, "diff", "--cached", "--name-only") == ""


def _on_branch(flow: Flow, path: str, text: str) -> None:
    (flow.wt / path).write_text(text, "utf-8")
    _git(flow.wt, "add", path)
    _git(flow.wt, "commit", "-q", "--no-verify", "-m", "a change after the review")


@pytest.mark.sr("SR-499")
def test_ex1_a_green_fix_lands_and_the_owner_is_asked_nothing(flow: Flow, capsys) -> None:
    repo = flow.repo
    assert _land(repo) == 0, capsys.readouterr().out
    assert "BUG" not in (repo / "src/iaso/calc.py").read_text("utf-8")
    assert _git(repo, "merge-base", "HEAD", BRANCH) == _git(repo, "rev-parse", BRANCH)
    assert debug.state(flow.row) == casestate.LANDED and flow.row["landed"]
    assert owner_asked(repo, LEAD) == []


def test_ex2_a_fix_that_rewords_a_requirement_does_not_land_and_is_one_question(
        flow: Flow, capsys) -> None:
    record = next((flow.wt / ".iaso/requirements").glob("SR-001*"))
    name = str(record.relative_to(flow.wt))
    said = "add returns the sum"
    _on_branch(flow, name, record.read_text("utf-8").replace(said, said + " or subtracts"))
    head = _head(flow.repo)
    assert _land(flow.repo) == 1 and _untouched(flow.repo, head)
    assert "would change SR-001" in capsys.readouterr().out
    (question,) = owner_asked(flow.repo, LEAD)
    assert "subtracts" in question and debug.state(flow.row) == casestate.OWNER


@pytest.mark.sr("SR-501")
def test_a_fix_that_drops_a_link_does_not_land_and_asks_nothing(flow: Flow, capsys) -> None:
    record = next((flow.wt / ".iaso/requirements").glob("SR-001*"))
    _on_branch(flow, str(record.relative_to(flow.wt)), record.read_text("utf-8").replace(
        "path: src/iaso/calc.py", "path: src/iaso/gone.py"))
    head = _head(flow.repo)
    assert _land(flow.repo) == 1 and _untouched(flow.repo, head)
    assert "SR-001's link to src/iaso/calc.py out" in capsys.readouterr().out
    assert "the link has to stay" in flow.row["held"] and owner_asked(flow.repo, LEAD) == []


@pytest.mark.sr("SR-499", "SR-501")
def test_ex3_a_held_merge_check_stops_the_landing_and_the_case_names_the_hold(
        flow: Flow, monkeypatch, capsys) -> None:
    head = _head(flow.repo)
    with monkeypatch.context() as patch:
        patch.setattr(premerge, "check", lambda core: premerge.PremergeReport(
            into="main", merging=BRANCH, untraced=("src/iaso/stray.py",), exit=1))
        assert _land(flow.repo) == 1 and _untouched(flow.repo, head)
    assert "src/iaso/stray.py" in capsys.readouterr().out
    (step,) = [c for c in debug.next_steps([flow.row])]
    assert step["state"] == casestate.READY and step["who"] == "the coordinator"
    assert "clear what holds" in step["next"] and "src/iaso/stray.py" in step["next"]
    assert _land(flow.repo) == 0                        # once cleared, the same command lands it


def test_ex3_a_check_that_did_not_run_is_not_a_green_one(flow: Flow, monkeypatch) -> None:
    head = _head(flow.repo)
    monkeypatch.setattr(premerge, "check", lambda core: premerge.PremergeReport(skipped="off"))
    assert _land(flow.repo) == 1 and _untouched(flow.repo, head) and "off" in flow.row["held"]


@pytest.mark.sr("SR-499", "SR-501")
def test_a_fix_whose_new_requirement_owes_its_proof_does_not_land(flow: Flow) -> None:
    """The proofs guard: tests green and reviewed, yet nobody saw the new behaviour working."""
    _on_branch(flow, ".iaso/requirements/SR-050.md",
               "---\nid: SR-050\ntitle: Sums are rounded\nstatement: a sum is rounded\n"
               "proof:\n  plan: add two prices and look at the total\n---\n")
    _full_run(flow)
    head = _head(flow.repo)
    assert _land(flow.repo) == 1 and _untouched(flow.repo, head)
    assert "Sums are rounded" in flow.row["held"] and "proof" in flow.row["held"]
    assert debug.state(flow.row) == casestate.READY


def test_ex3_a_fix_that_conflicts_with_main_leaves_main_as_it_was(flow: Flow) -> None:
    commit(flow.repo, "src/iaso/calc.py", "def add(a, b):\n    return b - a  # BUG\n", "main")
    head = _head(flow.repo)
    assert _land(flow.repo) == 1 and _untouched(flow.repo, head)
    assert "conflicts with main in src/iaso/calc.py" in flow.row["held"]


def test_code_changed_after_its_review_does_not_land(flow: Flow) -> None:
    _on_branch(flow, "src/iaso/calc.py", "def add(a, b):\n    return a + b + 0\n")
    head = _head(flow.repo)
    assert _land(flow.repo) == 1 and _untouched(flow.repo, head)
    assert "review" in flow.row["held"]


def test_main_merged_into_the_branch_keeps_its_review(flow: Flow) -> None:
    commit(flow.repo, "notes.txt", "main moved\n", "other work")
    _git(flow.wt, "merge", "-q", "--no-ff", "--no-verify", "-m", "main in", "main")
    assert _land(flow.repo) == 1 and "full test run" in flow.row["held"]
    assert "never ask for a waiver" in flow.row["held"] and owner_asked(flow.repo, LEAD) == []
    _full_run(flow)
    assert _land(flow.repo) == 0, flow.row["held"]


def test_ex4_an_intent_branch_is_not_covered(flow: Flow, capsys) -> None:
    repo = flow.repo
    _git(repo, "branch", "intent/other", BRANCH)
    debug._update(repo, [CASE], branch="intent/other")
    head = _head(repo)
    assert _land(repo) == 1 and _land(repo, "intent/other") == 1 and _untouched(repo, head)
    assert "only the fix of a debug case" in capsys.readouterr().out


def test_only_the_named_coordinator_lands(flow: Flow, monkeypatch, capsys) -> None:
    head = _head(flow.repo)
    monkeypatch.setenv("IASO_SESSION_ID", "another")
    assert _land(flow.repo) == 1 and _untouched(flow.repo, head)
    assert "coordinator" in capsys.readouterr().out


@pytest.mark.parametrize("how", ["--no-ff", "-sours"])     # with staged work, and with none
def test_another_sessions_merge_in_main_is_left_alone(flow: Flow, capsys, how: str) -> None:
    repo = flow.repo
    _git(repo, "checkout", "-q", "-b", "other")
    commit(repo, "other.txt", "x\n", "other work")
    _git(repo, "checkout", "-q", "main")
    _git(repo, "merge", "-q", how, "--no-commit", "other")
    assert _land(repo) == 1 and "busy" in capsys.readouterr().out
    assert (repo / ".git" / "MERGE_HEAD").exists()
    assert not flow.row.get("held")
