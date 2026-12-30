"""SR-455 EX-1..3 (P6): the GitHub Actions workflow runs the tests on three systems with two
workers, ruff once, and ``claude plugin validate --strict`` once; a failure on one system fails
the run."""

from __future__ import annotations

import json
import os
import subprocess
import sys

import pytest
import yaml

from .conftest_helpers import REPO

pytestmark = pytest.mark.sr("SR-455")


def _workflows() -> dict[str, dict]:
    folder = REPO / ".github" / "workflows"
    files = sorted([*folder.glob("*.yml"), *folder.glob("*.yaml")]) if folder.is_dir() else []
    assert files, ".github/workflows holds no workflow"
    return {f.name: yaml.safe_load(f.read_text(encoding="utf-8")) for f in files}


def _jobs() -> list[tuple[str, dict]]:
    return [(name, job) for wf in _workflows().values()
            for name, job in (wf.get("jobs") or {}).items()]


def _runs(job: dict) -> str:
    return "\n".join(str(s.get("run", "")) for s in job.get("steps") or [])


def _runners(job: dict) -> str:
    return json.dumps([job.get("runs-on"), (job.get("strategy") or {}).get("matrix")])


def test_it_runs_on_every_push_and_pull_request() -> None:
    for wf in _workflows().values():
        triggers = wf.get("on", wf.get(True))   # YAML reads a bare `on` as True
        assert "push" in triggers and "pull_request" in triggers


def test_tests_run_on_three_systems_with_two_workers() -> None:
    jobs = [j for _, j in _jobs() if "pytest" in _runs(j)]
    assert jobs, "no job runs pytest"
    runners = " ".join(_runners(j) for j in jobs)
    for system in ("ubuntu", "windows", "macos"):
        assert system in runners, system
    assert all("-n 2" in _runs(j) for j in jobs)


def _collected(*args: str) -> list[str]:
    done = subprocess.run([sys.executable, "-m", "pytest", "--collect-only", "-p",
                           "no:cacheprovider", *args], cwd=REPO, capture_output=True, text=True,
                          encoding="utf-8", env={**os.environ, "PYTHONUTF8": "1"}, timeout=600)
    assert done.returncode == 0, done.stdout[-2000:] + done.stderr[-2000:]
    return [line for line in done.stdout.splitlines() if "::" in line and " " not in
            line.split("::")[0]]


def test_the_two_windows_jobs_together_run_each_test_once() -> None:
    job = _workflows()["ci.yml"]["jobs"]["tests"]
    parts = {p["part"]: p["tests"].split() for p in job["strategy"]["matrix"]["include"]
             if p["os"] == "windows-latest"}
    assert sorted(parts) == [1, 2]
    [shared, *others] = [s for s in job["steps"] if "pytest" in s.get("run", "")]
    assert shared["run"].endswith("${{ matrix.tests }}") and "if" not in shared
    assert others and all("&& matrix.part != 1" in s["if"] for s in others)   # part 2 only
    one, two = _collected(*parts[1]), _collected(*parts[2])
    assert one and two and sorted(one + two) == sorted(_collected())


def test_ruff_and_plugin_validation_each_run_once() -> None:
    for tool, needle in (("ruff", "ruff check"), ("validate", "claude plugin validate")):
        jobs = [j for _, j in _jobs() if needle in _runs(j)]
        assert len(jobs) == 1, f"{tool}: {len(jobs)} jobs"
        assert "matrix" not in json.dumps(jobs[0].get("strategy") or {}), tool


def test_plugin_validation_is_strict_and_installs_the_claude_cli() -> None:
    job = next(j for _, j in _jobs() if "claude plugin validate" in _runs(j))
    assert "claude plugin validate --strict" in _runs(job)
    assert "claude-code" in _runs(job) or "claude-code" in json.dumps(job.get("steps"))


def test_a_failure_on_one_system_fails_the_run() -> None:
    for _, job in _jobs():
        assert job.get("continue-on-error") in (None, False)
        assert all(s.get("continue-on-error") in (None, False) for s in job.get("steps") or [])
