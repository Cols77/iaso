"""report-26f7cca6: the filed conflict question's recommended option carries a reason, so the
question hook accepts the exact text."""

from __future__ import annotations

from pathlib import Path

from iaso.api import open_core
from iaso.hosts.claude_code.pretool import incomplete_question
from iaso.mergedriver import conflicts
from mergedriver.mdhelpers import conflicted, ex, record


def test_recommended_option_without_why_still_passes_the_question_hook(repo: Path) -> None:
    conflicted(repo, base=record(statement="s", examples=[ex(1)]),
               ours=record(statement="s main", examples=[ex(1)]),
               theirs=record(statement="s branch", examples=[ex(1)]))
    core = open_core(repo)
    (conflict,) = conflicts.open_conflicts(core)
    for why in ("", "it is shorter"):
        conflicts.propose(core, conflict.ic, None, take="ours", why=why)
        (held,) = conflicts.open_conflicts(core)
        q = conflicts.question_of(held)
        assert any("(Recommended)" in o["label"] and why in o["description"]
                   for o in q["options"])
        assert incomplete_question({"questions": [q]}) == ""
