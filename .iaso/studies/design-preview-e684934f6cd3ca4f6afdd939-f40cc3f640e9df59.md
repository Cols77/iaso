---
title: "Design preview: Make iaso reliable by structure: each thing iaso keeps (work..."
topic: "Design preview: Make iaso reliable by structure: each thing iaso keeps (work..."
loop: "e684934f6cd3ca4f6afdd939"
step: "plan"
depth: "md"
design_preview: "yes"
presentation: {"intent": "INT-161", "baseline": "d894b71ecc76a0b5809daa71b454577ec8c87b08", "sources": [{"path": "src/iaso/selfdebug.py", "object": "fd5d66f1467553527a1c4075959e99c5091d3529"}, {"path": "src/iaso/guard.py", "object": "835f719a087eb85779f119715d6892f0d20ca38a"}, {"path": "src/iaso/main_guard.py", "object": "1999dfc4b5f71d33c512a6be67c966ea6bc1cbea"}, {"path": "src/iaso/boundary/landing.py", "object": "472dfd792205854afe495deefbeff5706eafa2d4"}, {"path": "src/iaso/boundary/prepush.py", "object": "8b88cc17f8ea7dbc0e2bdfcefcb8a5c28e127791"}], "plan": "# Plan for INT-161\n\n- P1 (SR-532): one iaso command (`iaso copy make`, module workcopy) makes every work copy under .iaso/wt/<kind>-<slug>, sparse without test-run history and cache, ledger in git common dir naming who it serves; selfdebug, loops and evaluate/proofcheck call it; refuses nesting and low disk (5 GB floor).\n- P2 (SR-533): shared pre-tool guard (guard.py / main_guard.py) refuses an agent's git worktree add/move on Claude Code, Codex, Hermes; the main guard message names the one command.\n- P3 (SR-534): every fixer round and loop build step ends committed on its branch, failed ones included.\n- P4 (SR-535): one sweep at landing and on demand: an unused copy (ledger plus live pid / VM job / fixer / open loop or case) gets its work committed on its branch (detached head or deleted branch: a new branch named after the copy), then is removed; never deletes a branch; ignored work-like files keep the copy (DEC-631); replaces finished_worktrees, idle_debug_copies, remove_idle, slim_copies and the fixer's idle removal; covers sibling-wt and nested copies.\n- P5 (SR-536): test-run entries go to a local store in git common dir shared by copies, untracked; other log kinds stay tracked (DEC-793, DEC-798).\n- P6 (SR-537): owner store in git common dir written only by the prompt and question-answer hooks; confirm.py, ownerconfig, evaluatorpref, verify/policy and approvals trust only entries present there.\n- P7 (SR-538): the guard refuses shell calls naming .iaso/log or the owner store; shell calls running inline or script code go to the judge, which blocks owner-word forging; pytest and similar are not judged; the main guard also covers python heredocs and git restore.\n- P8 (SR-539): merge check holds owner entries, settings and waivers the owner store lacks, and lists and holds new freeze paths; pre-push checks every pushed ref; a pre-commit check is built, on or off in iaso's config menu.\n- P9 (SR-540): one question store in git common dir; a session asks the questions it raised and those on records its branch, loop or case touches; cli runs belong to the session that ran them; an ended session's questions are asked by the next session opening that branch, loop or case before its first edit; no double asking.\n- P10 (SR-541): building waits for the judge on its records; a later judge question stops the session at its next step; edits to code linked to questioned records are refused until answered.\n- P11 (SR-542): unanswered 14 days: closed into an archive, never asked again; superseded-record questions archived at once; waiting questions over 14 days archived once at landing; status shows the oldest waiting question's age.", "previous": "", "revision": "f40cc3f640e9df596f0c7c2d6617a48e720f27fd64689042b29eaa0917e4d0db"}
records: [{"id": "INT-161", "title": "Make iaso reliable by structure: each thing iaso keeps (work...", "hash": "sha256:695b57e71b7c8e15c87efb24a5ef161cbce27343d93b3c589f2cb1587fca3e9c"}, {"id": "SR-532", "title": "One command makes every work copy, in one place and one shape", "hash": "sha256:004869b222a0c44489ab0409093114f81252df7bec218318b0fad214ca117e93"}, {"id": "SR-533", "title": "Agents cannot make a work copy any other way", "hash": "sha256:f0c1dbfd6f9046acfac4d30b4caba11c58fbb3d588df5edd51c72ee04653660e"}, {"id": "SR-534", "title": "Every attempt is committed on its branch", "hash": "sha256:e0ced6437ebbeaf971755ecc852e4f86dca596b4c651a873345bd3ccf85955a6"}, {"id": "SR-535", "title": "One sweep, one rule, replacing every cleanup", "hash": "sha256:377be6e1f5302882c83a7693574e50c3d91ff5dcce492d352efaf786017ea299"}, {"id": "SR-536", "title": "Test-run history leaves git; verdicts stay", "hash": "sha256:14d5e9f74e4d1edd765d5ae662a35f91359eb03818db693f7d37db863b604841"}, {"id": "SR-537", "title": "One writer of the owner's word, readers trust only it", "hash": "sha256:c02c370e27d8b8269fc6f9a81fd483b904b2c49ded3b86661f0924e6e9e168a6"}, {"id": "SR-538", "title": "Shell writes of the owner's word are refused or judged", "hash": "sha256:3805f44ded3772d4ecf0b40e43f5019e006e7d0af3183dd88820858b4072a7a7"}, {"id": "SR-539", "title": "The merge check holds owner entries the owner store lacks", "hash": "sha256:774917f1dd3dc6799041d5bd7f2e3120c0c852653e6c678bd8ba9d8534161936"}, {"id": "SR-540", "title": "One store of questions, asked by the session whose work they concern", "hash": "sha256:60264c3208c43792ad057cf8478f830b46a36a8216c0b155597993aba4edc3bf"}, {"id": "SR-541", "title": "Judge questions hold work on the records they question", "hash": "sha256:49eb340bf66406cd12acea6e6bf7a1a5dc3722f610c751e25db3d9ef54b38f63"}, {"id": "SR-542", "title": "Unanswered questions are closed into the archive after 14 days; status shows the...", "hash": "sha256:5a99c90301f450828d1a9196a38623bf296291bc64b406ac0d5c8f0e18daebe1"}, {"id": "DEC-789", "title": "How should forged owner entries be stopped?", "hash": "sha256:d4a40158181c0df789b3823ae4db4f96c9a3ee03bf554149d01d79306c2a4c48"}, {"id": "DEC-790", "title": "What of iaso's log stays in git?", "hash": "sha256:1235a3144b45afa2f1521778040a2686814da55793cc21293dfefa4726d8e795"}, {"id": "DEC-791", "title": "Who asks a waiting question, and do judge questions hold work?", "hash": "sha256:abdccee87e62abdbee91f2215b5fbb1e88b0030114798eb3a6cdb3bc9fd2d72f"}, {"id": "DEC-792", "title": "Does the landing's promise never to touch another worktree still...", "hash": "sha256:fb4fccebd9f3a3ccc51fed1724a5cdb4870a66201e975fc432a98163237597f5"}, {"id": "DEC-793", "title": "Which log kinds stay tracked once test-run history leaves git?", "hash": "sha256:4827cfbcb16b4c6e982240ab555357b142741cdae91b8d9811bb2779f17cd129"}, {"id": "DEC-794", "title": "Does the one writer of the owner's word replace the...", "hash": "sha256:2a251d2558a47b8e10908e2a439dc322b132b1f46dc4168505623ebbe22dbf0b"}, {"id": "DEC-795", "title": "Does the main-checkout guard keep its refusals?", "hash": "sha256:8e86b0f4047f6d5fa0f42eadcdef0bc80f28e9640dde95485fc6774f701bd6db"}, {"id": "DEC-796", "title": "Do the landing's asking of ended sessions' questions and the one...", "hash": "sha256:7842a5b69662d5b7411db1e611031b121a98ec68542d94d5095ba53f16b7c5cf"}, {"id": "DEC-797", "title": "Does the 14-day deletion apply to a post-merge proof question?", "hash": "sha256:e9dec47700c27d7fd4eaf816268faab4a279a3f27c744fad2e61f20da6d74995"}, {"id": "DEC-798", "title": "Does the log keep sharing what iaso needs once test-run history...", "hash": "sha256:f470db4f28eec6540c79fb1712f0ba383b405fa940c8392ee75ede44d3ebbad4"}]
status: "opened"
---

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
  `sibling-wt` are never swept. A failed fixer round is discarded by `_undo` (reset --hard).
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

