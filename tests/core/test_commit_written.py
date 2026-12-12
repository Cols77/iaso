"""DEC-634: what a unit of work writes in main's checkout is committed by that unit."""

from __future__ import annotations

import io
import json
import subprocess
import time
from pathlib import Path

import pytest
from loadbound import assert_within

from iaso import log, study
from iaso.api import open_core
from iaso.awareness import inflight
from iaso.boundary.landed import landed
from iaso.cli import main
from iaso.hosts.claude_code.hookio import run_hook
from iaso.paths import IasoPaths


def git(root, *args):
    return subprocess.run(["git", *args], cwd=root, capture_output=True, text=True,
                          check=True).stdout


@pytest.fixture
def repo(repo, monkeypatch):
    """The adopted scratch checkout on main, with a code file, as a fresh process sees it."""
    monkeypatch.setattr(log, "_WRITTEN", {})
    monkeypatch.setattr(log, "_RECORDS", {})
    (repo / "code.txt").write_text("one\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "start")
    return repo


def write(root, rel, text, *, note=True):
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    if note:
        log.note_write(root, path)
    path.write_text(text)


def dirty(root):
    return sorted(line[3:] for line in git(root, "status", "--porcelain",
                                           "--untracked-files=all").splitlines())


def test_commits_only_what_this_unit_wrote(repo):
    write(repo, ".iaso/decisions/DEC-002.md", "theirs\n", note=False)
    (repo / "code.txt").write_text("staged by someone\n")
    git(repo, "add", "code.txt")
    write(repo, ".iaso/decisions/DEC-001.md", "mine\n")

    assert log.commit_written() == []

    assert git(repo, "show", "--name-only", "--format=%s", "HEAD").split("\n")[0] \
        == log.RECORDS_SUBJECT
    assert git(repo, "show", "--name-only", "--format=", "HEAD").split() \
        == [".iaso/decisions/DEC-001.md"]
    assert dirty(repo) == [".iaso/decisions/DEC-002.md", "code.txt"]
    assert landed(repo, "HEAD~1").covered == (git(repo, "rev-parse", "HEAD").strip(),)


def test_a_file_changed_before_the_write_is_left_with_one_line(repo):
    write(repo, ".iaso/decisions/DEC-001.md", "theirs\n", note=False)
    write(repo, ".iaso/decisions/DEC-001.md", "theirs and mine\n")

    lines = log.commit_written()

    assert len(lines) == 1 and "DEC-001" in lines[0]
    assert dirty(repo) == [".iaso/decisions/DEC-001.md"]


def test_a_merge_in_progress_skips_with_one_line(repo):
    (repo / ".git" / "MERGE_HEAD").write_text(git(repo, "rev-parse", "HEAD"))
    write(repo, ".iaso/decisions/DEC-001.md", "mine\n")

    lines = log.commit_written()

    assert len(lines) == 1 and "MERGE_HEAD" in lines[0]
    assert dirty(repo) == [".iaso/decisions/DEC-001.md"]


@pytest.mark.parametrize("blocker", ["MERGE_HEAD", "index.lock"])
def test_a_skipped_commit_is_made_by_the_next_unit_of_work(repo, monkeypatch, blocker):
    (repo / ".git" / blocker).write_text(git(repo, "rev-parse", "HEAD"))
    write(repo, ".iaso/decisions/DEC-001.md", "mine\n")
    assert len(log.commit_written()) == 1
    monkeypatch.setattr(log, "_RECORDS", {})    # the next process knows nothing of it
    assert log.commit_written(repo) == []       # still blocked: kept, no second note
    assert len(log._pending(repo.resolve())[0]) == 1
    (repo / ".git" / blocker).unlink()

    assert main(["study", "list", "--root", str(repo)]) == 0

    assert dirty(repo) == []
    assert log.commit_written(repo) == [] and not log._pending(repo.resolve())[0]


def test_a_write_during_a_rebase_of_main_waits_for_its_end(repo):
    git(repo, "commit", "-q", "--allow-empty", "-m", "next")
    subprocess.run(["git", "rebase", "-q", "--exec", "false", "HEAD~1", "--force-rebase"],
                   cwd=repo, capture_output=True)
    write(repo, ".iaso/decisions/DEC-001.md", "mine\n")
    assert "rebase" in log.commit_written()[0]
    git(repo, "rebase", "--abort")

    assert log.commit_written(repo) == []
    assert dirty(repo) == []


def test_a_skipped_file_written_again_is_committed(repo, monkeypatch):
    (repo / ".git" / "MERGE_HEAD").write_text(git(repo, "rev-parse", "HEAD"))
    write(repo, ".iaso/decisions/DEC-001.md", "mine\n")
    log.commit_written()
    monkeypatch.setattr(log, "_RECORDS", {})
    (repo / ".git" / "MERGE_HEAD").unlink()
    write(repo, ".iaso/decisions/DEC-001.md", "mine, then more\n")

    assert log.commit_written() == []
    assert dirty(repo) == []


def test_a_skipped_file_someone_else_changed_is_left(repo, monkeypatch):
    (repo / ".git" / "MERGE_HEAD").write_text(git(repo, "rev-parse", "HEAD"))
    write(repo, ".iaso/decisions/DEC-001.md", "mine\n")
    log.commit_written()
    monkeypatch.setattr(log, "_RECORDS", {})
    (repo / ".git" / "MERGE_HEAD").unlink()
    write(repo, ".iaso/decisions/DEC-001.md", "edited by hand\n", note=False)

    assert log.commit_written(repo) == []
    assert dirty(repo) == [".iaso/decisions/DEC-001.md"]


def test_a_commit_another_process_made_first_is_no_failure(repo, monkeypatch):
    run_git = log._run_git

    def raced(root, *args, **kwargs):
        done = run_git(root, *args, **kwargs)
        if args[0] == "commit":
            raise RuntimeError("git commit: nothing to commit")
        return done

    monkeypatch.setattr(log, "_run_git", raced)
    write(repo, ".iaso/decisions/DEC-001.md", "mine\n")

    assert log.commit_written() == []
    assert dirty(repo) == [] and not log._pending(repo.resolve())[0]


def test_a_failing_commit_never_raises_and_unstages(repo):
    hook = repo / ".git" / "hooks" / "prepare-commit-msg"   # --no-verify does not skip it
    hook.write_text("#!/bin/sh\nexit 1\n")
    hook.chmod(0o755)
    write(repo, ".iaso/decisions/DEC-001.md", "mine\n")

    lines = log.commit_written()

    assert len(lines) == 1
    assert git(repo, "diff", "--cached", "--name-only") == ""


def test_a_worktree_and_another_branch_are_left_alone(repo):
    git(repo, "switch", "-q", "-c", "work")
    write(repo, ".iaso/decisions/DEC-001.md", "mine\n")
    head = git(repo, "rev-parse", "HEAD")

    assert log.commit_written() == []
    assert git(repo, "rev-parse", "HEAD") == head


def test_local_kinds_and_owner_words_are_never_committed(repo):
    paths = IasoPaths(repo)
    log.append(paths, "events", "prompt", {"text": "the owner's words"})
    head = git(repo, "rev-parse", "HEAD")

    assert log.commit_written() == []   # only local files changed: no commit
    assert git(repo, "rev-parse", "HEAD") == head

    log.append(paths, "events", "approval", {"by": "judge"})
    log.commit_written()

    committed = git(repo, "show", "--name-only", "--format=", "HEAD").split()
    assert committed and all("/approval/" in p for p in committed)


def test_code_renamed_into_the_records_folder_is_not_covered(repo):
    git(repo, "mv", "code.txt", ".iaso/code.txt")
    git(repo, "commit", "-q", "-m", log.RECORDS_SUBJECT)

    assert landed(repo, "HEAD~1").covered == ()


# -- each writer leaves main clean


def test_record_writer_leaves_main_clean(repo):
    store = open_core(repo).store
    record = store.write_record("decision", {"title": "t", "question": "q", "chosen": "c",
                                             "alternatives": ["a"]})
    assert log.commit_written() == []
    assert dirty(repo) == []

    store.set_links(record.id, [])
    log.commit_written()
    assert dirty(repo) == []


def test_a_command_commits_its_study_idea_when_it_ends(repo):
    assert main(["study", "propose", "--root", str(repo), "--session", "s", "--title",
                 "How merges are held", "--why", "asked", "--depth", "diagrams",
                 "--asked"]) == 0
    assert dirty(repo) == []


def test_study_marks_and_the_picture_leave_main_clean(repo):
    slug = study.propose(repo, title="How merges are held", why="asked", depth="diagrams",
                         loop="", step="", asked=True)
    study.choose(repo, slug, "diagrams")
    study.add(repo, slug, "A merge waits.\n")
    study.mark(repo, slug, "known")
    study.save_picture(repo, "I know merges.")

    assert log.commit_written() == []
    assert dirty(repo) == []

    head = git(repo, "rev-parse", "HEAD")
    study._set_mark(repo, slug, "A merge is held", "")   # what ``out_of_date`` writes
    study.refresh(repo, slug, False)   # both are this checkout's cache: no commit
    assert log.commit_written() == []
    assert (dirty(repo), git(repo, "rev-parse", "HEAD")) == ([], head)
    assert study.get(repo, slug)["refresh"] == "no"
    assert [s["refresh"] for s in study.studies(repo)] == ["no"]


def test_a_hook_commits_what_it_wrote(repo, monkeypatch):
    def handler(ctx):
        log.append(IasoPaths(ctx.root), "events", "approval", {"by": "judge"})

    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps({"cwd": str(repo),
                                                             "session_id": "s"})))
    assert run_hook("stop", handler, root=repo, watchdog=False) == 0
    assert dirty(repo) == []


