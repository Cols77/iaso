---
title: "Design preview: A deterministic stage freeze replaces the judge-based edit hold"
topic: "Design preview: A deterministic stage freeze replaces the judge-based edit hold"
loop: "9c8f45cb98015ee99aa1fde6"
step: "plan"
depth: "md"
design_preview: "yes"
presentation: {"intent": "INT-170", "baseline": "d16710dadf85abbcf926394688da8c68545dd8b2", "sources": [{"path": "src/iaso/questionedit.py", "object": "d7f4f1643e5021e8cd2e7cdd916252454317267b"}, {"path": "src/iaso/hosts/claude_code/pretool.py", "object": "029751e5796b626212a6577f0923c2644019a499"}], "plan": "# INT-170 plan, third round (P3, P4)\n\nP1 (SR-593), P2 (SR-589), P5 (SR-592) are built and green on this branch; the plan gate passed\nin round one. This round finishes two items the first round's review found incomplete, and\nanswers the round-two review (the loop's own working files must never be frozen).\n\n- P3 (SR-590): Finish the reopen transition: reopen() in src/iaso/stages.py checks the\n  fingerprint first (check_fingerprint, before _write() replaces it), then sets the stage\n  through _write() (unfreezing the old fingerprint's files, taking the new one) while keeping\n  the 'reopened' note; send the owner question through the question store, not only print it;\n  add a test that after reopen from build to clarify the records are writable again and the\n  stage file keeps its fingerprint.\n- P4 (SR-591): Finish shell freeze: stages._frozen_files includes untracked non-ignored files\n  (git ls-files -o --exclude-standard -z) as well as tracked ones, so\n  test_591_frozen_files_are_made_read_only_on_stage_change and test_591_ex2 pass. The loop's\n  own working files get their own row in the access table (owner: the loop, writable at every\n  stage) and are never frozen: root .plan-*, .brief-*, .review-plan-* files and .iaso/studies/;\n  add a failing test that an untracked .plan-*.md stays writable after a reopen to plan and a\n  study file stays writable at build.\n\nAcceptance tests (tests/core/test_stage_freeze.py), failing now for the missing feature:\n- test_590_ex1_reopen_unfreezes_the_records_and_takes_the_new_fingerprint (P3)\n- test_590_ex1_reopen_asks_the_owner_through_the_question_store (P3; reopen takes session=)\n- test_591_ex2_reopen_reports_frozen_files_changed_by_other_means (P3/P4; Reopened.changed,\n  which also proves the check runs before _write() replaces the fingerprint)\n- test_591_frozen_files_are_made_read_only_on_stage_change (P4, existing)\n- test_591_ex2_fingerprint_reports_a_frozen_file_changed_by_other_means (P4, existing)\n- test_591_the_loops_working_files_are_never_frozen (P4, new: untracked .plan-INT-170-r2.md\n  writable after reopen to plan, tracked and untracked studies writable at build, the plan file\n  not in the fingerprint)\n- test_592_the_loops_working_files_have_a_row_writable_at_every_stage (P4, new: access row\n  owner \"loop\" for .plan-/.brief-/.review-plan- files and .iaso/studies/, allowed at all four\n  stages)\n\nDesign choices: a reopen that finds frozen files changed by other means reports them\n(Reopened.changed, printed by iaso intent reopen) and still moves back; it never refuses,\nbecause the reopen is the agent's way out (stall-free, SR-592). advance() keeps refusing.\nThe loop row comes before the records and plans rows (first match wins); .iaso/studies/ leaves\nthe records row, and stages._kind gives the loop's files no frozen kind, so the access table\nand the freeze agree on one list. .findings-* files stay in the plans row.", "previous": "design-preview-9c8f45cb98015ee99aa1fde6-ddb7e11a45fe1092", "revision": "353006e7b562777ff067bb67588864bc9154c1384e39934b132c4e48f46641cc"}
records: [{"id": "INT-170", "title": "A deterministic stage freeze replaces the judge-based edit hold", "hash": "sha256:9127f6cbf683eb31315a31586639c0c35629c97fc646f53f5e85619e0f01a779"}, {"id": "SR-589", "title": "Each loop stage freezes a fixed kind of file or record", "hash": "sha256:fbfc0660790db471338bb8218157f70273ccbd857d676a90fce39cc540676cda"}, {"id": "SR-590", "title": "The only way back a stage is a recorded reopen with a question", "hash": "sha256:7ff2660ba8c27140cbd61f4efa48a2861581fd7b7b74dda4ff760ffeb9a29192"}, {"id": "SR-591", "title": "Shell commands obey the same freeze, checked on paths", "hash": "sha256:9250415006f8ebff1cee7c2cecd05f2841e104109f14ce8df92da6227d2d4296"}, {"id": "SR-592", "title": "The stage machine cannot stall the agent", "hash": "sha256:e96d1ece8febcdcb50887b46fd82d908dd3c67cacddc3dbdda605ab24cc3e573"}, {"id": "SR-593", "title": "One table names each kind of file, its owner and when it may be...", "hash": "sha256:7cb62c4cb614d68580c3c5756b6e186b4bf50d0010347dadde3628f7ae650929"}, {"id": "DEC-865", "title": "Should the stage freeze replace the judge-based edit hold completely?", "hash": "sha256:2529d7c5b15cb2f508ed8c3f6c6d9192d4247dce61b027622bcf419cd8cfc01a"}, {"id": "DEC-866", "title": "Does the stage freeze change SR-198's rule that a turn is held...", "hash": "sha256:06ae31a1d4cf21777b74f5159ef6f54f42c2467b2d5c5f61245a3b11fb316cf7"}, {"id": "DEC-867", "title": "Does freezing the intent's records at build change SR-227's...", "hash": "sha256:f1dcc68545577a84545d94e75f0b4e74175784adb8c87b624203c8863c09f031"}]
status: "opened"
---

