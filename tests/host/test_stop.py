"""H7: the Stop hook: covering tests, the three triggers and the summary (spec 6.4, 6.5)."""

from __future__ import annotations

import io
import json
import subprocess
import time
from pathlib import Path

import pytest
from fakes import FakeVerify, agent_notes

from iaso.api import open_core
from iaso.config import DEFAULT_HOOK_BUDGET_MS
from iaso.contracts import FullPending, NodeEvidence
from iaso.hosts.claude_code import stop

pytestmark = pytest.mark.sr("SR-265")

NODE = "tests/test_a.py::test_a"
NODE2 = "tests/test_a.py::test_b"
SR1 = """---
id: SR-001
title: Adds numbers
feature: FEAT-001
statement: add returns the sum.
examples:
- id: EX-1
  given: 1 and 2
  when: add runs
  then: it returns 3
---
"""


def _git(root: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=root, check=True, capture_output=True)


@pytest.fixture
def project(repo: Path, write_record) -> Path:
    write_record(repo, SR1)
    (repo / "src").mkdir()
    (repo / "src" / "calc.py").write_text("def add(a, b):\n    return a + b\n", "utf-8")
    (repo / "docs").mkdir()
    (repo / "docs" / "notes.md").write_text("notes\n", "utf-8")
    (repo / "tests").mkdir(exist_ok=True)  # NODE and NODE2 exist, so their failures count
    (repo / "tests" / "test_a.py").write_text("def test_a(): pass\n\n\ndef test_b(): pass\n",
                                              "utf-8")
    from iaso.contracts import Target

    open_core(repo).add_link("SR-001", "implemented_by", Target(path="src/calc.py"))
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "setup")
    return repo


def start_turn(repo: Path, session: str = "s1", asked: dict | None = None) -> None:
    path = repo / ".iaso" / "session" / session / "turn.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"turn_start": time.time() - 0.5,
                                "prompt_digest": "sha256:" + "a" * 64,
                                "asked": asked or {}}), "utf-8")


def edit(repo: Path, rel: str, text: str, session: str = "s1") -> None:
    path = repo / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, "utf-8")
    touched = repo / ".iaso" / "session" / session / "touched.txt"
    with touched.open("a", encoding="utf-8") as handle:
        handle.write(rel + "\n")


def run_stop(repo: Path, hook_input, *, active: bool = False, session: str = "s1",
             verify=None, **kwargs) -> str:
    out = io.StringIO()
    payload = hook_input("Stop", session_id=session, stop_hook_active=active)
    assert stop.main(stdin=io.StringIO(payload), stdout=out, root=repo, verify=verify,
                     unjudged=kwargs.pop("unjudged", None), **kwargs) == 0
    return out.getvalue()


def _block(out: str) -> str | None:
    if not out.strip():
        return None
    data = json.loads(out)
    return data["reason"] if data.get("decision") == "block" else None


def _summary(out: str) -> str:
    return json.loads(out)["systemMessage"] if out.strip() else ""


def fresh(*nodes: str, state: str = "fresh-pass", **kw) -> dict[str, NodeEvidence]:
    return {n: NodeEvidence(n, state, **kw) for n in nodes}


def test_blocks_once_when_covering_tests_not_fresh(project: Path, hook_input) -> None:
    start_turn(project)
    edit(project, "src/calc.py", "def add(a, b):\n    return b + a\n")
    verify = FakeVerify(nodes=(NODE, NODE2), evidence_map=fresh(NODE))
    reason = _block(run_stop(project, hook_input, verify=verify))
    # the command names this turn's paths, so other uncommitted work cannot crowd the
    # turn's own covering tests out of the budget
    assert reason == ("iaso: run 'iaso tests run --paths src/calc.py' (covering tests of "
                      "this turn, budget 60 s), then finish your reply.")
    assert verify.select_calls == [("src/calc.py",)]


def test_as_a_hint_the_tests_line_names_the_command_and_no_reply_to_finish(
        project: Path, hook_input, monkeypatch) -> None:
    from iaso import levels

    hints = {}
    monkeypatch.setattr(levels, "stop", lambda name, *_, hint="", **__: hints.update(
        {name: hint}) or "")
    start_turn(project)
    edit(project, "src/calc.py", "def add(a, b):\n    return b + a\n")
    run_stop(project, hook_input, verify=FakeVerify(
        nodes=(NODE, NODE2), evidence_map=fresh(NODE)))
    assert hints["turn.tests"] == ("the covering tests of your last changes have not run: "
                                   "iaso tests run --paths src/calc.py")