def _clean_within(root, seconds):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        try:
            if dirty(root) == []:
                return True
        except subprocess.CalledProcessError:
            pass    # the worker's commit holds the index for a moment
        time.sleep(0.2)
    return False


def _committed_in_budget(root, budget=40.0, give_up=300.0, what="the worker's commit"):
    """A worker that never commits fails as usual; one that commits late is a budget miss,
    reported load-bound (SR-307) rather than failed."""
    begun = time.monotonic()
    assert _clean_within(root, give_up), f"{what} never came"
    assert_within(time.monotonic() - begun, budget, what)


@pytest.fixture
def started(monkeypatch):
    """Every iaso process this test process starts (git calls are not recorded), each ended
    and collected at the test's end."""
    import sys

    started = []
    popen = subprocess.Popen

    def spy(argv, **options):
        child = popen(argv, **options)
        if isinstance(argv, (list, tuple)) and argv[:1] == [sys.executable]:
            started.append((argv, child))
        return child

    monkeypatch.setattr(subprocess, "Popen", spy)
    yield started
    for _, child in started:
        if child.poll() is None:
            child.kill()
        child.wait(timeout=30)


def _end_session(root, session):
    folder = root / ".iaso" / "session" / session
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "ended.json").write_text("{}", encoding="utf-8")


