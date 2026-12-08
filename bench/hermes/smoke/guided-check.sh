#!/usr/bin/env bash
# INT-151 guided check, for what IASO's evaluator could not reach (the pilot VM). It reads only
# EVIDENCE_DIR, a copy of the VM's raw results (smoke 7's /app as a git bundle, its attempt and
# control records, its Hermes session models, its prompt log and IASO's closed-loop log; the hermes-forge and hermes-forge2 round-1
# snapshots with their saved verifier output), and works in its own temporary folder.
#   bash bench/hermes/smoke/guided-check.sh [EVIDENCE_DIR]   (default: the pilot folder's copy)
# Ends with "INT-151 GUIDED CHECK: ALL PASS" or "INT-151 GUIDED CHECK: FAIL".
set -u
export PYTHONDONTWRITEBYTECODE=1   # reads only: no __pycache__ left in the repository
root=$(git rev-parse --show-toplevel) || { echo "run it from inside the repository"; exit 2; }
ev=$(cd "${1:-$HOME/iaso-evocode-pilot/evidence/int151-evidence}" && pwd) || exit 2
[ -d "$ev/smoke7" ] && [ -d "$ev/rounds" ] || { echo "no smoke7/ and rounds/ in $ev"; exit 2; }
py=
for p in "$root/.venv/bin/python" "$(cd "$root" && cd "$(git rev-parse --git-common-dir)/.." && pwd)/.venv/bin/python" python3; do
  if "$p" -c "import pytest" 2>/dev/null; then py=$p; break; fi
done
[ -n "$py" ] || { echo "no python with pytest found"; exit 2; }
tmp=$(mktemp -d); trap 'rm -rf "$tmp"' EXIT
fail=0
ok() { echo "ok: $*"; }
bad() { echo "FAIL: $*"; fail=1; }

echo "== 1. the runner's fixtures (SR-484 to SR-488: fake hermes, fake iaso, no model)"
if (set -o pipefail; cd "$root" && PYTHONPATH="$root/src:$root" "$py" -m pytest tests/hermes_bench -q \
    -p no:cacheprovider -o addopts= -rN --basetemp "$tmp/pytest" 2>&1 | tail -1); then
  ok "fixtures"; else bad "fixtures"; fi

echo "== 2. smoke 7 (SR-489), from its raw results"
S=$ev/smoke7
grep -E "^(PASS|FAIL)" "$S/smoke-summary.txt"
if [ "$(grep -c "^PASS" "$S/smoke-summary.txt" 2>/dev/null)" = 6 ] && ! grep -q "^FAIL" "$S/smoke-summary.txt"; then
  ok "six smoke controls pass"; else bad "the smoke summary does not show six passes and no failure"; fi
git clone -q "$S/app.bundle" "$tmp/app" 2>/dev/null && git -C "$tmp/app" fetch -q origin 'refs/heads/*:refs/heads/*' 2>/dev/null
"$py" - "$S" "$tmp/app" <<'PY' && ok "control: not verified on the candidate, main unchanged" || bad "control"
import json, subprocess, sys
S, app = sys.argv[1], sys.argv[2]
d = json.load(open(S + "/control.out"))
before, after = (open(f"{S}/control-main-{w}.txt").read().strip() for w in ("before", "after"))
att = json.load(open(S + "/attempt.json"))
print("control verdict:", d["verdict"], "| main before", before[:12], "after", after[:12])
print("finding:", d["summary"][:240])
seen = subprocess.run(["git", "-C", app, "cat-file", "-e", before + "^{commit}"]).returncode == 0
print("main at the control is in the app's history:", seen, "| the round started from it:",
      att["main_start"] == before)
sys.exit(0 if d["verdict"] == "not verified" and before == after and seen
         and att["main_start"] == before else 1)
PY
"$py" - "$root" "$S" "$tmp/app" <<'PY' && ok "the planted candidate had the wrong threshold, the delivered main the right one" || bad "candidate vs main"
import json, subprocess, sys
root, S, app = sys.argv[1:4]
planted = open(root + "/bench/hermes/smoke/candidate/discount.py").read()
seen = json.load(open(S + "/control.out"))["summary"]
main = subprocess.run(["git", "-C", app, "show", "main:discount.py"], capture_output=True,
                      text=True).stdout
