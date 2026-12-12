---
title: "Design preview: iaso's background processes exist only while they have work, and..."
topic: "Design preview: iaso's background processes exist only while they have work, and..."
loop: "959ab9b0ee5102ff6f284932"
step: "plan"
depth: "md"
design_preview: "yes"
presentation: {"intent": "INT-160", "baseline": "d894b71ecc76a0b5809daa71b454577ec8c87b08", "sources": [{"path": "src/iaso/understand/worker.py", "object": "9373326b201dd9377b3fc25dd2f4f8dd35cf1cdc"}, {"path": "src/iaso/background.py", "object": "21578300f82ebe3b9d4f27ab67d86771a76a2199"}], "plan": "# Plan for INT-160\n\n## P1 (SR-530): a worker lives only while there is work\nIn src/iaso/understand/worker.py the --stay worker no longer renews itself (_renew/execv) while\nidle. It exits once its queue stayed empty for the quiet spell (linger_s, about 120 s), whether or\nnot the session is open. A job queued as it exits still runs (the lock is released before the\nlast look, as today). A worker running a job past MAX_LIFE_S is neither renewed nor stopped.\nAcceptance tests: tests/understand/test_worker_lives_with_work.py, one per EX-1..EX-5 (EX-2 is the\n12 December case).\n\n## P2 (SR-531): a machine-wide process list\nThe one launch helper in src/iaso/background.py (new `launch`) writes each process it starts into a\nper-user list (new module src/iaso/proclist.py; one JSON file per pid in the user state dir, or\nIASO_PROCLIST_DIR: host, session, repo, kind, job, heartbeat, process start time to detect pid\nreuse). Workers refresh heartbeat and job there. A sweep (`proclist.sweep`), run from iaso steps\nthat already start Python (hooks, never the command guard, DEC-786), stops a listed process that\nholds no job and whose heartbeat is stale, never one holding a job, drops entries of gone\nprocesses, and never touches a reused pid.\nAcceptance tests: tests/understand/test_process_list.py, one per EX-1..EX-5.", "previous": "", "revision": "02768e4f1f2f8cd18807a47416fa20c63fef02be05337674a5220431e0c7e7e9"}
records: [{"id": "INT-160", "title": "iaso's background processes exist only while they have work, and...", "hash": "sha256:9725d4f1861ff72054774e07a128995adbdfcfb564a864b4535d13f8325ac077"}, {"id": "SR-530", "title": "A worker lives only while there is work", "hash": "sha256:3602c2a79fd5d7a0fd5f50d9637d27161e97c120afe2eb6400ba5b312b89e003"}, {"id": "SR-531", "title": "Every background process is listed and swept machine-wide", "hash": "sha256:1de7e403895c57d5c57034a25378c646b97e22fce1ac3aff7c8330b9c374c9da"}, {"id": "DEC-783", "title": "Which architecture should iaso follow for its background processes?", "hash": "sha256:bfd522f204f60ba7be1e037ab97b4edcada6d6b5784b29df875580f9f6d5e6d6"}, {"id": "DEC-784", "title": "Should idle workers also be capped by count or free memory?", "hash": "sha256:2ef9af4c2289bec64ac40ca3b1ae443ac9040d6b9b2f5270706832ff06609265"}, {"id": "DEC-785", "title": "Does listing every background process (SR-531) change SR-274's...", "hash": "sha256:b38f704b79f1b3073bff909c8034963c283af8fff5e69b6c50c87977a906212c"}, {"id": "DEC-786", "title": "Does the machine-wide sweep (SR-531) make the command guard start...", "hash": "sha256:9a4ad17c2efee41c7bbdbd80150d78ff8576cf93a1fc3743bfe97b6653587c09"}, {"id": "DEC-787", "title": "Does a worker that exits when idle (SR-530) change SR-273's...", "hash": "sha256:06597c5a97de4b8f86f054b6d498da7b99a9ff14749846373cfd592aac60c022"}]
status: "opened"
---

# INT-160: iaso's background processes exist only while they have work

## The question, for a returning reader
On 12 December six Claude Code sessions sat open and idle for 13 hours and each kept an iaso worker
alive (440-640 MB each). Why, and what will be different after this branch lands?

## Input held steady: six open sessions, idle for 13 hours
**Today (baseline d894b71ec, observed in src/iaso/understand/worker.py).** The `--stay` worker
waits for work. `_Leave` marks a session "seen" once the host lists it as running; a worker that
has seen its session never gives up on idleness (`_wait_for_work` only times out when the session
was not seen). Every `MAX_LIFE_S` (30 min) the old worker calls `_renew`, which `execv`s into a fresh
process in place. So an open session keeps one worker for as long as it is open: six sessions, six
workers, 13 hours. Only a session that ends (or is not listed) lets its worker go.

**After the branch lands (reviewed plan, SR-530).** The same six sessions: each worker leaves two
minutes after its queue empties, open session or not. Nothing renews it while idle. A hook that
queues a job starts a fresh worker (0.2 s, 22 MB measured on 12 December). A job queued at the
very moment the worker leaves still runs, since the lock is released before the last look at the
queue. A worker in the middle of a job past 30 minutes is neither renewed nor stopped.
Cost: a job after a quiet spell pays a 0.2 s start.

## Second input: a worker stuck in a call that never returns
**Today.** Nothing outside the worker watches it; the only per-session mark (`worker.present`) is
read by the session's own hooks, and a Codex or Hermes worker is not in the Claude session list at
all, so nothing sees it go quiet.

**After (reviewed plan, SR-531).** Every process started through the one launch helper in
`background.py` writes an entry (host, session, repo, kind, job, heartbeat, process start time) in
one per-user list. Any iaso step that already starts Python (a hook, never the command guard,
DEC-786) sweeps it: a listed process with no job and a stale heartbeat is stopped; a process
holding a job is never stopped whatever the memory; an entry whose process is gone is dropped; a
reused pid (start time differs) is never touched.

## What is evidence, and what is not
- Observed at baseline: the code paths above and the 12 December measurements in the loop's
  request.
- Records: SR-530 and SR-531 with their examples EX-1..EX-5 (proposed), DEC-783, DEC-784.
- Branch evidence: ten acceptance tests (two files, listed in the plan) that fail now for the
  feature's absence. No implementation exists yet; nothing is shown working.
- Landing evidence: none yet; both proofs go to an independent evaluator.

## Boundaries
No count or memory cap on idle workers (DEC-784 decides the quiet spell, not a cap). The sweep runs
in hooks, not in the command guard. Unknown: how often hooks run on a machine with no open session.

Written from: INT-160 iaso's background processes exist only while they have work, and..., SR-530 A worker lives only while there is work, SR-531 Every background process is listed and swept machine-wide, DEC-783 Which architecture should iaso follow for its background processes?, DEC-784 Should idle workers also be capped by count or free memory?, DEC-785 Does listing every background process (SR-531) change SR-274's..., DEC-786 Does the machine-wide sweep (SR-531) make the command guard start..., DEC-787 Does a worker that exits when idle (SR-530) change SR-273's...