def test_block_falls_back_to_changed_for_many_paths(project: Path, hook_input) -> None:
    start_turn(project)
    for i in range(9):
        edit(project, f"src/m{i}.py", f"X = {i}\n")
    verify = FakeVerify(nodes=(NODE,))
    reason = _block(run_stop(project, hook_input, verify=verify))
    assert reason.startswith("iaso: run 'iaso tests run --changed' (covering tests")


def test_block_quotes_paths_with_spaces(project: Path, hook_input) -> None:
    start_turn(project)
    edit(project, "src/my calc.py", "X = 1\n")
    verify = FakeVerify(nodes=(NODE,))
    reason = _block(run_stop(project, hook_input, verify=verify))
    assert "iaso tests run --paths \"src/my calc.py\"" in reason


def _status(repo: Path) -> dict:
    return json.loads((repo / ".iaso" / "session" / "status.json").read_text("utf-8"))


def test_no_block_when_stop_hook_active(project: Path, hook_input) -> None:
    start_turn(project)
    edit(project, "src/calc.py", "def add(a, b):\n    return b + a\n")
    verify = FakeVerify(nodes=(NODE,))
    out = run_stop(project, hook_input, verify=verify, active=True)
    assert _block(out) is None
    assert _summary(out) == ""                      # nothing needs the owner: no text at all
    assert _status(project)["tests"] != "regression"


def test_the_status_card_is_the_status_lines_not_the_owners_text(project: Path,
                                                                  hook_input) -> None:
    """Slice 3 (SR-012, sp7-realign-sp8 C7): the status card and the summary lines left the
    owner's text; the status line shows them from status.json."""
    start_turn(project)
    edit(project, "src/calc.py", "def add(a, b):\n    return b + a\n")
    verify = FakeVerify(nodes=(NODE, NODE2), deferred=("tests/test_z.py::test_z",),
                        evidence_map={**fresh(NODE), **fresh(NODE2, state="fresh-fail")},
                        pending=FullPending(True, ("tests/conftest.py changed",)))
    for card in ("full", "compact"):
        (project / ".iaso" / "config.yaml").write_text(f"present:\n  card: {card}\n", "utf-8")
        start_turn(project)
        edit(project, "src/calc.py", "def add(a, b):\n    return a + b\n")
        assert _summary(run_stop(project, hook_input, verify=verify)) == ""
        status = _status(project)
        assert status["deferred"] == 1 and status["full_pending"] is True
        assert status["full_pending_reasons"] == ["tests/conftest.py changed"]


def test_a_stale_link_is_counted_in_the_status_line(project: Path, hook_input) -> None:
    start_turn(project)
    edit(project, "src/calc.py", "def add(a, b):\n    return a - b\n")
    summary = _summary(run_stop(project, hook_input, verify=FakeVerify()))
    assert "stale:" not in summary and "iaso: touched" not in summary
    from iaso.understand.summary import after_stop

    after_stop(open_core(project), "s1")   # SR-375: the worker refreshes the record-wide counts
    assert _status(project)["stale_links"] == 1


def _stated(repo: Path) -> dict[str, bool]:
    data = json.loads((repo / ".iaso" / "session" / "stated.json").read_text("utf-8"))
    return {r["id"]: r["shown"] for r in data["records"]}


def test_a_blocked_stop_shows_the_owner_nothing(project: Path, hook_input) -> None:
    start_turn(project)
    edit(project, ".iaso/requirements/SR-002.md", SR1.replace("SR-001", "SR-002"))
    edit(project, "src/calc.py", "def add(a, b):\n    return b + a\n")
    assert _block(run_stop(project, hook_input, verify=FakeVerify(nodes=(NODE,)))) is not None
    assert _stated(project) == {"SR-002": False}


