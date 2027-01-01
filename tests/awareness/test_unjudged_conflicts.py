"""report-6b5d0287: a pair the judge could not judge at capture is remembered, and ``iaso
conflicts`` names it instead of saying no conflict waits. Every test drives the real capture
path (``capture`` -> ``early.claim`` -> ``check_records``, and ``check_live``)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from awareness.gitrepo import run_git as git
from awareness.scenario import new_requirement, setup
from iaso.contracts import Judgment
from iaso.judgment import JudgmentUnavailable
from iaso.present import owner_text

KEEP = "Deleted notes are never removed from the trash."
DROP = "Deleted notes are removed from the trash after 7 days."


class Down:
    """A judge that is configured but cannot answer."""

    name = "judge"

    def contradiction(self, prompt: str, record: Any) -> Judgment:
        raise JudgmentUnavailable("judge", "no key")


class Up:
    name = "judge"

    def __init__(self, verdict: str) -> None:
        self.verdict = verdict

    def contradiction(self, prompt: str, record: Any) -> Judgment:
        return Judgment(action="contradiction", subject=record.id, verdict=self.verdict,
                        confidence=0.95, tier="act", backend="judge", fingerprint="f")


def _conflicts(root: Path, capsys: pytest.CaptureFixture[str], *extra: str) -> str:
    from iaso.mergedriver import cli

    capsys.readouterr()
    assert cli.run("conflicts", ["--root", str(root), *extra]) == 0
    return capsys.readouterr().out


def _opposite_asks(tmp_path: Path, backend: Any) -> tuple[Path, Path, str]:
    main, other = setup(tmp_path)
    new_requirement(other, "trash emptied", DROP)
    result = new_requirement(main, "trash kept", KEEP, backend=backend)
    [mine] = [i for i in result.written if i.startswith("SR-")]
    return main, other, mine


def test_capture_with_a_judge_that_cannot_answer_is_named_by_conflicts(
        tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    main, _other, mine = _opposite_asks(tmp_path, Down())
    out = _conflicts(main, capsys)
    assert owner_text.NO_CONFLICTS not in out
    assert "never judged" in out
    assert mine in out and "feat-x" in out
    assert "7 days" in out and "never removed" in out      # both versions, to ask the owner


def test_capture_with_no_judge_configured_is_named_by_conflicts(
        tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """The default: ``judgment.backend`` unset, so no judge can be opened at all."""
    main, _other, mine = _opposite_asks(tmp_path, None)
    out = _conflicts(main, capsys)
    assert owner_text.NO_CONFLICTS not in out
    assert "never judged" in out and mine in out and "feat-x" in out


def test_the_pair_is_named_in_every_checkout_of_the_repository(
        tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Issue 008: git merges the two requirement files cleanly, so nothing in a record says
    the pair was never judged; the note is kept beside git's own files, which every worktree
    and every later merge of the repository shares."""
    _main, other, mine = _opposite_asks(tmp_path, Down())
    out = _conflicts(other, capsys)
    assert owner_text.NO_CONFLICTS not in out
    assert "never judged" in out and mine in out and "main" in out and "feat-x" in out
    assert "7 days" in out and "never removed" in out


def test_a_judge_that_is_back_judges_the_pair_and_then_the_all_clear_is_true(
        tmp_path: Path, capsys: pytest.CaptureFixture[str],
        monkeypatch: pytest.MonkeyPatch) -> None:
    main, _other, mine = _opposite_asks(tmp_path, Down())
    monkeypatch.setattr("iaso.judgment.get_backend", lambda core, hook: Up("benign"))
    assert owner_text.NO_CONFLICTS in _conflicts(main, capsys)
    monkeypatch.setattr("iaso.judgment.get_backend", lambda core, hook: Down())
    assert owner_text.NO_CONFLICTS in _conflicts(main, capsys)     # judged once: not kept


