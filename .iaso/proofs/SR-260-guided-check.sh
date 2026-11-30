#!/usr/bin/env bash
# SR-260: watch a merge into main being refused until you have said yes to the proof, then
# going through. A throwaway repository, the iaso of this checkout, no model asked. Your yes
# is played by the script: nothing here is recorded in your project.
set -eu
REPO=$(git rev-parse --show-toplevel)
PY=$(cd "$REPO" && cd "$(git rev-parse --git-common-dir)/.." && pwd)/.venv/bin/python
export PYTHONPATH="$REPO/src"
iaso() { "$PY" -m iaso "$@"; }
fail() { echo "FAILED: $*"; exit 1; }
"$PY" -c 'import iaso' || fail "iaso cannot run with $PY"
T=$(mktemp -d); cd "$T"
git init -q -b main; git config user.email check@example.com; git config user.name check
git commit -q --allow-empty -m start
iaso init >/dev/null
iaso hooks install >/dev/null
git add -A; git commit -qm "set up"
git checkout -qb feature
iaso new requirement --title "Greets you" --statement "The tool greets you." >/dev/null
printf 'print("Hello!")\n' > hello.py
"$PY" hello.py > greeting.txt
iaso proof SR-001 --plan "run the greeting" --kind command >/dev/null
iaso proof SR-001 --evidence greeting.txt --summary "it printed Hello!" --passed >/dev/null
git add -A; git commit -qm "greeting"
git checkout -q main

echo "1. Merging before you have said yes:"
if git merge --no-ff feature -m "merge greeting" > merge.log 2>&1; then
  cat merge.log; fail "the merge went through without a yes"
fi
grep -q "Greets you" merge.log || { cat merge.log; fail "refused, but not for this proof"; }
grep "Greets you" merge.log | head -3
echo "   => refused"

echo "2. You say yes to the proof question (played by this script):"
"$PY" - <<'PY'
from iaso.api import open_core
from iaso.capture import proof
core = open_core(".")
asked = proof.ask(core, "SR-001", "check")["questions"][0]
print("   " + asked["question"].splitlines()[0])
tag = proof.confirmation(core, "SR-001", asked["question"], [o["label"] for o in asked["options"]])
core.log_append("events", "proof-confirmed", {**tag, "answer": proof.YES})
print("   => " + proof.YES)
PY

echo "3. Finishing the same merge:"
if ! git commit --no-edit > commit.log 2>&1; then cat commit.log; fail "still refused after the yes"; fi
[ -f hello.py ] && git log -1 --format=%s | grep -q merge || fail "no merge was recorded"
echo "   => the merge is recorded: $(git log -1 --format=%s)"
echo "PASSED"
cd /; rm -rf "$T"
