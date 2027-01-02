"""A merge refused for links the branch left stale names one command that renews exactly those,
each with the tests and the model check a single renewal has."""

from __future__ import annotations

import re
import shlex
from pathlib import Path

import pytest
from merge_helpers import commit, git, project, write

from iaso import cli, links
from iaso.api import open_core
from iaso.boundary.premerge import check
from iaso.contracts import Target
from iaso.understand import repin
from iaso.understand.repin import Meaning

pytestmark = pytest.mark.sr("SR-306")

HELP = "def double(a):\n    return a * 2\n"


class Judge:
    """Says a change kept the meaning unless the new text carries ``CHANGED``."""

    def __init__(self) -> None:
        self.asked: list[str] = []

    def same_meaning(self, **shown) -> Meaning:
        self.asked.append(shown["link_id"])
        return Meaning("CHANGED" not in shown["after"], "read", 0.9)


@pytest.fixture
def judge(monkeypatch) -> Judge:
    it = Judge()
    monkeypatch.setattr(repin, "open_judge", lambda core: it)
    monkeypatch.setattr(repin, "open_decider_tier", lambda core: None)
    monkeypatch.setattr(repin, "open_diagnoser", lambda core: None)
    return it


@pytest.fixture
def pair(repo: Path, tmp_path: Path) -> tuple[Path, Path]:
    """main and the work copy of feat: SR-002 has two linked files, and its link to old.py was
    stale on main before feat left it."""
    project(repo)
    write(repo, "src/pkg/help.py", HELP)
    write(repo, "src/pkg/old.py", HELP)
    write(repo, "tests/test_help.py", "from pkg.help import double\nfrom pkg.old import double as "
          "old\n\n\ndef test_double():\n    assert double(2) == old(2) == 4\n")
    core = open_core(repo)
    core.add_link("SR-002", "implemented_by", Target(path="src/pkg/help.py"))
    core.add_link("SR-002", "implemented_by", Target(path="src/pkg/old.py"))
    commit(repo, "setup")
    write(repo, "src/pkg/old.py", "# moved on main\n" + HELP)
    commit(repo, "main leaves a link stale")
    copy = tmp_path / "feat"
    git(repo, "worktree", "add", "-q", "-b", "feat", str(copy))
    for name in ("mod", "help", "old"):
        path = copy / "src" / "pkg" / f"{name}.py"
        path.write_text(path.read_text("utf-8") + "\n\nEXTRA = 1\n", "utf-8")
    return repo, copy


def _merge(repo: Path):
    git(repo, "merge", "-q", "--no-ff", "--no-commit", "--no-verify", "feat")
    return check(open_core(repo))


def _stale(root: Path) -> set[str]:
    return {s.link.id for s in open_core(root).link_states() if s.state == "stale"}


def _full(copy: Path, capsys) -> str:
    assert cli.main(["tests", "run", "--full", "--root", str(copy)]) == 0
    return capsys.readouterr().out


def test_an_agent_gets_from_the_refusal_to_the_merge_by_what_it_says(pair, judge, capsys,
                                                                     monkeypatch) -> None:
    repo, copy = pair
    commit(copy, "edit\n\nSR: SR-001")
    ran = _full(copy, capsys)
    assert "iaso repin" not in "\n".join(_merge(repo).lines)    # the owner's own terminal
    git(repo, "merge", "--abort")
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "s1")
    refused = _merge(repo)
    said = "\n".join(refused.lines)
    assert refused.exit and [r.split()[0] for r in refused.stale_links] == ["SR-001#1", "SR-002#1"]
    assert "in the work copy of the branch" in said and "commit there" in said
    renew, undo = re.findall(r"`([^`]+)`", said)
    assert f"`{renew}`" in ran.splitlines()[-1]   # the full run said it before the merge did

    git(repo, *shlex.split(undo)[1:])
    ran_again, real = [], links.default_runner
    monkeypatch.setattr(links, "default_runner", lambda core: lambda paths: (
        ran_again.append(real(core)(paths)[1]) or (True, ran_again[-1])))
    assert cli.main([*shlex.split(renew)[1:], "--root", str(copy)]) == 0
    assert ran_again == ["passed earlier on this code"] * 2
    assert judge.asked == ["SR-001#1", "SR-002#1"]
    commit(copy, "links renewed")
    assert not _merge(repo).stale_links
    assert _stale(copy) == {"SR-002#2"}     # stale before the branch: not its to renew
    assert "iaso repin --branch" not in _full(copy, capsys)


