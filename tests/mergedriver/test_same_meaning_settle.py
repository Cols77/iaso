"""SR-469 (DEC-646, DEC-662): the same-meaning settling's edges: an unreachable or doubtful
judge, a conflict over several fields, main's wording kept whichever side main is in the merge,
and a listing that never writes."""

from __future__ import annotations

from pathlib import Path

import pytest
from understand.fakes import FakeDispatcher

from iaso.api import open_core
from iaso.mergedriver import conflicts, merge_texts
from mergedriver.mdhelpers import Counter, conflicted, ex, parse, record

pytestmark = pytest.mark.sr("SR-469")
SR = ".iaso/requirements/SR-005.md"
BASE = dict(statement="A relay pins every stated record.", scope="all records", examples=[ex(1)])
MAIN_WORDS = "A relay pins all the stated records."
BRANCH_WORDS = "Every stated record is pinned by a relay."


def _judge(monkeypatch: pytest.MonkeyPatch, fake: FakeDispatcher) -> FakeDispatcher:
    monkeypatch.setattr("iaso.understand.dispatch.configured", lambda *a, **k: fake)
    return fake


def _same(job):
    return {"verdict": "same", "same_meaning": True, "equivalent": True, "answer": "same"}


def _statement_conflict(repo: Path, labels: tuple[str, str] = ("main", "feat-x")) -> None:
    main_side = record(**{**BASE, "statement": MAIN_WORDS})
    branch_side = record(**{**BASE, "statement": BRANCH_WORDS})
    ours, theirs = (main_side, branch_side) if labels[0] == "main" else (branch_side, main_side)
    conflicted(repo, base=record(**BASE), ours=ours, theirs=theirs, labels=labels)


def test_an_unreachable_judge_leaves_the_conflict_for_the_owner(
        repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _judge(monkeypatch, FakeDispatcher().failing())
    _statement_conflict(repo)
    assert len(conflicts.conflict_rows(open_core(repo), hook=False, settle=True)) == 1


def test_a_judge_that_finds_different_meanings_leaves_the_conflict_for_the_owner(
        repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _judge(monkeypatch, FakeDispatcher(script=lambda job: {
        "verdict": "different", "same_meaning": False, "equivalent": False, "answer": "no"}))
    _statement_conflict(repo)
    assert len(conflicts.conflict_rows(open_core(repo), hook=False, settle=True)) == 1


def _several_fields(repo: Path) -> None:
    conflicted(repo, base=record(**BASE),
               ours=record(**{**BASE, "statement": MAIN_WORDS, "scope": "every record"}),
               theirs=record(**{**BASE, "statement": BRANCH_WORDS, "scope": "records, all"}))


def test_a_conflict_over_several_fields_is_settled_when_all_say_the_same(
        repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _judge(monkeypatch, FakeDispatcher(script=_same))
    _several_fields(repo)
    assert conflicts.conflict_rows(open_core(repo), hook=False, settle=True) == []
    data, body = parse((repo / SR).read_text(encoding="utf-8"))
    assert (data["statement"], data["scope"]) == (MAIN_WORDS, "every record")
    assert BRANCH_WORDS in body and "records, all" in body       # both other wordings noted


def test_one_differing_field_among_several_leaves_the_whole_conflict_open(
        repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def script(job):
        same = job.inputs["field"] == "statement"
        return {"verdict": "same", "same_meaning": same, "equivalent": same, "answer": "x"}

    _judge(monkeypatch, FakeDispatcher(script=script))
    _several_fields(repo)
    assert len(conflicts.conflict_rows(open_core(repo), hook=False, settle=True)) == 1
    assert "conflict" in parse((repo / SR).read_text(encoding="utf-8"))[0]   # nothing written


@pytest.mark.parametrize("labels", [("main", "feat-x"), ("feat-x", "main")])
def test_main_wording_is_kept_whichever_side_main_is_in_the_merge(
        repo: Path, monkeypatch: pytest.MonkeyPatch, labels: tuple[str, str]) -> None:
    _judge(monkeypatch, FakeDispatcher(script=_same))
    _statement_conflict(repo, labels)
    assert conflicts.conflict_rows(open_core(repo), hook=False, settle=True) == []
    data, body = parse((repo / SR).read_text(encoding="utf-8"))
    assert data["statement"] == MAIN_WORDS
    assert f"Other wording of What it says (feat-x): {BRANCH_WORDS}" in body


@pytest.mark.parametrize("labels", [("main", "feat-x"), ("feat-x", "main")])
def test_the_bookkeeping_of_main_is_kept_whichever_side_main_is_in_the_merge(
        labels: tuple[str, str]) -> None:
    main_side, branch_side = record(**BASE, status="proposed"), record(**BASE, status="confirmed")
    ours, theirs = (main_side, branch_side) if labels[0] == "main" else (branch_side, main_side)
    result = merge_texts(record(**BASE, status="draft"), ours, theirs, labels=labels,
                         reserve_ic=Counter(), main="main")
    data, body = parse(result.text)
    assert result.conflict is None and data["status"] == "proposed"
    assert "Other status (feat-x): confirmed" in body


def test_listing_the_conflicts_writes_nothing(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake = _judge(monkeypatch, FakeDispatcher(script=_same))
    _statement_conflict(repo)
    before = (repo / SR).read_text(encoding="utf-8")
    assert len(conflicts.conflict_rows(open_core(repo), hook=False)) == 1
    assert (repo / SR).read_text(encoding="utf-8") == before and not fake.ran()


def test_the_conflicts_command_settles_a_same_meaning_clash_and_asks_nothing(
        repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    from iaso.mergedriver.cli import _conflicts
    from iaso.present import owner_text

    _judge(monkeypatch, FakeDispatcher(script=_same))
    _statement_conflict(repo)
    assert _conflicts(["--root", str(repo)]) == 0
    out = capsys.readouterr().out
    # nothing is asked; with no conflict judge configured in this repository the line says
    # that too and is not the all-clear (report-6b5d0287)
    assert "Conflict on" not in out
    assert owner_text.NO_CONFLICTS in out or owner_text.NO_JUDGE_NO_CLEAR.split("(")[0] in out
    assert parse((repo / SR).read_text(encoding="utf-8"))[0]["statement"] == MAIN_WORDS


def test_settling_inside_a_real_merge_stages_the_record_with_its_note(
        repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import subprocess

    from conftest import git

    _judge(monkeypatch, FakeDispatcher(script=_same))
    git(repo, "checkout", "-q", "-b", "work")
    (repo / "notes.txt").write_text("work\n", encoding="utf-8")
    git(repo, "add", "notes.txt")
    git(repo, "commit", "-q", "-m", "work")
    git(repo, "checkout", "-q", "main")
    git(repo, "merge", "-q", "--no-ff", "--no-commit", "work")
    _statement_conflict(repo)
    assert conflicts.conflict_rows(open_core(repo), hook=False, settle=True) == []
    staged = subprocess.run(["git", "show", f":{SR}"], cwd=repo, capture_output=True,
                            text=True, check=True).stdout
    assert staged == (repo / SR).read_text(encoding="utf-8")
    assert f"Other wording of What it says (feat-x): {BRANCH_WORDS}" in staged
