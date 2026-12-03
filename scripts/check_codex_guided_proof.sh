#!/usr/bin/env bash
set -euo pipefail

cd "$(git rev-parse --show-toplevel)"
common_dir=$(git rev-parse --path-format=absolute --git-common-dir)
project_python="$PWD/.venv/bin/python"
if [[ ! -x "$project_python" ]]; then
  project_python="$common_dir/../.venv/bin/python"
fi
if [[ ! -x "$project_python" ]]; then
  printf '%s\n' 'The IASO development virtual environment is missing.' >&2
  exit 1
fi

codex --version
PYTHONPATH="$PWD/src" IASO_CODEX_LIVE_TEST=1 "$project_python" -m pytest -q \
  tests/hosts/test_codex_app_server.py \
  tests/hosts/test_codex.py::test_installed_answer_hook_requires_the_exact_native_question
printf '%s\n' 'The installed Codex hook applied the exact synchronous reply in the fixture.' \
  'The async prompt reply left the fixture proof open.'
