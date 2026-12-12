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

root="$(git rev-parse --show-toplevel)"
cd "$root"
printf '\n%s\n' 'Reviewed brief, restart, delivery and late review checks'
pytest -q tests/understand/test_reviewed_presentation.py \
    tests/understand/test_codex_thread.py tests/study/test_preview_narration.py

printf '\n%s\n' 'Open the reviewed example from the browser study room'
brief=design-preview-ca1e0c52e40d3210d3ed497a-c062e844e7a78c64
if [[ "${1:-}" != --automated ]]; then
    iaso study open "$brief" --root "$root"
fi

clip="$root/.iaso/proofs/INT-152-plan-review.mp4"
captions="$root/.iaso/proofs/INT-152-plan-review.vtt"
if ! command -v ffprobe >/dev/null; then
    printf '%s\n' 'ffprobe is required to check the recorded audio and video tracks.' >&2
    exit 2
fi
python3 - "$clip" "$captions" <<'PY'
import json
from pathlib import Path
import re
import subprocess
import sys

clip, captions = sys.argv[1:]
streams = subprocess.check_output(
    ["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,duration",
     "-of", "json", clip],
    text=True,
)
durations = {
    stream["codec_type"]: float(stream["duration"])
    for stream in json.loads(streams)["streams"]
}
text = Path(captions).read_text(encoding="utf-8")
cues = re.findall(r"(?m)^\d\d:\d\d:\d\d\.\d{3} --> \d\d:\d\d:\d\d\.\d{3}$", text)
assert len(cues) == 4, f"expected four caption cues, got {len(cues)}"
assert durations.get("audio", 0) >= 18.4 and durations.get("video", 0) >= 18.4, durations
print("The saved example has audio, video and four caption cues.")
PY

if [[ "${1:-}" == --automated ]]; then
    printf '%s\n' 'Automated check complete. Playback listening still needs the owner.'
    exit 0
fi
if ! command -v ffplay >/dev/null; then
    printf 'Play the clip and load the captions in your own player.\n%s\n%s\n' "$clip" "$captions"
    exit 2
fi
scratch="$(mktemp -d)"
trap 'rm -f "$scratch/clip.mp4" "$scratch/captions.vtt"; rmdir "$scratch"' EXIT
cp "$clip" "$scratch/clip.mp4"
cp "$captions" "$scratch/captions.vtt"
printf '%s\n' 'Listen for four clear phrases. A late result reaches plan B in the old gate and stops in the revised gate.'
(cd "$scratch" && ffplay -hide_banner -loglevel error -autoexit -vf 'subtitles=captions.vtt' clip.mp4)
