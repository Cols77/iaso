"""report-a6fd219a: a git older than 2.44 hands the merge driver no side labels (``%X %Y`` stay
as typed) and has not written MERGE_HEAD yet; the incoming side is still named by its branch."""

from __future__ import annotations

from pathlib import Path

import pytest

from iaso.mergedriver.driver import labels_of

pytestmark = pytest.mark.sr("SR-256")


def test_the_incoming_side_is_named_by_its_branch_without_labels(
        repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GITHEAD_" + "a" * 40, "feat-x")     # what git merge exports
    assert labels_of(repo, ["%X", "%Y"])[1] == "feat-x"
