#!/usr/bin/env bash
# INT-167 guided check (SR-567..572): runs a vague request ("let me pick models in the settings
# pane") through the new clarify and plan gates with a scripted judge, and the skill texts.
set -euo pipefail
cd "$(git rev-parse --show-toplevel)"
common_dir=$(git rev-parse --path-format=absolute --git-common-dir)
py="$PWD/.venv/bin/python"
[[ -x "$py" ]] || py="$common_dir/../.venv/bin/python"

PYTHONPATH="$PWD/src" "$py" -m pytest -o addopts="" -p no:warnings -p no:randomly -v \
  tests/understand/test_clarification_stage.py tests/understand/test_clarification_ponytail.py 2>&1 \
  | grep -E "PASSED|FAILED|ERROR|passed|failed" \
  | sed -E 's#^tests/[^:]+::##; s/test_(sr5[0-9]+)_/\1 /; s/_/ /g'
cat <<'EOF'

What each group shows (a vague request: "let me pick models in the settings pane"):
  sr567  the question rules (in one skill, the others pointing to it) make the agent ask its own questions one at a time, recommendation first,
         even when the automatic check says nothing needs asking; "go" stops them
  sr568  the clarify gate refuses and names a part your words left under-specified
         ("how a model is picked on screen") and anything beyond what you asked
  sr569  an overlap or contradiction with a live record is asked, naming that record
  sr570  the critic suggests a simpler or sturdier design, with "Keep my choice", never holding the gate
  sr571  the plan gate refuses an example with no acceptance test, and names plan items beyond the records
  sr572  without ponytail, init and status recommend installing it
EOF
