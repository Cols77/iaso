"""What holds a push: work its landing's check did not let through, less the backlog the owner
took once (owner, 2026-12-23: accept the past, strict from now)."""

from __future__ import annotations

import json
import sys
from datetime import UTC, datetime
from pathlib import Path

import pytest
from hosts.hosts_helpers import REAL_TERMINAL_CHECK
from merge_helpers import commit, git, write
from test_prepush import _question_on

from iaso import approvals, cli, levels, log
from iaso.api import open_core
from iaso.boundary import backlog, landing, premerge
from iaso.boundary.landed import landed
from iaso.boundary.prepush import ZERO, hook_bases
from iaso.boundary.report import merge_report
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
    code = cli.main(["merge-check", "--hook", "pre-push", "--no-run", "--root", str(repo)])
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


def _held_past(repo: Path) -> tuple[str, str]:
    """Two landings no check covered, and a question on the first: ``(base, main now)``."""
    base = _head(repo)
    for n, title in ((1, "First"), (2, "Second")):
        _branch(repo, n, title)
        git(repo, "merge", "-q", "--no-verify", "--no-ff", "-m", f"land {n}", f"feat-{n}")
    _question_on(repo, "SR-001")
    at = _head(repo)
    _ask(repo, at=_filed(repo, at))
    return base, at


def _filed(repo: Path, commit: str, seconds: int = 0) -> str:
    """The filing time ``seconds`` after ``commit``, as a question carries it."""
    made = int(git(repo, "show", "-s", "--format=%ct", commit))
    return datetime.fromtimestamp(made + seconds, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _ask(repo: Path, **changes: str) -> None:
    """The question on SR-001 with ``changes``, an empty one taken out."""
    path = repo / ".iaso" / "session" / "s1" / "judge_questions.json"
    asked = {**json.loads(path.read_text(encoding="utf-8"))[0], **changes}
    path.write_text(json.dumps([{k: v for k, v in asked.items() if v}]), encoding="utf-8")


def test_the_backlog_the_owner_took_lets_the_past_through_until_it_changes(
        repo: Path, monkeypatch, capsys) -> None:
    base, at = _held_past(repo)
    assert _push(repo, base, monkeypatch, capsys)[0] == 5
    assert cli.main(["merge-check", "--take-backlog", at, base, "--root", str(repo)]) == 0
    assert 'question waiting for you: "Is it new?"' in capsys.readouterr().out   # before the y/N
    listed = backlog.taken(open_core(repo))
    assert listed["at"] == at and listed["proofs"] == ["SR-001", "SR-002"]
    assert len(listed["questions"]) == 1 and "new" not in str(listed["questions"])
    capsys.readouterr()

    code, said = _push(repo, base, monkeypatch, capsys)
    assert code == 0, said
    assert at[:9] in said and '"First"' in said and '"Second"' in said and "1 question" in said

    # work landed later without a check holds: a new requirement, and a reworded listed one
    _branch(repo, 3, "Third")
    git(repo, "merge", "-q", "--no-verify", "--no-ff", "-m", "land 3", "feat-3")
    git(repo, "checkout", "-q", "-b", "reword")
    write(repo, ".iaso/requirements/SR-002.md", _sr(2, "Second", "does it otherwise"))
    commit(repo, "reword\n\nSR: SR-002")
    git(repo, "checkout", "-q", "main")
    git(repo, "merge", "-q", "--no-verify", "--no-ff", "-m", "land reword", "reword")
    code, said = _push(repo, base, monkeypatch, capsys)
    held, let = said.split("the backlog you let through")
    assert code == 5 and '"Third"' in held and '"Second"' in held and '"First"' not in held
    assert '"First"' in let and '"Second"' not in let

    # taken once: it never grows
    assert cli.main(["merge-check", "--take-backlog", _head(repo), base,
                     "--root", str(repo)]) == 1


@pytest.mark.parametrize("filed", ["later", "unknown"])
def test_a_question_not_known_to_be_asked_by_then_is_left_out(
        repo: Path, monkeypatch, capsys, filed: str) -> None:
    base, at = _held_past(repo)
    _ask(repo, at=_filed(repo, at, 60) if filed == "later" else "")
    assert cli.main(["merge-check", "--take-backlog", at, base, "--root", str(repo)]) == 0
    assert "Is it new?" not in capsys.readouterr().out
    listed = backlog.taken(open_core(repo))
    assert listed["questions"] == [] and listed["proofs"] == ["SR-001", "SR-002"]
    assert _push(repo, base, monkeypatch, capsys)[0] == 4   # the question still holds


def test_a_set_let_through_holds_again_on_its_changed_and_added_records_only(
        repo: Path, monkeypatch) -> None:
    base = _head(repo)
    git(repo, "checkout", "-q", "-b", "set")
    write(repo, ".iaso/intents/INT-002.md", "---\nid: INT-002\ntitle: Big one\nquote: q\n"
          "readback: r\nmode: escalated\nmembers: [SR-001, SR-002]\n---\n")
    for n, title in ((1, "First"), (2, "Second")):
        write(repo, f".iaso/requirements/SR-00{n}.md", _sr(n, title))
    commit(repo, "set\n\nSR: SR-001")
    git(repo, "checkout", "-q", "main")
    git(repo, "merge", "-q", "--no-verify", "--no-ff", "-m", "land set", "set")

    def waiting() -> list[list[str]]:
        report = merge_report(open_core(repo), base, run_full=False, hook=True)
        assert bool(report.unapproved_sets) != bool(report.backlog.get("sets"))
        return [sorted(set(r["waiting"]) - {"INT-002"}) for r in report.unapproved_sets]

    assert waiting() == [["SR-001", "SR-002"]]
    assert cli.main(["merge-check", "--take-backlog", "HEAD", base, "--root", str(repo)]) == 0
    assert waiting() == []
    write(repo, ".iaso/requirements/SR-002.md", _sr(2, "Second", "does it otherwise"))
    write(repo, ".iaso/requirements/SR-003.md", _sr(3, "Third").replace(
        "title:", "links:\n- {kind: derives_from, to: INT-002}\ntitle:"))
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "--no-verify", "-m", "change the set\n\nSR: SR-002")
    assert waiting() == [["SR-002", "SR-003"]]


def test_only_the_owner_takes_the_backlog(repo: Path, monkeypatch, capsys) -> None:
    base, at = _held_past(repo)
    monkeypatch.setattr(approvals, "owner_terminal_answer", REAL_TERMINAL_CHECK)
    assert cli.main(["merge-check", "--take-backlog", at, base, "--root", str(repo)]) == 3
    # an entry written by hand, in the owner's name, lets nothing through, even once iaso has
    # committed it on main
    monkeypatch.setattr(log, "OWNER_HOOK", False)
    core = open_core(repo)
    core.log_append("events", "config", {"by": "owner", backlog.KEY: {
        "at": at, "proofs": ["SR-001", "SR-002"], "sets": [], "questions": []}})
    log.commit_written()
    assert git(repo, "log", "-1", "--format=%s").strip() == log.RECORDS_SUBJECT
    assert backlog.taken(open_core(repo)) is None
    assert _push(repo, base, monkeypatch, capsys)[0] != 0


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
