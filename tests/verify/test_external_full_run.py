"""SR-627, SR-628 (DEC-931..933): a green full run made outside this machine (GitHub CI, the
cloud runner) of the exact commit counts as that tree's full run at the merge check; a red one
withdraws it; after main moves only the covering tests of what changed run."""

from __future__ import annotations

import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest
from verify_helpers import commit_all, make_project, write

from iaso.api import open_core
from iaso.boundary import fullrun
from iaso.verify import open_verify
from iaso.verify.cli import cmd_external


@pytest.fixture
def built(repo: Path) -> Path:
    """A committed project with no local full run."""
    make_project(repo)
    commit_all(repo, "base")
    return repo


def _counted(root: Path):
    core = open_core(root)
    return fullrun.run_of_merged_tree(core, open_verify(core))


@pytest.mark.sr("SR-627")
def test_ex1_a_green_github_run_of_the_commit_counts_with_no_local_full_run(built) -> None:
    assert _counted(built) is None
    fullrun.record_external(open_core(built), "HEAD", source="github", run="7", passed=True)
    counted = _counted(built)
    assert counted is not None and counted["run_id"] == "github-7"


@pytest.mark.sr("SR-627")
def test_ex2_a_green_runner_run_brought_back_counts(built, tmp_path) -> None:
    out = tmp_path / "run.out"
    out.write_text("....\n3021 passed, 2 xfailed in 230.12s (0:03:50)\n", encoding="utf-8")
    assert cmd_external("iaso tests external", ["HEAD", "--runner", str(out), "--run",
                                                 "vm-run.AbCd", "--root", str(built)]) == 0
    assert _counted(built)["run_id"] == "runner-vm-run.AbCd"


@pytest.mark.sr("SR-627")
def test_ex3_a_later_red_outside_run_withdraws_the_green_one(built) -> None:
    core = open_core(built)
    fullrun.record_external(core, "HEAD", source="github", run="7", passed=True)
    fullrun.record_external(core, "HEAD", source="runner", run="vm-run.X", passed=False,
                            failed=["tests/test_a.py::test_b"])
    assert _counted(built) is None
    assert "vm-run.X" in fullrun.why_not_counted(open_core(built))


@pytest.mark.sr("SR-627")
def test_ex4_a_github_run_still_running_records_nothing(built, monkeypatch) -> None:
    rows = '{"id": 1, "name": "lint", "status": "completed", "conclusion": "success"}\n' \
           '{"id": 2, "name": "tests (windows-latest)", "status": "in_progress"}\n'
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: SimpleNamespace(
        returncode=0, stdout=rows, stderr=""))
    with pytest.raises(ValueError, match="has not finished"):
        fullrun.github_verdict(built, "HEAD")


@pytest.mark.sr("SR-627")
def test_every_github_job_must_pass(built, monkeypatch) -> None:
    rows = '{"id": 1, "name": "lint", "status": "completed", "conclusion": "success"}\n' \
           '{"id": 2, "name": "plugin", "status": "completed", "conclusion": "failure"}\n'
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: SimpleNamespace(
        returncode=0, stdout=rows, stderr=""))
    assert fullrun.github_verdict(built, "HEAD") == ("2", False, ["plugin"])


@pytest.mark.sr("SR-627")
def test_a_runner_output_is_read_by_its_summary_line() -> None:
    assert fullrun.runner_verdict("..\n12 passed in 3.0s\n") == (True, [])
    passed, failed = fullrun.runner_verdict(
        "FAILED tests/a.py::t - boom\n1 failed, 11 passed in 3.0s\n")
    assert not passed and failed == ["tests/a.py::t"]
    with pytest.raises(ValueError):
        fullrun.runner_verdict("....\n")


@pytest.mark.sr("SR-628")
def test_ex1_after_main_moves_only_the_covering_tests_run_after_an_outside_run(built) -> None:
    fullrun.record_external(open_core(built), "HEAD", source="runner", run="vm-run.Y",
                            passed=True)
    write(built, "src/pkg/mod.py", "def add(a, b):\n    return b + a\n")   # main moved
    commit_all(built, "merge main")
    core = open_core(built)
    verify = open_verify(core)
    plan = fullrun.delta_plan(core, verify, fullrun.current_identity(core, verify))
    assert plan is not None and plan[0]["run_id"] == "runner-vm-run.Y"
    assert plan[1] == ["src/pkg/mod.py"]
    assert fullrun.run_delta(core, verify, *plan).ok
    counted = _counted(built)
    assert counted is not None and counted["extends"]["run_id"] == "runner-vm-run.Y"
