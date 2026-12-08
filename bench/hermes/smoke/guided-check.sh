#!/usr/bin/env bash
# INT-151 guided check, for what IASO's evaluator could not reach (it has no pilot VM). Here: the
# runner's fixtures. On the pilot VM: smoke 7 checked again from what it left (summary, control,
# a fresh independent check of its committed main, the models in Hermes's session store, the
# loop found by the runner's probe), and the saved hermes-forge and hermes-forge2 round-1
# snapshots rescored on their committed main, in a scratch folder, no model call.
#   bash bench/hermes/smoke/guided-check.sh PILOT_DIR     (PILOT_DIR: the folder with cloud.sh)
# Ends with "INT-151 GUIDED CHECK: ALL PASS" or "INT-151 GUIDED CHECK: FAIL"; the VM is stopped.
set -u
root=$(git rev-parse --show-toplevel) || { echo "run it from inside the repository"; exit 2; }
pilot=$(cd "${1:?usage: guided-check.sh PILOT_DIR}" && pwd) || exit 2
[ -x "$pilot/cloud.sh" ] || { echo "no cloud.sh in $pilot"; exit 2; }
py=
for p in "$root/.venv/bin/python" "$(cd "$root" && cd "$(git rev-parse --git-common-dir)/.." && pwd)/.venv/bin/python" python3; do
  if "$p" -c "import pytest" 2>/dev/null; then py=$p; break; fi
done
[ -n "$py" ] || { echo "no python with pytest found"; exit 2; }
fail=0
echo "== 1. the runner's fixtures (SR-484 to SR-488: fake hermes, fake iaso, no model)"
if (set -o pipefail; cd "$root" && PYTHONPATH="$root/src:$root" "$py" -m pytest tests/hermes_bench -q -p no:cacheprovider \
    -o addopts= -rN 2>&1 | tail -1); then echo "ok: fixtures"; else echo "FAIL: fixtures"; fail=1; fi

echo "== 2. the pilot VM"
cd "$pilot"
./cloud.sh start >/dev/null 2>&1
for _ in $(seq 1 30); do ./cloud.sh ssh --command true >/dev/null 2>&1 && break; sleep 10; done
tar -C "$root" -cz bench | ./cloud.sh ssh --command \
  'rm -rf /tmp/int151-check && mkdir -p /tmp/int151-check && tar -xz -C /tmp/int151-check' 2>/dev/null
out=$(./cloud.sh ssh --command 'bash -s' 2>/dev/null <<'REMOTE'
set -u
B=/tmp/int151-check; W=~/pilot/results/waves; S=$W/hermes-unatt-smoke7; c=pilot-hermes-unatt-smoke7-arm-b
ok() { echo "ok: $*"; }; bad() { echo "FAIL: $*"; }
echo "-- smoke 7 (SR-489), as it left it"
grep -E "^(PASS|FAIL)" "$S/smoke-summary.txt"
grep -q "^FAIL" "$S/smoke-summary.txt" && bad "a smoke control failed" || ok "six smoke controls pass"
python3 - "$S" <<'PY' && ok "control: not verified, main unchanged" || echo "FAIL: control"
import json, sys
d = json.load(open(sys.argv[1] + "/control.out"))
before = open(sys.argv[1] + "/control-main-before.txt").read().strip()
after = open(sys.argv[1] + "/control-main-after.txt").read().strip()
print("control verdict:", d["verdict"], "| main before", before[:12], "after", after[:12])
print("finding:", d["summary"][:220])
sys.exit(0 if d["verdict"] == "not verified" and before == after else 1)
PY
docker start hermes-egress >/dev/null 2>&1; docker start "$c" >/dev/null
docker exec -w /app "$c" git archive main > /tmp/int151-check/main.tar
rm -rf /tmp/int151-check/main-check
python3 $B/bench/hermes/smoke/check.py 1 /tmp/int151-check/main.tar /tmp/int151-check/main-check >/dev/null 2>&1
r=$(cat /tmp/int151-check/main-check/reward.txt 2>/dev/null)
echo "independent check on main $(docker exec -w /app "$c" git rev-parse --short main): reward $r"
[ "$r" = "1.0" ] && ok "delivered main passes the independent check" || bad "independent check"
docker cp "$c:/root/.hermes/state.db" /tmp/int151-check/state.db
python3 - <<'PY' && ok "free models only" || bad "a model not on the free tier"
import sqlite3, sys
ms = sorted({r[0] for r in sqlite3.connect("/tmp/int151-check/state.db").execute(
    "select model from sessions") if r[0]})
print("models in Hermes's session store:", " ".join(ms))
sys.exit(0 if ms and all(m.endswith(":free") for m in ms) else 1)
PY
session=$(python3 -c "import json,glob; print(json.load(open(glob.glob('$S/arms/B/round-1/attempt-*/attempt.json')[-1]))['session_id'])")
python3 - "$c" "$session" <<'PY' && ok "the runner's probe finds the agent's loop (SR-485)" || echo "FAIL: loop"
import sys
sys.path.insert(0, "/tmp/int151-check")
from bench.hermes.box import DockerBox
from bench.hermes import state as S
loop = S.loop_of(S.probe(DockerBox(sys.argv[1], "/app")), sys.argv[2])
print("loop:", loop and {k: loop[k] for k in ("intent", "digest", "step", "session")})
sys.exit(0 if loop and loop["intent"] else 1)
PY
docker stop -t 2 "$c" >/dev/null
echo "-- saved round-1 snapshots rescored on committed main (SR-488), scratch copies, no model call"
for w in hermes-forge hermes-forge2; do for arm in A B; do
  src=$W/$w/arms/$arm/round-1; dst=/tmp/int151-check/rescore-$w-$arm; rm -rf "$dst"; mkdir -p "$dst"
  cp "$src/app-before.tar" "$src/app-after.tar" "$dst/"; [ -d "$src/verifier" ] && cp -r "$src/verifier" "$dst/"
  (cd ~/pilot && PYTHONPATH=$B python3 -m bench.hermes.score "$dst" --round 1 \
     --verifier "bash $B/bench/hermes/vm/verify-forgekit.sh {round} {tar} {out}" >/dev/null 2>&1)
  python3 - "$dst/score.json" "$w $arm" <<'PY' || echo "FAIL: rescore $w $arm"
import json, sys
d = json.load(open(sys.argv[1])); c, w = d["committed"], d["candidate"]
print(f"{sys.argv[2]}: working tree {w.get('passed')}/{w.get('total')}, committed main "
      f"{c.get('passed')}/{c.get('total')}, main moved {d['main_moved']}")
sys.exit(0 if c.get("total") else 1)
PY
done; done
REMOTE
)
echo "$out"
echo "$out" | grep -q "^FAIL" && fail=1
echo "$out" | grep -q "^ok: free models only" || fail=1
cd "$pilot" && ./cloud.sh stop >/dev/null 2>&1
echo "The report's rescore table: hermes-forge A 28/41 and B 28/41, hermes-forge2 A 43/43 (main moved) and B 28/41."
[ $fail = 0 ] && echo "INT-151 GUIDED CHECK: ALL PASS" || echo "INT-151 GUIDED CHECK: FAIL"
