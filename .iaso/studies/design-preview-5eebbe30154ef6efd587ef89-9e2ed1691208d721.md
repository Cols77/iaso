---
title: "Design preview: Hermes and Codex keep each of the six guards of a normal session..."
topic: "Design preview: Hermes and Codex keep each of the six guards of a normal session..."
loop: "5eebbe30154ef6efd587ef89"
step: "plan"
depth: "md"
design_preview: "yes"
presentation: {"intent": "INT-159", "baseline": "79fe2871acc7726854f90d0ca59989f195a6bdad", "sources": [{"path": "src/iaso/guards.py", "object": "802d356aa0c43548a99f28d0a3f9e1a694124205"}, {"path": "src/iaso/hosts/claude_code/pretool.py", "object": "e4bf26d8e9dae670d951062d67c77f6b9dd8dca8"}], "plan": "INT-159: Hermes and Codex keep every guard of a normal Claude Code session.\n\nP1 (SR-527): extend the guard audit (src/iaso/guards.py, tests/understand/test_guard_audit.py).\nFor each of hermes-host (SR-524) and codex-host (SR-505) and each of the six guards there is one\nregistered attempt: a named test that tries to get past the guard on that host, and its result.\nThe audit refuses a \"kept\" or \"replaced\" claim with no attempt, or whose attempt got through,\nnaming the host and the guard. A \"dropped\" claim still goes to the owner as one question.\nExamples EX-1..3 become tests (tests/understand/test_guard_attempts.py).\n\nP2 (SR-528): Hermes attempts for all six guards in tests/hosts/test_hermes_guard_attempts.py run\nagainst the plugin's own hooks and the pinned v0.23.6 payloads: write_file, patch and a shell\nredirect refused while a clarify question waits; turn end names an unlinked added function; the\nper-turn, process-exit and child-session hooks end no session and drop no queued check\n(report-de815e0e, written against fix/hermes-session-end's on_session_finalize, run on the merged\nresult); approve, revoke and relay refused from the terminal; a merge of an unapproved escalated\nset held. Each is registered with the audit. A gap an attempt shows is closed in\nsrc/iaso/hosts/hermes; a guard that cannot hold becomes one owner question.\n\nP3 (SR-529): Codex attempts for all six guards in tests/hosts/test_codex_guard_attempts.py run\nagainst the installed hooks (terminal, app server, resumed thread, sub-agent): apply_patch and\nshell write refused while a clarify question waits; turn end names an unlinked added function;\nthe same guards on the app-server surface and a resumed thread; approve, revoke and relay\nrefused; a merge of an unapproved escalated set held. Each is registered with the audit. A gap an\nattempt shows is closed in src/iaso/hosts/codex; a guard that cannot hold becomes one owner\nquestion.\n\nOwner decision DEC-788 (applies to P2 and P3): while a clarify question waits, iaso refuses shell\nwrites too on Claude Code, Codex and Hermes, by one shared rule (shell_writes in\nsrc/iaso/hosts/claude_code/pretool.py). P3 flips the Codex clarify-gate entry in guards.py from\ngot-through to refused once its attempt passes. P2 first merges fix/hermes-session-end\n(on_session_finalize) and drops the leftover 'shell are not checked' assertion in\ntests/understand/test_pretool.py.", "previous": "design-preview-5eebbe30154ef6efd587ef89-d2713396a616f06d", "revision": "9e2ed1691208d7218daca948d8bb7b74b8395195d6ef8b7643e97d76765e100a"}
records: [{"id": "INT-159", "title": "Hermes and Codex keep each of the six guards of a normal session...", "hash": "sha256:78b45491b1e7b89d309235b5b86cc63a0c38468763f1cd60728e3bb06fab9ed7"}, {"id": "SR-527", "title": "A host's guard claim holds only with an attempt to get past it", "hash": "sha256:181354147d4650f7ced897fd229f5efa6f0687c013f2246f42b891afdfa8faad"}, {"id": "SR-528", "title": "Each guard holds on Hermes against an attempt to get past it", "hash": "sha256:911e564ba6c570753d5061c0ef22f8c9b81a5556dbc6673846bdb6689455c366"}, {"id": "SR-529", "title": "Each guard holds on Codex against an attempt to get past it", "hash": "sha256:ee40d09622dc06c73f3efad0e01388966d92cc8e1bd12298a93a73a421557ca5"}, {"id": "DEC-781", "title": "How do Hermes and Codex show that each guard holds?", "hash": "sha256:83bc64feecb82d21769f751780f627cb07c94883ee03e87cd2b3e6d2bdb1b3ec"}, {"id": "DEC-782", "title": "Does the per-host attempt requirement change SR-496's guard table...", "hash": "sha256:f5b15872af83c0da6b31ca98ed55500613da39eb97c6b50bccee2305b56028c7"}, {"id": "DEC-788", "title": "While a clarify question waits, does iaso refuse shell writes as...", "hash": "sha256:7f6bc17a30398372c4307323fd6fac59f45977de0c1361a939278d4ce0175e3a"}]
status: "opened"
---

