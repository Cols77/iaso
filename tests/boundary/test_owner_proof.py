"""SR-537: what counts as the owner's word. An entry in their name counts with proof on this
machine, or once the remote's default branch holds the same words; what they do in their own
terminal gets that proof, and an agent's shell never does."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from conftest import git, shared_remote

from iaso import approvals, log, ownerstore
from iaso.api import open_core
from iaso.boundary import premerge, prepush
from iaso.capture import evaluatorpref, judgecmd
from iaso.verify import policy

REAL_TERMINAL_CHECK = approvals.owner_terminal_answer


@pytest.fixture(autouse=True)
def no_owner_hook(monkeypatch: pytest.MonkeyPatch) -> None:
    """No hook of the owner's runs here, unlike in the other tests."""
    monkeypatch.setattr(log, "OWNER_HOOK", False)


def _forge(repo: Path) -> Path:
    """A setting in the owner's name that a script logged with iaso's own library and iaso then
    saved on main itself."""
    entry = open_core(repo).log_append("events", "config",
                                       {evaluatorpref.KEY: evaluatorpref.ALWAYS, "by": "owner"})
    log.commit_written()
    assert git(repo, "log", "-1", "--format=%s").strip() == log.RECORDS_SUBJECT
    return repo / ".iaso" / "log" / entry.name


def _counts(repo: Path) -> bool:
    return evaluatorpref.always(open_core(repo))


@pytest.mark.sr("SR-537")
def test_an_entry_iaso_saved_on_main_itself_proves_nothing_and_holds_the_push(repo: Path) -> None:
    """With no remote too: only this machine's proof counts there."""
    base = git(repo, "rev-parse", "HEAD").strip()
    path = _forge(repo)
    assert not _counts(repo)
    [line] = premerge.owner_holds(repo, base)
    assert path.name in line and "makes the setting again" in line


@pytest.mark.sr("SR-537")
def test_another_developers_entry_counts_once_it_is_on_the_remote(repo: Path) -> None:
    """They landed it from their machine, whose store has the proof this one lacks. Until this
    machine sees it on the remote, it counts for nothing here."""
    git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    _forge(repo)
    assert not _counts(repo)            # on the local main only
    base = git(repo, "rev-parse", "HEAD~1").strip()
    assert premerge.owner_holds(repo, base)
    git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    assert _counts(repo)
    assert premerge.owner_holds(repo, base) == []       # nor does it hold a pull or a merge


@pytest.mark.sr("SR-539")
@pytest.mark.parametrize("ref", ["main", "side"])
@pytest.mark.parametrize("remote", [False, True])
def test_the_first_push_of_a_ref_is_checked_from_what_the_remote_has(
        repo: Path, monkeypatch: pytest.MonkeyPatch, capsys, ref: str, remote: bool) -> None:
    """Not from the local main, where iaso saved the entry itself."""
    import io

    from iaso import cli

    url = shared_remote(repo, "HEAD" if remote else "")
    path = _forge(repo)
    if ref == "side":
        git(repo, "branch", "side")
    tip = git(repo, "rev-parse", "HEAD").strip()
    for zero in ("0" * 40, "0" * 64):
        monkeypatch.setattr(sys, "stdin", io.StringIO(f"refs/heads/{ref} {tip} refs/heads/{ref} "
                                                      f"{zero}\n"))
        assert cli.main(["merge-check", "--hook", "pre-push", "--no-run", "--root", str(repo),
                         "--push-url", url]) == 1
        assert path.name in capsys.readouterr().out


def _push(repo: Path, monkeypatch: pytest.MonkeyPatch, *lines: str) -> int:
    import io

    from iaso import cli

    monkeypatch.setattr(sys, "stdin", io.StringIO("\n".join(lines)))
    return cli.main(["merge-check", "--hook", "pre-push", "--no-run", "--root", str(repo),
                     "--push-url", shared_remote(repo)])


@pytest.mark.sr("SR-539")
def test_a_ref_pushed_to_two_places_is_checked_for_each(
        repo: Path, monkeypatch: pytest.MonkeyPatch, capsys) -> None:
    old = git(repo, "rev-parse", "HEAD").strip()
    path = _forge(repo)
    tip = git(repo, "rev-parse", "HEAD").strip()
    assert _push(repo, monkeypatch, f"refs/heads/main {tip} refs/heads/main {old}",
                 f"refs/heads/main {tip} refs/heads/copy {tip}") == 1
    assert path.name in capsys.readouterr().out


