"""SR-706: where iaso's questions about its own defects only warn, each kind is one plain line with
no question, nothing is marked as asked, and code a fix adds beyond its requirement is named at
the landing instead of stopping the round."""

# ruff: noqa: F811 - fixtures imported from the sibling test modules
from __future__ import annotations

from pathlib import Path

import pytest
from debug.test_defect_issues import LEAD, REAL, GitHub, github  # noqa: F401
from debug.test_selffix import CASE, Fixer, iaso_repo, no_real_models  # noqa: F401
from debug.test_selffix_guards import GuardJudge, _gfix, adds_inside_linked_file

from iaso import coordinator, debug, levels
from iaso.boundary import landing

pytestmark = pytest.mark.sr("SR-706")


def _all_at(level: str) -> None:
    levels.forget()
    path = levels.machine_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"*: {level}\n", encoding="utf-8")


def _said(repo: Path, session: str = LEAD) -> list[str]:
    return [t for k, t in landing.lines(repo, session=session) if "-list:" in k]


def test_real_defects_from_github_are_one_line_and_no_question(github: GitHub) -> None:
    _all_at("warn")
    github.has((4, "sums are wrong", REAL))
    github.look()
    (line,) = _said(github.repo)
    assert "1 real defect(s) reported on GitHub, not started: github-4" in line
    assert "question tool" not in line and github.asked() == []
    assert not github.rows()["#4"].get("question")      # nothing is marked as asked
    _all_at("silent")
    assert _said(github.repo) == [] and github.asked() == []


def test_unseen_issues_are_counted_and_nobody_is_offered_them(github: GitHub) -> None:
    _all_at("warn")
    github.has((4, "sums are wrong", REAL), (5, "again", REAL))
    github.opens(LEAD)
    assert github.offer(LEAD) == []
    assert _said(github.repo) == ["iaso: 2 open issue(s) on iaso's GitHub page that nobody "
                                  "looked at"]


@pytest.mark.parametrize("fields, words", [
    ({"stopped": True}, "iaso's fixer stopped on"),
    ({"asked": {"question": "Should that behaviour change?", "options": []}},
     "only a changed behaviour"),
    ({"state": "resolved", "landed": "abc", "screen": True}, "not confirmed"),
])
def test_each_kind_is_listed_for_the_session_that_keeps_the_defects(
        iaso_repo: Path, monkeypatch, fields: dict, words: str) -> None:
    _all_at("warn")
    debug._update(iaso_repo, [CASE], **fields)
    (line,) = _said(iaso_repo)
    assert words in line and CASE in line and "?" not in line
    monkeypatch.setattr(coordinator, "open_now", lambda root: "another")
    assert _said(iaso_repo) == []


def test_code_beyond_its_requirement_is_noted_and_the_fix_goes_on(iaso_repo: Path) -> None:
    _all_at("warn")
    judge = GuardJudge(within=False)
    out, _, _ = _gfix(iaso_repo, Fixer(adds_inside_linked_file), judge)
    assert out.state == "fixed" and judge.within_asked
    case = next(c for c in debug.all_cases(iaso_repo) if c["id"] == CASE)
    assert len(case["beyond"]) == 1 and "not within SR-001: it is new" in case["beyond"][0]


def test_with_the_check_off_no_judge_reads_the_added_code(iaso_repo: Path) -> None:
    _all_at("off")
    judge = GuardJudge(within=False)
    out, _, _ = _gfix(iaso_repo, Fixer(adds_inside_linked_file), judge)
    assert out.state == "fixed" and not judge.within_asked
