"""report-6b5d0287: with no requirement (a fresh checkout, or every record stashed away) the
status card and ``iaso drift`` say nothing was checked, never "0/0 ok" or "drift: none"."""

from __future__ import annotations

from pathlib import Path

import pytest

from iaso import cli
from iaso.present.render import status_card


def test_zero_requirements_are_not_counted_as_agreed() -> None:
    card = status_card({"requirements_total": 0, "requirements_confirmed": 0})
    assert "0/0" not in card and "ok" not in card.split()
    assert "nothing checked (no requirements)" in card
    assert "nothing checked (no requirements)" in status_card({}, ascii=True)


def test_the_counts_stay_when_requirements_exist() -> None:
    card = status_card({"requirements_total": 2, "requirements_confirmed": 1})
    assert "SR 1/2 ok" in card and "nothing checked" not in card


def test_drift_over_no_records_is_not_none(repo: Path,
                                           capsys: pytest.CaptureFixture[str]) -> None:
    capsys.readouterr()
    cli.main(["drift", "--root", str(repo)])
    out = capsys.readouterr().out
    assert "drift: none" not in out
    assert "drift: nothing checked" in out
