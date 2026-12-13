"""Landing a passing branch from its worktree is not a dead end (report-bfc940e8): the owner's
waiver counts where the merge is checked, the hold says why no recorded run counted and names
commands that run from a terminal, and a project without a .venv is tested with its own
Python when iaso's has no pytest."""

from __future__ import annotations

import io
import shutil
import sys
from pathlib import Path

import pytest
from merge_helpers import git, project, write

from iaso import launcher
from iaso.api import open_core
from iaso.boundary.premerge import check
from iaso.verify import open_verify
from iaso.verify.policy import WAIVE, ask_waiver, merged_digests, waive

pytestmark = pytest.mark.sr("SR-254")

BUMP = 'version = "0.2.0"\n'
PENDING = "full test suite is pending"


def commit(root: Path, message: str) -> str:
    """A commit without the log: a worktree's own log stays in its checkout, as in a landing."""
    git(root, "add", "-A", "--", ".", ":!.iaso/log")
    git(root, "commit", "-q", "-m", message)
    return git(root, "rev-parse", "HEAD").strip()


@pytest.fixture
def landing(repo: Path, tmp_path: Path) -> tuple[Path, Path, str]:
    """main with a full run recorded, and a worktree whose branch bumped pyproject.toml and
    recorded no full run of its own."""
    project(repo)
    before = commit(repo, "project")
    open_verify(open_core(repo)).run(full=True)
    from iaso import log

    log.commit_written(repo)   # main's own pending log commit lands before the branch, as in use
    before = git(repo, "rev-parse", "HEAD").strip()
    wt = tmp_path / "wt"
    git(repo, "worktree", "add", "-q", "-b", "fix", str(wt))
    write(wt, "pyproject.toml", BUMP + (wt / "pyproject.toml").read_text(encoding="utf-8"))
    commit(wt, "bump")
    return repo, wt, before


def _which_without(missing: str):
    real = shutil.which
    return lambda name, *a, **k: None if name == missing else real(name, *a, **k)


def _plugin_without_iaso_on_path(home: Path, tmp_path: Path, monkeypatch) -> None:
    """The plugin's case: the launcher sits in IASO_HOME/bin and ``iaso`` is not on PATH."""
    (home / "bin").mkdir(parents=True)
    (home / "bin" / "iaso").write_text("#!/bin/sh\n", encoding="utf-8")
    monkeypatch.setenv("IASO_HOME", str(home))
    monkeypatch.setenv("IASO_PLUGIN_ROOT", str(tmp_path / "plugin"))
    monkeypatch.setattr(shutil, "which", _which_without("iaso"))


def _fast_forward(repo: Path, before: str) -> list[str]:
    git(repo, "merge", "-q", "--ff-only", "fix")
    report = check(open_core(repo),
                   fast_forward=(before, git(repo, "rev-parse", "HEAD").strip(), "fix"))
    return list(report.verify_lines)


def _answer_waive(wt: Path, hook_input, monkeypatch) -> None:
    """The agent asks run-or-waive in the worktree; the owner answers WAIVE there."""
    from iaso.hosts.claude_code import question_answer

    monkeypatch.setenv("IASO_AGENT_SESSION", "claude-code")
    monkeypatch.setenv("IASO_SESSION_ID", "s1")
    asked = ask_waiver(open_core(wt), "main", "s1")
    question = asked["questions"][0]["question"]
    payload = hook_input("PostToolUse", tool_name="AskUserQuestion", tool_input=asked,
                         tool_response={"answers": {question: WAIVE}}, session_id="s1")
    assert question_answer.main(stdin=io.StringIO(payload), stdout=io.StringIO(), root=wt) == 0
    monkeypatch.delenv("IASO_AGENT_SESSION")


def test_a_waiver_answered_in_the_worktree_counts_for_the_merge_into_main(
        landing, hook_input, monkeypatch) -> None:
    """The dead end: the waiver pinned the worktree's own diff digest and stayed in the
    worktree's log; main's hook computed another digest from its own files and log."""
    repo, wt, before = landing
    write(repo, "scratch.py", "print('the owner tries something')\n")   # not part of the merge
    _answer_waive(wt, hook_input, monkeypatch)
    lines = _fast_forward(repo, before)
    assert not any(PENDING in line for line in lines), lines


