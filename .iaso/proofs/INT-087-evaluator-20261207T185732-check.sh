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
set -eu

repo=$(git rev-parse --show-toplevel) || iaso_check_stop "run it from the repository"
work=$(mktemp -d) || iaso_check_stop "could not create a temporary folder"
trap 'python -c "import shutil, sys; shutil.rmtree(sys.argv[1], ignore_errors=True)" "$work"' EXIT
export PYTHONDONTWRITEBYTECODE=1
export GIT_CONFIG_GLOBAL=/dev/null

iaso --version
echo "Checking the answer reader with a scripted dispatcher and real hooks."
if pytest -q -p no:cacheprovider --basetemp "$work/pytest" \
    "$repo/tests/understand/test_queue.py::test_ex1_prompt_hook_returns_within_budget_without_waiting" \
    "$repo/tests/understand/test_read_job.py::test_one_job_per_turn_six_items" \
    "$repo/tests/understand/test_e2e_flows.py::test_flow_2_mixed_answer_one_job_confirm_and_change" \
    "$repo/tests/understand/test_e2e_flows.py::test_flow_5_a_job_not_finished_at_the_turns_end_is_collected_next_turn" \
    "$repo/tests/understand/test_statusline_progress.py::test_a_one_call_step_shows_no_count" \
    "$repo/tests/understand/test_worker.py::test_the_turns_upkeep_runs_under_the_lock_with_a_fresh_heartbeat"
then
    echo "PASS: the prompt returned while the reader worked, progress said 'reading your answer', one read call handled the turn, and the result arrived once."
else
    echo "FAIL: inspect the pytest assertion above for the missing behavior."
    exit 1
fi
echo "This check uses scripted model responses. The animated band still needs an attended Claude Code session."