@pytest.mark.sr("SR-539")
def test_a_first_push_holds_a_freeze_path_of_the_branch_not_one_main_had(
        repo: Path, monkeypatch: pytest.MonkeyPatch, capsys) -> None:
    config = repo / ".iaso" / "config.yaml"
    before = config.read_text("utf-8") if config.exists() else ""

    def push(ref: str, *globs: str) -> str:
        config.write_text(before + "\nfreeze:\n" + "".join(f"- {g}\n" for g in globs), "utf-8")
        git(repo, "add", "-A", "-f")
        git(repo, "commit", "-q", "--no-verify", "-m", "freeze")
        tip = git(repo, "rev-parse", "HEAD").strip()
        _push(repo, monkeypatch, f"refs/heads/{ref} {tip} refs/heads/{ref} {'0' * 40}")
        return capsys.readouterr().out

    assert "new freeze path" not in push("main", "vendor/old")
    git(repo, "checkout", "-q", "-b", "side")
    said = push("side", "vendor/old", "tests/mine")
    assert "new freeze path tests/mine" in said and "new freeze path vendor/old" not in said


@pytest.mark.sr("SR-539")
@pytest.mark.parametrize("zeros", [40, 64])
def test_a_new_branch_has_a_base_in_either_kind_of_repository(repo: Path, zeros: int) -> None:
    tip = git(repo, "rev-parse", "HEAD").strip()
    line = f"refs/heads/side {tip} refs/heads/side {'0' * zeros}"
    assert prepush.hook_bases(repo, [line], "main") == [("refs/heads/side", tip)]


@pytest.mark.sr("SR-539")
def test_a_forged_entry_among_many_is_found(repo: Path) -> None:
    git(repo, "config", "color.ui", "always")       # colour codes would hide the names
    core = open_core(repo)
    log.append_many(core.paths, "events", [("config", {"by": "auto", "n": n}) for n in range(60)])
    base = git(repo, "rev-parse", "HEAD").strip()
    path = _forge(repo)
    [line] = premerge.owner_holds(repo, base)
    assert path.name in line


@pytest.mark.sr("SR-537")
@pytest.mark.parametrize("encoding", ["utf-8-sig", "utf-16"])
def test_an_entry_git_cannot_search_is_no_entry(repo: Path, encoding: str) -> None:
    path = _forge(repo)
    path.write_text(path.read_text("utf-8"), encoding)
    git(repo, "commit", "-q", "--no-verify", "-a", "-m", "encoded")
    git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    assert not _counts(repo)


@pytest.mark.sr("SR-537")
@pytest.mark.parametrize("spaced", [False, True])
def test_the_remote_proves_its_own_words_only(repo: Path, spaced: bool) -> None:
    """``spaced``: the file on the remote is not laid out as iaso writes it now."""
    path = _forge(repo)
    if spaced:
        path.write_text(json.dumps(json.loads(path.read_text("utf-8"))) + "\n", "utf-8")
        git(repo, "commit", "-q", "--no-verify", "-a", "-m", "laid out")
    git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    assert _counts(repo)
    entry = json.loads(path.read_text("utf-8"))
    entry["at"] = "2026-12-20T00:00:00Z"
    entry["digest"] = log.entry_digest(entry)
    path.write_bytes(log.canonical_json(entry) + b"\n")
    assert not _counts(repo)            # rewritten, before any commit
    git(repo, "commit", "-q", "--no-verify", "-a", "-m", "rewrite")
    assert not _counts(repo)


SETTINGS = {
    "evaluator": lambda core: evaluatorpref.set_terminal(core, evaluatorpref.ALWAYS),
    "auto-approve": lambda core: judgecmd.auto_approve(core, False),
    "waiver": lambda core: policy.waive(core, "sha256:" + "1" * 64, "a doc change"),
}


@pytest.mark.sr("SR-537")
@pytest.mark.parametrize("setting", SETTINGS)
def test_what_the_owner_does_in_their_terminal_passes_at_commit_merge_and_push(
        repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
        setting: str) -> None:
    base = git(repo, "rev-parse", "HEAD").strip()
    monkeypatch.setenv("PYTHONPATH", str(Path(premerge.__file__).parents[2]))
    premerge.install_pre_commit_hook(repo, sys.executable)
    entry = SETTINGS[setting](open_core(repo))
    assert "saving your answer" in capsys.readouterr().err   # the save is slow and was silent
    assert ownerstore.recorded(repo, entry)
    git(repo, "add", "-A", "-f")
    git(repo, "commit", "-q", "-m", "their setting")     # through the commit check
    assert premerge.owner_holds(repo, base) == []        # what the merge and the push read


@pytest.mark.sr("SR-537")
@pytest.mark.parametrize("setting", SETTINGS)
def test_a_no_or_an_agents_shell_gets_no_proof(repo: Path, monkeypatch: pytest.MonkeyPatch,
                                               setting: str) -> None:
    monkeypatch.setattr(approvals, "owner_terminal_answer", lambda question: "n")
    with pytest.raises(approvals.Declined):
        SETTINGS[setting](open_core(repo))
    monkeypatch.setattr(approvals, "owner_terminal_answer", REAL_TERMINAL_CHECK)
    with pytest.raises(PermissionError):                 # no terminal
        SETTINGS[setting](open_core(repo))
    monkeypatch.setattr(approvals, "_interactive", lambda: True)
    monkeypatch.setattr(approvals, "_under_an_agent", lambda: True)
    monkeypatch.setattr("builtins.input", lambda question: "y")
    with pytest.raises(PermissionError):                 # a terminal the agent made up
        SETTINGS[setting](open_core(repo))
    assert log.OWNER_HOOK is False
    assert not [e for e in open_core(repo).events() if e.payload.get("by") == "owner"]


