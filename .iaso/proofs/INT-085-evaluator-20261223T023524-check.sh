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
set -u
repo=$(git rev-parse --show-toplevel)
work=$(mktemp -d)
export GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_SYSTEM=/dev/null
python3 - "$work" <<'PY'
import json, os, subprocess, sys
from pathlib import Path

work = Path(sys.argv[1]); root = work / "main"; root.mkdir()


def sh(*a, cwd=root):
    r = subprocess.run(list(a), cwd=cwd, capture_output=True, text=True)
    print("$", " ".join(a)[:110], "->", r.returncode)
    out = (r.stdout + r.stderr).strip()
    if out:
        print(out[:1500])
    return r


def hook(name, cwd, session, **extra):
    p = {"session_id": session, "transcript_path": "", "cwd": str(cwd), "hook_event_name": name, **extra}
    r = subprocess.run(["iaso", "hook", name], cwd=cwd, input=json.dumps(p), capture_output=True, text=True)
    print(f"HOOK[{Path(cwd).name}] {name} {extra.get('tool_name', '')}: {r.stdout.strip()[:1500]}")


sh("git", "init", "-q", "-b", "main")
sh("git", "config", "user.email", "a@b.c"); sh("git", "config", "user.name", "x")
sh("git", "commit", "-q", "--allow-empty", "-m", "init")
sh("iaso", "init")
sh("iaso", "hooks", "install")
Path(root, ".git/hooks/post-commit").unlink(missing_ok=True)
doc = {"intent": {"quote": "relay", "readback": "Relays check.", "will": ["check"], "wont": []},
       "requirements": [{"title": "relay checks", "statement": "The relay checks every message for a sender.",
                         "examples": [{"given": "no sender", "when": "relay gets it", "then": "refuses"}]}]}
Path(root, "doc.json").write_text(json.dumps(doc))
sh("iaso", "capture", "--file", "doc.json")
sh("git", "add", "-A"); sh("git", "commit", "-q", "--no-verify", "-m", "records")
wx = work / "wt-x"; wm = work / "wt-m"
sh("git", "worktree", "add", "-q", "-b", "feat-x", str(wx))
f = wx / ".iaso/requirements/SR-001.md"
f.write_text(f.read_text().replace("for a sender.", "for a sender and a signature."))
hook("session-start", wx, "sx"); hook("prompt", wx, "sx", prompt="x")
hook("post-edit", wx, "sx", tool_name="Edit", tool_input={"file_path": str(f)}); hook("stop", wx, "sx")
sh("git", "worktree", "add", "-q", "-b", "feat-m", str(wm))
g = wm / ".iaso/requirements/SR-001.md"
hook("session-start", wm, "sm"); hook("prompt", wm, "sm", prompt="edit SR-001")
print("== EXPECT both refusals below name iaso capture")
hook("pre-tool", wm, "sm", tool_name="Edit", tool_input={"file_path": str(g), "old_string": "for a sender.", "new_string": "for a sender and rate limits."})
hook("pre-tool", wm, "sm", tool_name="Bash", tool_input={"command": "sed -i 's/sender\\./sender and rate limits./' .iaso/requirements/SR-001.md"})
Path(wm, "up.json").write_text(json.dumps({"updates": [{"id": "SR-001", "statement": "The relay checks every message for a sender and rate limits each sender."}]}))
print("== EXPECT capture says to ask the owner now, in this turn")
sh("iaso", "capture", "--file", "up.json", cwd=wm)
q = json.loads(sh("iaso", "conflict", "ask", "SR-001", cwd=wm).stdout)
print("== EXPECT one question naming feat-x and feat-m versions")
print("== answering feat-x's version")
hook("question-answer", wm, "sm", tool_name="AskUserQuestion", tool_input=q,
     tool_response={"questions": q["questions"], "answers": {q["questions"][0]["question"]: "feat-x's version"}})
print("== EXPECT feat-x's next prompt names the owner's answer")
hook("prompt", wx, "sx2", prompt="again")
print("== EXPECT feat-m prompt and status say SR-001 differs from the owner's answer")
hook("prompt", wm, "sm", prompt="again")
sh("iaso", "status", cwd=wm)
sh("ls", str(wm / ".iaso/decisions"))
PY
echo "work folder: $work (repository: $repo)"
