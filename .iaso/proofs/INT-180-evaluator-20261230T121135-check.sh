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
# Shows SR-636/SR-638 behaviour of the concept notes and the room's concepts API, without a model.
set -e
repo=$(git rev-parse --show-toplevel)
work=$(mktemp -d)
git init -q "$work/p"
git -C "$work/p" config user.email e@e.e
git -C "$work/p" config user.name e
cat > "$work/t.py" <<'PY'
import sys
from pathlib import Path
from iaso import concepts
from iaso.browser.service import BrowserService
d = Path(sys.argv[1])
concepts.write_note(d, "a", "Alpha", "Alpha means A.", "See [b](concept:b) and [c](concept:c).", names=["Aleph"], relations={"is part of": ["b"]})
concepts.write_note(d, "b", "Beta", "Beta means B.", "Mentions [c](concept:c).")
concepts.write_note(d, "c", "Gamma", "Gamma.", "Leaf. [a](concept:a)")
print("EX-1 both names find:", concepts.find(d, "Aleph"), concepts.find(d, "Alpha"))
s = BrowserService(d)
print("list:", [(c["slug"], c["summary"], c["names"]) for c in s.concepts()["concepts"]])
print("EX-2 relation:", s.concept("a")["relations"])
print("linked_from b:", s.concept("b")["linked_from"])
concepts.write_note(d, "x", "X", "x.", "", relations={"uses": ["ghost"]})
print("EX-3 check:", concepts.check(d))
PY
python3 "$work/t.py" "$work/p"
pytest -q "$repo/tests/understand/test_vocabulary.py" "$repo/tests/browser"
echo "Expect: both names -> a; relation 'is part of' -> Beta; EX-3 check names note 'x' and 'ghost'; pytest passes."
