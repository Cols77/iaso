#!/usr/bin/env bash
# SR-472: watch a guided check being offered and held, in a throwaway repository, with the
# iaso of this checkout. No model is asked; nothing here is touched.
set -eu
REPO=$(git rev-parse --show-toplevel)
PY=$(cd "$REPO" && cd "$(git rev-parse --git-common-dir)/.." && pwd)/.venv/bin/python
export PYTHONPATH="$REPO/src"
iaso() { "$PY" -m iaso "$@"; }
T=$(mktemp -d); cd "$T"
git init -q -b main; git config user.email check@example.com; git config user.name check
git commit -q --allow-empty -m start
iaso init >/dev/null
iaso new requirement --title "Greets you" --statement "The tool greets you." >/dev/null
printf 'echo "Hello!"\n' > greet-check.sh
iaso proof SR-001 --plan "run the greeting" --kind command >/dev/null
iaso proof SR-001 --guided greet-check.sh --expect "it prints Hello!" --failure "nothing prints" >/dev/null
cat > show.py <<'PY'
from iaso.api import open_core
from iaso.capture import proof
def waits():
    return "WAITS" if proof.unconfirmed_proofs(open_core("."), ["SR-001"]) else "released"
core = open_core(".")
asked = proof.ask(core, "SR-001", "check")["questions"][0]
labels = [o["label"] for o in asked["options"]]
print("1. The question you would be asked:\n\n" + asked["question"] + "\n")
print("   Answers: " + " | ".join(labels))
print("2. Before your answer, the merge:", waits())
tag = proof.confirmation(core, "SR-001", asked["question"], labels)
core.log_append("events", "proof-confirmed", {**tag, "answer": proof.YES})
print("3. After a yes, the merge:", waits())
open("greet-check.sh", "a").write("echo changed\n")
print("4. After the script changes, the merge:", waits())
PY
"$PY" show.py
cd /; rm -rf "$T"
