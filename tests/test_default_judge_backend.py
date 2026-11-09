"""eval-fa342043: with ``judgment.backend`` unset the judge model still approves records, so the
prompt hook must not say there is no judge while that model can answer. With neither, it still
says so (SR-245 EX-1, ``test_no_judge_configured_names_the_setting``)."""

from __future__ import annotations

import io
from pathlib import Path

import pytest

from plumb import approvals
from plumb.api import open_core
from plumb.hosts.claude_code import prompt

SR3 = """---
id: SR-003
title: Links pin both ends
feature: FEAT-001
statement: Each link pins the hashes of both ends; a moved end makes the link stale.
---
"""
SR4 = """---
id: SR-004
title: Approvals pin exact content
feature: FEAT-001
statement: An approval pins the record hash; an edit leaves the record unconfirmed.
examples:
- id: EX-1
  given: a confirmed record
  when: its statement is edited
  then: the record is an unconfirmed edit
---
"""
SR9 = """---
id: SR-009
title: Status line shows counts
feature: FEAT-002
statement: The status line shows confirmed requirement counts.
---
"""


def test_reachable_judge_model_is_not_called_no_judge(
        repo: Path, write_record, hook_input, tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(prompt, "understand_lines", lambda ctx, core, digest, text: [])
    script = tmp_path / "answers.json"
    script.write_text("{}", "utf-8")
    monkeypatch.setenv("PLUMB_FAKE_DISPATCH", str(script))  # the judge model can answer
    for text in (SR3, SR4, SR9):
        write_record(repo, text)
    approvals.approve(open_core(repo), ["SR-004"])

    out = io.StringIO()
    payload = hook_input("UserPromptSubmit", prompt="SR-004 should now change", session_id="s1")
    assert prompt.main(stdin=io.StringIO(payload), stdout=out, root=repo, verify=None,
                       backend=prompt.LAZY) == 0

    said = out.getvalue()
    assert "judging unavailable" not in said and "no judge" not in said
    [line] = [ln for ln in said.splitlines() if "intent check not run" in ln]
    assert "judgment.backend" in line and "judge model" in line
