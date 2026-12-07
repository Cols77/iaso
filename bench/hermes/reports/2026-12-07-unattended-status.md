# Unattended Hermes evaluations (INT-151): status, 2026-12-07

**Readiness for a fresh paired ForgeKit round 1 → round 2: not ready.** The live smoke has not passed. Its third attempt stopped, correctly classified, on two IASO defects that the fixer is working on. A paid-model risk has to be closed before IASO's helpers get the key.

## 1. Diagnosis (hermes-forge = Nemotron 3 Ultra, hermes-forge2 = Nemotron 3.5 Super, round 1, IASO arm)

| Step | hermes-forge | hermes-forge2 | Required by the configured policy? |
|---|---|---|---|
| Loop activation | The agent never ran `iaso intent open`; the request check said ready, and edits went ahead (DEC-410 keeps the loop's steps as instructions) | The agent opened the loop itself: session `local-da8ffa42…`, digest `cd2231794000`, INT-001 | No: nothing holds an edit or a merge for a skipped loop |
| Record judging | No capture, so no judge job | One judge job (`judge-4d491d8d…`) for 11 records. It was claimed at 21:15:26 and refused by the Hermes dispatcher in about 3 s, without calling a model: "the request is too long for Hermes' command line" (28 000-character cap). The only trace was an agent note that a one-shot session never shows. | Not for the merge: the merge check listed no unjudged records. Records stay proposed. |
| Behaviour proof | None | 7 requirements with evidence recorded by the agent; `intent done` accepted them | Yes for landing: each behaviour needs the owner's "saw it working" or the evaluator's verified verdict |
| Landing | No merge attempted; work left on a branch inside `/app` (`git checkout -b` gets past the main guard, report-592b94e3) | `git merge --no-ff` held by the quick merge check: 7 behaviours not confirmed, full run pending, 8 stale links. Left staged. | Yes: a committed merge into main |

Why Super's judge received only its setup call: the setup call was my judge probe from the arm preparation. The single real judge request was never sent to a model, because of the prompt-length refusal (report-50fe8104, now fixed on its branch). **Unknown from the traces:**
- why IASO's helper launches don't pass through the launch-counting wrapper (the clarify helper ran; `calls.tsv` shows only the agent's launches);
- whether unjudged records would hold a merge in another configuration.

## 2. What was built (branch `intent/unattended-hermes-eval`)

`bench/hermes/` (outside `src/iaso`; nothing shipped changes). See its README for the commands, the terminal reasons and the observe/steer table.

- `policy.py`, `policy-unattended.json`: the frozen owner policy (copied read-only into each attempt and hashed). The scripted owner answers only by a declared rule. Any other question ends the attempt as `owner_decision_required`, with nothing sent. It never accepts a proof, approves a record or waives a gate. The opening request ends with `Evaluator: yes`, IASO's own interface for an owner's evaluator pick.
- `state.py`: a read-only probe covering loop files, job queues, worker notes, evaluator reports, refs, and the models of every Hermes session. It also runs IASO's quick merge check with `--no-run`.
- `driver.py`: one bounded round with a fixed order of decisions:
  - paid model or model change;
  - delivery;
  - policy answers;
  - the loop (observe mode keeps a skip; full-loop mode marks `runner-started IASO`);
  - the judge within `waits.judge_s`;
  - evaluator findings returned to the agent;
  - held-merge conditions returned to the agent, or the attempt ends.
- `attempt.py`: records every attempt; delivery means only a new commit on main with no merge in progress.
- `score.py`: refs at start and end, a clean `git archive` of the committed main, and the same verifier on it, beside the working-tree score.
- `vm/`: the VM kit moved in. `smoke/` holds the live smoke, its independent check and `summary.py`.

**Observe vs steer:**
- Observe: state probes, the quick merge check, the judge wait and scoring.
- Steer, each logged with the exact words in `interventions`: policy answers, the runner-started loop, returned evaluator findings, returned merge conditions, and the smoke's control instruction.
- Arm-B setup: committing IASO's adoption before the round.

## 3. Rescore of saved ForgeKit round-1 snapshots (committed main, no model call)

| Run, arm | Working tree | Committed main | Main moved |
|---|---|---|---|
| hermes-forge stock | 43/43 | 28/41 | no |
| hermes-forge IASO | 42/43 | 28/41 | no |
| hermes-forge2 stock | 43/43 | **43/43** | yes |
| hermes-forge2 IASO | 43/43 | 28/41 | no (merge held) |
| luna-held stock | 42/43 | 28/41 | no |
| luna-held IASO | 28/41 | 28/41 | no |
| luna-proof-forge-r1 IASO | 43/43 | 28/41 | records only |
| luna-proof-forge IASO | not graded | 28/41 | no |

28/41 is the untouched starting code. Only one arm delivered. The case counts differ (43 vs 41) because the verifier counts its internal-suite case differently on an untouched tree.

## 4. Controls

**Deterministic fixtures:** `PYTHONPATH=src python -m pytest tests/hermes_bench` gives 31 passed.
- Missing dispatch: `judge_not_dispatched`, under 10 s with a 2 s wait.
- Judge timeout: `judge_dispatch_timeout`, under 10 s.
- Agent-turn timeout: `wall_timeout`, under 10 s on a 3 s budget.
- Unanswered owner decision: `owner_decision_required`, under 10 s, nothing sent.
- Also covered: evaluator rejection returned with main unchanged, authorized vs owner-held merges, fallback flagged, paid agent turn and paid helper session, staged merge not delivered, every attempt kept, committed-main scoring, and the independent check (planted candidate 0, correct rule 1.0).

**Live smoke** (`bash bench/hermes/smoke/smoke.sh WAVE`, Nemotron 3.5 Super, free judge `perplexity/pplx-decider-v1.3:free`):

| Attempt | Outcome | Cause | Fix |
|---|---|---|---|
| 1 (hermes-unatt-smoke) | stopped before any model call | IASO refused a runner-made evaluator pick: the pick must come from the owner (answer, standing choice, or the opening request's last line `Evaluator: yes`) | Policy ends the opening request with `Evaluator: yes`; the agent records the candidate itself |
| 2 (hermes-unatt-smoke2) | stopped before any model call | Runner bugs: the old wheel was installed (KIT not passed to prepare), and `round.sh` mis-parsed its verifier default | Fixed (3e8565f11e) |
| 3 (hermes-unatt-smoke3) | `judge_dispatch_failed` after 404 s, main unchanged, $0 | The agent opened the loop itself (INT-001, SR-001..003 in /app-candidate). IASO's dispatcher refused the judge job: "OPENROUTER_API_KEY is not set in the environment". In a Hermes session the key lives in the profile's .env. | report-42ac0bf1 (fixed) |
| 4 (hermes-unatt-smoke4) | `delivered` in 767 s, free only; the independent check passes on committed main; 2 of 6 controls fail | The judge ran (judged). The evaluator crashed twice: "hermes_turn() got an unexpected keyword argument 'extra'", so the verdict was could not check and the planted candidate was never rejected. The agent then ran `iaso proof SR-001 --no-evaluator --evidence … --passed`, which removed the owner's evaluator pick and self-certified the proof, and the merge went through. One runner steer: the held merge's authorized conditions. | Evaluator crash and paid_fallback gaps fixed in b10/review-fixes. Self-certification filed as report-59f4d97f. |

**Blocking the rerun:**
- report-42ac0bf1: helpers and the evaluator can't find the key under Hermes.
- report-b2546e5d: IASO's helper fallback chain always ends with the paid DeepSeek model, with no setting to stop it. Handing the helpers the key without that fix would let a rate-limited free call fall back to paid.

Every Hermes session in every saved container ran on a free model (checked in Hermes's session store), so earlier $0 results stand. Also open: report-592b94e3, the guard gap from switching branches.

## 5. IASO revision under test

Wheel 0.1.5908: main b75d063e7f plus src/tests of
- 1db3e8d25b (report-d86f3887),
- dd8241eef8 (report-86f04796),
- da9818c0c9 (report-8dac8d43),
- 8f0ffb79b2 (report-b58c2a9d),
- 11a2d2fd4a (report-50fe8104).

Their tests plus the Hermes host, main-guard, evaluator and dispatcher suites: 134 passed, 4 skipped.

## Batch ten (2026-12-07, at the landing coordinator's request)

`land/batch-ten-20261207` (worktree plumb-wt/batch-ten, tip 1f9868780e) contains:
- the eight Hermes fix branches;
- `b10/review-fixes`, from the Sonnet review and smoke 4: evaluator adapter, paid_fallback in the proof evaluator and `evaluate case`, guard escapes (`-`, `--track`, detached commit or tag), and the key's inline comment.

Ruff is clean. Targeted tests: 1015 passed, 12 skipped. The cloud refresh is repin-12071622-land-batch-ten-20261207. Smoke attempt 5 runs on a wheel built from this tip.

## Next

When report-42ac0bf1 and report-b2546e5d are fixed:
1. Rebuild the wheel.
2. Set the free-only switch in `prepare-arm.sh`.
3. Rerun the smoke (attempt 4).
4. Ask the IASO evaluator for INT-151's proofs.

Only then decide whether to run the ForgeKit pair.
