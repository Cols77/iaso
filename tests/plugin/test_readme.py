"""SR-379 EX-6: the README stays short and names no retired command.

The cap was 60 lines; the owner decided (DEC-827) that the public README rewrite wins and
raised it to 150."""

from __future__ import annotations

from pathlib import Path

import pytest

README = Path(__file__).resolve().parents[2] / "README.md"


@pytest.mark.sr("SR-379")
def test_readme_is_one_page_and_names_no_retired_command() -> None:
    text = README.read_text(encoding="utf-8")
    assert len(text.splitlines()) <= 150
    for retired in ("iaso approve", "iaso revoke", "iaso relay", "settle", "pushback",
                    "triage --approve", "spec approve"):
        assert retired not in text, retired
    for kept in ("/iaso intent", "/iaso status", "/iaso go", "iaso --help"):
        assert kept in text, kept
