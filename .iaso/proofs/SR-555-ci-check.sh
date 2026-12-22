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
cd "$IASO_CHECK_REPO"
command -v gh >/dev/null 2>&1 || iaso_check_stop "GitHub CLI is required"
python - <<'PY_CHECK'
import ast
import json
from pathlib import Path
import subprocess
import sys


def read(*args):
    result = subprocess.run(args, capture_output=True, text=True)
    if result.returncode:
        sys.exit(f"CHECK COULD NOT RUN: {args[0]} could not read the required evidence.")
    return result.stdout


def require(condition, message):
    if not condition:
        sys.exit(f"FAIL: {message}")


commit = "04f7fb844368e23d623fe9d16eda754d8c3f0abf"
run_id = "49215261459"
repository = "repos/Cols77/iaso"
run = json.loads(read("gh", "api", f"{repository}/actions/runs/{run_id}"))
require(run["head_sha"] == commit, "the GitHub run covers a different commit")
require(run["conclusion"] == "success", "the GitHub run did not succeed")
jobs = json.loads(read("gh", "api", f"{repository}/actions/runs/{run_id}/jobs"))["jobs"]
expected = {"plugin", "lint", "tests (ubuntu-latest)", "tests (macos-latest)",
            "tests (windows-latest)"}
require(len(jobs) == len(expected) and {j["name"] for j in jobs} == expected,
        "the GitHub run has a different job matrix")
require(all(j["status"] == "completed" and j["conclusion"] == "success" for j in jobs),
        "one or more required jobs did not pass")
for job in sorted(jobs, key=lambda item: item["name"]):
    print(f"{job['name']}: {job['conclusion']}")

checks = [".github/workflows/ci.yml", "tests/fakecommand.py",
          "tests/evaluate/test_hermes_host.py", "tests/hosts/test_hermes_models.py"]
for path in checks:
    require(Path(path).read_text() == read("git", "show", f"{commit}:{path}"),
            f"{path} differs from the tested public baseline")
workflow = Path(checks[0]).read_text()
require("claude plugin validate --strict plugin" in workflow,
        "the workflow no longer runs strict plugin validation")
helper = Path(checks[1]).read_text()
require('sys.platform == "win32"' in helper and "cmd.exe drops the lines" in helper,
        "the Windows exception has lost its documented reason")


def is_exception(node):
    return isinstance(node, ast.Call) and isinstance(node.func, ast.Name) \
        and node.func.id == "fake_needs_exe"


waived = {test.name for p in checks[2:] for test in ast.parse(Path(p).read_text()).body
          if isinstance(test, ast.FunctionDef) and any(map(is_exception, test.decorator_list))}
require(waived == {
    "test_ex1_hermes_works_judges_and_plays_the_owner_with_no_claude",
    "test_ex1_hermes_defaults_every_role_to_the_free_model_never_haiku",
    "test_ex2_every_free_model_rate_limited_retries_once_on_the_paid_one_and_says_so",
    "test_ex2_a_free_answer_is_never_reported_as_paid",
}, "the set of documented Windows exceptions changed")
print(f"PASS: {commit[:9]} has all five green jobs, strict plugin validation, and four documented Windows exceptions.")
print(run["html_url"])
PY_CHECK
