"""SR-558: the free-shipping example is a small project a visitor can try IASO on, and its own
tests pass; the getting-started guide covers what a first run needs."""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.sr("SR-558")

ROOT = Path(__file__).resolve().parents[2]
EXAMPLE = ROOT / "examples" / "free-shipping"


def test_the_example_runs_its_own_tests(tmp_path: Path) -> None:
    """EX-1: copied to a scratch folder, its pytest suite passes."""
    import shutil
    scratch = tmp_path / "free-shipping"
    shutil.copytree(EXAMPLE, scratch)
    assert list(scratch.rglob("test_*.py"))
    done = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"],
                          cwd=scratch, capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stdout + done.stderr


def test_the_example_states_the_free_shipping_rule() -> None:
    assert re.search(r"100", (EXAMPLE / "README.md").read_text("utf-8"))
    assert "EUR" in (EXAMPLE / "README.md").read_text("utf-8")


def test_getting_started_covers_the_first_run() -> None:
    """EX-3: prerequisites, credentials, costs, human steps and removal are told up front."""
    text = (ROOT / "docs" / "getting-started.md").read_text("utf-8")
    for needle in ("/plugin marketplace add Cols77/iaso", "/plugin install iaso@iaso",
                   "/iaso init", "/iaso intent", "/iaso status", "/iaso explain", "OpenRouter",
                   "examples/free-shipping", "uninstall"):
        assert needle in text, needle
    assert re.search(r"cost", text, re.IGNORECASE) and "Python 3.12" in text