def test_a_judge_that_is_back_and_finds_a_contradiction_says_so(
        tmp_path: Path, capsys: pytest.CaptureFixture[str],
        monkeypatch: pytest.MonkeyPatch) -> None:
    main, _other, mine = _opposite_asks(tmp_path, Down())
    monkeypatch.setattr("iaso.judgment.get_backend", lambda core, hook: Up("contradicts"))
    out = _conflicts(main, capsys)
    assert owner_text.NO_CONFLICTS not in out
    assert "contradict" in out and mine in out and "feat-x" in out
    assert "never judged" not in out


def test_a_dry_run_notes_nothing(tmp_path: Path, capsys: pytest.CaptureFixture[str],
                                 monkeypatch: pytest.MonkeyPatch) -> None:
    from awareness.scenario import capture

    main, other = setup(tmp_path)
    new_requirement(other, "trash emptied", DROP)
    capture(main, {"intent": "INT-001", "requirements": [
        {"title": "trash kept", "statement": KEEP, "feature": "FEAT-002",
         "examples": [{"given": "g", "when": "w", "then": "t"}]}]}, backend=Down(), dry_run=True)
    monkeypatch.setattr("iaso.judgment.get_backend", lambda core, hook: Up("benign"))
    assert owner_text.NO_CONFLICTS in _conflicts(main, capsys)


def test_a_live_requirement_never_checked_is_named_by_conflicts(
        tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """``check_live`` (capture, one checkout): a new requirement close to a live one, with a
    judge that cannot answer."""
    main, _other = setup(tmp_path)
    result = new_requirement(main, "relay checks none",
                             "A relay pins no stated record, never every stated record.",
                             backend=Down())
    assert any("not checked against SR-005" in line for line in result.lines)
    [mine] = [i for i in result.written if i.startswith("SR-")]
    out = _conflicts(main, capsys)
    assert owner_text.NO_CONFLICTS not in out
    assert "never judged" in out and mine in out and "SR-005" in out


def test_no_judge_and_nothing_noted_is_not_an_all_clear(
        tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    main, _other = setup(tmp_path)
    out = _conflicts(main, capsys)
    assert owner_text.NO_CONFLICTS not in out
    assert "no judge" in out.lower()


def test_json_lists_the_unjudged_pairs(tmp_path: Path,
                                       capsys: pytest.CaptureFixture[str]) -> None:
    import json

    main, _other, mine = _opposite_asks(tmp_path, Down())
    data = json.loads(_conflicts(main, capsys, "--json"))
    assert [(u["record"], u["branch"]) for u in data["unjudged"]] == [(mine, "feat-x")]


def test_a_pair_the_merge_check_could_not_judge_is_kept_for_later(
        tmp_path: Path, capsys: pytest.CaptureFixture[str],
        monkeypatch: pytest.MonkeyPatch) -> None:
    """report-ad0fa55d: the merge passed and nothing said afterwards that the pair was open."""
    from iaso.api import open_core
    from iaso.boundary import premerge

    main, _other = setup(tmp_path)
    result = new_requirement(main, "relay checks none",
                             "A relay pins no stated record, never every stated record.",
                             backend=Up("benign"))
    [mine] = [i for i in result.written if i.startswith("SR-")]
    core = open_core(main)
    monkeypatch.setattr("iaso.judgment.get_backend", lambda core, hook: Down())
    monkeypatch.setattr(premerge, "_reworded", lambda *a: [mine])
    assert premerge._contradictions(core, "HEAD", [], core.index()) == (
        [], [], owner_text.PREMERGE_NOT_JUDGED)
    out = _conflicts(main, capsys)
    assert mine in out and "never judged" in out


def test_a_pair_of_a_branch_that_is_gone_is_dropped(
        tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """report-49645087: a record that only ever lived on a deleted branch was listed for good."""
    main, other = setup(tmp_path)
    new_requirement(other, "relay checks none",
                    "A relay pins no stated record, never every stated record.", backend=Down())
    assert "never judged" in _conflicts(main, capsys)
    branch = "feat-x"
    git(main, "worktree", "remove", "--force", str(other))
    git(main, "branch", "-D", branch)
    assert "never judged" not in _conflicts(main, capsys)
