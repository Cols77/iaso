"""SR-356, SR-357: a debug case is fixed only once proven where it hurt, a recurrence reopens
the old case with its history, and the register of known issues reaches every session, gated
on the plugin build Claude Code runs (its MANIFEST against main's)."""

from __future__ import annotations

import io
import json
import shutil
from pathlib import Path

import pytest
from hosts.hosts_helpers import QuietVerify

from iaso import build, debug
from iaso.hosts.claude_code import session_start

REGISTER = Path(__file__).resolve().parents[2] / ".iaso" / "known-issues.json"
CASE = "field-answers-dropped-after-upgrade"


@pytest.fixture
def plugin(repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """``plugin(same)``: Claude Code runs a plugin whose build is iaso's repository's (or an
    older one)."""
    monkeypatch.setattr(build, "_latest", lambda url: "main")  # its main
    monkeypatch.setenv("IASO_SESSION_ID", "s2")
    for name in ("CLAUDE_PLUGIN_ROOT", "IASO_PLUGIN_ROOT"):
        monkeypatch.delenv(name, raising=False)

    def run(same: bool) -> None:
        loaded = tmp_path / "cache" / "iaso" / "vendor"
        loaded.mkdir(parents=True, exist_ok=True)
        (loaded / "MANIFEST.json").write_text(json.dumps(
            {"source_digest": "main" if same else "old"}), "utf-8")
        (loaded.parent / ".claude-plugin").mkdir(exist_ok=True)
        (loaded.parent / ".claude-plugin" / "plugin.json").write_text(json.dumps(
            {"repository": "https://github.com/Cols77/iaso"}), "utf-8")
        monkeypatch.setenv("CLAUDE_PLUGIN_ROOT", str(loaded.parent))
        monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "claude"))
        (tmp_path / "claude" / "plugins").mkdir(parents=True, exist_ok=True)
        (tmp_path / "claude" / "plugins" / "installed_plugins.json").write_text(json.dumps(
            {"plugins": {"iaso@iaso": [{"scope": "user", "installPath": str(loaded.parent),
                                          "gitCommitSha": "main" if same else "old"}]}}), "utf-8")
    return run


@pytest.fixture
def register(repo: Path) -> Path:
    shutil.copy(REGISTER, repo / ".iaso" / "known-issues.json")
    return repo


def _report(repo: Path, words: str, capsys) -> str:
    capsys.readouterr()
    assert debug.run("debug", ["--root", str(repo), "report", *words.split()]) == 0
    return capsys.readouterr().out


def test_the_build_is_outdated_only_when_the_loaded_plugin_differs_from_main(
        repo: Path, plugin) -> None:
    assert build.outdated(repo) == (False, "")      # no plugin runs this process
    plugin(True)
    assert build.outdated(repo) == (False, "")
    plugin(False)
    assert build.outdated(repo) == (True, "installed plugin old differs from its "
                                         "repository's main: update the plugin, then reload "
                                         "plugins")


@pytest.mark.sr("SR-356")
def test_ex1_a_landed_fix_on_the_old_cached_plugin_reads_landed_not_proven(
        repo: Path, plugin, capsys) -> None:
    plugin(False)
    debug.open_case(repo, id=CASE, kind="report", target="flagged",
                    detail="answers dropped after the upgrade", session="s2")
    debug._update(repo, [CASE], branch="debug/x", state="resolved", landed="a15e6bbcd")
    assert debug.run("debug", ["--root", str(repo), "done", CASE]) == 1
    assert "stays landed, not proven" in capsys.readouterr().out
    (row,) = debug.all_cases(repo)
    assert debug.state(row) == debug.LANDED and "proven" not in row
    ((key, text),) = debug.lines(repo, "s2")
    assert key == f"reload:{CASE}" and "reload plugins" in text
    debug.run("debug", ["--root", str(repo)])
    assert f"{CASE}: landed, not proven" in capsys.readouterr().out
    plugin(True)   # reloaded: checked live in a session running main's build
    assert debug.run("debug", ["--root", str(repo), "done", CASE]) == 0
    assert debug.state(debug.all_cases(repo)[0]) == "confirmed"      # SR-657


@pytest.mark.sr("SR-356")
def test_ex1_done_from_a_plain_bash_reads_the_plugin_the_session_started_with(
        repo: Path, plugin, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys) -> None:
    """The agent's Bash has no plugin variable: the session's host.json names the plugin."""
    plugin(False)
    monkeypatch.delenv("CLAUDE_PLUGIN_ROOT")
    host = repo / ".iaso" / "session" / "s2" / "host.json"
    host.parent.mkdir(parents=True, exist_ok=True)
    host.write_text(json.dumps({"plugin": str(tmp_path / "cache" / "iaso")}), "utf-8")
    debug.open_case(repo, id=CASE, kind="report", target="flagged",
                    detail="answers dropped after the upgrade", session="s2")
    debug._update(repo, [CASE], branch="debug/x", state="resolved", landed="a15e6bbcd")
    assert debug.run("debug", ["--root", str(repo), "done", CASE]) == 1
    assert "stays landed, not proven" in capsys.readouterr().out


