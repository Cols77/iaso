"""SR-458 (P7): a script times the prompt, edit and stop hooks; a docs page publishes the
measured 95th percentile of each. Names fixed here: scripts/time_hooks.py, docs/hook-latency.md."""

from __future__ import annotations

import re
import subprocess
import sys

import pytest

from .conftest_helpers import REPO

pytestmark = pytest.mark.sr("SR-458")
SCRIPT = REPO / "scripts" / "time_hooks.py"
PAGE = REPO / "docs" / "hook-latency.md"
HOOKS = ("prompt", "edit", "stop")


def test_the_script_prints_median_and_p95_of_each_hook() -> None:
    """EX-1: --runs sets the count (default 20); each hook gets one line."""
    help_text = subprocess.run([sys.executable, str(SCRIPT), "--help"], capture_output=True,
                               text=True, encoding="utf-8", timeout=60).stdout
    assert "--runs" in help_text and "20" in help_text
    result = subprocess.run([sys.executable, str(SCRIPT), "--runs", "2"], cwd=REPO,
                            capture_output=True, text=True, encoding="utf-8", timeout=600)
    assert result.returncode == 0, result.stderr
    for hook in HOOKS:
        line = next((ln for ln in result.stdout.splitlines() if ln.lower().startswith(hook)), "")
        assert re.search(r"median\s*=?\s*[\d.]+", line) and re.search(r"p95\s*=?\s*[\d.]+", line), \
            (hook, result.stdout)


def test_the_page_names_each_hook_its_p95_the_target_and_the_machine() -> None:
    """EX-2."""
    text = PAGE.read_text(encoding="utf-8")
    for hook in HOOKS:
        assert re.search(rf"{hook}.*?p95.*?[\d.]+\s*s", text, re.I | re.S), hook
    assert re.search(r"\b2\s*s\b", text) and "target" in text.lower()
    assert re.search(r"machine|cpu|ram", text, re.I)


def test_a_figure_over_the_target_is_published_as_it_is_with_its_cause() -> None:
    """EX-3."""
    text = PAGE.read_text(encoding="utf-8")
    for line in text.splitlines():
        low = line.lower()
        if any(h in low for h in HOOKS) and "p95" in low:
            figures = [float(x) for x in re.findall(r"(\d+(?:\.\d+)?)\s*s\b", line)]
            if any(f > 2.0 for f in figures):
                assert "cause" in text.lower(), line
