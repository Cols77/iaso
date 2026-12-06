#!/usr/bin/env bash
set -euo pipefail

repo=$(git rev-parse --show-toplevel)
if ! command -v codex >/dev/null 2>&1; then
  echo "codex is not installed here: the live part cannot run" >&2
  exit 1
fi
codex --version
# Live adapter check: scripted model, disposable Codex profile. Shows the native
# hooks refusing both writes in the default checkout, allowing them in a worktree,
# the synchronous answer reaching Iaso and the async prompt-text reply leaving the proof open.
PYTHONPATH="$repo/src" IASO_CODEX_LIVE_TEST=1 python3 -m pytest -q -rs -p no:cacheprovider \
  "$repo/tests/hosts/test_codex_app_server.py" \
  "$repo/tests/hosts/test_codex.py"
echo "Look for: 0 skipped and all passed."