Written from: INT-161 Make iaso reliable by structure: each thing iaso keeps (work..., SR-532 One command makes every work copy, in one place and one shape, SR-533 Agents cannot make a work copy any other way, SR-534 Every attempt is committed on its branch, SR-535 One sweep, one rule, replacing every cleanup, SR-536 Test-run history leaves git; verdicts stay, SR-537 One writer of the owner's word, readers trust only it, SR-538 Shell writes of the owner's word are refused or judged, SR-539 The merge check holds owner entries the owner store lacks, SR-540 One store of questions, asked by the session whose work they concern, SR-541 Judge questions hold work on the records they question, SR-542 Unanswered questions are closed into the archive after 14 days; status shows the..., DEC-789 How should forged owner entries be stopped?, DEC-790 What of iaso's log stays in git?, DEC-791 Who asks a waiting question, and do judge questions hold work?, DEC-792 Does the landing's promise never to touch another worktree still..., DEC-793 Which log kinds stay tracked once test-run history leaves git?, DEC-794 Does the one writer of the owner's word replace the..., DEC-795 Does the main-checkout guard keep its refusals?, DEC-796 Do the landing's asking of ended sessions' questions and the one..., DEC-797 Does the 14-day deletion apply to a post-merge proof question?, DEC-798 Does the log keep sharing what iaso needs once test-run history...
