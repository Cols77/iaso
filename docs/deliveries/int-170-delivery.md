# INT-170 delivery

Status: historical. How the delivered work of INT-170 compares with its opening example.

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

- The gates move the stage: `iaso intent gate` and `iaso intent done` call
  `stages.set_stage`/`advance`; landing (`premerge._withdraw_merged`) and `iaso intent drop`
  call `stages.close`, so a landed or dropped loop leaves nothing locked. iaso's own record
  writes (proof evidence, links, judge outcomes) lift the read-only bit and refresh the
  fingerprint. A record is written through `iaso capture` alone: Edit, Write and shell writes
  to a record are refused at every stage naming capture (DEC-876). A clarify refusal names the
  gate, not a reopen.

Differs from the example: the independent evaluator (2026-12-14, second run) saw the loop
through clarify, plan, build and proven, the reopen, the fingerprint and the landing close
working, and SR-594's question hold. Not verified: (1) a shell write into `.iaso/log` is
refused with the plain store text, without the log row and its owner, because the hook does
not decide from `access.decide_command` (SR-593 EX-2); (2) `cp src/a.py /tmp/x` is refused
for its source, a read (SR-591). Both fixes are in `pretool.py`, whose edit is held by an open
judge question on SR-223. The hand-edit path of the early conflict question (SR-259) is
retired by DEC-876; the judge put SR-259's wording to the owner. A squash-merged loop at
proven stays locked: drop refuses past build.
