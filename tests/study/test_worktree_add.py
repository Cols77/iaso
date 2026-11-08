"""A study idea filed in main's checkout is added from the worktree that holds the records
(report-209a51fc): the main guard keeps a loop's records in a worktree, so ``plumb study add``
there finds the idea main holds and keeps the worktree's records with their hashes."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from conftest import git

from plumb import study
from plumb.study import cli

ONLY_IN_WT = """---
id: SR-940
title: A merge is held until the owner confirms its records
statement: The merge check holds a merge that touches unconfirmed records.
examples:
- id: EX-1
  given: a branch changes an unconfirmed record
  when: it is merged
  then: the merge is held
links: []
---
"""


def test_add_from_a_worktree_finds_the_idea_filed_in_main(repo: Path, write_record: Any,
                                                          tmp_path: Path) -> None:
    wt = tmp_path / "wt"
    git(repo, "worktree", "add", "-q", "-b", "side", str(wt))
    write_record(wt, ONLY_IN_WT)                 # a record only the worktree has
    slug = study.propose(repo, title="How merges are held", why="asked", depth="md",
                         loop="l", step="clarify", asked=True)
    study.choose(repo, slug, "md")               # the owner's press, in main's checkout
    body = tmp_path / "body.md"
    body.write_text("How merges are held.\n", encoding="utf-8")
    code = cli.run("study", ["add", slug, "--file", str(body), "--records", "SR-940",
                             "--root", str(wt)])
    assert code == 0
    got = study.get(wt, slug)
    assert got["status"] == "new" and [r["id"] for r in got["records"]] == ["SR-940"]
    assert got["records"][0]["hash"]
