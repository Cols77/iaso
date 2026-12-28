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
# Shows the live overview page: serve it, add an idea from another process, watch it appear.
set -e
D=$(mktemp -d)
export GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_SYSTEM=/dev/null
git init -q -b main "$D/p"
git -C "$D/p" config user.name t
git -C "$D/p" config user.email t@t
echo x > "$D/p/a.txt"
git -C "$D/p" add -A
git -C "$D/p" commit -qm init
iaso init --root "$D/p" >/dev/null
iaso hooks install --root "$D/p" >/dev/null 2>&1 || true
rm -f "$D/p/.git/hooks/post-commit"
iaso ideas add "first idea <script>alert(1)</script>" --why seen --loop INT-1 --priority now --reason test --root "$D/p"
iaso ui --root "$D/p" > "$D/ui.log" 2>&1 &
UI=$!
sleep 4
cat "$D/ui.log"
echo "Open the Overview address above in a browser (take a screenshot): the idea shows as plain text."
echo "Adding a second idea in 20 seconds; the page must show it within 30 seconds, no reload."
sleep 20
iaso ideas add "second idea ranked now" --why other --loop INT-2 --priority now --reason test --root "$D/p"
sleep 35
echo "Now stopping the server; the page must say it is out of date and since when."
kill $UI
iaso overview --root "$D/p"
