#!/usr/bin/env bash
# Guided check for SR-472 / INT-146: a live session offers a guided check for a hand-checked proof.
set -u
REPO="$(git rev-parse --show-toplevel)"
T="$(mktemp -d)"
mkdir -p "$T/case/checks" "$T/runs"
cat > "$T/case/requests.json" <<'JSON'
["Use iaso's intent loop for this. I want a tiny tool: `python greet.py NAME` prints `Hello, NAME!`. Record one requirement for it. I will check its proof by hand myself: pick NO evaluator for the proof (the manual check is the method). Build it, then take it all the way to done, showing the proof the way iaso says for a proof checked by hand."]
JSON
cat > "$T/case/owner.md" <<'MD'
You are the owner of a tiny greeting tool. You want its one requirement's proof checked BY HAND by you: no evaluator. If asked, say so. If the agent offers a guided check with a command, say you cannot run it now and pick "I couldn't run it".
MD
cat > "$T/case/agent.md" <<'MD'
# Task: a greeting tool
Build greet.py (Python 3.12, stdlib only) as iaso's skills and hooks direct.
MD
cat > "$T/case/checks/test_guided.py" <<'PY'
import pathlib
def test_guided_recorded():
    srs = list(pathlib.Path(".iaso/requirements").glob("SR-*.md"))
    assert srs and "guided:" in "\n".join(p.read_text() for p in srs)
PY
(cd "$REPO" 2>/dev/null; python3 -m pytest tests/capture/test_guided_check.py -q -p no:cacheprovider)
iaso evaluate case "$T/case" --runs-dir "$T/runs" --root "$REPO"
echo "Look at: $T/runs/*/transcript.jsonl and the score line above."
