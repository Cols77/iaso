"""The comparison of recipes from saved runs (``iaso evaluate compare``): correct work, then cost,
then time and interruptions; undecided when the runs are too few."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from iaso.evaluate import compare

pytestmark = pytest.mark.sr("SR-717")
MODEL = "claude-opus-5-6"


def _runs(arm: str, right: int, n: int = 20, *, model: str = MODEL, **over: Any) -> list[dict]:
    """``n`` tasks, the first ``right`` of them solved."""
    return [{"case": f"task-{i:02}", "arm": arm, "recipe": {"agent": model}, "hash": arm,
             "right": i < right, "usd": 1.0, "seconds": 600, "questions": 0, **over}
            for i in range(n)]


def test_ex1_as_many_right_the_cheaper_one_is_proposed_even_when_slower() -> None:
    dear, cheap = _runs("dear", 18), _runs("cheap", 18, usd=0.5, seconds=1500)
    (row,) = compare.report([*dear, *cheap])
    assert row["proposed"] == "cheap"
    assert "$0.50 against $1.00" in row["pairs"][0]["why"]


def test_ex2_clearly_more_right_wins_and_its_extra_cost_is_beside_it() -> None:
    (row,) = compare.report([*_runs("strict", 19, usd=3.0), *_runs("light", 10)])
    assert row["proposed"] == "strict"
    assert row["pairs"][0]["why"] == "9 more of 20 tasks right, for $2.00 more a task"


@pytest.mark.parametrize(("a", "b", "n"), [(7, 5, 8), (8, 8, 8), (20, 17, 20)])
def test_ex3_too_few_runs_are_undecided_and_say_how_many_more_would_tell(
        a: int, b: int, n: int) -> None:
    (row,) = compare.report([*_runs("one", a, n), *_runs("two", b, n, usd=0.1)])
    (pair,) = row["pairs"]
    assert row["proposed"] == "" and pair["better"] == "" and pair["more"] > 0
    said = compare.show([row])
    assert f"about {pair['more']} more runs of each would tell" in said
    assert "no change proposed" in said
    m = n + pair["more"]        # the same split, with that many more, does settle it
    got = compare.compare(_runs("one", round(a * m / n), m), _runs("two", round(b * m / n), m,
                                                                   usd=0.1))
    assert got.better


def test_ex4_a_proposal_changes_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                        capsys: pytest.CaptureFixture[str]) -> None:
    from iaso import levels

    for k, run in enumerate([*_runs("a", 18, model="local"), *_runs("b", 5, model="local")]):
        (tmp_path / f"{k:03}").mkdir()
        (tmp_path / f"{k:03}" / "run.json").write_text(json.dumps(run))
    before = levels.machine()
    assert compare.main([str(tmp_path)]) == 0
    assert "proposed default: a; nothing changes without the owner's yes" \
        in capsys.readouterr().out
    assert levels.machine() == before and not levels.machine_file().exists()


def test_time_and_questions_decide_together_when_work_and_cost_are_level() -> None:
    quiet, asks = _runs("quiet", 18, seconds=900), _runs("asks", 18, seconds=600, questions=2)
    assert compare.compare(quiet, asks).better == "quiet"
    assert compare.compare(quiet, _runs("same", 18, seconds=880)) == compare.Answer(
        "", "no difference that matters in 20 tasks")


def test_models_are_never_mixed_and_the_best_must_beat_every_other() -> None:
    rows = compare.report([
        *_runs("strict", 19, usd=3.0, model="small"), *_runs("light", 8, model="small"),
        *_runs("strict", 19, usd=3.0, model="big"), *_runs("light", 19, model="big"),
        *_runs("new", 3, 3, model="big")])
    assert [(r["model"], r["proposed"]) for r in rows] == [("big", ""), ("small", "strict")]


def test_a_recipe_changed_between_its_runs_is_not_counted_as_one() -> None:
    with pytest.raises(ValueError, match="light was changed"):
        compare.report([*_runs("light", 3, 3), *_runs("light", 3, 3, hash="other")])


def test_only_tasks_both_ran_count_and_repeats_are_paired_in_order() -> None:
    a, b = _runs("a", 2, 2), _runs("b", 3, 3)
    assert len(compare.pairs([*a, *a], b)) == 2
    assert len(compare.pairs([*a, *a], [*b, *b])) == 4
    assert compare.compare(a, _runs("b", 1, 1, case="other")).why == "they ran no task in common"


@pytest.mark.parametrize("n", [4, 12, 30])
def test_ex3_each_winning_as_often_alone_still_says_how_many_more_runs_would_tell(n: int) -> None:
    a, b = _runs("one", n), _runs("two", n)
    a, b = a[:n], b[:n]
    a[0]["right"] = b[1]["right"] = False
    (row,) = compare.report([*a, *b])
    (pair,) = row["pairs"]
    if pair["better"] == "" and "can't tell" in pair["why"]:
        assert pair["more"] > 0 and f"about {pair['more']} more runs" in compare.show([row])
    else:
        assert n == 30      # enough: as good as each other


def test_so_many_more_runs_as_said_do_settle_it() -> None:
    more = compare._more(1, 1, 4)
    k = (4 + more) // 4
    assert compare._as_good(k, k, 4 + more) and not compare._as_good(1, 1, 4)
