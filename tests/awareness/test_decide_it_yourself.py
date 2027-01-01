"""report-5f9ec801: where a clash of two versions is only a hint, the agent told to decide it
itself can record that choice on the decision iaso wrote for it."""

from __future__ import annotations

from pathlib import Path

import pytest

from awareness.gitrepo import add_worktree
from awareness.scenario import capture, change, setup
from iaso import levels
from iaso.api import open_core

pytestmark = pytest.mark.sr("SR-259")


def test_the_choice_the_agent_is_told_to_make_is_not_refused(tmp_path: Path) -> None:
    path = levels.machine_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("preset: trial\n", encoding="utf-8")   # this check is a hint, asks nobody
    main, other = setup(tmp_path)
    change(other, "A relay pins the stated group, named by its title.")
    mine = add_worktree(main, tmp_path / "wt-y", "feat-y")
    said = "\n".join(change(mine, "A relay pins only the records the owner's words affirm.").lines)
    decisions = [r for r in open_core(mine).index().values() if r.kind == "decision"]
    assert len(decisions) == 1, (said, decisions)
    if "Decide it yourself" not in said:
        return                                  # the agent is not told to choose
    capture(mine, {"intent": "INT-001",
                   "updates": [{"id": decisions[0].id, "chosen": "both, combined"}]})
    fields = open_core(mine).index()[decisions[0].id].fields
    assert fields["chosen"] == "both, combined"
    assert "both, combined" not in fields["alternatives"] and len(fields["alternatives"]) == 2