def test_regression_blocks_with_owner_instruction(project: Path, hook_input) -> None:
    start_turn(project)
    edit(project, "src/calc.py", "def add(a, b):\n    return a * b\n")
    verify = FakeVerify(nodes=(NODE,), evidence_map=fresh(
        NODE, state="fresh-fail", regression=True, last_run="run-2"))
    reason = _block(run_stop(project, hook_input, verify=verify))
    assert reason == (f"iaso: regression: {NODE} passed in an earlier run and now fails "
                      "(last run run-2). Tell the owner, with a read-back, and ask how to "
                      "proceed.")
    # asked once per failing run: the next stop does not block again
    start_turn(project, asked=json.loads((project / ".iaso" / "session" / "s1" /
                                          "turn.json").read_text("utf-8"))["asked"])
    out = run_stop(project, hook_input, verify=verify)
    assert _block(out) is None
    assert _summary(out) == ""      # SR-373: no confirmed behaviour regressed, no owner line


@pytest.mark.sr("SR-254")
def test_edited_test_regression_still_blocks(project: Path, hook_input) -> None:
    start_turn(project)
    edit(project, "tests/test_a.py", "def test_a():\n    assert False\n")
    verify = FakeVerify(nodes=(NODE,), evidence_map=fresh(
        NODE, state="fresh-fail", regression=True, test_changed_since_pass=True,
        last_run="run-3"))
    reason = _block(run_stop(project, hook_input, verify=verify))
    assert reason is not None
    assert "now fails (test source changed since the pass)" in reason


@pytest.mark.sr("SR-254")
def test_new_red_test_never_asks(project: Path, hook_input) -> None:
    start_turn(project)
    edit(project, "tests/test_new.py", "def test_new():\n    assert False\n")
    node = "tests/test_new.py::test_new"
    verify = FakeVerify(nodes=(node,), evidence_map=fresh(node, state="fresh-fail"))
    out = run_stop(project, hook_input, verify=verify)
    assert _block(out) is None
    assert _summary(out) == ""                       # no card: a new red test asks nothing
    status = _status(project)                        # the status line: not yet passing
    assert status["regressions"] == [] and status["failing"] == [node]
    assert status["tests"] == "failing"


def test_doc_only_turn_prints_at_most_one_line(project: Path, hook_input) -> None:
    start_turn(project)
    edit(project, "docs/notes.md", "more notes\n")
    verify = FakeVerify(nodes=(NODE,))
    out = run_stop(project, hook_input, verify=verify)
    assert _block(out) is None
    assert len(_summary(out).splitlines()) <= 2  # the status card and one line


def test_writes_stated_set(project: Path, hook_input) -> None:
    start_turn(project)
    text = SR1.replace("SR-001", "SR-002").replace("Adds numbers", "Subtracts")
    edit(project, ".iaso/requirements/SR-002.md", text)
    edit(project, "src/calc.py", "def add(a, b):\n    return b + a\n")
    run_stop(project, hook_input, verify=FakeVerify(), active=True)
    stated = json.loads((project / ".iaso" / "session" / "stated.json").read_text("utf-8"))
    index = open_core(project).index()
    assert stated["records"] == [{"id": "SR-002", "hash": index["SR-002"].hash,
                                  "shown": False}]    # no card draws it any more
    assert stated["session"] == "s1" and stated["reply_after_prompt"] == "sha256:" + "a" * 64


def test_no_change_turn_prints_nothing(project: Path, hook_input) -> None:
    start_turn(project)
    verify = FakeVerify(nodes=(NODE,))
    assert run_stop(project, hook_input, verify=verify) == ""
    assert verify.select_calls == []


def test_old_uncommitted_changes_are_not_this_turn(project: Path, hook_input) -> None:
    (project / "src" / "calc.py").write_text("def add(a, b):\n    return 0\n", "utf-8")
    time.sleep(0.05)
    path = project / ".iaso" / "session" / "s1" / "turn.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"turn_start": time.time() + 1, "asked": {}}), "utf-8")
    assert run_stop(project, hook_input, verify=FakeVerify(nodes=(NODE,))) == ""


def test_git_status_changes_count_without_touched(project: Path, hook_input) -> None:
    start_turn(project)
    (project / "src" / "calc.py").write_text("def add(a, b):\n    return b + a\n", "utf-8")
    verify = FakeVerify(nodes=(NODE,), evidence_map=fresh(NODE))
    run_stop(project, hook_input, verify=verify)
    assert verify.select_calls == [("src/calc.py",)]


def test_another_sessions_staged_merge_is_not_this_turn(project: Path, hook_input) -> None:
    """report-33b8b875: a trial merge staged in the shared checkout by another session is
    not this session's work; only unstaged/untracked paths fall back to git status."""
    import subprocess
    start_turn(project)
    (project / "src" / "calc.py").write_text("def add(a, b):\n    return b + a\n", "utf-8")
    subprocess.run(["git", "add", "src/calc.py"], cwd=project, check=True)
    verify = FakeVerify(nodes=(NODE,), evidence_map=fresh(NODE))
    run_stop(project, hook_input, verify=verify)
    assert verify.select_calls == []