@pytest.mark.sr("SR-537")
@pytest.mark.skipif(not Path("/proc/self/environ").exists(), reason="reads /proc")
@pytest.mark.parametrize("proc", ["/proc", "/no-such-folder"])    # the second: as on macOS
@pytest.mark.parametrize("host", sorted(approvals.AGENTS))
def test_a_terminal_an_agents_program_started_is_known_without_the_marker(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, host: str, proc: str) -> None:
    """The real shape: no marker anywhere, the host's program two processes above."""
    program = tmp_path / host
    program.write_text('#!/bin/sh\nsh -c \'"$0" "$@"; exit $?\' "$@"\nexit $?\n', "utf-8")
    program.chmod(0o755)
    ask = (f"from iaso import approvals; approvals.AGENTS &= {{'{host}'}}; "
           f"approvals._PROC = approvals.Path('{proc}'); "
           "print(approvals._under_an_agent())")
    out = subprocess.run([str(program), sys.executable, "-c", ask], text=True,
                         capture_output=True, check=True,
                         env={**os.environ, "PYTHONPATH": str(Path(approvals.__file__).parents[1])})
    assert out.stdout.strip() == "True"
    monkeypatch.setattr(approvals, "AGENTS", {"no-such-program"})
    monkeypatch.setattr(approvals, "_PROC", Path(proc))
    assert approvals._under_an_agent() is False          # the owner's own terminal


@pytest.mark.sr("SR-537")
def test_a_terminal_nothing_can_be_said_about_takes_no_yes(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """As on Windows: no process list, and no ``ps`` that says what started the terminal."""
    monkeypatch.setattr(approvals, "_interactive", lambda: True)
    monkeypatch.setattr(approvals, "owner_terminal_answer", REAL_TERMINAL_CHECK)
    monkeypatch.setattr("builtins.input", lambda question: "y")
    monkeypatch.setattr(approvals, "_PROC", tmp_path)
    monkeypatch.setenv("PATH", str(tmp_path))
    with pytest.raises(PermissionError, match="answer its question in the chat"):
        approvals.require_owner("conflict choose", "Keep it?")
    ps = tmp_path / "ps"
    ps.write_text("#!/bin/sh\necho 'ps: unknown option -- o' >&2; exit 1\n", "utf-8")
    ps.chmod(0o755)
    assert approvals._under_an_agent()


@pytest.mark.parametrize(("above", "found"), [("editor", "False"), ("bash", "True")])
def test_a_file_named_like_an_agent_counts_only_as_the_script_that_runs(
        tmp_path: Path, above: str, found: str) -> None:
    """A terminal inside an editor opened on such a file or folder is the owner's own."""
    named = tmp_path / "no-such-host"
    named.write_text('"$@"\nexit $?\n', "utf-8")
    ask = ("from iaso import approvals; approvals.AGENTS = {'no-such-host'}; "
           "print(approvals._under_an_agent())")
    argv, shell = [above, str(named), sys.executable, "-c", ask], "/bin/bash"
    if sys.platform == "win32":     # it does not say what runs above: always taken as an agent's
        argv, shell, found = argv[2:], None, "True"
    out = subprocess.run(argv, executable=shell, text=True, capture_output=True, check=True,
                         env={**os.environ, "PYTHONPATH": str(Path(approvals.__file__).parents[1])})
    assert out.stdout.strip() == found


@pytest.mark.sr("SR-537")
@pytest.mark.parametrize("early", ["\n", "y\n"])
def test_what_was_typed_before_the_question_shows_answers_nothing(early: str) -> None:
    """Commands run one after another leave silent seconds between two questions: an Enter
    pressed there declined the next one, and a "y" would approve what the owner had not read."""
    pty = pytest.importorskip("pty")
    ours, theirs = pty.openpty()
    ask = ("from iaso import approvals; approvals._under_an_agent = lambda: False; "
           "print('GOT', approvals.owner_terminal_answer('Keep it? [y/N] '))")
    os.write(ours, early.encode())
    child = subprocess.Popen([sys.executable, "-c", ask], stdin=theirs, stdout=theirs,
                             stderr=theirs, start_new_session=True,
                             env={**os.environ,
                                  "PYTHONPATH": str(Path(approvals.__file__).parents[1])})
    os.close(theirs)
    shown = b""
    try:
        while b"Keep it? [y/N] " not in shown:
            shown += os.read(ours, 1024)
        os.write(ours, b"yes\n")
        while b"GOT" not in shown or not shown.endswith(b"\n"):
            shown += os.read(ours, 1024)
        assert b"GOT yes" in shown, shown
    finally:
        child.wait(20)
        os.close(ours)
