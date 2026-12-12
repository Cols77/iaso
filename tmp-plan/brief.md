# INT-161: make iaso reliable by structure

## Goal and one input

An owner who has run iaso for weeks asks: why do 40 work copies fill the disk, why does a
question appear in three sessions, and why can an agent write "the owner approved" itself?
Input held steady below: **a fixer opens a debug case, a loop builds, and the agent shell writes
a log file saying the owner approved.**

## Today (baseline d894b71ecc76, observed in the code)

- Copies: made by `git worktree add` in selfdebug (`_add_copy`), loops (`understand/loops.py`),
  and a temp tree in `evaluate/proofcheck.py`; removed by four separate paths
  (`finished_worktrees`, `idle_debug_copies`, `remove_idle`, `slim_copies`). Folders such as
  `plumb-wt` are never swept. A failed fixer round is discarded by `_undo` (reset --hard).
- Guard: `guard.denied` refuses owner-only iaso commands; it does not refuse `git worktree add`;
  the main-checkout guard message tells the agent to use `git worktree add`. Shell calls that name
  `.iaso/log` are not refused; the edit tools are.
- Owner word: log entries say `by owner`; readers believe the field. A shell-written entry
  counts. Test-run entries are tracked in git inside each copy (large copies).
- Questions: kept per session under `.iaso/session/*/judge_questions.json`; a command-line run
  or an ended session leaves questions nobody asks; the same question can be asked twice; there
  is no age limit.
- Merge check: holds a freeze or owner setting only through other rules; pre-push checks only the
  ref equal to HEAD.

## Proposed (when the branch lands; reviewed plan, not yet built)

For the same input: the fixer calls `iaso copy make`, getting `.iaso/wt/debug-<slug>` sparse (about
90 MB, no test-run history), with a ledger line naming the case. A failed round is a commit on
`debug/<slug>`. The sweep, at each landing and on demand, commits and removes copies with no
live user, never deleting a branch. The agent's `git worktree add` is refused on Claude Code,
Codex and Hermes, naming the command. The shell write of an owner entry is refused by the guard
(inline code goes to the judge), and even if one reached git, the owner store in git's shared
folder (written only by the prompt and answer hooks) lacks it, so readers ignore it and the
merge check holds it. Questions live in one store; the session that raised one, or the next to
open its loop, asks it once; after 14 days it is archived, its record stays unconfirmed.

## Cost and boundary

New: workcopy, ownerstore and questions modules, one guard row set, one judge call per inline
script. Removed: four sweeping paths and the guard message's old advice. Not covered: the owner
typing in their own shell (nothing refuses it). Existing copies migrate after landing.

## Evidence status

Requirements SR-532..542 are proposed, not shown working. Acceptance tests are in
`tests/fitness/` and fail at the baseline because the interface is absent. Nothing is
delivered yet. Interface names in the tests (`iaso.workcopy`, `iaso.ownerstore`, `iaso.questions`,
`iaso copy make`, `premerge.owner_holds`, `scriptjudge.ask`) are the plan's choices.
