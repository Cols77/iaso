#!/usr/bin/env bash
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
# Guided check for INT-146 / SR-472: what iaso offers for a proof you check by hand.
set -u
S="$(mktemp -d)"
git init -q -b main "$S"
git -C "$S" config user.name "Check"
git -C "$S" config user.email "check@example.com"
git -C "$S" commit -q --allow-empty -m initial
iaso init --root "$S" >/dev/null || { echo "FAILED: iaso init"; exit 1; }
rm -f "$S/.git/hooks/post-commit"
mkdir -p "$S/.iaso/requirements" "$S/checks"
printf -- '---\nid: SR-001\ntitle: Greeting\nstatement: The tool greets by name.\n---\n' \
  > "$S/.iaso/requirements/SR-001.md"
echo 'echo "Hello, Ada!"' > "$S/checks/hello.sh"

echo "=== 1. record a hand-checked proof and its guided check"
iaso proof SR-001 --root "$S" --plan "run the greeting" --kind command
iaso proof SR-001 --root "$S" --guided checks/hello.sh \
  --expect "it prints Hello, Ada!" --failure "anything else, or an error"

echo "=== 2. the question iaso gives the agent to ask you"
iaso proof SR-001 --root "$S" --ask

echo "=== 3. before any yes, the proof is still owed"
iaso proof SR-001 --root "$S"
echo "Throwaway repository: $S"
