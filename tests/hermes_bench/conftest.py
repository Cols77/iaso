"""Fixtures for the unattended runner (INT-151): a temporary /app repository, a fake ``hermes``
that plays scripted agent turns, and a fake ``iaso`` that answers the merge check and opens a
loop. Nothing here starts Docker or calls a model."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from bench.hermes import attempt as A
from bench.hermes import policy as P
from bench.hermes.box import LocalBox

ROOT = Path(__file__).resolve().parents[2]
POLICY = ROOT / "bench" / "hermes" / "policy-unattended.json"
MODEL = "test/model:free"

FAKE_HERMES = r'''#!PYTHON
import json, os, pathlib, subprocess, sys, time
args = sys.argv[1:]
usage = args[args.index("--usage-file") + 1]
counter = pathlib.Path(os.environ["FAKE_STATE"])
steps = json.loads(pathlib.Path(os.environ["FAKE_SCRIPT"]).read_text())
k = int(counter.read_text()) if counter.exists() else 0
counter.write_text(str(k + 1))
pathlib.Path(os.environ["FAKE_STATE"] + f".prompt-{k}").write_text(args[args.index("-z") + 1])
step = steps[min(k, len(steps) - 1)]
app = os.getcwd()
for path, text in step.get("write", {}).items():
    p = pathlib.Path(app, path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text if isinstance(text, str) else json.dumps(text))
for cmd in step.get("sh", []):
    subprocess.run(cmd, shell=True, cwd=app, check=True, capture_output=True)
time.sleep(step.get("sleep", 0))
pathlib.Path(usage).write_text(json.dumps({
    "session_id": step.get("session", "local-s1"), "model": step.get("model", "MODEL"),
    "api_calls": 1, "total_tokens": 10, "estimated_cost_usd": 0}))
print(step.get("reply", "Done."))
'''

FAKE_IASO = r'''#!PYTHON
import json, os, pathlib, sys
args = sys.argv[1:]
pathlib.Path(os.environ["FAKE_STATE"] + ".iaso").open("a").write(" ".join(args) + "\n")
if args[:1] == ["merge-check"]:
    print(pathlib.Path(os.environ["FAKE_MERGE"]).read_text())
elif args[:2] == ["intent", "open"]:
    s = args[args.index("--session") + 1]
    p = pathlib.Path(os.getcwd(), ".iaso/session", s, "intent", "abc123.json")
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"digest": "sha256:abc123", "intent": None, "step": "clarify",
                             "opened_at": "2026-12-07T00:00:00Z"}))
    print("loop opened")
'''


def git(root: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True,
                          check=True).stdout.strip()


class Rig:
    def __init__(self, tmp: Path) -> None:
        self.app = tmp / "app"
        self.app.mkdir()
        git(self.app, "init", "-q", "-b", "main")
        git(self.app, "config", "user.email", "t@example.com")
        git(self.app, "config", "user.name", "T")
        (self.app / "README").write_text("task\n")
        git(self.app, "add", "-A")
        git(self.app, "commit", "-q", "-m", "start")
        self.bin, self.usage, self.out = tmp / "bin", tmp / "usage", tmp / "round"
        for d in (self.bin, self.usage):
            d.mkdir()
        for name, text in (("hermes", FAKE_HERMES), ("iaso", FAKE_IASO)):
            path = self.bin / name
            path.write_text(text.replace("#!PYTHON", "#!" + sys.executable)
                            .replace('"MODEL"', json.dumps(MODEL)))
            path.chmod(0o755)
        self.state, self.script = tmp / "fake.count", tmp / "fake.json"
        self.merge = tmp / "merge.json"
        self.db = tmp / "state.db"          # Hermes's session store, empty until a test fills it
        self.merge.write_text(json.dumps({"exit": 0}))
        self.box = LocalBox(str(self.app), {
            "PATH": f"{self.bin}{os.pathsep}{os.environ['PATH']}",
            "FAKE_STATE": str(self.state), "FAKE_SCRIPT": str(self.script),
            "FAKE_MERGE": str(self.merge)})

    def run(self, steps: list[dict[str, Any]], *, arm: str = "B", mode: str = "full-loop",
            seconds: float = 30, policy_edit: dict[str, Any] | None = None,
            merge: dict[str, Any] | None = None) -> A.Attempt:
        self.script.write_text(json.dumps(steps))
        if merge is not None:
            self.merge.write_text(json.dumps(merge))
        data = json.loads(POLICY.read_text())
        data.update(policy_edit or {})
        source = self.out.parent / "policy-under-test.json"
        source.write_text(json.dumps(data))
        n, folder = A.next_folder(self.out)
        policy = P.freeze(source, folder)
        att = A.Attempt(wave="fixture", arm=arm, round=1, number=n,
                        mode=mode if arm == "B" else "none", model_requested=MODEL,
                        policy_sha256=policy.sha256)
        from bench.hermes.driver import run_round

        return run_round(self.box, prompt_text="Fix the task.", policy=policy, folder=folder,
                         attempt=att, seconds=seconds, usage_dir=str(self.usage),
                         python=sys.executable, hermes_db=str(self.db))

    def sessions(self, *models: str) -> None:
        import sqlite3

        with sqlite3.connect(self.db) as db:
            db.execute("create table if not exists sessions (id text, model text)")
            db.executemany("insert into sessions values (?, ?)",
                           [(f"s{i}", m) for i, m in enumerate(models)])

    def prompts(self) -> list[str]:
        k = int(self.state.read_text()) if self.state.exists() else 0
        return [Path(f"{self.state}.prompt-{i}").read_text() for i in range(k)]


@pytest.fixture
def rig(tmp_path: Path) -> Rig:
    return Rig(tmp_path)


# what a fake agent writes into IASO's state
SESSION = "local-s1"
LOOP = {".iaso/session/local-s1/intent/abc123.json": {
    "digest": "sha256:abc123", "intent": "INT-001", "step": "build",
    "opened_at": "2026-12-07T00:00:00Z"}}
RECORDS = {".iaso/intents/INT-001.md": "---\nid: INT-001\n---\n",
           ".iaso/requirements/SR-001.md": "---\nid: SR-001\n---\n"}
JUDGE_QUEUED = {".iaso/session/local-s1/jobs/judge-1.json": {"kind": "judge", "id": "judge-1"}}
JUDGE_STARTED = {".iaso/session/local-s1/ran/judge-1": "2785 2026-12-07T00:00:01Z"}
JUDGE_DONE = {".iaso/session/local-s1/results/judge-1.json": {"status": "ok", "error": None}}
COMMIT_ON_MAIN = ["echo fixed > fix.txt", "git add fix.txt", "git commit -q -m fix"]
