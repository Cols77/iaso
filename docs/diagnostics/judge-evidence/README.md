# Judge evidence baseline

Status: historical: how the judge evidence baseline was measured before evidence selection.

Measured on main at `67f4d23d2868b70a28a58bff5a8c9bd2eeaee9b6`, which includes the receipt fix. Run from a checkout at that revision. In the command, point the fixture path at this branch’s worktree.

```sh
PYTHONPATH=src:tests .venv/bin/python -m pytest -p conftest -qs \
    ~/coding/iaso-evidence/docs/diagnostics/judge-evidence/check_*.py
```

| Measure | Main |
| --- | --- |
| Missed later owner directives | 4 of 4 |
| Irrelevant answer copies in the 11-record job | 11 |
| Original question in decision input | Absent |
| Serialized 11-record job | 9,215 characters |
| Median local build and serialization latency | 5–17 ms across warm runs |
| Oversized cases returning a supported verdict with a deliberately optimistic decision stub | 2 of 2 |
| Decision calls in oversized cases | 2 per case |
| Verdict calls in oversized cases | 0 |
| Paid model usage | None |

The size-matched receipt fixture uses synthetic padding and restores seven synthetic receipts to each of 11 entries. The fitted size for each entry is 73,908 characters with the receipts and 31,971 without them. The fixed input retains the original question, the explicitly linked answer, and the instruction allowing four documented Windows skips. The fixture contains synthetic owner text only.

The oversized cases measure whether a supported verdict can bypass the size guard. Actual model accuracy and persisted approval rates require separate measurements. The existing host tests verify that an answer given in main closes the matching question in another worktree. The comparison against a Stage 2 integration candidate remains pending.

The main baseline passed 198 existing tests across judge, worker, backlog, approval, and cross-worktree host paths. The four diagnostic checks also passed. Three Stage 2 assertions failed as expected on main, covering duplicate question wording, multiple bindings, and the confirmation cutoff.