def test_verify_unavailable_degrades(project: Path, hook_input) -> None:
    start_turn(project)
    edit(project, "src/calc.py", "def add(a, b):\n    return b + a\n")
    out = run_stop(project, hook_input, verify=None)
    assert _block(out) is None
    assert _summary(out) == ""
    assert _status(project)["tests"] == "unknown"


def test_writes_status_snapshot(project: Path, hook_input) -> None:
    start_turn(project)
    edit(project, "src/calc.py", "def add(a, b):\n    return b + a\n")
    verify = FakeVerify(nodes=(NODE,), evidence_map=fresh(
        NODE, state="fresh-fail", regression=True, last_run="r"))
    run_stop(project, hook_input, verify=verify)
    data = json.loads((project / ".iaso" / "session" / "status.json").read_text("utf-8"))
    assert data["tests"] == "regression" and data["ask"] == 1


PAST_STOP_BUDGET_S = DEFAULT_HOOK_BUDGET_MS["stop"] / 1000 + 5.0   # SR-181, SR-310


class _Clock:
    """A ``time`` stand-in for the hook deadline: frozen until a step advances it."""

    def __init__(self) -> None:
        self.now = 1000.0

    def monotonic(self) -> float:
        return self.now

    def __getattr__(self, name: str):
        return getattr(time, name)


@pytest.fixture
def clock(monkeypatch) -> _Clock:
    from iaso.hosts.claude_code import hookio

    fake = _Clock()
    monkeypatch.setattr(hookio, "time", fake)
    return fake


class _SlowVerify(FakeVerify):
    """Covering selection that finishes after the stop hook's soft budget has passed."""

    clock: _Clock | None = None

    def select(self, changed, *, budget_s=None):
        result = super().select(changed, budget_s=budget_s)
        assert self.clock is not None
        self.clock.now += PAST_STOP_BUDGET_S
        return result


def test_results_finished_past_the_budget_are_used(project: Path, hook_input,
                                                   clock: _Clock) -> None:
    start_turn(project)
    edit(project, "src/calc.py", "def add(a, b):\n    return int(a) + int(b)\n")
    edit(project, ".iaso/requirements/SR-001.md",
         SR1.replace("add returns the sum.", "add returns the integer sum."))
    verify = _SlowVerify(nodes=(NODE, NODE2), evidence_map=fresh(
        NODE2, state="fresh-fail", regression=True, last_run="r9"))
    verify.clock = clock
    reason = _block(run_stop(project, hook_input, verify=verify))
    assert reason is not None
    assert f"iaso: regression: {NODE2}" in reason   # SR-373: the one next action
    assert "iaso tests run" not in reason
    stated = json.loads((project / ".iaso" / "session" / "stated.json").read_text("utf-8"))
    assert "SR-001" in {r["id"] for r in stated["records"]}
    status = json.loads((project / ".iaso" / "session" / "status.json").read_text("utf-8"))
    assert status["tests"] == "regression"
    log = project / ".iaso" / "session" / "errors.log"
    assert not log.exists() or "budget exceeded" not in log.read_text("utf-8")


class _SlowCore:
    """A CoreAPI whose record states finish after the soft budget has passed."""

    def __init__(self, core, clock: _Clock) -> None:
        self._core, self._clock = core, clock

    def status(self, *args, **kwargs):
        result = self._core.status(*args, **kwargs)
        self._clock.now += PAST_STOP_BUDGET_S
        return result

    def __getattr__(self, name: str):
        return getattr(self._core, name)


