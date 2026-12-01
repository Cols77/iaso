"""SR-470 (extends SR-267): a question names the thing by title, shows two versions by their
differing words side by side with the shared rest once (DEC-648), and each option says what it
does and what it gives up (DEC-649)."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from iaso.api import open_core
from iaso.mergedriver import conflicts
from mergedriver.mdhelpers import conflicted, ex, record

pytestmark = pytest.mark.sr("SR-470")
SHARED = "The relay pins every stated record."
TAIL = "It never pins a record twice."


def _question(repo: Path, **sides) -> dict:
    conflicted(repo, **sides)
    (conflict,) = conflicts.open_conflicts(open_core(repo))
    return conflicts.question_of(conflict)


def test_ex1_two_versions_differing_in_one_sentence_show_that_sentence_and_the_rest_once(
        repo: Path) -> None:
    def text(middle: str) -> str:
        return f"{SHARED} {middle} {TAIL}"
    q = _question(repo, base=record(statement=text("Base middle."), examples=[ex(1)]),
                  ours=record(statement=text("Main says pin early."), examples=[ex(1)]),
                  theirs=record(statement=text("Branch says pin late."), examples=[ex(1)]))
    asked = q["question"]
    assert "relay checks" in asked and "SR-005" not in asked      # by title, in plain words
    assert "Main says pin early." in asked and "Branch says pin late." in asked
    assert asked.count(SHARED) == 1 and asked.count(TAIL) == 1    # the shared rest once
    assert re.search(r"\[[^\]]*pin early[^\]]*\]|\*\*[^*]*pin early|<[^>]*pin early", asked)


def test_ex2_each_option_says_what_it_does_and_what_it_gives_up(repo: Path) -> None:
    q = _question(repo, base=record(statement="s", examples=[ex(1)]),
                  ours=record(statement="s main", examples=[ex(1, then="main's result")]),
                  theirs=record(statement="s branch",
                                examples=[ex(1, then="the branch's new example")]))
    for option in q["options"]:
        assert re.search(r"\bgives? up\b|\bloses?\b", option["description"], re.I), option
    keep_main = next(o for o in q["options"] if o["label"].startswith("Keep main"))
    assert "the branch's new example" in keep_main["description"]   # what it gives up
