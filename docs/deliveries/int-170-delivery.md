# INT-170 delivery

Opening example: the loop is at build. The agent finds that requirement SR-589's wording is
wrong and runs `iaso intent reopen --intent INT-170 --to clarify --reason "SR-589 wording is wrong"`.
Separately, at clarify, the agent creates an untracked `src/a.py`; the loop keeps an untracked
plan `.plan-INT-170-r2.md` at the worktree root and a study under `.iaso/studies/`.

Delivered:
- Edits are held by stage and path alone (`src/iaso/stages.py`), read from one access table
  (`src/iaso/access.py`); a refusal names the row, its owner and the one next step. The
  judge-based edit hold (`questionedit.blocks_edit`) no longer refuses edits.
- Reopen checks the fingerprint first, reports frozen files changed by other means, then moves
  the stage through the same transition as a gate advance: the records frozen at build become
  writable, code is made read-only for clarify, the stage file keeps a fresh fingerprint and the
  reopened note, and the owner question goes into the question store under the session.
- The new untracked `src/a.py` is made read-only and fingerprinted at clarify (tracked and
  untracked non-ignored files).
- The loop's own files (root `.plan-*`, `.brief-*`, `.review-plan-*`, `.iaso/studies/`) have
  their own row, owner the loop, writable at every stage and never frozen.
- Shell commands writing frozen paths or iaso's log are refused by the hook.

Differs from the example: none in behaviour. The link SR-591 -> INT-170 is still stale: the
link judge reads the intent as no longer backing SR-591's shell-freeze specifics, which needs
the owner's answer. Files written by shell commands with computed paths are caught only by
the fingerprint, not the hook.
