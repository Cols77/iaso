"""report-5efc95d7: an unsure reply the agent is told to decide on must not dead-end at capture."""

from __future__ import annotations

import re

import pytest
from host.test_question_non_answer import _answers, core
from host.test_unsure_reply import SAID, SECOND, reader, reply
from understand import test_read_job

from iaso import levels
from iaso.api import open_core
from iaso.capture.capture import capture
from iaso.capture.records import CaptureError

__all__ = ["core"]
pytestmark = pytest.mark.sr("SR-468")


def test_an_unsure_reply_can_be_linked_or_the_refusal_says_what_to_do(
        repo, hook_input, core, monkeypatch):
    levels.machine_file().parent.mkdir(parents=True, exist_ok=True)
    levels.machine_file().write_text("preset: trial\n", encoding="utf-8")
    monkeypatch.setattr(test_read_job, "SESSION", "test-session")   # the hook's session
    request = test_read_job.log_prompt(open_core(repo), "Settle which version holds")
    reader(monkeypatch, option=SECOND)
    assert "Decide" in reply(repo, hook_input, SAID)
    source = list(_answers(repo))[-1]

    try:
        capture(open_core(repo), {"updates": [{"id": "SR-001"}], "answer_links": [
            {"source": source.digest, "target": "SR-001", "point": "which version holds"}]},
            prompt_digest=request)
    except CaptureError as refused:
        assert re.search(r"\b(ask|leave|without|instead|capture|drop|remove|quote)",
                         str(refused), re.I), f"the refusal names no next step: {refused}"
