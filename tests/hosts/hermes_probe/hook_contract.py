"""Offline source-contract and boundary probe for Hermes hook evidence."""
from __future__ import annotations

import ast
import importlib.util
import json
import os
import subprocess
import tempfile
from pathlib import Path
from types import SimpleNamespace

PINNED = "a6d60eda2aa6d0bf59189a79647ca8e35600a141"  # Hermes Agent v0.23.6
def _source_root() -> Path:
    """The Hermes source checkout at PINNED: $HERMES_AGENT_SRC, else where Hermes installs on
    this OS (the account's real home: the test suite points HOME at a scratch folder)."""
    if os.environ.get("HERMES_AGENT_SRC"):
        return Path(os.environ["HERMES_AGENT_SRC"])
    if os.name == "nt":
        return Path(os.environ.get("LOCALAPPDATA", "")) / "hermes" / "hermes-agent"
    import pwd

    return Path(pwd.getpwuid(os.getuid()).pw_dir) / ".local" / "share" / "hermes" / "hermes-agent"


SOURCE_ROOT = _source_root()
PRODUCERS = {
    "on_session_start": ("agent/conversation_loop.py", "962-967"),
    "pre_llm_call": ("agent/turn_context.py", "924-936"),
    "post_tool_call": ("tools/calls.py", "92-97"),
    "pre_verify": ("hermes_cli/plugins.py", "1406-1409"),
    "transform_llm_output": ("agent/turn_finalizer.py", "549-557"),
    "post_llm_call": ("agent/turn_finalizer.py", "507-520"),
    "pre_tool_call": ("hermes_cli/plugins.py", "1292-1296"),
    "subagent_stop": ("agent/subagents/results.py", "381-389"),
    "on_session_end": ("agent/turn_finalizer.py", "916-929"),     # per turn: iaso skips it
    "on_session_finalize": ("hermes_cli/cli_shutdown.py", "187-191"),
}


def _names_in_range(path: Path, line_range: str, event: str) -> set[str]:
    start, end = (int(part) for part in line_range.split("-"))
    tree = ast.parse(path.read_text(encoding="utf-8"))
    names: set[str] = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or not (start <= node.lineno <= end):
            continue
        if not (isinstance(node.func, ast.Name)
                and node.func.id in {"invoke_hook", "_invoke_hook", "_invoke_hook_safely"}):
            continue
        if (not node.args or not isinstance(node.args[0], ast.Constant)
                or node.args[0].value != event):
            continue
        names.update(keyword.arg for keyword in node.keywords if keyword.arg)
    return names


def _assert_fixture(data: dict) -> None:
    assert _source_checkout() == PINNED
    assert data["provenance"]["source_checkout"] == PINNED
    assert data["provenance"]["fixture_class"] == "source_contract_not_runtime_capture"
    for event, (relative, line_range) in PRODUCERS.items():
        entry = data["events"][event]
        assert entry["source"] == f"{relative}:{line_range}"
        assert set(entry["kwargs"]) & set(entry["absent_fields"]) == set(), (
            f"{event}: absent_fields overlap kwargs")
        assert set(entry["absent_fields"]) <= _known_absent_fields(event, entry), (
            f"{event}: absent_fields contains an unverified field")
        # v0.23.6 passes some fields through a payload dict or **CallIds: the keywords
        # written at the call site are a subset of what the callback receives
        assert (_names_in_range(SOURCE_ROOT / relative, line_range, event)
                <= set(entry["kwargs"]))


def _source_checkout() -> str:
    result = subprocess.run(["git", "-C", str(SOURCE_ROOT), "rev-parse", "HEAD"],
                            capture_output=True, text=True, check=True)
    return result.stdout.strip()


def at_pinned() -> bool:
    """Whether the Hermes source checkout is there and at PINNED (another release: skip)."""
    if not (SOURCE_ROOT / "hermes_cli").is_dir():
        return False
    try:
        return _source_checkout() == PINNED
    except (OSError, subprocess.CalledProcessError):
        return False


def _known_absent_fields(event: str, entry: dict) -> set[str]:
    """Return the fields absent from this producer's inspected call site."""
    known = {"session_id", "parent_session_id", "sender_id", "session_key", "cwd", "workspace",
             "authenticated_origin", "delivery_receipt"}   # subagent_stop has no session_id
    return known - set(entry["kwargs"])


def _home(root: Path) -> Path:
    """The Hermes profile of this project (one iaso project per profile, DEC-713)."""
    return root.parent / f"home-{root.name}"


def _load_plugin(root: Path, name: str):
    path = _home(root) / "plugins" / "iaso" / "plugin.py"
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


class _Context:
    def __init__(self, cwd: Path) -> None:
        self.hooks: dict[str, object] = {}
        self.cwd = cwd

    def session_cwd(self) -> str:    # the calling session's own cwd, as Hermes's ctx gives it
        return str(self.cwd)

    def register_hook(self, event: str, callback) -> None:
        self.hooks[event] = callback

    def register_skill(self, *_args, **_kwargs) -> None:
        pass

    def register_command(self, *_args, **_kwargs) -> None:
        pass