# INT-170 round three: the way back unfreezes, new files freeze, the loop's own files never do

**Goal.** INT-170 replaces the judge-based edit hold with a stage freeze decided by stage and
path alone, with one table saying who owns each kind of file. Three gaps remain on this branch:
going back a stage leaves files locked, a brand-new source file is never locked, and once new
files are locked, the loop's own working files (its plan, brief and studies) would be locked
too, stalling the loop that writes them.

**One input, held steady.** The loop is at *build*. The agent finds that requirement SR-589's
wording (an existing record of this intent) is wrong and runs
`iaso intent reopen --intent INT-170 --to clarify --reason "SR-589 wording is wrong"`.
Separately, during *clarify*, the agent creates a new file `src/a.py` that git does not track
yet; and the loop keeps an untracked plan file `.plan-INT-170-r2.md` at the worktree root and
a study `.iaso/studies/who-may-write.md`.

| | At the baseline (main, d16710dad) | On the branch today (round one) | When this round lands |
|---|---|---|---|
| Who holds an edit | `questionedit.blocks_edit` in `pretool.py`: a path linked to a record the judge still asks about is refused (judge-based) | `stages.frozen`: stage + path only | unchanged |
| `iaso intent reopen` | does not exist | moves the stage file back, records the reason, prints one question | first checks the fingerprint, then also unfreezes: the records made read-only at build become writable again; code is made read-only for clarify |
| Stage file after reopen | n/a | `{"stage", "reopened"}`, fingerprint lost | `{"stage", "fingerprint", "reopened"}` |
| Owner question | n/a | printed only | also stored in the question store (`questions.raise_`) under the session, linked to the intent, so it is asked once and survives the turn |
| New untracked `src/a.py` at clarify | n/a | not locked, not fingerprinted (only `git ls-files` tracked files) | made read-only and fingerprinted (tracked + untracked non-ignored files) |
| A frozen file changed by other means, then reopen | n/a | not noticed | reported by the reopen (`Reopened.changed`, printed); the reopen still happens |
| `.plan-INT-170-r2.md`, `.brief-…`, `.review-plan-…` | no stage freeze: writable | access row `plans` (owner: intent) refuses them from build; tracked ones read-only at clarify/plan as "code" | own access row `loop` (owner: the loop), writable at every stage, never made read-only, not in the fingerprint |
| `.iaso/studies/who-may-write.md` | no stage freeze: writable | access row `records`: refused and read-only at build, where `iaso study propose` writes | in the `loop` row: writable at every stage |

Evidence: baseline behaviour from `src/iaso/questionedit.py` and
`src/iaso/hosts/claude_code/pretool.py` at d16710dad (`stages.py` and `access.py` do not exist
there). "Branch today" from `src/iaso/stages.py` and `src/iaso/access.py` at this branch's
HEAD: `reopen()` writes the stage file directly instead of calling `_write()`; `_frozen_files()`
runs `git ls-files -z` only; `_kind()` calls every path outside `.iaso/` "code" and
`.iaso/studies/` "records". "When this round lands" is the reviewed plan, backed by seven
failing acceptance tests in `tests/core/test_stage_freeze.py`; nothing in that column is shown
working yet.

**Why this way.** Reusing `_write()` makes reopen the same transition as a gate advance (unlock
old set, lock new set, store fingerprint), so there is one place that changes locks; the
fingerprint is checked before `_write()` replaces it. The question goes through the existing
store rather than a new channel. The loop's files get one row in the access table and the
freeze reads the same list, so the table and the locks cannot disagree.

**Cost and boundary.** A reopen that finds outside changes reports them and does not refuse:
the reopen is the agent's way out of a freeze, and refusing it would leave the agent stuck
(SR-592). `advance()` still refuses on a changed fingerprint. Listing untracked files adds one
`git ls-files -o` call per stage change. The loop's plan, brief and studies are no longer held
at build: they are the loop's working notes, and the plan gate pins the plan it reviewed by
revision. `.findings-*` files stay frozen from build. Files written by shell commands with
computed paths are still caught only by the fingerprint, not the hook.

**Status and next boundary.** P1, P2, P5 built and green. P3 and P4 tests written and failing
for the missing feature. Next: build P3 and P4, then prove SR-589..593 with the evaluator.

Written from: INT-170 A deterministic stage freeze replaces the judge-based edit hold, SR-589 Each loop stage freezes a fixed kind of file or record, SR-590 The only way back a stage is a recorded reopen with a question, SR-591 Shell commands obey the same freeze, checked on paths, SR-592 The stage machine cannot stall the agent, SR-593 One table names each kind of file, its owner and when it may be..., DEC-865 Should the stage freeze replace the judge-based edit hold completely?, DEC-866 Does the stage freeze change SR-198's rule that a turn is held..., DEC-867 Does freezing the intent's records at build change SR-227's...
