#!/bin/sh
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
  for p in python python3; do   # the project's interpreter, which has pytest
    printf '#!/bin/sh\nexec "%s" "$@"\n' "$IASO_CHECK_PY" > "$IASO_CHECK_BIN/$p"
  done
  printf '#!/bin/sh\nexec "%s" -m pytest "$@"\n' "$IASO_CHECK_PY" > "$IASO_CHECK_BIN/pytest"
  chmod +x "$IASO_CHECK_BIN/iaso" "$IASO_CHECK_BIN/python" "$IASO_CHECK_BIN/python3" \
    "$IASO_CHECK_BIN/pytest"
  export PATH="$IASO_CHECK_BIN:$PATH"
fi
iaso --version >/dev/null 2>&1 || iaso_check_stop "the iaso command does not run here"
# iaso guided check: end of iaso's own lines
# INT-191: presses the three choices of the Checks tab through the same command the pane runs,
# in a throwaway home and repository, and tries an edit in main's checkout after each press.
# Your own ~/.config/iaso/levels is not touched. It does not draw the pane itself.
set -u
git rev-parse --show-toplevel >/dev/null || exit 1
tmp=$(mktemp -d)
export HOME="$tmp/home" IASO_HOME="$tmp/home/.iaso"
mkdir -p "$HOME" "$tmp/repo"
repo="$tmp/repo"
cd "$repo" || exit 1
git init -q -b main
git config user.name owner
git config user.email owner@example.invalid
echo "x = 1" > a.py
git add -A && git commit -qm start
iaso init >/dev/null || { echo "FAIL: iaso init did not run"; exit 1; }
git add -A
git commit -qm iaso >/dev/null || true

key=a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1
digest=$(python3 -c "import hashlib,sys; print(hashlib.sha256(bytes.fromhex(sys.argv[1])).hexdigest())" "$key")
printf '{"key_digest":"%s"}' "$digest" | iaso mod hello --session s1 --root "$repo" --json >/dev/null

mark() {
  python3 -c 'import json,sys
c=json.load(sys.stdin)["checks"]
for o in c["choices"]: print("    %s %s" % ("(*)" if o["value"]==c["now"] else "( )", o["label"]))
print("    checks with their own level:", c["own"])'
}
press() {
  printf '{"tab":"checks","value":"%s","key":"%s"}' "$1" "$key" | iaso mod settings --session s1 --root "$repo" --json | mark
}
edit() {
  out=$(printf '{"session_id":"s1","cwd":"%s","hook_event_name":"PreToolUse","tool_name":"Edit","tool_input":{"file_path":"%s/a.py","old_string":"x = 1","new_string":"x = 2"}}' "$repo" "$repo" | iaso hook pre-tool)
  case "$out" in
    *'"deny"'*) echo "    edit of a.py: REFUSED" ;;
    *"only a hint"*) echo "    edit of a.py: goes through with a hint" ;;
    *) echo "    edit of a.py: goes through" ;;
  esac
}

echo "Nothing set on this machine:"
echo '{}' | iaso mod settings --session s1 --root "$repo" --json | mark
edit
for choice in trial landing full; do
  echo "Press $choice:"
  press "$choice"
  edit
done
echo "A press without the pane's key:"
if echo '{"tab":"checks","value":"trial"}' | iaso mod settings --session s1 --root "$repo" --json >/dev/null 2>&1; then
  echo "    FAIL: accepted"
else
  echo "    refused"
fi
echo "A line iaso cannot read, then press trial:"
printf 'preset: full\ngaurd.stage: off\n' > "$HOME/.config/iaso/levels"
printf '{"tab":"checks","value":"trial","key":"%s"}' "$key" | iaso mod settings --session s1 --root "$repo" --json 2>&1 | sed 's/^/    /'
echo "    the levels file still holds:"
sed 's/^/      /' "$HOME/.config/iaso/levels"
echo "Project settings changed (nothing listed means unchanged):"
git -C "$repo" status --porcelain .iaso/config.yaml
echo "To see the pane itself: in a Claude Code session, press iaso's settings button, tab Checks."