@pytest.mark.load_bound
def test_a_hook_hands_its_commit_to_a_background_process(repo, monkeypatch, started):
    monkeypatch.setenv("IASO_FAKE_DISPATCH", "1")
    monkeypatch.setenv("PYTHONPATH", str(Path(log.__file__).parents[1]))
    write(repo, ".iaso/decisions/DEC-001.md", "mine\n")
    head = git(repo, "rev-parse", "HEAD")
    log.commit_later(repo, "s")
    assert dirty(repo) != []    # the hook itself commits nothing and waits for no commit
    [(argv, _)] = started
    assert "worker" in argv and "--stay" in argv     # the session's worker makes it
    _committed_in_budget(repo)
    assert git(repo, "rev-parse", "HEAD") != head
    _end_session(repo, "s")


@pytest.mark.load_bound
def test_hooks_in_a_row_start_one_process_and_it_ends_with_the_session(
        repo, monkeypatch, started):
    """report-1619d3a3: each hook that wrote a record started a process of its own for the
    commit and ended before it; with nothing left to collect them, every one stayed in the
    process table as a defunct entry. Now a session's hooks start one process, the session's
    worker, which makes each commit, waits for the next, and ends when the session ends."""
    monkeypatch.setenv("IASO_FAKE_DISPATCH", "1")
    monkeypatch.setenv("IASO_WORKER_LINGER_S", "600")
    monkeypatch.setenv("PYTHONPATH", str(Path(log.__file__).parents[1]))
    session = "s1"
    def handler(ctx):
        log.append(IasoPaths(ctx.root), "events", "approval", {"by": "judge"})

    for n in range(3):

        monkeypatch.setattr(log, "_WRITTEN", {})    # each hook is a process of its own
        monkeypatch.setattr(log, "_RECORDS", {})
        monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps({"cwd": str(repo),
                                                                 "session_id": session})))
        head = git(repo, "rev-parse", "HEAD")
        assert run_hook("stop", handler, root=repo, watchdog=False) == 0
        _committed_in_budget(repo, what=f"hook {n}'s commit")
        assert git(repo, "rev-parse", "HEAD") != head, n   # this hook's own commit is made
    assert len(started) == 1, [argv for argv, _ in started]   # not one process for each hook
    argv, worker = started[0]
    assert "worker" in argv and "--stay" in argv
    assert worker.poll() is None    # it lives and waits: the next hook's commit is its work
    _end_session(repo, session)
    assert worker.wait(timeout=90) == 0     # and goes with the session, leaving no process


