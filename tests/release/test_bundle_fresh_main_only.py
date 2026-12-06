"""SR-455 EX-4 (P1, DEC-604): bundle freshness is a main-only check. On a branch whose src/iaso
differs from the bundle's source the check skips (the landing rebuilds the bundle); on main it
still fails."""

from __future__ import annotations

import os
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest

from .conftest_helpers import REPO

pytestmark = pytest.mark.sr("SR-455")


def _checkout(tmp_path: Path, branch: str) -> Path:
    archive = tmp_path / "head.tar"
    # the committed records log is ~95% of HEAD and the bundle check never reads it
    subprocess.run(["git", "archive", "-o", str(archive), "HEAD", "--", ".",
                    ":(exclude).iaso/log"], cwd=REPO, check=True)
    root = tmp_path / "checkout"
    with tarfile.open(archive) as tar:
        tar.extractall(root, filter="data")
    git = ["git", "-c", "user.name=t", "-c", "user.email=t@example.com"]
    for args in (["init", "-q", "-b", branch], ["add", "-A"], ["commit", "-q", "-m", "base"]):
        subprocess.run([*git, *args], cwd=root, check=True, capture_output=True)
    # a source change with no bundle rebuild
    template = root / "src" / "iaso" / "hosts" / "claude_code" / "templates" / "gate.sh"
    template.open("a", encoding="utf-8").write("\n# changed\n")
    subprocess.run([*git, "commit", "-q", "-am", "change src"], cwd=root, check=True,
                   capture_output=True)
    return root


def _run(root: Path) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "PYTHONPATH": str(root / "src")}
    return subprocess.run(
        [sys.executable, "-m", "pytest", "-p", "no:cacheprovider", "-n", "0", "-q", "-rs",
         "tests/plugin/test_bundle_fresh.py::test_bundle_fresh"],
        cwd=root, env=env, capture_output=True, text=True, encoding="utf-8", timeout=600)


def test_a_branch_changing_src_sees_the_check_skip(tmp_path: Path) -> None:
    result = _run(_checkout(tmp_path, "scratch"))
    assert result.returncode == 0, result.stdout[-2000:]
    assert "skipped" in result.stdout.lower() and "landing" in result.stdout


def test_main_still_fails_on_a_stale_bundle(tmp_path: Path) -> None:
    result = _run(_checkout(tmp_path, "main"))
    assert result.returncode != 0, result.stdout[-2000:]


def test_ci_checks_the_bundle_only_on_pushes_to_main() -> None:
    import yaml
    folder = REPO / ".github" / "workflows"
    text = "\n".join(p.read_text(encoding="utf-8") for p in folder.glob("*.y*ml")) \
        if folder.is_dir() else ""
    assert "test_bundle_fresh" in text, "no CI step runs the bundle check"
    wfs = [yaml.safe_load(p.read_text(encoding="utf-8")) for p in folder.glob("*.y*ml")]
    steps = [s for w in wfs for j in w["jobs"].values() for s in j.get("steps") or []
             if "test_bundle_fresh" in str(s.get("run", ""))
             and "--deselect" not in str(s.get("run", ""))]
    assert steps and all("refs/heads/main" in str(s.get("if", "")) for s in steps)
