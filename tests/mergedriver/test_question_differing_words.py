"""SR-470: a conflict question shows differing words side by side and each option's cost."""

from __future__ import annotations

from pathlib import Path

import pytest

from iaso.api import open_core
from iaso.mergedriver import open_conflicts
from iaso.mergedriver.conflicts import question_of
from mergedriver.mdhelpers import conflicted, ex, record

pytestmark = pytest.mark.sr("SR-470")


def _question(repo: Path, base: str, ours: str, theirs: str) -> dict:
    conflicted(repo, base=base, ours=ours, theirs=theirs)
    (conflict,) = open_conflicts(open_core(repo))
    return question_of(conflict)


def test_ex1_title_and_differing_words_side_by_side_rest_once(repo: Path) -> None:
    q = _question(repo, record(statement="It checks the relay every day at noon."),
                  record(statement="It checks the relay every day at dawn."),
                  record(statement="It checks the relay every day at dusk."))
    text = q["question"]
    assert '"relay checks"' in text and "SR-" not in text
    assert "[main: dawn. | feat-x: dusk.]" in text
    assert text.count("It checks the relay every day at") == 1


def test_ex2_each_option_says_what_it_does_and_gives_up(repo: Path) -> None:
    # both sides rewrite EX-1, so the example conflicts: a one-sided new example merges in
    # and no option gives it up
    q = _question(repo, record(statement="s", examples=[ex(1)]),
                  record(statement="s1", examples=[ex(1, "an empty shelf", "it totals", "zero")]),
                  record(statement="s2", examples=[ex(1, "a cart", "it totals", "the sum")]))
    said = {o["label"]: o["description"] for o in q["options"]}
    keep_main = next(d for lab, d in said.items() if "main" in lab)
    assert "Gives up:" in keep_main and "a cart" in keep_main
    assert all("Gives up:" in d or "dropped" in d or "neither" in d.lower() for d in said.values())


def test_ex3_changes_a_word_or_two_apart_join_into_one_pair(repo: Path) -> None:
    q = _question(repo, record(statement="A green small cube."),
                  record(statement="A red big round."),
                  record(statement="A blue big square."))
    assert "[main: red big round. | feat-x: blue big square.]" in q["question"]