def test_a_claim_of_main_drops_what_the_commit_holds_and_keeps_its_answers(repo):
    store = open_core(repo).store
    record = store.write_record("decision", {"title": "t", "question": "q", "chosen": "c",
                                             "alternatives": ["a"]})
    entry = inflight.record_entry(open_core(repo).index()[record.id])
    conflict = {"record": record.id, "with": "work:", "dec": record.id}
    inflight.record_claim(open_core(repo), records={record.id: entry}, summary="s", intent=None,
                          conflicts=[conflict])
    log.commit_written()

    [claim] = inflight.read(repo, allow_git=True)[1]["claims"]
    assert claim["head"] == git(repo, "rev-parse", "HEAD").strip()
    assert claim["records"] == {} and claim["conflicts"] == [conflict]


@pytest.mark.parametrize("argv", [["merge-driver", "x"], ["merge-check", "--hook", "x"],
                                  ["trailers", "check-msg", "x"], ["hook", "x"],
                                  ["hooks", "status"]])
def test_a_command_git_runs_never_commits(monkeypatch, argv):
    ran = []
    monkeypatch.setattr("iaso.cli.commit_records", lambda *_: ran.append(1))
    main(argv)   # refused for its arguments or not: nothing is committed either way
    assert ran == []


def test_a_commit_another_git_keeps_from_the_index_is_asked_again(repo):
    """The worker's commit met another git's index.lock (a `git status` refreshing the index):
    it was logged and dropped, and with no later hook the records stayed uncommitted."""
    from iaso import background
    from iaso.understand import worker

    log.append(IasoPaths(repo), "events", "approval", {"by": "judge"})
    key = str(repo.resolve())
    assert background.ask(repo, "s", "commit", key=key, records={},
                          written=log._WRITTEN.pop(key))   # the hook ends
    (repo / ".git" / "index.lock").write_text("")
    worker.do_asked(repo, "s", [])
    assert worker._asked(repo, "s")     # kept for the next look, not dropped
    (repo / ".git" / "index.lock").unlink()
    worker.do_asked(repo, "s", [])
    assert dirty(repo) == [] and not worker._asked(repo, "s")


def test_a_waiting_worker_sees_a_request_its_folder_time_missed(repo, monkeypatch):
    """A request written in the same clock tick as the look before it leaves the folder's time
    unchanged: the waiting worker looks at the request files themselves."""
    from iaso import background
    from iaso.understand import worker

    monkeypatch.setenv("IASO_WORKER_LINGER_S", "0")
    background.ask(repo, "s", "commit", key=str(repo), records={}, written=[])
    signs = worker._signs(repo, "s")    # taken after the write, as when the tick hid it
    here, leave = worker._Present(repo, "s"), worker._Leave(repo, "s")
    assert worker._wait_for_work(repo, "s", signs, here, leave, []) is True