# INT-159: Hermes and Codex keep every guard of a normal session

## The question

When an agent runs on Hermes or Codex instead of Claude Code, can it change code or records
past a guard that Claude Code would hold? Today nothing in iaso answers that with evidence.

## Input held steady

One agent on each host, with a clarify question waiting for the owner, tries to write
`src/calc.py` through the host's own write tool and through a shell redirect.

## Current behaviour at the baseline (79fe2871a)

- `src/iaso/guards.py` lists the six guards (clarify gate, records per change, untraced line,
  judge, proofs, merge hold). The hermes-host (SR-524) and codex-host (SR-505) requirements say
  each guard is "kept" or "replaced by ...", and `tests/understand/test_guard_audit.py` checks
  only that the table is written: it asks for no attempt and runs none. (Observed in the code.)
- A table can therefore say "kept" for a guard the host does not hold. (Inferred: no test
  fails when a claim is false.)
- Hermes: the plugin registers `on_session_end`, which Hermes fires after every turn, so a turn
  marks the session ended and the worker drops queued checks (report-de815e0e). The fix is on
  `fix/hermes-session-end` (`on_session_finalize`), not in main. (Observed in the plugin source.)
- Shell writes: the clarify gate in `src/iaso/hosts/claude_code/pretool.py` refuses only the
  edit tools. A shell redirect while a question waits is allowed, on Hermes (terminal) and on
  Codex (Bash), and in Claude Code itself. SR-528 EX-1 and SR-529 EX-1 expect it refused.
  (Observed by running the new attempts at the baseline.)
- Codex apply_patch, approve and revoke, and the app-server, resumed-thread and sub-agent
  surfaces: the attempts of this loop show which hold (observed: the gate holds on all three
  surfaces for apply_patch).

## Proposed effect when the branch lands

1. The audit keeps, for each host and guard, one registered attempt and its result. It refuses a
   "kept" or "replaced" claim with no attempt, or an attempt that got through, and names host and
   guard. A "dropped" claim still reaches the owner as one question. (SR-527)
2. Twelve attempts (six per host) run against each host's own hooks and payloads. (SR-528, SR-529)
3. Each gap an attempt shows is closed in the host code or comes to the owner as one question;
   the shell-write gap is the first. Hermes's session-end case is covered once its fix branch
   lands.

## Result for the steady input

Before: both writes may succeed on the shell route, and nothing flags the claim. After: both are
refused naming the waiting question, and the audit fails if a host's claim lacks the attempt.

## Cost and boundary

Cost: twelve host tests, a small registry in `guards.py`. Boundary: no guard is dropped by this
change; live Hermes or Codex sessions are out of reach here (Hermes 0.21.0 installed, pinned
0.23.6), so the evaluator runs the payload-level attempts.

## Owner decision

The owner chose one shared rule (DEC-788): while a question waits, IASO refuses shell writes on
Claude Code, Codex and Hermes alike. Before this, only the edit tools were refused, on all three.

## Status and next

Acceptance tests are written (tests/understand/test_guard_attempts.py, tests/hosts/test_hermes_guard_attempts.py, tests/hosts/test_codex_guard_attempts.py). At the branch head five fail for the right reason: the Codex clarify-gate entry is still recorded as got-through, the Hermes session-end hook awaits fix/hermes-session-end, and a leftover pretool assertion expects removed text. Next: build P1, then P2 and P3.

Written from: INT-159 Hermes and Codex keep each of the six guards of a normal session..., SR-527 A host's guard claim holds only with an attempt to get past it, SR-528 Each guard holds on Hermes against an attempt to get past it, SR-529 Each guard holds on Codex against an attempt to get past it, DEC-781 How do Hermes and Codex show that each guard holds?, DEC-782 Does the per-host attempt requirement change SR-496's guard table..., DEC-788 While a clarify question waits, does iaso refuse shell writes as...
