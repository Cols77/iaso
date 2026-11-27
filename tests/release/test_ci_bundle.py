"""SR-455 EX-1 (P1): the bundle-fresh check holds on a plain checkout, as CI makes one: only the
committed files, no history, no ``main`` ref, no ignored or untracked file around."""

from __future__ import annotations

import os
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest

from .conftest_helpers import REPO

pytestmark = pytest.mark.sr("SR-455")


def test_bundle_fresh_holds_on_a_bare_checkout(tmp_path: Path) -> None:
    archive = tmp_path / "head.tar"
    # without the log: half a gigabyte the check never reads, which filled a RAM-backed temp
    # folder in the middle of a full run and failed this test only there (report-b83aebee)
    subprocess.run(["git", "archive", "-o", str(archive), "HEAD", "--", ".",
                    ":(exclude).iaso/log"], cwd=REPO, check=True)
    checkout = tmp_path / "checkout"
    with tarfile.open(archive) as tar:
        tar.extractall(checkout, filter="data")
    env = {**os.environ, "PYTHONPATH": str(checkout / "src")}
    result = subprocess.run(
        [sys.executable, "-m", "pytest", "-p", "no:cacheprovider", "-n", "0", "-q", "-x",
         "tests/plugin/test_bundle_fresh.py::test_bundle_fresh"],
        cwd=checkout, env=env, capture_output=True, text=True, encoding="utf-8", timeout=600)
    assert result.returncode == 0, result.stdout[-3000:] + result.stderr[-1000:]
