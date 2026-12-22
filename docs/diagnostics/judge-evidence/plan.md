# Judge evidence selection acceptance plan

Status: internal: the acceptance plan of judge evidence selection.

| Example | Check |
| --- | --- |
| SR-613/EX-1 | Build a real job with uncited exceptions, corrections, broader scope and contrary instructions. Check both model inputs for full instructions and the original question. |
| SR-613/EX-2 | Exercise explicit links, unlinked answers, a stale version and the same question on two branches against Stage 2. A candidate can prompt review without supplying assent. |
| SR-613/EX-3 | Build three decisions against one event snapshot and count the scans. Check that each retains its eligible answer. |
| SR-613/EX-4 | Run the owner-quote tests and exercise repeated prompt lookup on the same snapshot. |
| SR-613/EX-5 | Run the same synthetic comparison on main and the branch. Count missed contradictions, irrelevant answers, incorrect supports or approvals, repeat questions, serialized characters, latency and model calls and cost. Only consider an extra retrieval model when measurements support it. |
| SR-613/EX-6 | Run both model paths, worker recomputation of historical jobs, and cross-worktree question closure tests. Review SR-239, SR-298, SR-450 and the same-session tests. |
| SR-613/EX-7 | Give both models two unresolved applicable instructions. Assert that approval waits and the owner can see each instruction, the tradeoffs, timing and source. |
| SR-614/EX-1 | Run the size-matched receipt reproduction and check that original question context, the linked answer and four Windows skips survive. |
| SR-614/EX-2 | Test single huge and many individually relevant answers. Assert no model receives the oversized record, the size notice is visible, and a sibling record still reaches judgment. |
| SR-614/EX-3 | Run unavailable-model and partial-progress regressions. |
| SR-614/EX-4 | Verify main ancestry and receipt fix. Run proof and readiness on the candidate and hand back its SHA and holds. |
| SR-614/EX-5 | Check backlog deduplication and retry when new evidence makes the same version fit. |

Build evidence selection once per job, with separate fields for record evidence and possible omissions. Keep question and approval ownership in Stage 2. Keep receipt and raw log text out of the new tracked evidence. Enforce size before either model sees a record. The verdict continues to make its own judgment.

Verify Stage 2 integration in a separate checkout against a specific candidate SHA. Compare that integrated candidate with the same anonymized baseline.
