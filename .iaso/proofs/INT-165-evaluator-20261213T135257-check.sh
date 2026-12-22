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
# iaso guided check: end of iaso's own lines
# Local checks of what can be shown without GitHub. Run from the repository.
set -u
cd "$(git rev-parse --show-toplevel)" || exit 1
echo "== SR-554: quiet turn end starts no worker and stays under budget"
python -m pytest tests/understand/test_turn_end_cheap.py -q -p no:cacheprovider 2>&1 | tail -5
echo "== SR-555: CI matrix and strict plugin validation are still present"
grep -n "ubuntu-latest, windows-latest, macos-latest" .github/workflows/ci.yml
grep -n "validate --strict" .github/workflows/ci.yml
echo "== SR-555: skip/xfail marks in tests (review each)"
grep -rnE "pytest\.mark\.(skip|xfail)" tests | head -20
echo "== SR-556: forbidden claims in README (expect no hits)"
grep -niE "guarantee|production-grade|fewer tokens|reduces? (token|cost)|success rate" README.md
echo "== SR-557: tags (expect none new)"
git tag
ls CONTRIBUTING.md SECURITY.md CHANGELOG.md .github/ISSUE_TEMPLATE docs/assets/social-preview.png
echo "== SR-560: count of tracked files with home paths"
git grep -lE "/home/[a-z]+/" | wc -l
