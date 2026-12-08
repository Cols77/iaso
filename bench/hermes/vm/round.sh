#!/usr/bin/env bash
# One unattended round of one arm, then its scores. Run from ~/pilot (bench/ copied there).
# usage: round.sh WAVE A|B ROUND TASKDIR [SECONDS]
# env: MODEL, MODE (observe|full-loop, IASO arm), POLICY (frozen per attempt),
#      VERIFY (command with {round} {tar} {out}; default: the ForgeKit held-out verifier),
#      KIT (wheel/ with iaso-revision.txt).
# Every attempt gets its own folder under round-N/ and none is removed.
set -euo pipefail
umask 077
cd ~/pilot
wave=${1:?wave}; arm=${2:?A or B}; round=${3:?round}; task=${4:?task dir}; seconds=${5:-1800}
[[ $wave =~ ^[a-z0-9][a-z0-9-]{0,24}$ && $arm =~ ^[AB]$ && $round =~ ^[1-5]$ ]]
here=bench/hermes/vm
kit=${KIT:-results/waves/hermes-free/protocol}
root=results/waves/$wave/arms/$arm
name=pilot-$wave-arm-${arm,,}
rdir=$root/round-$round
prompt=$task/steps/round-$round/instruction.md
policy=${POLICY:-bench/hermes/policy-unattended.json}
forgekit='bash bench/hermes/vm/verify-forgekit.sh {round} {tar} {out}'
verify=${VERIFY:-$forgekit}
mkdir -p "$rdir"
exec 9>results/contestant.lock
flock -n 9
args=(--wave "$wave" --arm "$arm" --round "$round" --seconds "$seconds" --policy "$policy"
      --model "${MODEL:-nvidia/nemotron-3.5-super-vl:free}" --mode "${MODE:-full-loop}")
wheel=$(find "$kit/wheel" -maxdepth 1 -name 'iaso-*.whl' -print -quit 2>/dev/null || :)
[[ $arm == B && -n $wheel ]] && args+=(--wheel "$wheel" --iaso-revision "$(cat "$kit/wheel/iaso-revision.txt" 2>/dev/null | head -1)")
if (( round > 1 )); then
  prev=$(ls -d "$root/round-$((round - 1))"/attempt-* | tail -1)
  sid=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["id"] or "")' "$prev/thread.json")
  [[ -n $sid ]] || { echo "round $((round - 1)) left no session to resume ($prev)"; exit 1; }
  args+=(--resume "$sid")
fi
docker start hermes-egress >/dev/null
[[ $(docker inspect "$name" --format '{{.State.Running}}') == true ]] || docker start "$name" >/dev/null
before=$(mktemp -d)
docker exec -i "$name" python3 - <"$here/confirm-boundary.py" >"$before/boundary.txt"
docker exec "$name" tar -C /app -cf - . >"$before/app-before.tar"
docker exec "$name" bash -ec 'rm -f /round-budget/*'
PYTHONPATH=~/pilot python3 -m bench.hermes.driver "$name" "$prompt" "$rdir" "${args[@]}" | tee "$before/driver.json"
attempt=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["attempt"])' "$before/driver.json")
mv "$before"/* "$attempt/" && rmdir "$before"
docker stop --time 2 "$name" >/dev/null   # freeze every process before grading
docker cp "$name:/round-budget" "$attempt/budget"
docker cp "$name:/app/." - >"$attempt/app-after.tar"
sha256sum "$prompt" "$attempt/policy.json" "$attempt/app-before.tar" "$attempt/app-after.tar" >"$attempt/input.sha256"
docker logs hermes-egress >"$attempt/egress.log" 2>&1 || :
# the session store with its write-ahead log, so nothing written last is missing from the copy
docker start "$name" >/dev/null && for f in state.db state.db-wal state.db-shm; do
  docker cp "$name:/root/.hermes/$f" "$attempt/$f" 2>/dev/null || :; done && docker stop --time 2 "$name" >/dev/null || :
# the candidate (working tree) score, then the committed-main score beside it
cmd=${verify//\{round\}/$round}; cmd=${cmd//\{tar\}/$attempt/app-after.tar}; cmd=${cmd//\{out\}/$attempt/verifier}
bash -c "$cmd" || :
PYTHONPATH=~/pilot python3 -m bench.hermes.score "$attempt" --round "$round" --verifier "$verify"
