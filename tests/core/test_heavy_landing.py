"""SR-386: the one-heavy-job lock taken by the commands themselves, and the landing queue."""

from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

SRC = str(Path(__file__).resolve().parents[2] / "src")


def run(repo: Path, *args: str, **kw) -> subprocess.CompletedProcess:
    env = {**os.environ, "PYTHONPATH": SRC, "IASO_HEAVY_WAIT_S": "0.1"}
    return subprocess.run([sys.executable, "-m", "iaso", *args], cwd=repo, env=env,
                          capture_output=True, text=True, encoding="utf-8", **kw)


def popen(repo: Path, *args: str) -> subprocess.Popen:
    env = {**os.environ, "PYTHONPATH": SRC, "IASO_HEAVY_WAIT_S": "0.1"}
    return subprocess.Popen([sys.executable, "-m", "iaso", *args], cwd=repo, env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                            encoding="utf-8")


@pytest.fixture
def gitrepo(tmp_path: Path) -> Path:
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    return tmp_path


@pytest.mark.sr("SR-386")
def test_second_heavy_command_waits_for_the_first_and_says_so_once(gitrepo: Path) -> None:
    """EX-1: B waits, says once what it waits for, starts when A's run ends."""
    lock = gitrepo / ".git" / "iaso-heavy.lock"
    marker = gitrepo / "a-done"
    a = popen(gitrepo, "heavy", "--", sys.executable, "-c",
              f"import time, pathlib; time.sleep(2); pathlib.Path(r'{marker}').write_text('x')")
    for _ in range(100):
        if lock.exists():
            break
        time.sleep(0.05)
    assert lock.exists()
    first, pid_line = lock.read_text(encoding="utf-8").splitlines()[:2]
    assert pid_line.startswith("pid ")
    b = run(gitrepo, "heavy", "--", sys.executable, "-c",
            f"import pathlib; print('B saw A done:', pathlib.Path(r'{marker}').exists())")
    a.communicate()
    assert b.returncode == 0 and "B saw A done: True" in b.stdout
    assert b.stderr.count(first) == 1
    assert not lock.exists()


@pytest.mark.sr("SR-386")
def test_a_lock_of_a_dead_process_is_taken_over_and_said_once(gitrepo: Path) -> None:
    """EX-2: the lock names a process no longer running."""
    lock = gitrepo / ".git" / "iaso-heavy.lock"
    done = subprocess.run([sys.executable, "-c", "import os; print(os.getpid())"],
                          capture_output=True, text=True)
    dead = done.stdout.strip()
    lock.write_text(f"old job\npid {dead}\n", encoding="utf-8")
    r = run(gitrepo, "heavy", "--", sys.executable, "-c", "print('ran')", timeout=30)
    assert r.returncode == 0 and "ran" in r.stdout
    assert r.stderr.count(dead) == 1
    assert not lock.exists()


@pytest.mark.sr("SR-386")
def test_no_lock_held_runs_at_once_and_says_nothing(gitrepo: Path, capsys) -> None:
    """EX-3: in process, no lock held."""
    from iaso.heavy import heavy

    lock = gitrepo / ".git" / "iaso-heavy.lock"
    with heavy(gitrepo, "a job"):
        assert lock.read_text(encoding="utf-8").splitlines()[0] == "a job"
        assert os.environ.get("IASO_HEAVY_HELD") == "1"
    out = capsys.readouterr()
    assert out.out == "" and out.err == "" and not lock.exists()
    assert "IASO_HEAVY_HELD" not in os.environ


@pytest.mark.sr("SR-386")
def test_two_queued_branches_land_one_at_a_time_and_the_board_shows_both(gitrepo: Path) -> None:
    """EX-4: the second waits while the first is landing; the board shows both."""
    assert run(gitrepo, "landing", "add", "intent/a", "--session", "s-a").returncode == 0
    assert run(gitrepo, "landing", "add", "intent/b", "--session", "s-b").returncode == 0
    assert run(gitrepo, "landing", "add", "intent/b").returncode == 0     # twice: no change
    first = run(gitrepo, "landing", "next")
    assert first.returncode == 0 and first.stdout.strip() == "intent/a"
    second = run(gitrepo, "landing", "next")
    assert second.returncode != 0 and "intent/a" in second.stdout + second.stderr
    board = run(gitrepo, "landing").stdout
    assert "intent/a" in board and "landing" in board and "s-a" in board
    assert "intent/b" in board and "waiting" in board and "s-b" in board
    assert board.count("intent/b") == 1
    assert run(gitrepo, "landing", "done", "intent/a").returncode == 0
    assert run(gitrepo, "landing", "next").stdout.strip() == "intent/b"


@pytest.mark.sr("SR-386")
def test_no_branch_lands_while_the_last_landings_job_still_works_in_main(gitrepo: Path) -> None:
    """report-49645087: its merge was in main, so the next one could start under its commit."""
    from iaso.background import landing_job

    assert run(gitrepo, "landing", "add", "intent/b").returncode == 0
    with landing_job(gitrepo):
        held = run(gitrepo, "landing", "next")
        assert held.returncode == 1 and not held.stdout and "still being tidied" in held.stderr
        assert "intent/b: waiting" in run(gitrepo, "landing").stdout
    assert run(gitrepo, "landing", "next").stdout.strip() == "intent/b"


