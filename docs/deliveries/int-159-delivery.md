# INT-159 delivery

Status: historical. How the delivered work of INT-159 compares with the opening example.

Opening example: on Claude Code, Codex and Hermes, a guard that is meant to hold (clarify gate, records per change, untraced line, owner-only commands, merge hold, session end) is attempted once per host, and a missing or got-through attempt is refused.

Delivered:
- The guard audit (src/iaso/guards.py) reads each attempt's result from a run of its test, so a stale hand-kept string cannot pass.
- Hermes: all attempts pass, including the per-turn, process-exit and child-session hook attempt, after merging fix/hermes-session-end.
- Codex: the clarify gate now refuses shell writes through the shared rule (DEC-788), and its audit entry is refused; the other Codex attempts pass.

Differs from the example: none known; the live-session proof on Hermes 0.23.6 is checked by the evaluator, local Hermes is 0.21.0.
