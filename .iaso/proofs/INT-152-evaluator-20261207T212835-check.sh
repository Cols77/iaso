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

repo=$(git rev-parse --show-toplevel) || {
  echo 'CHECK COULD NOT RUN: run this from the repository.' >&2
  exit 97
}
work=$(mktemp -d)
command -v chromium >/dev/null || {
  echo 'CHECK COULD NOT RUN: Chromium is required.' >&2
  exit 97
}
iaso --version
export GIT_CONFIG_GLOBAL=/dev/null
export PYTHONDONTWRITEBYTECODE=1
export INT152_SOURCE="$repo"
export PYTHONPATH="$repo/src:$repo/tests${PYTHONPATH:+:$PYTHONPATH}"
export BROWSER="$work/browser-observer %s"

cat > "$work/browser-observer" <<'PY'
#!/usr/bin/env python3
import json
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

url = sys.argv[-1]
slug = parse_qs(urlsplit(url).query).get("study", ["missing-study"])[0]
out = Path(__file__).parent / "browser-observations"
out.mkdir(exist_ok=True)
with tempfile.TemporaryDirectory(prefix="parcel-chromium-") as profile:
    result = subprocess.run(
        ["chromium", "--headless", "--disable-gpu", "--no-first-run",
         "--disable-dev-shm-usage", "--no-default-browser-check",
         f"--user-data-dir={profile}", "--virtual-time-budget=5000", "--dump-dom", url],
        capture_output=True, text=True, timeout=35,
    )
body = result.stdout.replace(urlsplit(url).fragment, "[removed]")
(out / f"{slug}.html").write_text(body)
(out / f"{slug}.json").write_text(json.dumps({
    "study": slug, "status": result.returncode,
    "svg": 'aria-label="Diagram"' in body and "<svg" in body,
    "parcel": "Inspect parcel" in body and "Print label" in body,
    "video": "<video" in body,
    "captions": 'kind="subtitles"' in body or 'kind="captions"' in body,
    "sample": "What changes at the end of design" in body,
}))
if result.returncode:
    print(result.stderr[-2000:], file=sys.stderr)
sys.exit(result.returncode)
PY
chmod +x "$work/browser-observer"
cat > "$work/test_gate_and_browser.py" <<'PY'
import json
from pathlib import Path
from unittest.mock import patch

from iaso import study
from iaso.browser import launch
from understand.test_intent_loop import _loop, _run, intent

DRAFT = """## Parcel Desk today and proposed

Today, Inspect parcel precedes Print label. The proposed workflow does these steps in reverse.

```mermaid
flowchart LR
    subgraph Today
      I1[Inspect parcel] --> L1[Print label]
    end
    subgraph Proposed
      L2[Print label] --> I2[Inspect parcel]
    end
```
"""

def test_real_browser_at_reviewed_gate(intent, tmp_path, capsys):
    root = intent
    findings = tmp_path / "findings.json"
    body = tmp_path / "design.md"
    findings.write_text("[]")
    body.write_text(DRAFT)
    assert _run(root, "gate", "clarify", "--intent", "INT-001", "--findings", str(findings)) == 0
    cmd = ("gate", "plan", "--intent", "INT-001", "--findings", str(findings),
           "--preview-file", str(body))
    findings.write_text(json.dumps([{"level":"high","what":"Failed inspection needs label voiding"}]))
    assert _loop(root)["stages"]["plan"]["state"] == "open"
    assert _run(root, *cmd) != 0
    assert "Failed inspection needs label voiding" in capsys.readouterr().err
    assert _loop(root)["stages"]["plan"]["state"] == "open"
    assert study.studies(root) == []
    assert not list((OBS / "browser-observations").glob("design-preview-aaaaaaaaaaaa-*.json"))

    findings.write_text("[]")
    body.write_text(DRAFT + "\nVoid the label if inspection fails. Never dispatch that parcel.\n")
    real_popen = launch.subprocess.Popen
    servers = []

    def track(command, *args, **kwargs):
        child = real_popen(command, *args, **kwargs)
        if isinstance(command, list) and "ui" in command and "--token-stdin" in command:
            servers.append(child)
        return child

    try:
        with patch.object(launch.subprocess, "Popen", track):
            assert _run(root, *cmd) == 0
        [preview] = study.studies(root)
        assert _loop(root)["stages"]["plan"]["state"] == "passed"
        assert _loop(root)["stages"]["build"]["state"] == "open"
        assert preview["status"] == "opened"
        assert "Void the label" in preview["body"]
        observation = OBS / "browser-observations" / f"{preview['slug']}.json"
        observed = json.loads(observation.read_text())
        assert observed["study"] == preview["slug"] and observed["status"] == 0
        assert observed["svg"] and observed["parcel"]
        print("Refused review left design open. Passing review opened Chromium on the new study before the build stage.")
    finally:
        for server in servers:
            server.terminate()
            server.wait(timeout=10)

OBS = Path(__file__).resolve().parent

def test_bundled_video_in_chromium(intent):
    import os
    import shutil

    slug = "design-preview-6ab32f1ae142-8e6ad19f18e251cf"
    source = study.folder(Path(os.environ["INT152_SOURCE"]))
    dest = study.folder(intent)
    dest.mkdir(parents=True, exist_ok=True)
    for path in source.glob(f"{slug}.*"):
        shutil.copy2(path, dest / path.name)
    markdown = dest / f"{slug}.md"
    markdown.write_text(markdown.read_text().replace('status: "opened"', 'status: "new"'))
    real_popen = launch.subprocess.Popen
    servers = []

    def track(command, *args, **kwargs):
        child = real_popen(command, *args, **kwargs)
        if isinstance(command, list) and "ui" in command and "--token-stdin" in command:
            servers.append(child)
        return child

    try:
        with patch.object(launch.subprocess, "Popen", track):
            launch.open_design_preview(intent, slug)
        result = json.loads((OBS / "browser-observations" / f"{slug}.json").read_text())
        assert result["study"] == slug and result["status"] == 0
        assert all(result[tag] for tag in ("sample", "svg", "video", "captions"))
        print("Chromium displayed the saved study, Mermaid SVG, Manim player and captions track.")
    finally:
        for server in servers:
            server.terminate()
            server.wait(timeout=10)
PY

pytest -q -p no:cacheprovider "$repo/tests/understand/test_design_preview.py" "$repo/tests/browser/test_launch.py"
pytest -q -s -c "$repo/pyproject.toml" --noconftest -p conftest -p no:cacheprovider "$work/test_gate_and_browser.py"

printf '\n%s\n' 'PASS: a blocked review stayed open, a passing review opened the new study before build, and Chromium displayed the saved sample with the diagram, Manim player and captions track.'
printf '%s\n' "Open the HTML under $work/browser-observations to inspect the browser output."
printf '%s\n' 'The media check uses the saved sample. This script does not run the headless agent or judge.'
