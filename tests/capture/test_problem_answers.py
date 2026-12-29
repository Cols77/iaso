"""SR-630 EX-2: the intent keeps the owner's answers on the problem."""

from __future__ import annotations

from pathlib import Path

import pytest

from iaso.api import open_core
from iaso.capture.capture import capture
from iaso.capture.records import CaptureError
from iaso.understand import coverage

SAID = {"who": "people new to the project", "situation": "their first loop",
        "hurts": "the questions start with details", "success": "they agree before the plan",
        "out_of_scope": "a chat"}


@pytest.mark.sr("SR-630")
def test_ex2_the_intent_holds_each_answer_and_a_correction_keeps_the_others(repo: Path) -> None:
    capture(open_core(repo), {"intent": {"quote": "agree first", "problem": SAID}})
    core = open_core(repo)
    assert core.index()["INT-001"].fields["problem"] == SAID
    assert coverage._inputs(core, "s", "INT-001", [], "")["intent"]["problem"] == SAID
    capture(core, {"updates": [{"id": "INT-001", "problem": {"who": "everyone"}}]})
    assert open_core(repo).index()["INT-001"].fields["problem"] == {**SAID, "who": "everyone"}


@pytest.mark.sr("SR-630")
def test_an_unknown_topic_is_refused_not_dropped(repo: Path) -> None:
    with pytest.raises(CaptureError, match="out_of_scope"):
        capture(open_core(repo), {"intent": {"quote": "agree", "problem": {"scope": "a chat"}}})