def test_a_link_whose_meaning_changed_is_still_refused(pair, judge, capsys) -> None:
    repo, copy = pair
    write(copy, "src/pkg/help.py", HELP + "\n\nCHANGED = 1\n")
    commit(copy, "edit\n\nSR: SR-001")
    assert cli.main(["repin", "--branch", "--root", str(copy)]) == 1
    said = capsys.readouterr()
    assert "refused to repin SR-002#1" in said.err and "repinned SR-001#1" in said.out
    commit(copy, "links renewed")
    refused = _merge(repo)
    assert refused.exit and [r.split()[0] for r in refused.stale_links] == ["SR-002#1"]


def test_a_failing_test_refuses_only_the_links_it_covers(pair, judge, capsys) -> None:
    _, copy = pair
    write(copy, "src/pkg/help.py", HELP.replace("* 2", "* 3"))
    assert cli.main(["repin", "--branch", "--root", str(copy)]) == 1
    assert "SR-002#1: its linked tests do not pass" in capsys.readouterr().err
    assert judge.asked == ["SR-001#1"] and _stale(copy) == {"SR-002#1", "SR-002#2"}


def test_nothing_is_renewed_when_the_branch_s_start_cannot_be_read(pair, judge, monkeypatch,
                                                                   capsys) -> None:
    _, copy = pair
    monkeypatch.setattr("iaso.stale.stale_at", lambda root, base, rows: None)
    before = _stale(copy)
    assert cli.main(["repin", "--branch", "--root", str(copy)]) == 1
    assert "cannot read the records" in capsys.readouterr().err
    assert _stale(copy) == before and not judge.asked


def test_a_link_stale_only_with_main_s_newer_commits_is_renewed_once_main_is_in(
        pair, judge, capsys, monkeypatch) -> None:
    repo, copy = pair
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "s1")
    git(copy, "checkout", "-q", ".")
    open_core(copy).add_link("SR-001", "implemented_by", Target(path="src/pkg/help.py"))
    commit(copy, "SR-001 also rests on help.py\n\nSR: SR-001")
    write(repo, "src/pkg/help.py", HELP + "\n\nMOVED = 1\n")
    links.repin(open_core(repo), "SR-002#1")
    commit(repo, "main moves on")
    refused = _merge(repo)
    assert [r.split()[0] for r in refused.stale_links] == ["SR-001#3"]
    assert "merge main into the branch first, then run it again" in "\n".join(refused.lines)
    assert "iaso: what holds it: " in refused.lines[-2] and "SR-001#3" in refused.lines[-2]
    git(repo, "merge", "--abort")
    renew = ["repin", "--branch", "--root", str(copy)]
    assert cli.main(renew) == 0 and "nothing to repin" in capsys.readouterr().out
    git(copy, "merge", "-q", "--no-verify", "--no-edit", "main")
    assert cli.main(renew) == 0 and judge.asked == ["SR-001#3"]
    capsys.readouterr()
    assert cli.main(renew) == 0     # a second look says why the merge check still refuses
    assert capsys.readouterr().out.splitlines()[-1] == (
        "iaso: links were renewed in .iaso/requirements/SR-001.md and that is not committed yet; "
        "the merge check reads what is committed, so commit it")
    commit(copy, "links renewed")
    assert not _merge(repo).stale_links


def test_a_merge_older_than_its_branch_says_so_before_the_links(pair, judge, capsys,
                                                                monkeypatch) -> None:
    """Links renewed while the merge is open: it still sees the old ones, and says the one step
    that ends it, not the command that would find nothing."""
    repo, copy = pair
    commit(copy, "edit\n\nSR: SR-001")
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "s1")
    _full(copy, capsys)
    _merge(repo)
    assert cli.main(["repin", "--branch", "--root", str(copy)]) == 0
    commit(copy, "links renewed")
    said = "\n".join(check(open_core(repo)).lines)
    assert "SR-001#1" in said and re.findall(r"git merge --abort|iaso repin --branch", said) == [
        "git merge --abort"]
    git(repo, "merge", "--abort")
    assert not _merge(repo).stale_links