def test_a_waiver_given_in_main_before_the_merge_counts_beside_unrelated_files(landing) -> None:
    """The command the hold names, run in main: ``tests waive --merge fix``."""
    repo, _wt, before = landing
    write(repo, "notes.py", "TODO = 1\n")
    write(repo, "README.md", "edited, not staged\n")
    also = merged_digests(repo, "fix")
    assert also
    waive(open_core(repo), "sha256:" + "0" * 64, "version bump only", also)
    lines = _fast_forward(repo, before)
    assert not any(PENDING in line for line in lines), lines


def test_a_commit_after_the_waiver_brings_the_hold_back(landing, hook_input, monkeypatch) -> None:
    repo, wt, before = landing
    _answer_waive(wt, hook_input, monkeypatch)
    write(wt, "src/pkg/mod.py", "def add(a, b):\n    return b + a\n")
    commit(wt, "later code")
    lines = _fast_forward(repo, before)
    assert any(PENDING in line for line in lines), lines


def test_the_waiver_still_counts_after_main_moved(landing, hook_input, monkeypatch) -> None:
    """A real merge: what is recorded is the merged tree, which no checkout held before."""
    repo, wt, _before = landing
    write(repo, "docs.md", "main moved\n")
    commit(repo, "main moves")
    git(repo, "merge", "-q", "--no-ff", "--no-commit", "fix")
    report = check(open_core(repo))
    assert any(PENDING in line for line in report.verify_lines), report.lines
    git(repo, "merge", "--abort")
    _answer_waive(wt, hook_input, monkeypatch)
    git(repo, "merge", "-q", "--no-ff", "--no-commit", "fix")
    report = check(open_core(repo))
    assert not report.skipped
    assert not any(PENDING in line for line in report.verify_lines), report.verify_lines


def test_the_hold_says_why_no_run_counted_and_names_commands_that_run(
        landing, tmp_path, monkeypatch) -> None:
    """A run on uncommitted files never counts (SR-254 EX-20); the hold says so, and its
    commands carry the launcher's path when ``iaso`` is not on PATH (the plugin's case)."""
    from iaso.boundary.premerge import verification_lines

    repo, wt, before = landing
    pyproject = (wt / "pyproject.toml").read_text(encoding="utf-8")
    write(wt, "pyproject.toml", "# dirty\n" + pyproject)
    open_verify(open_core(wt)).run(full=True)       # before the commit
    write(wt, "pyproject.toml", "# later\n" + pyproject)   # SR-536: runs are shared
    commit(wt, "later infra")
    text = "\n".join(_fast_forward(repo, before))
    assert PENDING in text
    assert "uncommitted" in text and "never counts" in text, text
    assert "iaso tests run --full" in text, text
    assert 'iaso tests waive --merge fix --reason "<why>"' in text, text
    # under the plugin the launcher is not on PATH: the same lines carry its full path
    _plugin_without_iaso_on_path(tmp_path / "iaso-home", tmp_path, monkeypatch)
    cli = launcher.user_launcher()
    text = "\n".join(verification_lines(
        {"available": True, "full_pending": True, "full_pending_reasons": ["x changed"],
         "full_run_not_counted": "y"}, "fix"))
    assert "no full run was counted: y" in text, text
    assert f"{cli} tests run --full" in text, text
    assert f'{cli} tests waive --merge fix --reason "<why>"' in text, text


def test_the_hold_names_the_files_that_keep_a_run_from_counting(landing) -> None:
    repo, wt, before = landing
    open_verify(open_core(wt)).run(full=True)
    write(wt, "pyproject.toml", "# later\n" + (wt / "pyproject.toml").read_text(encoding="utf-8"))
    commit(wt, "later infra")       # SR-536: runs are shared, so the merged tree must differ
    write(repo, "scratch.py", "X = 1\n")
    text = "\n".join(_fast_forward(repo, before))
    assert PENDING in text and "scratch.py" in text, text
    assert "iaso tests waive --merge fix" in text      # outside the plugin: plain ``iaso``


