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
# Everything iaso could not see from its sandbox, shown from your machine. Run it from the
# repository (or its worktree) with gh logged in and uv installed. It changes nothing in the
# repository; the clean install goes into a throwaway folder under $HOME and is removed.
set -u
cd "$(git rev-parse --show-toplevel)" || exit 1
BRANCH=intent/public-baseline
WORK=$(mktemp -d "$HOME/iaso-clean-XXXXXX")     # scratch under $HOME: /tmp can be full
export TMPDIR="$WORK" GIT_AUTHOR_NAME=t GIT_AUTHOR_EMAIL=t@t GIT_COMMITTER_NAME=t GIT_COMMITTER_EMAIL=t@t
echo "== SR-555: the latest GitHub CI run of $BRANCH, job by job"
RID=$(gh run list --branch "$BRANCH" --limit 1 --json databaseId -q '.[0].databaseId')
gh run view "$RID" --json headSha,status,jobs -q '.headSha[0:9], .status, (.jobs[] | "  \(.name): \(.status) \(.conclusion)")'
echo "== SR-557: repository description and topics"
gh repo view Cols77/iaso --json description,repositoryTopics -q '.description, ([.repositoryTopics[].name] | join(", "))'
echo "== SR-557: social preview image file (upload it by hand in Settings, General, Social preview)"
file docs/assets/social-preview.png
echo "== SR-554: memory of one turn end, with nothing waiting (a worker used to start at ~500 MB)"
python scripts/measure_turn_end.py . 2>&1 | tail -3   # the worker's full upkeep: what a turn end used to start
echo "   with nothing waiting no worker starts and the turn end stays under 120 MB (tests):"
python -m pytest tests/understand/test_turn_end_cheap.py -q -p no:cacheprovider 2>&1 | tail -1
echo "== SR-558: first-time experience from a clean environment (clone, install, try the example)"
T=$WORK
( set -e; cd "$T"; unset PYTHONPATH   # the clean environment borrows nothing from this repository
  git clone -q --branch "$BRANCH" --depth 1 https://github.com/Cols77/iaso.git repo
  cp -r repo/examples/free-shipping try; cd try
  git init -q; git add -A; git commit -q -m start
  uv run -q --no-dev --project ../repo --with pytest pytest -q 2>&1 | tail -1
  IASO_HOME="$T/home" uv run -q --no-dev --project ../repo iaso init > /dev/null
  IASO_HOME="$T/home" uv run -q --no-dev --project ../repo iaso status --card | head -1
)
LEFT=$(ps -eo args | grep "$T" | grep -c "iaso.*\(worker\|stay\)" || true)
echo "background iaso processes left in the clean folder: $LEFT (expect 0)"
rm -rf "$WORK"