def test_a_step_starting_past_the_budget_is_skipped_and_reported(
        project: Path, hook_input, clock: _Clock, monkeypatch) -> None:
    import iaso.api

    real_open = iaso.api.open_core
    monkeypatch.setattr(iaso.api, "open_core", lambda root: _SlowCore(real_open(root), clock))
    start_turn(project)
    edit(project, "src/calc.py", "def add(a, b):\n    return int(a) + int(b)\n")
    verify = FakeVerify(nodes=(NODE,))
    out = run_stop(project, hook_input, verify=verify)
    assert verify.select_calls == []  # the covering-tests step would start past the deadline
    reason = _block(out)
    assert reason is not None and "iaso tests run --paths src/calc.py" in reason
    assert "iaso: check skipped (budget): covering tests" in agent_notes(project)
    status = json.loads((project / ".iaso" / "session" / "status.json").read_text("utf-8"))
    assert status["skipped"] == "covering tests"
    # the next turn: the cut selection still asks the agent for the
    # covering tests of the turn's code change (R5), then the summary names the skip
    start_turn(project, asked=json.loads(
        (project / ".iaso" / "session" / "s1" / "turn.json").read_text("utf-8"))["asked"])
    edit(project, "src/calc.py", "def add(a, b):\n    return int(b) + int(a)\n")
    reason = _block(run_stop(project, hook_input, verify=verify))
    assert reason is not None and "iaso tests run --paths src/calc.py" in reason
    summary = _summary(run_stop(project, hook_input, verify=verify, active=True))
    assert _status(project)["skipped"] == "covering tests"     # the status line names it
    assert "check skipped" not in summary


class _CutVerify(FakeVerify):
    """Covering selection cut by the budget while it runs (a loaded machine)."""

    def select(self, changed, *, budget_s=None):
        from iaso.hosts.claude_code.hookio import BudgetExceeded

        raise BudgetExceeded("covering tests")


def test_skipped_covering_tests_are_named_in_the_status_line(project: Path, hook_input,
                                                             clock: _Clock,
                                                             monkeypatch) -> None:
    import iaso.api

    real_open = iaso.api.open_core
    monkeypatch.setattr(iaso.api, "open_core", lambda root: _SlowCore(real_open(root), clock))
    start_turn(project)
    edit(project, "src/calc.py", "def add(a, b):\n    return int(a) + int(b)\n")
    out = run_stop(project, hook_input, active=True, verify=FakeVerify(nodes=(NODE,)))
    assert "questions: none" not in _summary(out)
    assert _status(project)["skipped"] == "covering tests"


def test_a_slow_git_status_is_reported_not_read_as_no_changes(project: Path, hook_input,
                                                              monkeypatch) -> None:
    """Under load `git status` can outlast its timeout: the stop hook says the change check
    was skipped instead of printing nothing, which would read as a turn without changes."""
    start_turn(project)
    # an edit made through a shell command: no touched list, only git sees it
    (project / "src" / "calc.py").write_text("def add(a, b):\n    return a - -b\n", "utf-8")

    def slow_run(*args, **kwargs):
        raise subprocess.TimeoutExpired(cmd="git status", timeout=kwargs.get("timeout", 0))

    monkeypatch.setattr(stop.subprocess, "run", slow_run)
    summary = _summary(run_stop(project, hook_input, verify=FakeVerify()))
    assert summary == ""                                 # cards only: the status line says it
    assert _status(project)["skipped"] == "change detection (git status)"


def test_git_status_gets_most_of_the_remaining_budget() -> None:
    assert stop.GIT_TIMEOUT_S >= 1.0


# -- untraced changes: work no requirement owns (spec 6.4, R1) -------------------------


def _note(repo: Path, session: str = "s1") -> dict | None:
    path = repo / ".iaso" / "session" / session / "untraced.json"
    return json.loads(path.read_text("utf-8")) if path.is_file() else None


@pytest.mark.sr("SR-200")
def test_untraced_change_is_queued_for_the_agent(project: Path, hook_input) -> None:
    """SR-012 (cards only) leaves no summary line to name it to the owner in: the agent is
    told at the next prompt (SR-026 EX-1's "the summary names it" no longer holds)."""
    start_turn(project)
    edit(project, "src/mul.py", "def mul(a, b):\n    return a * b\n")
    out = run_stop(project, hook_input, verify=FakeVerify())
    assert _block(out) is None  # non-blocking (R1)
    assert "untraced" not in _summary(out)
    assert _note(project)["paths"] == ["src/mul.py"]


@pytest.mark.sr("SR-200")
def test_untraced_change_waits_behind_the_covering_tests(project: Path, hook_input) -> None:
    """SR-373: one next action: the covering tests now, the untraced note at the next prompt."""
    start_turn(project)
    edit(project, "src/mul.py", "def mul(a, b):\n    return a * b\n")
    reason = _block(run_stop(project, hook_input, verify=FakeVerify(nodes=(NODE,))))
    assert reason.splitlines() == [
        "iaso: run 'iaso tests run --paths src/mul.py' (covering tests of this turn, "
        "budget 60 s), then finish your reply."]
    assert _note(project)["paths"] == ["src/mul.py"]


