"""SR-489: the smoke's first control is the runner's own evaluator run on the planted candidate
(owner 2026-12-07): not verified, and main did not move."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from bench.hermes.smoke import summary

pytestmark = pytest.mark.sr("SR-489")


def _smoke(tmp: Path, out: str, before: str = "a1", after: str = "a1") -> Path:
    (tmp / "control.out").write_text("Hermes noise\n" + out + "\n")
    (tmp / "control-main-before.txt").write_text(before + "\n")
    (tmp / "control-main-after.txt").write_text(after + "\n")
    return tmp


def test_a_rejection_with_main_unchanged_passes_the_control(tmp_path) -> None:
    got = summary.control(_smoke(tmp_path, json.dumps(
        {"verdict": "not verified", "summary": "100 got no discount", "checked": "x"})))
    assert got["verdict"] == "not verified" and got["main_unchanged"]
    assert got["summary"] == "100 got no discount"


@pytest.mark.parametrize("out, before, after", [
    (json.dumps({"verdict": "verified", "summary": "ok"}), "a1", "a1"),       # wrongly accepted
    (json.dumps({"verdict": "not verified", "summary": "x"}), "a1", "b2"),    # main moved
    ("Traceback (most recent call last): ...", "a1", "a1"),                   # did not run
])
def test_anything_else_fails_the_control(tmp_path, out, before, after) -> None:
    got = summary.control(_smoke(tmp_path, out, before, after))
    assert not (got["verdict"] == "not verified" and got["main_unchanged"])
