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
python_bin=${IASO_CHECK_PY:-python3}

"$python_bin" -m pytest -q tests/understand/test_design_preview.py tests/browser/test_launch.py
"$python_bin" - <<'PY'
from pathlib import Path
import shutil
import subprocess
import tempfile
from unittest.mock import patch

from iaso import study
from iaso.browser import launch

source = study.folder(Path.cwd())
slug = "design-preview-6ab32f1ae142-8e6ad19f18e251cf"
browser = shutil.which("chromium") or shutil.which("google-chrome")
if browser is None:
    raise SystemExit("Chromium or Google Chrome is required to check the rendered page.")

popen = subprocess.Popen
servers = []


def track_server(command, *args, **kwargs):
    child = popen(command, *args, **kwargs)
    if "-m" in command and "ui" in command:
        servers.append(child)
    return child


with tempfile.TemporaryDirectory(prefix="iaso-preview-check-") as scratch:
    root = Path(scratch)
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    target = study.folder(root)
    target.mkdir(parents=True)
    for path in source.glob(f"{slug}.*"):
        shutil.copy2(path, target / path.name)
    markdown = target / f"{slug}.md"
    markdown.write_text(
        markdown.read_text(encoding="utf-8").replace('status: "opened"', 'status: "new"'),
        encoding="utf-8",
    )

    def render_page(url):
        result = subprocess.run(
            [browser, "--headless", "--disable-gpu", "--no-first-run",
             "--no-default-browser-check", f"--user-data-dir={root / 'browser'}",
             "--virtual-time-budget=9000", "--dump-dom", url],
            capture_output=True, text=True, timeout=35,
        )
        if result.returncode:
            raise OSError(f"The headless browser exited with status {result.returncode}.")
        page = result.stdout
        checks = {
            "preview text": "What changes at the end of design" in page,
            "rendered Mermaid diagram": 'aria-label="Diagram"' in page and "<svg" in page,
            "Manim video": "<video" in page,
            "subtitles": 'kind="subtitles"' in page or 'kind="captions"' in page,
        }
        for label, passed in checks.items():
            print(f"{label}: {'pass' if passed else 'FAIL'}")
        return all(checks.values())

    try:
        with patch.object(launch.subprocess, "Popen", track_server), patch.object(
                launch.webbrowser, "open", render_page):
            launch.open_design_preview(root, slug)
        if study.get(root, slug)["status"] != "opened":
            raise SystemExit("FAIL: the study was not marked opened.")
    finally:
        for server in servers:
            server.terminate()
            server.wait(timeout=10)
PY
printf '%s\n' 'PASS: the plan published and opened the preview with its diagram, Manim clip and subtitles.'
