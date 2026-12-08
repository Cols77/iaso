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
set -euo pipefail

cd "$IASO_CHECK_REPO"
browser=$(command -v chromium || command -v google-chrome) || iaso_check_stop "Chromium is needed"
cli="$IASO_CHECK_REPO/ui/node_modules/@playwright/test/cli.js"
[ -f "$cli" ] || iaso_check_stop "install the UI dependencies first"
work=$(mktemp -d)
export IASO_PYTHON="${IASO_CHECK_PY:-python3}"
export IASO_E2E_SWAP="$work/swap"
export IASO_CHECK_BROWSER="$browser"
export IASO_CHECK_SCRATCH="$work"

cat > "$work/playwright.config.mts" <<'TS'
import { resolve } from 'node:path';
const root = process.env.IASO_CHECK_REPO ?? process.cwd();
const ui = resolve(root, 'ui');
export default {
  testDir: resolve(ui, 'tests/e2e'),
  outputDir: resolve(process.env.IASO_CHECK_SCRATCH!, 'results'),
  timeout: 60000,
  expect: { timeout: 10000 },
  workers: 1,
  reporter: 'list',
  use: {
    baseURL: 'http://127.0.0.1:8765',
    launchOptions: { executablePath: process.env.IASO_CHECK_BROWSER },
  },
  webServer: {
    cwd: ui,
    command: '"$IASO_PYTHON" tests/e2e/server.py',
    url: 'http://127.0.0.1:8765/',
    timeout: 30000,
  },
};
TS
export IASO_CHECK_REPO
node "$cli" test --config "$work/playwright.config.mts" study-scroll.spec.ts
pytest -q -p no:cacheprovider tests/study/test_preview_narration.py
python - <<'PY'
import array
import json
import os
import subprocess
from pathlib import Path

from iaso.study import narration, video

clip = next(Path(".iaso/studies").glob("design-preview-*.when-the-preview-opens.storyboard.json"))
timings = video.cues(json.loads(clip.read_text(encoding="utf-8")))
source = clip.with_name(clip.name.removesuffix(".storyboard.json") + ".mp4")
render_folder = Path(os.environ["IASO_CHECK_SCRATCH"])
output = narration.add_to_video(source, timings, render_folder)
decoded = subprocess.check_output([
    "ffmpeg", "-v", "error", "-i", str(output), "-map", "0:a:0",
    "-ar", "24000", "-ac", "1", "-f", "s16le", "pipe:1",
])
samples = array.array("h", decoded)
for index, cue in enumerate(timings, 1):
    section = samples[round(cue["start"] * 24000):round(cue["end"] * 24000)]
    if not section or max(map(abs, section)) < 500:
        raise SystemExit(f"FAIL: caption cue {index} has no audible narration.")
    print(f"Caption cue {index} has audible narration.")
PY
printf '%s\n' 'PASS: the browser reached the bottom at both widths, and the narration render spoke during every caption cue.'
