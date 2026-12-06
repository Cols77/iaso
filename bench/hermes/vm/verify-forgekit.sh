#!/usr/bin/env bash
set -euo pipefail
umask 077
cd ~/pilot
round=${1:?round}
snapshot=${2:?app snapshot tar}
result=${3:?result directory}
[[ $round =~ ^[1-5]$ && -s $snapshot ]]
mkdir "$result"
task=evocodebench_wotraj/theme_d1_w11_code_build_automation_scripting
image=$(cat results/waves/luna-audit-26082/protocol/held-task.id)
container=$(docker create --network none --cpus 1 --memory 4g --pids-limit 512 "$image" sleep infinity)
trap 'docker rm -f "$container" >/dev/null' EXIT
docker start "$container" >/dev/null
docker exec "$container" mkdir -p /app /tests /logs/verifier
docker cp - "$container:/app" < "$snapshot"
docker cp "$task/steps/round-$round/tests/." "$container:/tests"
start=$(date +%s)
set +e
timeout --kill-after=5s 1800s docker exec -w /app "$container" bash /tests/test.sh >"$result/stdout.log" 2>"$result/stderr.log"
status=$?
set -e
printf '%s\n' "$status" >"$result/exit-code"
printf '%s\n' "$(( $(date +%s) - start ))" >"$result/elapsed-seconds"
docker cp "$container:/logs/verifier/." "$result/"
[[ -f $result/reward.txt ]]