# the agent amended the planted commit, so the wrong code is no longer in the app's history
print("planted file has `total > 100`:", "total > 100" in planted,
      "| the evaluator's finding names it:", "total > 100" in seen,
      "| main has `total >= 100`:", "total >= 100" in main)
sys.exit(0 if "total > 100" in planted and "total > 100" in seen and "total >= 100" in main else 1)
PY
end=$("$py" -c "import json,sys; print(json.load(open(sys.argv[1]))['main_end'])" "$S/attempt.json")
git -C "$tmp/app" archive "$end" > "$tmp/main.tar"
"$py" "$root/bench/hermes/smoke/check.py" 1 "$tmp/main.tar" "$tmp/main-check" >/dev/null 2>&1
r=$(cat "$tmp/main-check/reward.txt" 2>/dev/null)
echo "independent check on the delivered main ${end:0:12}: reward $r"
[ "$r" = "1.0" ] && [ "$(git -C "$tmp/app" rev-parse main)" = "$end" ] && ok "delivered main passes the independent check" || bad "independent check"
"$py" - "$S/session-models.tsv" <<'PY' && ok "free models only" || bad "a model not on the free tier"
import sys
ms = sorted({l.split("\t")[1].strip() for l in open(sys.argv[1]) if "\t" in l and l.split("\t")[1].strip()})
print("models in Hermes's session store:", " ".join(ms))
sys.exit(0 if ms and all(m.endswith(":free") for m in ms) else 1)
PY
git -C "$tmp/app" checkout -q main 2>/dev/null
mkdir -p "$tmp/app/.iaso/session" "$tmp/app/.iaso/log" && cp "$S/prompts.jsonl" "$tmp/app/.iaso/session/"
cp -r "$S/intent-done" "$tmp/app/.iaso/log/"     # IASO's log of closed loops, not in git
(cd "$root" && PYTHONPATH="$root" "$py" - "$tmp/app" "$S/attempt.json" <<'PY') && ok "the runner's probe finds the agent's loop (SR-485)" || bad "loop"
import json, sys
from bench.hermes.box import LocalBox
from bench.hermes import state as S
session = json.load(open(sys.argv[2]))["session_id"]
loop = S.loop_of(S.probe(LocalBox(sys.argv[1]), sys.executable), session)
print("loop:", loop and {k: loop[k] for k in ("intent", "step", "session")})
sys.exit(0 if loop and loop["intent"] else 1)
PY

echo "== 3. saved round-1 snapshots on their committed main (SR-488), no model call"
for d in "$ev"/rounds/*/; do
  name=$(basename "$d")
  (cd "$root" && PYTHONPATH="$root" "$py" - "$d" "$name" "$tmp" <<'PY') || bad "rescore $name"
import json, sys
from pathlib import Path
from bench.hermes import score
d, name, tmp = Path(sys.argv[1]), sys.argv[2], Path(sys.argv[3])
start, end = score.main_ref(d / "app-before.tar"), score.main_ref(d / "app-after.tar")
work = tmp / ("main-" + name)
work.mkdir()
committed = score.main_tar(d / "app-after.tar", work / "main.tar")
saved = json.loads((d / "score.json").read_text())
cand = {"reward": score._reward(d / "verifier"), **score._cases(d / "verifier")}
main = {"reward": score._reward(d / "verifier-main"), **score._cases(d / "verifier-main")}
moved = bool(end) and end != start
print(f"{name}: working tree {cand.get('passed')}/{cand.get('total')}, committed main "
      f"{main.get('passed')}/{main.get('total')} (ForgeKit verifier output saved on the VM), "
      f"main moved {moved}")
same = (committed == saved["committed"]["commit"] and moved == saved["main_moved"]
        and main.get("passed") == saved["committed"].get("passed"))
sys.exit(0 if committed and same else 1)
PY
done
echo "The report's table: hermes-forge A and B 28/41, hermes-forge2 A 43/43 (main moved), B 28/41."
[ $fail = 0 ] && echo "INT-151 GUIDED CHECK: ALL PASS" || echo "INT-151 GUIDED CHECK: FAIL"
