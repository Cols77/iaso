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
# Shows, without any model or login: provider choice (SR-465), default models (SR-464),
# a Codex that cannot serve making the job wait without starting claude (SR-463, SR-467).
set -e
REPO=$(git rev-parse --show-toplevel)
T=$(mktemp -d)
cat > "$T/t.py" <<'EOF'
import os, sys, pathlib, subprocess, tempfile
repo = sys.argv[1]
sys.path.insert(0, repo + '/src')
base = pathlib.Path(tempfile.mkdtemp())
bin_ = base / 'bin'; bin_.mkdir()
mark = base / 'claude-called'
(bin_ / 'codex').write_text('#!/bin/sh\necho "You have hit your usage limit" >&2\nexit 1\n')
(bin_ / 'claude').write_text(f'#!/bin/sh\ntouch {mark}\nexit 1\n')
for f in bin_.iterdir(): f.chmod(0o755)
home = base / 'home'; home.mkdir()
os.environ['IASO_HOME'] = str(home)
os.environ['PATH'] = f'{bin_}:/usr/bin:/bin'
for k in [k for k in os.environ if k in ('IASO_AGENT_SESSION', 'CLAUDE_PROJECT_DIR') or k.startswith(('CLAUDE_CODE_', 'HERMES_'))]:
    os.environ.pop(k)
root = base / 'repo'; (root / '.iaso').mkdir(parents=True)
subprocess.run(['git', 'init', '-q', str(root)])
from iaso.config import load_config, model_of
from iaso.contracts import Job
from iaso.understand.dispatch import configured, providers
from iaso import modelruns
class Core: pass
def mk(y):
    (root / '.iaso' / 'config.yaml').write_text(y)
    c = Core(); c.root = root; c.config = load_config(root); return c
core = mk('understand:\n  dispatch: codex\n')
print('project says codex ->', providers.resolve(core, None, 'judge')[0])
(home / 'config.yaml').write_text('understand:\n  roles:\n    evaluator: claude-code\n')
print('owner evaluator=claude ->', providers.resolve(core, None, 'evaluator')[0], 'judge:', providers.resolve(core, None, 'judge')[0])
os.remove(home / 'config.yaml')
print('codex models by level:', [model_of(core.config, l, 'codex') for l in ('haiku', 'sonnet', 'opus', 'fable')])
steps = []
try:
    configured(core, role='judge', model='haiku').run(Job(id='judge-x', kind='judge'), system='s', user='u', schema={}, on_step=steps.append)
except Exception as e:
    print('job error:', e)
print('claude started (must be False):', mark.exists())
print('\n'.join(modelruns.lines(modelruns.read(root))))
EOF
python3 "$T/t.py" "$REPO"
