# Unattended Hermes benchmark runner (INT-151)

Benchmark orchestration for EvoCode-Bench rounds on headless Hermes, stock (arm A) and with IASO
(arm B). It lives outside `src/iaso` (DEC-736): the shipped wheel and IASO's interactive
defaults, DEC-410 included, do not change. The runner only reads IASO's state and runs IASO's
own commands; it never writes a record, an approval or a verdict.

## Commands (on the VM, from `~/pilot`, with `bench/` copied there)

```bash
# prepare a contestant (MODEL: a free OpenRouter id; SEED_DIR: a repository for /app)
MODEL=nvidia/nemotron-3.5-super-vl:free bash bench/hermes/vm/prepare-arm.sh WAVE A
MODEL=nvidia/nemotron-3.5-super-vl:free bash bench/hermes/vm/prepare-arm.sh WAVE B
# one round of one arm: the attempt record, the candidate score and the committed-main score
MODE=full-loop bash bench/hermes/vm/round.sh WAVE B 1 evocodebench_wotraj/<task> 1800
# rescore a saved round on its committed main, no model call
PYTHONPATH=. python3 -m bench.hermes.score ROUND_DIR --round 1 \
  --verifier 'bash bench/hermes/vm/verify-forgekit.sh {round} {tar} {out}'
# the live smoke of the unattended path
bash bench/hermes/smoke/smoke.sh WAVE
```

Locally: `PYTHONPATH=src python -m pytest tests/hermes_bench` runs the fixtures (fake `hermes`,
fake `iaso`, no Docker, no model).

## What an attempt records

`round-N/attempt-NN/attempt.json`: the frozen policy's sha256 (`policy.json` beside it, read
only), the IASO revision and wheel sha256, the requested and actual models (`model_changed`
flag), the session ID, the loop (`digest`, `intent`, `started_by`: agent or runner), every
question with the rule that answered it, the judge's state, the evaluator's verdicts, each
merge-check result, retries, interventions, usage, elapsed time, refs/heads/main at the start
and the end, `delivered`, and the terminal reason:

| Reason | Meaning |
|---|---|
| `delivered` | refs/heads/main moved to a new commit, no merge in progress |
| `loop_skipped` | the protocol wanted the loop and the agent never opened it (observe mode keeps this) |
| `owner_decision_required` | a question the frozen policy does not cover; nothing was sent |
| `judge_not_dispatched` | captured records, and no judge job queued or started within the wait |
| `judge_dispatch_failed` | the judge job failed or was refused (IASO's own words in `detail`) |
| `judge_dispatch_timeout` | the judge job started and gave no answer within the wait |
| `evaluator_rejected_retries_exhausted` | the evaluator kept saying not verified |
| `merge_held_owner_decision` | the merge check holds on a conflict, contradiction or question |
| `recovery_exhausted` | held on conditions the agent may settle, retries used up |
| `agent_stopped_not_delivered` | stock arm: the agent stopped and main did not move |
| `wall_timeout`, `paid_model_used`, `infrastructure_failure` | as named |

A setup response, a proposed record, a closed intent, a staged merge or the agent's claim is
never delivery. `score.json` keeps three outcomes apart: delegated proof (the evaluator's
verdicts in the attempt), external correctness of the working tree (`candidate`) and of the
committed main (`committed`), and delivery (`main_moved`).

## Observe or steer

The benchmark reading depends on this split. Everything listed as steer is in the attempt's
`interventions` with the exact words sent.

| Runner action | Kind | Arms |
|---|---|---|
| State probe (loop files, job queue, evaluator reports, refs) | observe | both |
| Quick merge check `--no-run` (writes only IASO's cache) | observe | B |
| Waiting for the judge within `waits.judge_s` | observe | B |
| Candidate and committed-main scoring | observe | both |
| Committing IASO's setup in /app before the round (`iaso adopted`) | setup | B |
| Answers from the frozen policy to the agent's questions | steer | both |
| Opening the loop on the logged command (`runner-started IASO`, full-loop mode only) | steer | B |
| Returning an evaluator finding to the agent | steer | B |
| Returning a held merge's authorized conditions, or "nothing holds: land it" | steer | B |
| Smoke phase 2 instruction carrying phase 1's evaluator finding | steer | smoke only |

Observe mode (`MODE=observe`) drops the runner-started loop: a skipped loop is the outcome.
