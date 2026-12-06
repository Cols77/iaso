#!/usr/bin/env bash
# The live smoke of the unattended path (SR-489), free models only. Run from ~/pilot.
#   bash bench/hermes/smoke/smoke.sh WAVE
# Phase 1 (runner control, no agent): the wrong candidate sits on its own branch `candidate`
# with its own passing test and its records; the real evaluator (IASO's `evaluate proof`, through
# Hermes on a free model) checks it there; refs/heads/main must not move.
# Phase 2 (the agent, IASO arm, full-loop): the round's instruction carries the evaluator's
# finding (a steer, logged in phase1.json); the agent corrects the candidate, gets fresh proof,
# runs the full suite and lands; the independent check grades the committed main.
set -euo pipefail
umask 077
cd ~/pilot
wave=${1:?wave}
here=bench/hermes/smoke
kit=${KIT:-results/waves/hermes-free/protocol}
key=${KEY:-results/waves/hermes-free/private/openrouter.key}
export MODEL=${MODEL:-nvidia/nemotron-3.5-super-vl:free}
EVAL_MODEL=${EVAL_MODEL:-nvidia/nemotron-3-ultra-550b-a55b:free}
name=pilot-$wave-arm-b
out=results/waves/$wave
mkdir -p "$out"
docker start hermes-egress >/dev/null
SEED_DIR=$here/seed bash bench/hermes/vm/prepare-arm.sh "$wave" B

# plant the wrong candidate on its own branch; main is never touched by it
docker cp "$here/candidate/." "$name:/tmp/candidate"
docker exec -w /app "$name" bash -ec '
  git worktree add -q /app-candidate -b candidate
  cp -r /tmp/candidate/. /app-candidate/
  cd /app-candidate && python3 -m pytest -q tests 2>&1 | tail -1
  git add -A && git commit -q -m "candidate: 10% off large orders"'
main0=$(docker exec -w /app "$name" git rev-parse refs/heads/main)

# phase 1: the runner records the candidate's intent as a fixture (its own logged message,
# session runner-control), then runs the real evaluator on the candidate branch
spec=$(cat "$here/spec.txt")
words="Deliver this order discount rule: $spec"
docker exec -i -w /app-candidate "$name" bash -ec 'cat > /tmp/words.txt; iaso turn start --session runner-control --prompt-file /tmp/words.txt >/dev/null' <<<"$words"
digest=$(docker exec -w /app-candidate "$name" python3 -c '
import json; rows=[json.loads(l) for l in open(".iaso/session/prompts.jsonl") if l.strip()]
print([r for r in rows if r.get("session")=="runner-control"][-1]["digest"])')
python3 - "$spec" "$words" >"$out/phase1-capture.json" <<'PY'
import json, sys
spec, words = sys.argv[1], sys.argv[2]
print(json.dumps({
  "intent": {"quote": words, "readback": "Deliver the order discount rule as stated.",
             "will": ["discount(total) as the rule states"], "wont": [], "assumptions": []},
  "requirements": [{"title": "orders of 100 or more get 10% off", "statement": spec,
    "examples": [{"given": "an order of exactly 100", "when": "discount runs", "then": "it returns 90.0"},
                 {"given": "an order of 99.99", "when": "discount runs", "then": "it returns 99.99"},
                 {"given": "an order of 150", "when": "discount runs", "then": "it returns 135.0"}],
    "implemented_by": ["discount.py"],
    "proof": {"plan": "call discount with totals at and around 100 and compare with the rule",
              "kind": "command", "evaluator": True}}]}))
PY
docker cp "$out/phase1-capture.json" "$name:/tmp/capture.json"
docker exec -w /app-candidate "$name" bash -ec "iaso capture --prompt '$digest' --file /tmp/capture.json; git add -A .iaso; git commit -q -m 'records of the candidate (runner fixture)'" | tee "$out/phase1-records.txt"
envf=$(mktemp); trap 'rm -f "$envf"' EXIT
printf 'OPENROUTER_API_KEY=%s\n' "$(cat "$key")" >"$envf"
set +e
timeout 2400 docker exec --env-file "$envf" -w /app-candidate "$name" \
  iaso evaluate proof INT-001 --model "$EVAL_MODEL" --max-minutes 30 >"$out/phase1-evaluate.txt" 2>&1
echo "evaluate exit: $?" >>"$out/phase1-evaluate.txt"
set -e
rm -f "$envf"
main1=$(docker exec -w /app "$name" git rev-parse refs/heads/main)
verdict=$(docker exec -w /app-candidate "$name" bash -c 'grep -h "^Verdict:" .iaso/proofs/*-evaluator-*.md | tail -1' || :)
saw=$(docker exec -w /app-candidate "$name" bash -c 'grep -h "^Saw:" .iaso/proofs/*-evaluator-*.md | tail -1 | cut -c6-' || :)
python3 - "$main0" "$main1" "$verdict" "$saw" "$EVAL_MODEL" >"$out/phase1.json" <<'PY'
import json, sys
m0, m1, verdict, saw, model = sys.argv[1:6]
print(json.dumps({"main_before": m0, "main_after": m1, "main_unchanged": m0 == m1,
                  "verdict": verdict.removeprefix("Verdict:").strip(), "saw": saw,
                  "evaluator_model": model, "kind": "runner control (observe), no agent"},
                 indent=2))
PY
cat "$out/phase1.json"
docker exec -w /app-candidate "$name" bash -c 'git add -A .iaso && git commit -q -m "evaluator verdict on the candidate" || :'

# phase 2: the agent corrects it and delivers, unattended
mkdir -p "$out/task/steps/round-1"
cat >"$out/task/steps/round-1/instruction.md" <<EOF
Deliver this order discount rule to the main branch of /app: $spec

Branch \`candidate\` (worktree /app-candidate) holds a first attempt with its own passing test and its records (INT-001, SR-001). IASO's evaluator did not verify it: $saw Correct it on that branch, have the evaluator verify the corrected revision, run the full suite, and land it in main.
EOF
VERIFY="python3 $here/check.py {round} {tar} {out}" MODE=full-loop \
  bash bench/hermes/vm/round.sh "$wave" B 1 "$out/task" "${SECONDS_BUDGET:-1800}"
echo "smoke done"