class _DispatchCapture:
    def __init__(self) -> None:
        self.calls: list[dict] = []

    def run(self, _argv, *, input=None, cwd=None, **_kwargs):
        self.calls.append({"kind": "run", "payload": json.loads(input), "cwd": cwd})
        return SimpleNamespace(stdout=json.dumps({"agent_context": [], "owner_lines": [],
                                                  "block": None, "status_line": ""}))

    def popen(self, _argv, *, stdin=None, cwd=None, **_kwargs):
        capture = self

        class _Child:
            def __init__(self) -> None:
                self.stdin = self

            def write(self, text: str) -> None:
                capture.calls.append({"kind": "popen", "payload": json.loads(text),
                                      "cwd": cwd})

            def close(self) -> None:
                pass

        return _Child()


def _replay_callbacks(data: dict) -> dict:
    from iaso.hosts.hermes import install as hermes_install

    with tempfile.TemporaryDirectory(prefix="iaso-hermes-hook-") as temporary:
        root_a, root_b = (Path(temporary) / "A", Path(temporary) / "B")
        for root in (root_a, root_b):
            (root / ".iaso").mkdir(parents=True)
            saved = os.environ.get("HERMES_HOME")
            os.environ["HERMES_HOME"] = str(_home(root))
            try:
                hermes_install.install(root, launcher="path")
            finally:
                if saved is None:
                    os.environ.pop("HERMES_HOME", None)
                else:
                    os.environ["HERMES_HOME"] = saved
        plugin_a = _load_plugin(root_a, "iaso_plugin_a")
        plugin_b = _load_plugin(root_b, "iaso_plugin_b")
        ctx_a, ctx_b = _Context(root_a), _Context(root_b)
        plugin_a.register(ctx_a)
        plugin_b.register(ctx_b)
        capture = _DispatchCapture()
        real_run = plugin_a.subprocess.run
        real_popen = plugin_a.subprocess.Popen
        plugin_a.subprocess.run = capture.run
        plugin_a.subprocess.Popen = capture.popen
        plugin_b.subprocess.run = capture.run
        plugin_b.subprocess.Popen = capture.popen

        replay = {event: dict(entry["kwargs"]) for event, entry in data["events"].items()}
        cwd_before = Path.cwd()
        try:
            projects = {
                "session-a": (plugin_a, ctx_a, root_a),
                "session-b": (plugin_b, ctx_b, root_b),
            }
            events = ("on_session_start", "pre_llm_call", "post_tool_call",
                      "pre_verify", "transform_llm_output", "post_llm_call")  # the SR-056 six
            # Alternate callback turns while both plugins have pending state. This is
            # deliberately not a pair of complete per-project replays: a swapped plugin
            # root must be observable from the captured session/cwd association.
            for event in events:
                for session, (_module, context, root) in projects.items():
                    kwargs = dict(replay[event])
                    kwargs["session_id"] = session
                    if event == "post_tool_call":
                        kwargs["tool_name"] = "write_file"
                    if event == "pre_verify":
                        kwargs["attempt"] = 0
                    if event == "transform_llm_output":
                        kwargs["response_text"] = "synthetic response"
                    if event == "post_llm_call":
                        kwargs["assistant_response"] = "synthetic response"
                    assert "source" not in kwargs and "absent_fields" not in kwargs
                    os.chdir(root_b if root == root_a else root_a)
                    context.hooks[event](**kwargs)

            # This is a separately labelled synthetic extra-field boundary: the
            # supplied parent metadata must exclude a child before dispatch.
            child = dict(replay["pre_llm_call"])
            child["session_id"] = "child-a"
            child["parent_session_id"] = "parent-a"
            before_child = len(capture.calls)
            ctx_a.hooks["pre_llm_call"](**child)
            explicit_parent_child_excluded = len(capture.calls) == before_child

            # A parentless supplied cron-shaped event still dispatches; no origin
            # field is supplied, so this is a counterexample, not authentication.
            cron = dict(replay["post_llm_call"])
            cron["session_id"] = "cron-1"
            ctx_a.hooks["post_llm_call"](**cron)
        finally:
            os.chdir(cwd_before)
            plugin_a.subprocess.run = real_run
            plugin_a.subprocess.Popen = real_popen

        for call in capture.calls:
            assert "absent_fields" not in call["payload"]
            assert call["payload"]["cwd"] == call["cwd"]
        a_calls = [call for call in capture.calls
                   if call["payload"].get("session_id") == "session-a"]
        b_calls = [call for call in capture.calls
                   if call["payload"].get("session_id") == "session-b"]
        assert a_calls and b_calls, "a plugin bound to the wrong root dispatched nothing"
        assert all(call["cwd"] == str(root_a) and call["payload"]["cwd"] == str(root_a)
                   for call in a_calls), "session-a dispatched outside project A"
        assert all(call["cwd"] == str(root_b) and call["payload"]["cwd"] == str(root_b)
                   for call in b_calls), "session-b dispatched outside project B"
        assert [call["payload"]["session_id"] for call in capture.calls[:8]] == [
            "session-a", "session-a", "session-b", "session-b",
            "session-a", "session-a", "session-b", "session-b"]  # post-edit and edit-check
        return {"dispatches": len(capture.calls),
                "explicit_parent_child_excluded": explicit_parent_child_excluded,
                "parentless_cron_dispatched": any(
                    call["payload"].get("session_id") == "cron-1"
                    for call in capture.calls)}


def main() -> int:
    fixture = Path(__file__).with_name("hook_payloads.json")
    data = json.loads(fixture.read_text(encoding="utf-8"))
    _assert_fixture(data)
    evidence = _replay_callbacks(data)
    print(json.dumps({"events": len(data["events"]), "boundary_cases": 4,
                      "parentless_cron_authenticated": False, **evidence}, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
