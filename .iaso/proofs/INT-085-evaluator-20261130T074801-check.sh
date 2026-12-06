#!/bin/bash
# Hook proof for INT-085: refused merge naming why, then success once approved.
set -u
t=$(mktemp -d); cd "$t"
git init -q -b main s && cd s
git config user.email a@b.c; git config user.name t
echo 'x=1' > a.py; git add -A; git commit -qm init
iaso init >/dev/null
iaso hooks install >/dev/null 2>&1
git add -A; git commit -qm adopt
git checkout -qb feat
iaso new requirement --title "Greets the owner" --statement "The tool greets the owner by name."
echo 'def greet(n): return "hi "+n' > greet.py
iaso link SR-001 implemented_by greet.py
iaso proof SR-001 --plan "run greet" --kind command
iaso proof SR-001 --evidence https://x.test/r --summary "printed hi" --passed
git add -A; git commit -qm "greeting SR-001"; git checkout -q main
echo "=== 1. git merge: expect a refusal naming 'Greets the owner' (not confirmed by you), exit 1"
git merge --no-ff feat -m m; echo "exit $?"
echo "=== 2. In a Claude session on $t/s, answer Yes to the question printed by: iaso proof SR-001 --ask"
echo "=== 3. Then git merge --continue should succeed; git push to a remote runs the check with the covering tests only"
echo "work folder: $t/s"
