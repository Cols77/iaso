"""SR-260 EX-2: a text line naming the full run's reasons shows 10 and "+N more".

The full-pending reasons hold one entry per path, so every line that prints them is capped
the way the untraced-paths list is; the JSON forms keep the whole list.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from iaso import commands
from iaso.boundary import premerge, report
from iaso.present import api as present_api
from iaso.present.owner_text import capped_join
from iaso.verify import cli as verify_cli

REASONS = [f"src/p{i:02}.py changed" for i in range(26)]
SHOWN = REASONS[9]
HIDDEN = REASONS[10]


def _capped(line: str, *, more: str = "+16 more") -> None:
    assert SHOWN in line
    assert HIDDEN not in line
    assert more in line


def test_capped_join_shows_ten_and_counts_the_rest():
    assert capped_join(REASONS[:10]) == ", ".join(REASONS[:10])
    assert capped_join(REASONS) == ", ".join(REASONS[:10]) + " +16 more"
    assert capped_join(REASONS[:11], sep="; ") == "; ".join(REASONS[:10]) + " +1 more"
    assert capped_join(None) == ""
    assert capped_join(iter(REASONS)).endswith("+16 more")


@pytest.mark.parametrize("state", ["waived", "needed"])
def test_full_run_line_caps_its_reasons(state):
    line = report._full_run_line({state: True, "reasons": REASONS}, {"available": True})
    assert line.startswith("full run: " + state)
    _capped(line, more="+16 more (iaso merge-check --json)")


def test_full_run_line_keeps_its_fallback_reason():
    line = report._full_run_line({"needed": True, "reasons": []}, {"available": True})
    assert "touched acceptance tests unverified" in line


@pytest.mark.parametrize("waived", [True, False])
def test_report_verification_line_caps_its_reasons(waived):
    verification = {"available": True, "full_pending": True, "full_waived": waived,
                    "full_pending_reasons": REASONS}
    merge_report = SimpleNamespace(
        verification=verification, full_run={"needed": True, "reasons": REASONS},
        base="main", failing={}, unverified={}, regressions=[], soft=())
    lines = report._verification_lines(merge_report, lambda record_id, item: "")
    pending = [line for line in lines if "full verification pending" in line]
    assert len(pending) == 1
    _capped(pending[0], more="+16 more (iaso merge-check --json)")
    assert all(HIDDEN not in line for line in lines)


def test_quick_check_line_caps_its_reasons():
    lines = premerge.verification_lines(
        {"available": True, "full_pending": True, "full_pending_reasons": REASONS})
    pending = [line for line in lines if "full test suite is pending" in line]
    assert len(pending) == 1
    _capped(pending[0])


def _verification():
    return {"available": True, "full_pending": True, "full_pending_reasons": list(REASONS)}


def test_status_line_caps_its_reasons(monkeypatch, tmp_path, capsys):
    data = {"records": {"requirement": 0},
            "requirements": {"total": 0, "confirmed": 0, "covered": 0, "failing": 0},
            "failing": {}, "confirmation": {"proposed": 0, "confirmed": 0,
                                            "unconfirmed-edit": 0},
            "links": {"current": 0, "stale": 0, "dangling": 0, "unpinned": 0},
            "stale": [], "awaits_you": [], "judge_approved": [], "changed_tests": {},
            "unreadable": [],
            "verification": _verification(), "auto_approve": None}
    monkeypatch.setattr(commands, "_core", lambda args: SimpleNamespace(root=tmp_path))
    monkeypatch.setattr(commands, "status_data", lambda core: data)
    monkeypatch.setattr(commands, "_awareness_section", lambda core, asked: [])
    monkeypatch.setattr("iaso.landing.board_lines", lambda root: [])
    assert commands.cmd_status("status", []) == 0
    line = next(row for row in capsys.readouterr().out.splitlines()
                if row.startswith("verification: full verification pending"))
    _capped(line)


def _brief_core(monkeypatch):
    import iaso.query

    core = SimpleNamespace(config=SimpleNamespace(hooks=SimpleNamespace(brief_lines=30)))
    monkeypatch.setattr(iaso.query, "brief_lines",
                        lambda core, cap, show_all=False: ["IASO brief"])
    monkeypatch.setattr(commands, "verification_state", lambda core: _verification())
    monkeypatch.setattr(commands, "auto_approve_line", lambda core, quiet=False: None)
    return core


def test_brief_command_line_caps_its_reasons(monkeypatch, capsys):
    core = _brief_core(monkeypatch)
    monkeypatch.setattr(commands, "_core", lambda args: core)
    assert commands.cmd_brief("brief", []) == 0
    line = next(row for row in capsys.readouterr().out.splitlines()
                if row.startswith("tests: full verification pending"))
    _capped(line)


def test_brief_view_line_caps_its_reasons(monkeypatch):
    core = _brief_core(monkeypatch)
    line = next(row for row in present_api.brief(core)
                if row.startswith("tests: full verification pending"))
    _capped(line)


def _run_report(run_id):
    return SimpleNamespace(
        selection=None, run_id=run_id, full=False,
        full_pending=SimpleNamespace(pending=True, reasons=REASONS),
        outcomes={"tests/test_a.py::test_a": "passed"}, regressions=[], failed=[],
        not_yet_passing=[], elapsed_s=1.0, timed_out=False, aborted=None, discarded=None,
        collection_errors=[], flaky=[], removed_after_passing=[], notes=[])


@pytest.mark.parametrize("run_id", [None, "r1"])
def test_tests_run_line_caps_its_reasons(run_id):
    lines = verify_cli.report_lines(_run_report(run_id))
    pending = [line for line in lines if "full verification pending" in line]
    assert len(pending) == 1
    _capped(pending[0])
