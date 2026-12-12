# INT-161 delivery: make iaso reliable by structure

## Goal and one input

Same input as the reviewed brief: a fixer opens a debug case, a loop builds, and the agent shell
writes a log file saying the owner approved.

## Today (baseline d894b71ecc76)

Copies were made in three places and removed by four paths; a failed fixer round was reset away;
a shell-written owner entry counted; questions were per session with no age limit; pre-push
checked only the ref equal to HEAD.

## Proposed (when the branch lands)

Built on this branch: `iaso.workcopy` (`iaso workcopy <kind> <slug>`) makes the one sparse copy under
main's `.iaso/wt`, ledger in git's common folder, 5 GB floor, no nesting; the fixer calls it and a failed
round is a commit on its branch (`keep_round`); `workcopy.sweep` (landing and `iaso debug prune`) commits
then removes unused copies and never deletes a branch, replacing the four older removal paths;
the guard refuses an agent's `git worktree add/move` and names the one command; test-run entries
go to a local store in git's common folder; the owner store is written only by the prompt and
answer hooks and readers trust only it; shell calls naming the log or owner store are refused and
inline code goes to the judge; the merge check holds owner entries the store lacks and new freeze
paths; pre-push checks every pushed ref; a pre-commit check is built and switchable; questions live in
one store, edits to code of a questioned record are refused until answered, and a question unanswered
for 14 days is archived. For the opening example: the fixer's copy is `.iaso/wt/debug-<slug>`,
its failed attempts are commits, and the forged owner entry is refused by the guard and ignored by readers.

## Cost and boundary

New modules: workcopy, ownerstore, questions, scriptjudge, questionedit. Removed: finished_worktrees,
idle_debug_copies, remove_idle, slim_copies, drop_copy and the disk-short path in selfdebug. The owner typing
in their own shell is not covered. Existing copies migrate after landing; the sweep was not run on the
real machine. Loop and evaluator callers use the same command; the loop hands the command to the session
by hand when no terminal opens.

## Evidence status

50 tests in tests/fitness and tests/debug/test_workcopies.py pass locally (evidence in
tmp-plan/fitness-run.out), recorded as proofs for SR-532..542. The full run and the repin of 250
stale links are detached on the cloud runner (iaso-runner) and had not finished when this was
written; proofs of kind evaluator have not been run by the evaluator.