@pytest.mark.sr("SR-356")
def test_ex2_a_proven_case_seen_again_reopens_with_its_history(repo: Path, plugin) -> None:
    plugin(True)
    debug.hook_error(repo, "stop", 'File "a.py", in answer\nKeyError: \'answer\'')
    (first,) = debug.open_cases(repo)
    debug._update(repo, [first["id"]], state="resolved", branch="debug/x", landed="abc",
                  proven="2026-10-20")
    # a later session, another traceback with the same symptom: matched by symptom, not name
    debug.hook_error(repo, "stop", 'File "b.py", in record\nKeyError: \'answer\'')
    (row,) = debug.open_cases(repo)
    assert row["id"] == first["id"] and row["came_back"] == "s2"
    assert row["history"] == [{"state": "resolved", "landed": "abc", "proven": "2026-10-20",
                               "session": first["session"], "detail": "KeyError: 'answer'"}]
    ((key, text),) = debug.lines(repo, "s2")
    assert key.startswith("back:") and "came back" in text and "history" in text


@pytest.mark.sr("SR-357")
def test_ex1_a_fresh_session_is_told_the_open_known_issue(register: Path, hook_input,
                                                         monkeypatch) -> None:
    monkeypatch.setattr(session_start, "hook_budget", lambda name: (lambda root: 4000.0))
    out = io.StringIO()
    assert session_start.main(stdin=io.StringIO(hook_input("SessionStart", source="startup")),
                              stdout=out, root=register, verify=QuietVerify()) == 0
    said = [line for line in out.getvalue().splitlines() if "known issues" in line]
    assert said[0].startswith("iaso: known issues open: KI-4 judge line shown while the "
                              "judge answered") and len(said) <= 2


@pytest.mark.sr("SR-357")
def test_ex2_on_an_older_plugin_a_fixed_issue_says_reload_and_reopens_nothing(
        register: Path, plugin, capsys) -> None:
    plugin(False)
    out = _report(register, "iaso re-asks the answered questions", capsys)
    assert "fixed in main, reload plugins" in out
    assert debug.open_cases(register) == []


@pytest.mark.sr("SR-357")
def test_ex3_on_mains_build_a_fixed_issue_seen_again_reopens_it(register: Path, plugin,
                                                                 capsys) -> None:
    plugin(True)
    out = _report(register, "iaso re-asks the answered questions", capsys)
    (row,) = debug.open_cases(register)
    assert row["id"] == "KI-5" and row["history"] == [{"state": "fixed",
                                                       "landed": "3a1d16d2f"}]
    assert "KI-5 came back" in out
    assert "KI-5" in debug.known_lines(register)[0]   # open again at the next session start


@pytest.mark.sr("SR-367")
def test_ex4_the_session_owning_a_case_is_told_when_it_is_proven(repo: Path, plugin) -> None:
    plugin(True)
    debug.open_case(repo, id=CASE, kind="report", target="flagged",
                    detail="answers dropped after the upgrade", session="s1")
    debug._update(repo, [CASE], branch="debug/x", state="resolved", landed="abc",
                  proven="2026-10-25")
    ((key, text),) = debug.lines(repo, "s1")
    assert key == f"proven:{CASE}" and "proven fixed" in text
    assert debug.lines(repo, "s3") == []


@pytest.mark.sr("SR-367")
def test_ex4_the_owning_session_is_told_its_problem_came_back_elsewhere(
        repo: Path, plugin, monkeypatch: pytest.MonkeyPatch) -> None:
    plugin(True)
    monkeypatch.setenv("IASO_SESSION_ID", "s1")
    debug.hook_error(repo, "stop", 'File "a.py", in answer\nKeyError: \'answer\'')
    (first,) = debug.open_cases(repo)
    debug._update(repo, [first["id"]], state="resolved", branch="debug/x", landed="abc",
                  proven="2026-10-20")
    assert first["session"] == "s1"
    monkeypatch.setenv("IASO_SESSION_ID", "s2")
    debug.hook_error(repo, "stop", 'File "b.py", in record\nKeyError: \'answer\'')
    ((key, text),) = debug.lines(repo, "s1")
    assert key.startswith("back:") and "came back in another session" in text
    assert debug.lines(repo, "s3") == []


@pytest.mark.sr("SR-412")
def test_ex5_the_owning_session_is_told_once_at_its_next_prompt(repo: Path, plugin) -> None:
    """SR-412: debug.py is the one sender; the prompt shows its line once, to the owner only."""
    from iaso.hosts.claude_code.hookio import Deadline, HookContext
    from iaso.present.delta import Line, emit

    plugin(True)
    debug.open_case(repo, id=CASE, kind="report", target="flagged",
                    detail="answers dropped after the upgrade", session="s1")
    debug._update(repo, [CASE], branch="debug/x", state="resolved", landed="abc",
                  proven="2026-10-25")

    def prompt(session: str) -> list[str]:
        ctx = HookContext(name="prompt", data={}, root=repo, session_id=session,
                          deadline=Deadline(10_000))
        return emit(ctx, [Line(t, subject=f"landing:{k}", must=True)
                          for k, t in debug.lines(repo, session)], "prompt")

    first = prompt("s1")
    assert len(first) == 1 and "proven fixed" in first[0]
    assert prompt("s1") == []   # told once, not at every prompt
    assert prompt("s3") == []   # a session that does not own the case is not told
