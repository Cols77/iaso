"""Case report-5f3a5de0: a step that stages the log while a merge is in progress stages the
entries it wrote itself, never the untracked entries other sessions left in the checkout."""

from __future__ import annotations

import subprocess
from pathlib import Path

from conftest import git

from iaso import log
from iaso.api import open_core
from iaso.mergedriver import conflicts


def _staged(repo: Path) -> set[str]:
    out = subprocess.run(["git", "diff", "--cached", "--name-only"], cwd=repo,
                         capture_output=True, text=True, check=True).stdout
    return {line for line in out.splitlines() if line}


def test_staging_during_a_merge_leaves_other_sessions_entries_untracked(repo: Path) -> None:
    core = open_core(repo)
    # entries of another session, lying untracked in the checkout before the merge
    left = [core.log_append("events", "rejection", {"reason": "left by another session"}),
            core.log_append("evidence", "merge-evidence", {"branch": "x", "head": "abc"})]
    log._WRITTEN.clear()                      # ... written by another process
    git(repo, "checkout", "-q", "-b", "work")
    (repo / "notes.txt").write_text("work\n", encoding="utf-8")
    git(repo, "add", "notes.txt")
    git(repo, "commit", "-q", "-m", "work")
    git(repo, "checkout", "-q", "main")
    git(repo, "merge", "-q", "--no-ff", "--no-commit", "work")

    # a shared kind: a local one (repin, verdict ...) is never staged at all (SR-321)
    own = core.log_append("events", "waiver", {"note": "written by this step"})
    conflicts.stage_choice(core)

    staged = _staged(repo)
    assert f".iaso/log/{own.name}" in staged
    for entry in left:
        assert f".iaso/log/{entry.name}" not in staged
        assert (repo / ".iaso" / "log" / entry.name).is_file()   # kept on disk, untracked
    assert staged == {"notes.txt", f".iaso/log/{own.name}"}