@pytest.mark.sr("SR-386")
def test_a_branch_waiting_on_the_owner_does_not_hold_the_next(gitrepo: Path) -> None:
    """EX-5: the first waits on the owner, the next lands; main mid-merge refuses."""
    run(gitrepo, "landing", "add", "intent/a", "--session", "s-a")
    run(gitrepo, "landing", "add", "intent/b", "--session", "s-b")
    assert run(gitrepo, "landing", "wait", "intent/a", "--on", "an answer on SR-9").returncode == 0
    (gitrepo / ".git" / "MERGE_HEAD").write_text("0" * 40 + "\n", encoding="utf-8")
    held = run(gitrepo, "landing", "next")
    assert held.returncode != 0 and "merge" in (held.stdout + held.stderr).lower()
    (gitrepo / ".git" / "MERGE_HEAD").unlink()
    assert run(gitrepo, "landing", "next").stdout.strip() == "intent/b"
    board = run(gitrepo, "landing").stdout
    assert "an answer on SR-9" in board and "owner" in board
    assert run(gitrepo, "landing", "ready", "intent/a").returncode == 0
    assert "an answer on SR-9" not in run(gitrepo, "landing").stdout


@pytest.mark.sr("SR-386")
def test_status_prints_the_board_only_when_the_queue_is_not_empty(gitrepo: Path) -> None:
    """Item 10: status ends with the board; an empty queue adds nothing."""
    assert "intent/a" not in run(gitrepo, "status").stdout
    run(gitrepo, "landing", "add", "intent/a", "--session", "s-a")
    out = run(gitrepo, "status")
    assert "intent/a" in out.stdout and "s-a" in out.stdout, out.stderr


@pytest.mark.sr("SR-386")
def test_the_list_changes_nothing_and_every_queue_change_is_said(gitrepo: Path) -> None:
    """Case report-d040de30 (IASO-030): `landing next` looked like a read but marked the
    branch landing in silence, and add, wait and ready printed nothing."""
    queue = gitrepo / ".git" / "iaso-landing.json"
    added = run(gitrepo, "landing", "add", "feat-a")
    assert added.returncode == 0 and "feat-a added to the landing queue" in added.stdout
    again = run(gitrepo, "landing", "add", "feat-a")
    assert "already in the landing queue" in again.stdout and "nothing changed" in again.stdout
    before = queue.read_text(encoding="utf-8")
    assert "feat-a: waiting" in run(gitrepo, "landing").stdout      # the read
    assert queue.read_text(encoding="utf-8") == before
    waits = run(gitrepo, "landing", "wait", "feat-a", "--on", "an answer")
    assert "feat-a now waits on the owner (an answer)" in waits.stdout
    assert "feat-a is waiting to land again" in run(gitrepo, "landing", "ready", "feat-a").stdout
    taken = run(gitrepo, "landing", "next")
    assert taken.stdout.strip() == "feat-a"
    assert "feat-a is now marked landing" in taken.stderr
    assert "iaso landing done feat-a" in taken.stderr
    assert "removed from the landing queue" in run(gitrepo, "landing", "done", "feat-a").stdout
    from iaso.landing import USAGE as usage

    assert "list the queue, changing nothing" in usage and "mark it landing" in usage


def test_a_heavy_job_does_not_start_when_the_disk_or_temp_is_short(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """report-dadc31d7 (b): refused with the numbers, the lock never taken."""
    import shutil
    from types import SimpleNamespace

    from iaso import heavy

    monkeypatch.delenv(heavy.HELD, raising=False)
    monkeypatch.delenv("IASO_SKIP_SPACE_CHECK")
    from iaso import selfdebug

    monkeypatch.setattr(selfdebug, "FLOOR_GB", 5)    # the suite sets it to 0
    monkeypatch.setattr(shutil, "disk_usage", lambda p: SimpleNamespace(free=2 * 10**9))
    with pytest.raises(heavy.SpaceShort, match=r"only 2\.0 GB free .*floor is 5 GB"):
        with heavy.heavy(tmp_path, "iaso tests run"):
            pass
    small = tmp_path / "small"
    small.mkdir()
    monkeypatch.setattr("tempfile.tempdir", str(small))
    monkeypatch.setattr(shutil, "disk_usage", lambda p: SimpleNamespace(
        free=(0.5 if Path(p) == small else 10) * 10**9))
    with pytest.raises(heavy.SpaceShort, match="floor is 1 GB"):
        with heavy.heavy(tmp_path, "iaso tests run"):
            pass


@pytest.mark.sr("SR-386")
def test_a_free_lock_goes_to_the_job_that_waited_longest(
        gitrepo: Path, monkeypatch: pytest.MonkeyPatch, capsys) -> None:
    """report-4dab45ee: a job taking the lock again at once starved a waiting one. A new
    comer queues behind a live waiter, even with the lock free; a dead one's place is
    dropped."""
    from iaso import heavy

    monkeypatch.delenv(heavy.HELD, raising=False)
    lock, queue = gitrepo / ".git" / "iaso-heavy.lock", gitrepo / ".git" / "iaso-heavy.queue"
    queue.mkdir()
    done = subprocess.run([sys.executable, "-c", "import os; print(os.getpid())"],
                          capture_output=True, text=True)
    gone = queue / f"{1:020d}-{done.stdout.strip()}"
    waiter = queue / f"{2:020d}-{os.getppid()}"
    gone.touch()
    waiter.touch()
    slept: list[bool] = []

    def waiter_takes_its_turn(_s: float) -> None:
        slept.append(lock.exists())
        assert len(list(queue.iterdir())) == 2      # the waiter's ticket and this job's
        waiter.unlink()

    monkeypatch.setattr(heavy.time, "sleep", waiter_takes_its_turn)
    with heavy.heavy(gitrepo, "a looping job"):
        assert slept == [False] and not list(queue.iterdir())
    err = capsys.readouterr().err
    assert err.count("waiting for another heavy job") == 1 and "by hand" not in err
