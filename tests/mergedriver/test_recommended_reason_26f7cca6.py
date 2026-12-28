"""report-26f7cca6: the question hook accepts the conflict question iaso builds: a recommended
option carries the reason given, and with no reason given no option is recommended."""

from __future__ import annotations

from pathlib import Path

from iaso.api import open_core
from iaso.hosts.claude_code.pretool import incomplete_question
from iaso.mergedriver import conflicts
from mergedriver.mdhelpers import conflicted, ex, record


def _asked(repo: Path, why: str) -> dict:
    conflicted(repo, base=record(statement="s", examples=[ex(1)]),
               ours=record(statement="s main", examples=[ex(1)]),
               theirs=record(statement="s branch", examples=[ex(1)]))
    core = open_core(repo)
    (conflict,) = conflicts.open_conflicts(core)
    conflicts.propose(core, conflict.ic, None, take="ours", why=why)
    (conflict,) = conflicts.open_conflicts(core)
    return conflicts.question_of(conflict)


def test_a_reason_without_a_reason_word_is_shown_and_passes_the_question_hook(repo: Path) -> None:
    q = _asked(repo, "it is shorter")
    (marked,) = [o for o in q["options"] if "(Recommended)" in o["label"]]
    assert marked["description"].endswith("Recommended: it is shorter")
    assert incomplete_question({"questions": [q]}) == ""


def test_with_no_reason_no_option_is_recommended(repo: Path) -> None:
    q = _asked(repo, "")
    assert "recommended" not in str(q).lower()
    assert incomplete_question({"questions": [q]}) == ""