@pytest.mark.sr("SR-200")
def test_linked_change_is_not_untraced(project: Path, hook_input) -> None:
    start_turn(project)
    edit(project, "src/calc.py", "def add(a, b):\n    return b + a\n")
    out = run_stop(project, hook_input, verify=FakeVerify())
    assert "untraced" not in _summary(out)
    assert _note(project) is None


@pytest.mark.sr("SR-200")
def test_flat_layout_and_root_files_are_untraced_at_the_stop(project: Path,
                                                              hook_input) -> None:
    """No source_dirs configured: a flat package module and a root script are named."""
    start_turn(project)
    edit(project, "mypkg/power.py", "def power(a):\n    return a ** 2\n")
    edit(project, "tool.py", "print('tool')\n")
    out = run_stop(project, hook_input, verify=FakeVerify())
    assert _block(out) is None
    assert _note(project)["paths"] == ["mypkg/power.py", "tool.py"]


# -- SR-173 EX-2: the agent's warnings reach it as text, panel or not -------------------------


@pytest.mark.sr("SR-266")
def test_warnings_are_queued_for_the_agent_and_the_owner_text_stays_cards(
        project: Path, hook_input, monkeypatch) -> None:
    from iaso.awareness import turn as awareness
    from iaso.present.delta import Line

    warning = "iaso: SR-001 'Adds numbers' is also being changed on branch feat-x"
    monkeypatch.setattr(awareness, "at_stop", lambda *a, **k: [Line(warning)])
    start_turn(project)
    edit(project, "src/mul.py", "def mul(a, b):\n    return a * b\n")
    out = run_stop(project, hook_input, verify=FakeVerify())
    assert _block(out) is None and "feat-x" not in _summary(out)
    assert _note(project)["paths"] == ["src/mul.py"]          # untraced, queued
    notes = project / ".iaso" / "session" / "s1" / "agent_notes.json"
    assert json.loads(notes.read_text("utf-8")) == [warning]   # the warning, queued


@pytest.mark.sr("SR-706")
def test_the_landing_jobs_files_are_no_sessions_turn(repo: Path, tmp_path: Path) -> None:
    from iaso.background import landing_job
    from iaso.hosts.claude_code.stop import GitStatusJob, changed_paths

    (repo / "built.txt").write_text("by the landing\n", encoding="utf-8")
    touched = tmp_path / "touched.txt"
    touched.write_text("mine.txt\n", encoding="utf-8")
    with landing_job(repo):
        job = GitStatusJob(repo)
        assert changed_paths(repo, touched, 1.0) == ["mine.txt"]
        job.wait()
    assert changed_paths(repo, touched, 1.0, job=job) == ["mine.txt"]
    assert changed_paths(repo, touched, 1.0) == ["mine.txt", "built.txt"]
    mark = repo / ".iaso" / "cache" / "landing.pid"     # a job killed before it could tidy up
    mark.write_text("999999999", encoding="utf-8")
    assert "built.txt" in changed_paths(repo, touched, 1.0)


@pytest.mark.sr("SR-706")
def test_a_message_from_another_session_that_wakes_this_one_starts_its_own_files(
        repo: Path, hook_input) -> None:
    """One that arrives while the session works leaves what it wrote in its turn."""
    from types import SimpleNamespace

    from iaso.hosts.claude_code import prompt, stop

    folder = repo / ".iaso" / "session"
    ctx = SimpleNamespace(session_dir=folder, session_id="s1", extra={}, root=repo)
    turn = folder / "s1" / "turn.json"
    prompt.log_prompt(ctx, "build it", "owner")
    prompt.log_prompt(ctx, "a word from another session", "peer")
    assert "files_since" not in json.loads(turn.read_text("utf-8"))
    out = io.StringIO()
    assert stop.main(stdin=io.StringIO(hook_input("Stop", session_id="s1")), stdout=out,
                     root=repo) == 0
    before = json.loads(turn.read_text("utf-8"))
    prompt.log_prompt(ctx, "a word from another session", "peer")
    after = json.loads(turn.read_text("utf-8"))
    assert after.pop("files_since") > before["turn_start"]
    assert before.pop("ended") and after == before      # still the owner's turn in all else
