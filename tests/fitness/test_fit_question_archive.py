"""SR-542: ``iaso question archive`` closes old questions: a dry run by default, and with
``--apply`` only closable store entries, never a LIVE one or one the judge is still reading."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from core.test_log_compaction import ex, record

from iaso import questions, questiontriage
from iaso.understand import judge

AT = "2026-12-10T00:00:00Z"


@pytest.fixture
def two(repo: Path, write_record) -> Path:
    for n in (1, 2):
        write_record(repo, record(f"SR-00{n}", "rule", statement="s", examples=[ex(1)]))
    return repo


def verdicts(root: Path) -> dict[str, str]:
    return {r.key: r.verdict for r in questiontriage.triage(root)}


def filed(root: Path, key: str, records: list[dict]) -> None:
    """A judge question file of a session, as the judge writes it."""
    path = judge.questions_path(root, "S1")
    path.parent.mkdir(parents=True, exist_ok=True)
    old = json.loads(path.read_text(encoding="utf-8")) if path.exists() else []
    path.write_text(json.dumps([*old, {"key": key, "records": records, "at": AT}]),
                    encoding="utf-8")


@pytest.mark.sr("SR-542")
def test_a_question_asked_at_an_old_hash_is_outdated_and_a_current_one_live(two: Path) -> None:
    from iaso.api import open_core

    filed(two, "old hash", [{"id": "SR-001", "hash": "sha256:old"}])
    filed(two, "same hash", [{"id": "SR-002", "hash": open_core(two).index()["SR-002"].hash}])
    assert verdicts(two) == {"old hash": "OUTDATED", "same hash": "LIVE"}


@pytest.mark.sr("SR-542")
def test_of_two_near_same_questions_the_newest_stays(two: Path) -> None:
    questions.raise_(two, "S1", "which wording should stand for the rule?", ["SR-001"], at=AT)
    questions.raise_(two, "S1", "which wording should stand for the rule", ["SR-001"],
                     at="2026-12-11T00:00:00Z")
    assert verdicts(two) == {"which wording should stand for the rule?": "DUPLICATE",
                             "which wording should stand for the rule": "LIVE"}


@pytest.mark.sr("SR-542")
def test_a_named_live_question_is_refused_and_nothing_moves(two: Path, capsys) -> None:
    questions.raise_(two, "S1", "still live?", ["SR-001"], at=AT)
    assert questiontriage.archive(two, ["still live"], apply=True) == 1
    assert "refused" in capsys.readouterr().out
    assert [q["key"] for q in questions.open_(two)] == ["still live?"]


@pytest.mark.sr("SR-542")
def test_a_question_the_judge_is_reading_is_refused(two: Path) -> None:
    questions.raise_(two, "S1", "being read", ["SR-001"], at=AT)
    questions.mark_judging(two, "SR-001")
    assert questiontriage.archive(two, ["being read"], apply=True) == 1
    with pytest.raises(ValueError):
        questions.archive_keys(two, ["being read"], "test")
    assert [q["key"] for q in questions.open_(two)] == ["being read"]


@pytest.mark.sr("SR-542")
def test_a_dry_run_changes_nothing_and_apply_archives_only_the_closable(two: Path,
                                                                        capsys) -> None:
    questions.raise_(two, "S1", "gone record", ["SR-999"], at=AT)
    questions.raise_(two, "S1", "false hold: type /iaso go to release the hold", ["SR-001"],
                     at=AT)
    questions.raise_(two, "S1", "live one", ["SR-002"], at=AT)
    assert questiontriage.archive(two, [], apply=False) == 0
    assert "would be archived" in capsys.readouterr().out
    assert len(questions.open_(two)) == 3 and questions.archived(two) == []
    assert questiontriage.archive(two, [], apply=True) == 0
    assert [q["key"] for q in questions.open_(two)] == ["live one"]
    assert sorted(q["key"] for q in questions.archived(two)) == [
        "false hold: type /iaso go to release the hold", "gone record"]
