#!/usr/bin/env bash
# SR-472: watch a guided check being offered and held, in a throwaway repository, with the
# iaso of this checkout. No model is asked; nothing here is touched.
set -eu
# iaso guided check: iaso's own lines, keep them as they are
unset IASO_PLUGIN_ROOT CLAUDE_PLUGIN_DATA IASO_HOME GIT_DIR GIT_WORK_TREE GIT_INDEX_FILE
unset GIT_COMMON_DIR GIT_OBJECT_DIRECTORY GIT_ALTERNATE_OBJECT_DIRECTORIES GIT_NAMESPACE
unset GIT_PREFIX GIT_CEILING_DIRECTORIES
export GIT_CONFIG_GLOBAL=/dev/null
iaso_check_stop() {
  echo "CHECK COULD NOT RUN: $1. This is not the result of the check." >&2
  exit 97
}
IASO_CHECK_REPO=$(git rev-parse --show-toplevel 2>/dev/null) \
  || iaso_check_stop "run it from inside the repository"
if [ -d "$IASO_CHECK_REPO/src/iaso" ]; then
  IASO_CHECK_MAIN=$(cd "$IASO_CHECK_REPO" 2>/dev/null \
    && cd "$(git rev-parse --git-common-dir 2>/dev/null)/.." 2>/dev/null && pwd)
  export PYTHONPATH="$IASO_CHECK_REPO/src${PYTHONPATH:+:$PYTHONPATH}"
  IASO_CHECK_PY=
  for p in "$IASO_CHECK_REPO/.venv/bin/python" "$IASO_CHECK_MAIN/.venv/bin/python" \
      "$(command -v python3)" "$(command -v python)"; do
    if [ -x "$p" ] && "$p" -c "import iaso.cli" 2>/dev/null; then IASO_CHECK_PY=$p; break; fi
  done
  [ -n "$IASO_CHECK_PY" ] || iaso_check_stop \
    "no python here can run iaso from $IASO_CHECK_REPO/src (tried .venv, python3, python)"
  IASO_CHECK_BIN=$(mktemp -d)
  printf '#!/bin/sh\nexec "%s" -m iaso "$@"\n' "$IASO_CHECK_PY" > "$IASO_CHECK_BIN/iaso"
  chmod +x "$IASO_CHECK_BIN/iaso"
  export PATH="$IASO_CHECK_BIN:$PATH"
fi
iaso --version >/dev/null 2>&1 || iaso_check_stop "the iaso command does not run here"
# iaso guided check: end of iaso's own lines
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
    return ("the merge is still blocked" if proof.unconfirmed_proofs(open_core("."), ["SR-001"])
            else "the merge is allowed")
core = open_core(".")
asked = proof.ask(core, "SR-001", "check")["questions"][0]
labels = [o["label"] for o in asked["options"]]
print("1. The question you would be asked:\n\n" + asked["question"] + "\n")
print("   Answers: " + " | ".join(labels))
print("2. Before your answer:", waits())
tag = proof.confirmation(core, "SR-001", asked["question"], labels)
core.log_append("events", "proof-confirmed", {**tag, "answer": proof.YES})
print("3. After you answer yes:", waits())
open("greet-check.sh", "a").write("echo changed\n")
print("4. After someone changes the script:", waits())
PY
"$IASO_CHECK_PY" show.py
cd /; rm -rf "$T"
