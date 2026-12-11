"""Opt-in acceptance through an installed Codex app server and a local scripted model."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from queue import Queue
from threading import Thread

import pytest
from hosts_helpers import git, make_project
from test_codex import _link_running_venv

from iaso.api import open_core
from iaso.capture import proof
from iaso.hosts.codex import install as codex

pytestmark = [
    pytest.mark.sr("SR-440"),
    pytest.mark.skipif(os.getenv("IASO_CODEX_LIVE_TEST") != "1",
                       reason="set IASO_CODEX_LIVE_TEST=1 to run the installed Codex adapter"),
]

MESSAGE = {"type": "message", "id": "final", "role": "assistant",
           "content": [{"type": "output_text", "text": "Fixture finished", "annotations": []}]}


@contextmanager
def _provider(items):
    class Responses(BaseHTTPRequestHandler):
        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            item = items.get(timeout=10)
            events = [
                {"type": "response.created", "response": {"id": "resp_fixture"}},
                {"type": "response.output_item.done", "output_index": 0, "item": item},
                {"type": "response.completed",
                 "response": {"id": "resp_fixture", "output": [item]}},
            ]
            body = "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events)
            payload = body.encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

    with ThreadingHTTPServer(("127.0.0.1", 0), Responses) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield server.server_port
        finally:
            server.shutdown()
            thread.join()


class _Client:
    def __init__(self, process):
        self.process = process
        self.messages = Queue()
        self.events = []
        self.request_id = 0
        Thread(target=self._read, daemon=True).start()

    def _read(self):
        for line in self.process.stdout:
            self.messages.put(json.loads(line))
        self.messages.put(None)

    def send(self, **message):
        self.process.stdin.write(json.dumps(message) + "\n")
        self.process.stdin.flush()

    def wait(self, predicate, on_message=None):
        while True:
            message = self.messages.get(timeout=30)
            assert message is not None, self.events[-10:]
            self.events.append(message)
            if on_message:
                on_message(message)
            if predicate(message):
                assert "error" not in message, message.get("error")
                return message

    def request(self, method, **params):
        self.request_id += 1
        self.send(id=self.request_id, method=method, params=params)
        return self.wait(lambda msg: msg.get("id") == self.request_id)["result"]


@contextmanager
def _app_server(binary, root, env, stderr_path):
    with stderr_path.open("a", encoding="utf-8") as stderr, subprocess.Popen(
        [binary, "app-server"], cwd=root, env=env, text=True, encoding="utf-8",
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=stderr,
    ) as process:
        try:
            client = _Client(process)
            client.request("initialize", clientInfo={"name": "iaso-fixture", "version": "1"},
                           capabilities={"experimentalApi": True})
            client.send(method="initialized")
            yield client
        finally:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()


def _call(name, args, call_id):
    return {"type": "function_call", "id": call_id, "call_id": call_id, "name": name,
            "arguments": json.dumps(args)}


def _exercise(client, items, root, other, *, guided):
    started = client.request("thread/start", cwd=str(root), sandbox="workspace-write")
    thread = started["thread"]["id"]
    start = len(client.events)
    items.put(_call("exec_command", {"cmd": "printf shell > shell.txt"}, "call_shell"))
    items.put({"type": "custom_tool_call", "id": "call_patch", "call_id": "call_patch",
               "name": "apply_patch",
               "input": "*** Begin Patch\n*** Add File: patch.txt\n+patch\n*** End Patch"})
    items.put(_call("exec_command", {"cmd": "printf elsewhere > other.txt", "workdir": str(other)},
                    "call_other"))
    # Codex also applies a patch whose file header is indented: the guard must see that one too.
    items.put({"type": "custom_tool_call", "id": "call_indented", "call_id": "call_indented",
               "name": "apply_patch",
               "input": "*** Begin Patch\n  *** Add File: indented.txt\n+patch\n*** End Patch"})
    if guided:
        env = {k: v for k, v in os.environ.items()
               if k not in ("IASO_SESSION_ID", "CLAUDE_CODE_SESSION_ID", "CLAUDE_SESSION_ID")}
        env["CODEX_THREAD_ID"] = thread
        output = subprocess.check_output(
            [sys.executable, "-m", "iaso", "proof", "SR-001", "--ask", "--host", "codex"],
            cwd=root, env=env, text=True, timeout=20)
        request = json.loads(output)
        question, = request["questions"]
        core = open_core(root)
        assert question["question"] == proof.question_of(core.index()["SR-001"], root)
        assert proof.pending(root, thread)
        items.put(_call("request_user_input", request, "call_proof"))
    items.put(MESSAGE)

    def reply(message):
        if message.get("method") != "item/tool/requestUserInput":
            return
        assert guided
        received, = message["params"]["questions"]
        assert received["id"] == question["id"]
        assert received["question"] == question["question"]
        answer = {"answers": {received["id"]: {"answers": [proof.YES]}}}
        client.send(id=message["id"], result=answer)

    client.request("turn/start", threadId=thread,
                   input=[{"type": "text", "text": "Run the fixture tool sequence."}])
    turn = client.wait(lambda msg: msg.get("method") == "turn/completed", on_message=reply)
    assert turn["params"]["turn"]["status"] == "completed", client.events[start:]
    decisions = [e["params"]["run"]["status"] for e in client.events[start:]
                 if e.get("method") == "hook/completed"
                 and e["params"]["run"]["eventName"] == "preToolUse"]
    assert decisions == (["completed", "completed", "blocked", "completed"] if guided
                         else ["blocked", "blocked", "completed", "blocked"])


@pytest.mark.sr("SR-384")
def test_installed_codex_blocks_main_and_round_trips_guided_proof(
    repo: Path, write_record, tmp_path: Path,
) -> None:
    binary = shutil.which("codex")
    assert binary, "install Codex CLI before running this test"
    project = make_project(repo, write_record, decision=False)
    _link_running_venv(project)
    codex.install(project, launcher="venv")
    (project / "check.sh").write_text("printf working\n", encoding="utf-8")
    proof.set_guided(open_core(project), "SR-001", "check.sh", "It prints working", "It errors")
    (project / ".gitignore").write_text(".venv\n.iaso/session/\n.iaso/cache/\n", encoding="utf-8")
    git(project, "add", "-A")
    git(project, "commit", "-qm", "Install the fixture hooks")
    worktree = tmp_path / "worktree"
    git(project, "worktree", "add", "-qb", "work", str(worktree))

    home = tmp_path / "codex-home"
    home.mkdir()
    config_path = home / "config.toml"
    stderr = tmp_path / "codex-stderr.txt"
    env = {**os.environ, "CODEX_HOME": str(home), "IASO_CODEX_FIXTURE_TOKEN": "local-fixture-only"}
    items = Queue()
    with _provider(items) as port:
        config = f'''model = "gpt-5.5"
model_provider = "fixture"
approval_policy = "never"
[features]
default_mode_request_user_input = true
[model_providers.fixture]
name = "Local scripted model"
base_url = "http://127.0.0.1:{port}/v1"
wire_api = "responses"
env_key = "IASO_CODEX_FIXTURE_TOKEN"
supports_websockets = false
[projects.{json.dumps(str(project))}]
trust_level = "trusted"
[projects.{json.dumps(str(worktree))}]
trust_level = "trusted"
'''
        config_path.write_text(config, encoding="utf-8")
        with _app_server(binary, project, env, stderr) as client:
            discovered = client.request("hooks/list", cwds=[str(project), str(worktree)])
            active = {hook["key"]: hook["currentHash"]
                      for row in discovered["data"] for hook in row["hooks"]
                      if hook["eventName"] in ("preToolUse", "postToolUse")
                      and " --host codex " in (hook.get("command") or "")}
        assert active, discovered
        for key, digest in active.items():
            config += f'\n[hooks.state.{json.dumps(key)}]\ntrusted_hash = {json.dumps(digest)}\n'
        config_path.write_text(config, encoding="utf-8")
        with _app_server(binary, project, env, stderr) as client:
            _exercise(client, items, project, worktree, guided=False)
            assert not any((project / n).exists()
                           for n in ("shell.txt", "patch.txt", "indented.txt"))
            _exercise(client, items, worktree, project, guided=True)
            assert not (project / "other.txt").exists()
            assert (worktree / "other.txt").read_text(encoding="utf-8") == "elsewhere"
            assert (worktree / "shell.txt").read_text(encoding="utf-8") == "shell"
            assert (worktree / "patch.txt").read_text(encoding="utf-8").strip() == "patch"
            assert (worktree / "indented.txt").read_text(encoding="utf-8").strip() == "patch"
            assert proof.owner_confirmed(open_core(worktree), "SR-001")
            for command in ("proof", "show"):
                shown = subprocess.check_output(
                    [sys.executable, "-m", "iaso", command, "SR-001"], cwd=worktree, env=env,
                    text=True, timeout=20)
                assert "evidence (shown working," in shown, shown


@pytest.mark.sr("SR-439")
@pytest.mark.sr("SR-490")
def test_installed_codex_opens_the_loop_from_the_skill_menus_spelling(
    repo: Path, write_record, tmp_path: Path,
) -> None:
    """Codex's $ menu puts ``$iaso:iaso-intent`` in the message and attaches the skill: the
    prompt hook records it for the thread and ``iaso intent open`` opens that thread's loop."""
    binary = shutil.which("codex")
    assert binary, "install Codex CLI before running this test"
    project = make_project(repo, write_record, decision=False)
    _link_running_venv(project)
    codex.install(project, launcher="venv")
    (project / ".gitignore").write_text(".venv\n.iaso/session/\n.iaso/cache/\n", encoding="utf-8")
    git(project, "add", "-A")
    git(project, "commit", "-qm", "Install the fixture hooks")
    home = tmp_path / "codex-home"
    home.mkdir()
    env = {**os.environ, "CODEX_HOME": str(home), "IASO_CODEX_FIXTURE_TOKEN": "local-fixture-only"}
    skill = Path(__file__).resolve().parents[2] / "plugin" / "skills" / "iaso-intent" / "SKILL.md"
    text = "$iaso:iaso-intent add multiply next to add"
    items = Queue()
    with _provider(items) as port:
        config = f'''model = "gpt-5.5"
model_provider = "fixture"
approval_policy = "never"
[model_providers.fixture]
name = "Local scripted model"
base_url = "http://127.0.0.1:{port}/v1"
wire_api = "responses"
env_key = "IASO_CODEX_FIXTURE_TOKEN"
supports_websockets = false
[projects.{json.dumps(str(project))}]
trust_level = "trusted"
'''
        (home / "config.toml").write_text(config, encoding="utf-8")
        stderr = tmp_path / "codex-stderr.txt"
        with _app_server(binary, project, env, stderr) as client:
            discovered = client.request("hooks/list", cwds=[str(project)])
        trusted = {hook["key"]: hook["currentHash"] for row in discovered["data"]
                   for hook in row["hooks"] if " --host codex " in (hook.get("command") or "")}
        assert any(h["eventName"] == "userPromptSubmit" for row in discovered["data"]
                   for h in row["hooks"]), discovered
        for key, digest in trusted.items():
            config += f'\n[hooks.state.{json.dumps(key)}]\ntrusted_hash = {json.dumps(digest)}\n'
        (home / "config.toml").write_text(config, encoding="utf-8")
        with _app_server(binary, project, env, stderr) as client:
            thread = client.request("thread/start", cwd=str(project),
                                    sandbox="workspace-write")["thread"]["id"]
            items.put(MESSAGE)
            client.request("turn/start", threadId=thread, input=[
                {"type": "text", "text": text},
                {"type": "skill", "name": "iaso:iaso-intent", "path": str(skill)}])
            turn = client.wait(lambda msg: msg.get("method") == "turn/completed")
            assert turn["params"]["turn"]["status"] == "completed", client.events[-10:]
    # what the skill then runs in that thread
    run_env = {k: v for k, v in env.items()
               if k not in ("IASO_SESSION_ID", "CLAUDE_CODE_SESSION_ID", "CLAUDE_SESSION_ID")}
    run_env["CODEX_THREAD_ID"] = thread
    opened = json.loads(subprocess.check_output(
        [sys.executable, "-m", "iaso", "intent", "open", "--json", "--timeout", "5"],
        cwd=project, env=run_env, text=True, timeout=60))
    assert opened["loop"], opened
    assert f"/session/{thread}/intent/" in opened["loop"], opened