def test_hints_beyond_the_hook_spell_the_launcher_when_iaso_is_not_on_path(
        tmp_path, monkeypatch) -> None:
    """The status card, the merge report's lines and the run-or-waive question."""
    from iaso.boundary import report as merge_report
    from iaso.contracts import StatusSnapshot
    from iaso.present.render import status_card

    # a space in the path: it is quoted
    _plugin_without_iaso_on_path(tmp_path / "iaso home", tmp_path, monkeypatch)
    cli = f'"{launcher.user_launcher()}"'
    assert launcher.cli() == cli
    snap = StatusSnapshot(at="2026-10-06T00:00:00Z", requirements_total=1,
                          requirements_confirmed=1, proposed=0, stale_links=0,
                          dangling_links=0, tests="ok", intent_summary="x", full_pending=True)
    assert f"{cli} tests run --full" in status_card(snap)
    monkeypatch.setattr(merge_report, "_render", lambda report: [
        "iaso merge-check: main..HEAD plus uncommitted changes",
        "full run: needed (x); not run: iaso merge-check runs it once",
        "+3 more (iaso merge-check --json)",
        "needs a passing run (iaso tests run --nodes <test>)"])
    assert merge_report.render(None) == [
        "iaso merge-check: main..HEAD plus uncommitted changes",
        f"full run: needed (x); not run: {cli} merge-check runs it once",
        f"+3 more ({cli} merge-check --json)",
        f"needs a passing run ({cli} tests run --nodes <test>)"]


def test_on_path_or_outside_the_plugin_the_hint_stays_iaso(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(shutil, "which", _which_without("iaso"))
    assert launcher.cli() == "iaso"                  # no plugin
    monkeypatch.setenv("IASO_PLUGIN_ROOT", str(tmp_path / "plugin"))
    assert launcher.cli() == "iaso"                  # plugin, but no launcher installed
    assert launcher.runnable("(iaso tests run --full)") == "(iaso tests run --full)"


@pytest.mark.sr("SR-255")
def test_without_pytest_in_iasos_python_the_projects_python_on_path_runs_the_tests(
        tmp_path, monkeypatch) -> None:
    """Under the plugin iaso's private Python has no pytest; a plain python3 + pytest project
    has no .venv and sets no verify.python."""
    import importlib.util

    from iaso.verify import envid

    real = importlib.util.find_spec
    project_python = str(tmp_path / "bin" / "python3")
    with monkeypatch.context() as patch:
        patch.setattr(importlib.util, "find_spec",
                      lambda name, *a, **k: None if name == "pytest" else real(name, *a, **k))
        patch.setattr(shutil, "which",
                      lambda name, *a, **k: project_python if name == "python3" else None)
        patch.setattr(envid, "_FALLBACK", {})
        assert envid.test_interpreter(tmp_path) == project_python
        # nothing on PATH either: iaso's own, and the runner says pytest is missing there
        patch.setattr(shutil, "which", lambda name, *a, **k: None)
        patch.setattr(envid, "_FALLBACK", {})
        assert envid.test_interpreter(tmp_path) == sys.executable
    # a configured interpreter and iaso's own Python with pytest are left as they were
    assert envid.test_interpreter(tmp_path) == sys.executable
    assert envid.test_interpreter(tmp_path, "/opt/py/bin/python") == "/opt/py/bin/python"


def test_the_short_merge_check_spells_the_launcher_too(tmp_path, monkeypatch) -> None:
    """``iaso merge-check`` prints the short form (insights.merge), not report.render: its
    hints are runnable at a terminal too."""
    from types import SimpleNamespace

    from iaso.boundary import premerge
    from iaso.boundary import report as merge_report
    from iaso.present import insights

    _plugin_without_iaso_on_path(tmp_path / "iaso home", tmp_path, monkeypatch)
    cli = f'"{launcher.user_launcher()}"'
    monkeypatch.setattr(premerge, "drift_lines", lambda report: [])
    monkeypatch.setattr(premerge, "hold_lines", lambda report, where: [])
    monkeypatch.setattr(merge_report, "_verification_lines", lambda report, failing: [
        "needs a passing run (iaso tests run --nodes <test>)"])
    report = SimpleNamespace(error=None, integrity=[], links=[], unmerged=[], into_default=True,
                             id_collisions=[],
                             exit=5, intent_conflicts=[], base="main")
    lines = [line.text for line in insights.merge(None, {"report": report})]
    assert lines[0] == f"iaso merge-check: main..HEAD: held (exit 5); {cli} context merge main " \
        "prints the full report"
    assert f"needs a passing run ({cli} tests run --nodes <test>)" in lines
