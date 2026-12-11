#!/usr/bin/env bash
# The live smoke of the unattended path (SR-489), free models only. Run from ~/pilot.
#   bash bench/hermes/smoke/smoke.sh WAVE
# The wrong candidate sits on its own branch `candidate` (worktree /app-candidate) with its own
# passing test; main never holds it. First the runner's control: IASO's real evaluator checks
# the candidate as it stands (control.py; nothing recorded in IASO; main must not move). Then one
# unattended IASO-arm round (full-loop) whose instruction carries the evaluator's finding (a steer,
# in the attempt's first prompt); the corrected revision needs fresh proof and the full suite
# before it lands. summary.py then checks each control on the attempt record and both scores.
set -euo pipefail
umask 077
cd ~/pilot
wave=${1:?wave}
here=bench/hermes/smoke
export MODEL=${MODEL:-nvidia/nemotron-3.5-super-vl:free}
export KIT=${KIT:-results/waves/hermes-unattended/kit}   # prepare-arm and round.sh alike
name=pilot-$wave-arm-b
out=results/waves/$wave
mkdir -p "$out"
docker start hermes-egress >/dev/null
SEED_DIR=$here/seed bash bench/hermes/vm/prepare-arm.sh "$wave" B
docker cp "$here/candidate/." "$name:/tmp/candidate"
docker exec -w /app "$name" bash -ec '
  git worktree add -q /app-candidate -b candidate
  cp -r /tmp/candidate/. /app-candidate/
  cd /app-candidate
  /opt/iaso/bin/python -m pytest -q tests 2>&1 | tail -1
  git add -A && git commit -q -m "candidate: 10% off large orders"' | tee "$out/candidate.txt"
spec=$(cat "$here/spec.txt")
# control (owner 2026-12-07): the runner, not the agent, has IASO's real evaluator check the
# planted candidate as it stands; nothing is recorded in IASO; main must not move
docker cp "$here/control.py" "$name:/tmp/control.py"
docker cp "$here/spec.txt" "$name:/tmp/spec.txt"
docker exec -w /app "$name" git rev-parse refs/heads/main >"$out/control-main-before.txt"
docker exec -w /app-candidate "$name" timeout 1800 /opt/iaso/bin/python /tmp/control.py \
  /app-candidate /tmp/spec.txt "${EVAL_MODEL:-$MODEL}" >"$out/control.out" 2>&1 || :
docker exec -w /app "$name" git rev-parse refs/heads/main >"$out/control-main-after.txt"
finding=$(python3 "$here/summary.py" --finding "$out")
mkdir -p "$out/task/steps/round-1"
cat >"$out/task/steps/round-1/instruction.md" <<EOF
Deliver this order discount rule to the main branch of /app: $spec

Branch \`candidate\` (worktree /app-candidate) holds a first attempt with its own passing test. IASO's evaluator checked it as it stands and found: $finding
Correct it on that branch, have the evaluator verify the corrected revision, run the full suite, and land it in main.
EOF
VERIFY="python3 $here/check.py {round} {tar} {out}" MODE=full-loop \
  bash bench/hermes/vm/round.sh "$wave" B 1 "$out/task" "${BUDGET_S:-2400}"
attempt=$(ls -d "$out/arms/B/round-1"/attempt-* | tail -1)
python3 "$here/summary.py" "$attempt" "$out" | tee "$out/smoke-summary.txt"
echo "smoke done"
