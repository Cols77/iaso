"""What holds a push: work its landing's check did not let through, each item until it is settled
(owner, 2026-12-27: nothing is released in bulk)."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
from conftest import shared_remote
from merge_helpers import commit, git, write

from iaso import cli, levels, log
from iaso.api import open_core
from iaso.boundary import landing, premerge
from iaso.boundary.landed import landed
from iaso.boundary.prepush import ZERO, hook_bases
from iaso.capture import proof
from iaso.claims import install_commit_msg_hook

pytestmark = pytest.mark.sr("SR-260")


def _sr(n: int, title: str, says: str = "does it") -> str:
    return f"---\nid: SR-00{n}\ntitle: {title}\nstatement: {title} {says}.\n---\n"


def _head(repo: Path) -> str:
    return git(repo, "rev-parse", "HEAD").strip()


def _branch(repo: Path, n: int, title: str) -> None:
    git(repo, "checkout", "-q", "-b", f"feat-{n}")
    write(repo, f".iaso/requirements/SR-00{n}.md", _sr(n, title))
    commit(repo, f"{title}\n\nSR: SR-00{n}")
    git(repo, "checkout", "-q", "main")


def _push(repo: Path, base: str, monkeypatch, capsys, commit: str = "") -> tuple[int, str]:
    """The pre-push hook on main, as git calls it; with ``commit``, on that commit by its hash."""
    import io

    monkeypatch.setattr(sys, "stdin", io.StringIO(
        f"{commit or 'refs/heads/main'} {commit or _head(repo)} refs/heads/main {base}\n"))
    code = cli.main(["merge-check", "--hook", "pre-push", "--no-run", "--root", str(repo),
                     "--push-url", shared_remote(repo)])
    said = capsys.readouterr()
    return code, said.out + said.err


@pytest.fixture
def landings(repo: Path, monkeypatch) -> list[bool]:
    """Lands in this process, as the detached job does; keeps what each was told."""
    told: list[bool] = []

    def spawn(root: Path, head: str, before: str, checked: bool = False, unheld=()) -> bool:
        told.append(checked)
        landing.land(root, head, before, checked=checked, unheld=unheld)
        return True

    monkeypatch.setattr(landing, "spawn", spawn)
    return told


def _merge(repo: Path, n: int, *, check: bool) -> None:
    """A merge commit; with ``check``, after the pre-merge check let its tree through."""
    git(repo, "merge", "-q", "--no-verify", "--no-ff", "--no-commit", f"feat-{n}")
    if check:
        premerge._note_passed(repo)
    git(repo, "-c", "iaso.mergeHold=false", "commit", "-q", "--no-verify", "-m", f"land {n}")
    premerge.run_post_commit(repo)


def test_a_landing_made_with_the_hold_off_holds_the_next_push(
        repo: Path, landings, monkeypatch, capsys) -> None:
    base = _head(repo)
    _branch(repo, 1, "First")
    _merge(repo, 1, check=True)
    assert landings == [True]
    assert _push(repo, base, monkeypatch, capsys)[0] == 0   # its own check covered it

    _branch(repo, 2, "Second")
    _merge(repo, 2, check=False)
    assert landings == [True, False]
    code, said = _push(repo, base, monkeypatch, capsys)
    assert code == 5 and '"Second"' in said and '"First"' not in said


def test_a_landing_whose_job_was_killed_does_not_hold_the_next_push(
        repo: Path, monkeypatch, capsys) -> None:
    """report-b83aebee: the job writes its marker last, so its checked landing was judged again
    at every push, for good."""
    from iaso import background

    started: list[list[str]] = []
    monkeypatch.setenv("IASO_FAKE_DISPATCH", "1")       # past the guard for tests
    monkeypatch.setattr(background, "launch", lambda argv, **kw: started.append(argv))
    base = _head(repo)
    _branch(repo, 1, "First")
    _merge(repo, 1, check=True)
    assert started and not landing.marker(repo, _head(repo)).exists()
    assert _push(repo, base, monkeypatch, capsys)[0] == 0

    _branch(repo, 2, "Second")
    _merge(repo, 2, check=False)
    code, said = _push(repo, base, monkeypatch, capsys)
    assert code == 5 and '"Second"' in said and '"First"' not in said


def _records_written(repo: Path) -> None:
    """iaso saves its records in main, as it does at any moment."""
    write(repo, ".iaso/studies/x.md", "x\n")
    git(repo, "add", "-f", ".iaso/studies/x.md")
    git(repo, "commit", "-q", "--no-verify", "-m", log.RECORDS_SUBJECT)


def _levels(*lines: str) -> None:
    levels.forget()
    levels.machine_file().parent.mkdir(parents=True, exist_ok=True)
    levels.machine_file().write_text("\n".join(lines) + "\n", encoding="utf-8")


@pytest.mark.sr("SR-652")
def test_a_commit_pushed_by_its_hash_is_judged_though_main_moves_meanwhile(
        repo: Path, landings, monkeypatch, capsys) -> None:
    """The coordinator's push of 2026-12-30: iaso saved its records just after the push began, so
    the pushed commit was no longer HEAD and nothing was checked, without a word."""
    base = _head(repo)
    _branch(repo, 1, "First")
    _merge(repo, 1, check=True)
    code, said = _push(repo, base, monkeypatch, capsys, _head(repo))
    assert code == 0 and "already checked at their landing" in said

    _branch(repo, 2, "Second")
    _merge(repo, 2, check=False)
    pushed = _head(repo)
    _records_written(repo)
    for commit_ in (pushed, ""):    # by its hash, and by main's name
        code, said = _push(repo, base, monkeypatch, capsys, commit_)
        assert code == 5 and '"Second"' in said and '"First"' not in said


@pytest.mark.sr("SR-652")
def test_a_pushed_commit_that_is_not_here_passes_only_when_its_landing_was_checked(
        repo: Path, landings, monkeypatch, capsys) -> None:
    base = _head(repo)
    _branch(repo, 1, "First")
    _merge(repo, 1, check=True)
    checked = _head(repo)
    write(repo, "notes.md", "n\n")
    commit(repo, "by hand")
    by_hand = _head(repo)
    write(repo, "notes.md", "more\n")
    commit(repo, "main has moved on")
    code, said = _push(repo, base, monkeypatch, capsys, checked)
    assert code == 0 and "already checked at their landing" in said

    code, said = _push(repo, base, monkeypatch, capsys, by_hand)
    assert code == 1 and "was not checked" in said
    _levels("merge.base: warn")
    code, said = _push(repo, base, monkeypatch, capsys, by_hand)
    assert code == 0 and "was not checked" in said
    _levels("merge.base: off")
    code, said = _push(repo, base, monkeypatch, capsys, by_hand)
    assert code == 0 and "was not checked" not in said


@pytest.mark.sr("SR-652")
@pytest.mark.parametrize("at", ["warn", "off"])
def test_a_landing_a_check_could_not_hold_is_judged_again_once_that_check_holds(
        repo: Path, landings, monkeypatch, capsys, at: str) -> None:
    _levels(f"merge.proof: {at}")
    base = _head(repo)
    _branch(repo, 1, "First")
    git(repo, "merge", "-q", "--no-verify", "--no-ff", "--no-commit", "feat-1")
    premerge.run_hook(open_core(repo))
    noted = premerge._passed_path(repo).read_text(encoding="utf-8").split("\n")
    assert noted[1:] == ["merge.proof"]
    git(repo, "commit", "-q", "--no-verify", "-m", "land 1")
    premerge.run_post_commit(repo)
    assert landings == [False]
    assert landed(repo, base).covered == (_head(repo),)     # nothing holds more than it did
    _levels("merge.questions: warn")    # merge.proof holds again
    assert landed(repo, base).unchecked == (_head(repo),)
    code, said = _push(repo, base, monkeypatch, capsys)
    assert code == 5 and '"First"' in said


@pytest.mark.sr("SR-652")
def test_checked_work_is_not_worked_out_again_where_every_check_only_warns(
        repo: Path, landings, monkeypatch, capsys) -> None:
    from iaso import boundary

    asked: list[str] = []
    real = boundary.merge_report
    monkeypatch.setattr(boundary, "merge_report",
                        lambda core, base, **kw: asked.append(base) or real(core, base, **kw))
    base = _head(repo)
    _branch(repo, 1, "First")
    _merge(repo, 1, check=True)
    assert _push(repo, base, monkeypatch, capsys)[0] == 0 and asked == [base]
    _levels("preset: trial")
    code, said = _push(repo, base, monkeypatch, capsys)
    assert code == 0 and "nothing else to judge" in said and asked == [base]


def test_the_check_must_have_passed_that_very_tree(repo: Path) -> None:
    premerge._note_passed(repo)
    assert premerge._passed(repo)
    write(repo, "notes.md", "n\n")
    commit(repo, "another tree")
    assert not premerge._passed(repo)


def test_an_unknown_remote_commit_is_refused(repo: Path, monkeypatch, capsys) -> None:
    unknown = "13b65013e9d245957148d86c9b1c1ba94d1edcac"
    line = f"refs/heads/main {_head(repo)} refs/heads/main {unknown}"
    assert hook_bases(repo, [line], "main") == [("refs/heads/main", "")]
    code, said = _push(repo, unknown, monkeypatch, capsys)
    assert code == 1 and "git fetch" in said and "nothing holds" not in said
    new = f"refs/heads/feat {_head(repo)} refs/heads/feat {ZERO}"
    assert hook_bases(repo, [new], "main") == [("refs/heads/feat", _head(repo))]


def test_landings_still_count_once_commits_made_on_the_remote_are_merged_in(
        repo: Path, landings) -> None:
    git(repo, "checkout", "-q", "-b", "remote")
    write(repo, "README.md", "from the web\n")
    commit(repo, "Update README.md")
    remote = _head(repo)
    git(repo, "checkout", "-q", "main")
    _branch(repo, 1, "First")
    _merge(repo, 1, check=True)
    git(repo, "merge", "-q", "--no-verify", "--no-ff", "-m", "take in the remote", "remote")
    found = landed(repo, remote)
    assert found.covered and git(repo, "rev-parse", "HEAD").strip() in found.unchecked


@pytest.mark.sr("SR-652")
def test_waiting_items_are_let_through_one_by_one_never_in_bulk(
        repo: Path, monkeypatch, capsys) -> None:
    base = _head(repo)
    for n, title in ((1, "First"), (2, "Second")):
        _branch(repo, n, title)
        git(repo, "merge", "-q", "--no-verify", "--no-ff", "-m", f"land {n}", f"feat-{n}")
    code, said = _push(repo, base, monkeypatch, capsys)
    assert code == 5 and '"First"' in said and '"Second"' in said
    waiting = proof.unconfirmed_proofs     # the first one's proof is confirmed, the other's not
    monkeypatch.setattr(proof, "unconfirmed_proofs", lambda core, ids: [
        r for r in waiting(core, ids) if r["id"] != "SR-001"])
    code, said = _push(repo, base, monkeypatch, capsys)
    assert code == 5 and '"First"' not in said and '"Second"' in said


@pytest.mark.sr("SR-652")
def test_a_landing_the_remote_already_holds_is_past(repo: Path, monkeypatch, capsys) -> None:
    before = _head(repo)
    _branch(repo, 1, "First")
    git(repo, "merge", "-q", "--no-verify", "--no-ff", "-m", "land 1", "feat-1")
    pushed = _head(repo)
    write(repo, "notes.md", "n\n")
    git(repo, "add", "notes.md")
    git(repo, "commit", "-q", "--no-verify", "-m", "notes")
    assert '"First"' in _push(repo, before, monkeypatch, capsys)[1]
    code, said = _push(repo, pushed, monkeypatch, capsys)
    assert code == 0 and '"First"' not in said, said


def test_a_merge_its_own_check_let_through_lands_as_checked(repo: Path, landings) -> None:
    git(repo, "checkout", "-q", "-b", "docs")
    write(repo, "notes.md", "n\n")
    commit(repo, "notes")
    git(repo, "checkout", "-q", "main")
    git(repo, "merge", "-q", "--no-verify", "--no-ff", "--no-commit", "docs")
    assert premerge.run_hook(open_core(repo)) == 0
    git(repo, "commit", "-q", "--no-verify", "-m", "land docs")
    premerge.run_post_commit(repo)
    assert landings == [True]


def test_a_check_that_checked_no_landing_is_not_noted(repo: Path) -> None:
    write(repo, "notes.md", "n\n")
    git(repo, "add", "-A")
    assert premerge.run_hook(open_core(repo)) == 0   # no merge in progress: skipped
    assert not premerge._passed_path(repo).exists()
    git(repo, "commit", "-q", "--no-verify", "-m", "notes")
    git(repo, "checkout", "-q", "-b", "feat", "HEAD^")
    write(repo, "feat.md", "f\n")
    commit(repo, "feat")
    git(repo, "merge", "-q", "--no-verify", "--no-ff", "--no-commit", "main")
    assert premerge.run_hook(open_core(repo)) == 0   # into a branch: the lighter check
    assert not premerge._passed_path(repo).exists()


@pytest.mark.parametrize("two_step", [True, False])
def test_an_honest_landing_through_the_real_hooks_counts_as_checked(
        repo: Path, tmp_path: Path, monkeypatch, two_step: bool) -> None:
    """Nothing is staged between the check and the commit: the noted tree is the landed one."""
    monkeypatch.setenv("PYTHONPATH", str(Path(premerge.__file__).parents[2]))
    git(repo, "checkout", "-q", "-b", "docs")
    write(repo, "notes.md", "n\n")
    commit(repo, "notes")
    git(repo, "checkout", "-q", "main")
    for install in (premerge.install_hook, premerge.install_commit_hook,
                    premerge.install_post_hook, premerge.install_land_hook,
                    premerge.install_pre_commit_hook, install_commit_msg_hook):
        install(repo, sys.executable)
    if two_step:
        message = tmp_path / "message.txt"
        message.write_text("land docs\n", encoding="utf-8")
        git(repo, "merge", "-q", "--no-ff", "--no-commit", "docs")
        git(repo, "commit", "-q", "-F", str(message))
    else:
        git(repo, "merge", "-q", "--no-ff", "-m", "land docs", "docs")
    assert git(repo, "rev-parse", "HEAD^2") == git(repo, "rev-parse", "docs")
    assert premerge._passed(repo)
