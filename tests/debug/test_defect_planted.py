"""SR-663: three planted defects go through the whole flow and each ends differently. Everything
but the agents, the judge and the test run is the real thing: the queue, the worker, git, the
coordinator's landing and the merge check. ``turn`` is what one message of the owner sets off."""

from __future__ import annotations

from pathlib import Path

import pytest
from debug.flow import FINDS, Flow
from debug.staged import diagnosis
from debug.test_defect_landing import _full_run, _land, _tests_of
from debug.test_defect_rounds import LIMIT, limit
from debug.test_selffix import CASE, Judge, _git, fixes_add, iaso_repo, no_real_models  # noqa: F401

from iaso import casestate, coordinator, debug, selfdebug
from iaso.api import open_core
from iaso.boundary import landing
from iaso.understand import issues, queue, worker
from iaso.understand.repin import Meaning

pytestmark = pytest.mark.sr("SR-663")
LEAD = "lead"


class Planted:
    """The planted defect of ``flow``, taken along by the session's own turns and its worker."""

    def __init__(self, repo: Path, monkeypatch: pytest.MonkeyPatch, *steps, **how) -> None:
        self.flow, self.repo, self.asked = Flow(repo, *steps, check=FINDS, **how), repo, []
        real, flow = selfdebug.fix, self.flow
        monkeypatch.setattr(selfdebug, "fix", lambda core, case, **kw: real(
            core, case, fixer=flow.fixer, checker=flow.check, diagnoser=flow.diagnoser,
            reviewer=flow.reviewer, runner=flow.runner, judge=Judge(Meaning(True, "same", 0.9)),
            **kw))
        debug._update(repo, [CASE], state="resolved")       # the helper's own case
        debug.hook_error(repo, "stop", "ValueError: the sum of two numbers is wrong (SR-001)")
        flow.case = next(c["id"] for c in debug.open_cases(repo))

    def turn(self) -> str:
        """One message of the owner, then what the background worker does; the case's state."""
        core = open_core(self.repo)
        queue.retry_failed(core, LEAD)
        self.asked += [t for k, t in landing.lines(self.repo, session=LEAD) if "Ask once" in t]
        worker.run_once(core, LEAD)
        return debug.state(self.flow.row)


@pytest.fixture
def plant(iaso_repo: Path, write_record, monkeypatch):  # noqa: F811
    monkeypatch.setenv("IASO_SESSION_ID", LEAD)
    monkeypatch.setattr(coordinator, "named", lambda root: LEAD)
    monkeypatch.setattr(worker, "start_detached", lambda *a, **k: None)     # ``turn`` runs it
    monkeypatch.setattr(issues, "fetch", lambda: [])
    monkeypatch.setattr("iaso.merge._verification", _tests_of)
    write_record(iaso_repo, "---\nid: FEAT-001\ntitle: Sums\n---\n")
    _git(iaso_repo, "add", ".iaso/features")
    _git(iaso_repo, "commit", "-qm", "the feature")
    return lambda *steps, **how: Planted(iaso_repo, monkeypatch, *steps, **how)


def test_ex1_a_fixable_defect_is_fixed_landed_and_confirmed_with_nothing_asked(
        plant, monkeypatch, capsys) -> None:
    planted = plant(fixes_add)
    repo, flow = planted.repo, planted.flow
    assert planted.turn() == casestate.READY
    branch = flow.row["branch"]
    monkeypatch.setattr("debug.test_defect_landing.BRANCH", branch)
    _full_run(flow)
    assert _land(repo, flow.case) == 0, capsys.readouterr().out
    assert "BUG" not in _git(repo, "show", "main:src/iaso/calc.py")
    assert debug.state(flow.row) == casestate.LANDED        # in main is not yet the end
    tried = len(flow.runner.calls)
    assert planted.turn() == casestate.CONFIRMED
    assert len(flow.runner.calls) == tried + 1              # what first failed ran again there
    assert flow.ran == ["check", "diagnosis", "fix", "review"]
    planted.turn()
    assert planted.asked == []


def test_ex2_a_defect_with_its_cause_elsewhere_names_it_and_waits_with_no_fixer(plant) -> None:
    planted = plant(fixes_add, diagnoses=[
        {**diagnosis("the total comes from a branch"), "verdict": "elsewhere",
         "waits_on": "intent/sums"}, diagnosis()])
    repo, flow = planted.repo, planted.flow
    _git(repo, "branch", "intent/sums")
    _git(repo, "worktree", "add", "-q", str(repo / ".iaso/wt/sums"), "intent/sums")
    sums = repo / ".iaso/wt/sums"
    (sums / "sums.txt").write_text("x", "utf-8")
    _git(sums, "add", "sums.txt")
    _git(sums, "commit", "-q", "--no-verify", "-m", "sums")
    assert planted.turn() == casestate.WAITING
    planted.turn()                                          # nothing runs while it waits
    assert flow.ran == ["check", "diagnosis"]
    (step,) = [s for s in debug.next_steps(debug.all_cases(repo)) if s["case"] == flow.case]
    assert "intent/sums" in step["next"]
    assert planted.asked == [] and not flow.row.get("branch")


def test_ex3_a_usage_limit_goes_on_by_itself_in_the_same_round(plant, monkeypatch) -> None:
    planted = plant(limit)
    flow = planted.flow
    assert planted.turn() == casestate.WAITING and LIMIT[:20] in flow.row["waiting"]
    planted.turn()                                          # the limit is not over: no new try
    assert flow.ran.count("fix") == 1
    flow.fixer.steps = [fixes_add]
    monkeypatch.setattr(queue, "due", lambda *a, **k: True)     # it is over
    assert planted.turn() == casestate.READY
    assert flow.trail == [("check", 0), ("diagnosis", 1), ("fix", 1), ("fix", 1), ("review", 1)]
    assert planted.asked == []
