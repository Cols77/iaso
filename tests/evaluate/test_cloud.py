"""The evaluator on the owner's cloud machine: real git and a real shell stand in for the machine
(``ssh`` runs the command here, in another home), only the evaluator's own session is a double."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest
from fakecommand import write_command
from logs.gitrepo import commit_all, run_git

from iaso import approvals, cli, log, ownerstore, workcopy
from iaso.api import open_core
from iaso.boundary import premerge
from iaso.capture import proof
from iaso.evaluate import cloud

SR = ("---\nid: {id}\ntitle: One\nstatement: s\nexamples:\n"
      "  - {{id: EX-1, given: g, when: w, then: t}}\n---\n")
SSH = '#!/bin/sh\nfor last; do :; done\nHOME="{home}" exec sh -c "$last"\n'
# the installed iaso: the wheel is checked, the evaluator's session is what the test says
UVX = '''#!{python}
import json, os, pathlib, sys
sys.path.insert(0, {src!r})
assert sys.argv[1] == "--from" and pathlib.Path(sys.argv[2]).read_bytes() == b"installed wheel"
from iaso import cli
from iaso.evaluate import proofcheck
said = json.loads(pathlib.Path({said!r}).read_text())
def evaluate(root, name, subject, **kw):
    pathlib.Path({seen!r}).write_text(json.dumps([subject, (root / "code.txt").read_text(), kw]))
    return proofcheck.Verdict(name, said[0], said[1], pathlib.Path())
proofcheck.evaluate = evaluate
sys.exit(cli.main(sys.argv[4:]))
'''


@pytest.fixture
def machine(repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The machine's home, with a clone of the project; the owner has named it."""
    monkeypatch.setattr(log, "OWNER_HOOK", False)
    (repo / ".iaso/requirements/SR-001.md").write_text(SR.format(id="SR-001"), encoding="utf-8")
    (repo / "code.txt").write_text("one\n", encoding="utf-8")
    proof.set_plan(open_core(repo), "SR-001", "run it", "command", evaluator=True)
    wheel = tmp_path / "plugin/vendor/iaso-1.0-py3-none-any.whl"
    wheel.parent.mkdir(parents=True)
    wheel.write_bytes(b"installed wheel")
    monkeypatch.setenv("CLAUDE_PLUGIN_ROOT", str(tmp_path / "plugin"))
    commit_all(repo, "start")
    home, bin_ = tmp_path / "far", tmp_path / "bin"
    bin_.mkdir()
    home.mkdir()
    run_git(tmp_path, "clone", "-q", str(repo), str(home / "clone"))
    (tmp_path / "said.json").write_text('["verified", "saw it work"]', encoding="utf-8")
    for name, text in (("ssh", SSH.format(home=home)), ("uvx", UVX.format(
            python=sys.executable, src=str(Path(log.__file__).parents[1]),
            said=str(tmp_path / "said.json"), seen=str(tmp_path / "seen.json")))):
        (bin_ / name).write_text(text, encoding="utf-8")
        (bin_ / name).chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setattr(approvals, "require_owner", lambda *a: None)
    cloud.set_runner(repo, "far:~/clone")
    return home


@pytest.fixture
def copy(repo: Path, machine: Path) -> Path:
    made = workcopy.make(repo, "fix", "x", {"session": "s"}, free_gb=100)
    (made / "code.txt").write_text("two\n", encoding="utf-8")
    run_git(made, "commit", "-q", "--no-verify", "-am", "the work")
    return made


def iaso(root: Path, *args: str) -> int:
    return cli.main([*args, "--root", str(root)])


def sent(copy: Path, machine: Path) -> Path:
    """Start it and wait for the machine to be done; its folder for the run."""
    if sys.platform == "win32":
        pytest.skip("the far machine is always Linux; here this computer's own sh, nohup and ps "
                    "play it, and Windows has none")
    assert iaso(copy, "evaluate", "proof", "SR-001", "--cloud") == 0
    [folder] = (machine / ".iaso-cloud").iterdir()
    for _ in range(300):
        if (folder / "done").exists():
            return folder
        time.sleep(0.1)
    raise AssertionError((folder / "log").read_text("utf-8"))


def verdicts(root: Path) -> list[str]:
    return [e.kind for e in open_core(root).events() if e.kind.startswith("proof-")]


@pytest.mark.sr("SR-705")
@pytest.mark.parametrize("said", ["verified", "not verified", "could not check"])
def test_iaso_fetches_the_answer_and_saves_it_itself(
        copy: Path, machine: Path, tmp_path: Path, capsys, said: str) -> None:
    (tmp_path / "said.json").write_text(json.dumps([said, "what it saw"]), encoding="utf-8")
    before = run_git(copy, "rev-parse", "HEAD").stdout.strip()
    folder = sent(copy, machine)
    assert not (folder / "tree").exists()
    subject, code, _ = json.loads((tmp_path / "seen.json").read_text("utf-8"))
    assert "SR-001" in subject and code == "two\n"      # the commit that was sent
    assert iaso(copy, "evaluate", "fetch") == (0 if said == "verified" else 1)
    assert "what it saw" in capsys.readouterr().out
    kind = {"could not check": "proof-unchecked"}.get(said, "proof-" + said.replace(" ", "-"))
    assert verdicts(copy) == [kind]
    [name] = [n for n in run_git(copy, "diff", "--name-only", before, "HEAD").stdout.split()
              if not n.endswith(".sig")]
    assert name.split("/")[2] == kind                    # committed by iaso, nobody asked
    assert premerge.owner_holds(copy, before) == []     # with its receipt: no merge asks for more
    assert proof.confirmed(open_core(copy), "SR-001") is (said == "verified")
    assert iaso(copy, "evaluate", "fetch") == 1 and verdicts(copy) == [kind]      # once


@pytest.mark.sr("SR-705")
def test_a_branch_of_iaso_itself_is_checked_by_its_own_version(
        copy: Path, machine: Path, capsys, monkeypatch: pytest.MonkeyPatch) -> None:
    """report-24015f1e: main's iaso was sent, so a branch that changes iaso was never tried."""
    from iaso import selfdebug

    monkeypatch.setattr(selfdebug, "_known", lambda: [copy])
    (copy / "pyproject.toml").write_text('[project]\nname = "iaso"\n', encoding="utf-8")
    own = copy / "src/iaso"
    own.mkdir(parents=True)
    (own / "__init__.py").write_text("", encoding="utf-8")
    (own / "__main__.py").write_text(
        "import json, sys\nfrom pathlib import Path\n"
        "job = json.loads(Path(sys.argv[3]).read_text())\n"
        "Path(sys.argv[4]).write_text(json.dumps({**job, 'verdicts': [{'name': e['name'],\n"
        "    'verdict': 'verified', 'summary': 'the branch checked it', 'checked': '',\n"
        "    'limit': False, 'check': '', 'expect': '', 'failure': ''}\n"
        "    for e in job['evaluations']]}))\n", encoding="utf-8")
    python = machine / ".local/bin/python"      # stands in for the one uv sync makes there
    python.parent.mkdir(parents=True)
    python.write_text(f'#!/bin/sh\nPYTHONPATH="$PWD/src" exec {sys.executable} "$@"\n',
                      encoding="utf-8")
    python.chmod(0o755)
    commit_all(copy, "iaso itself")
    folder = sent(copy, machine)
    assert not list(folder.glob("*.whl"))
    assert iaso(copy, "evaluate", "fetch") == 0
    assert "the branch checked it" in capsys.readouterr().out


@pytest.mark.sr("SR-705")
def test_a_branch_that_lacks_main_is_not_sent(
        repo: Path, copy: Path, machine: Path, capsys) -> None:
    (repo / "code.txt").write_text("main moved\n", encoding="utf-8")
    commit_all(repo, "main moves on")
    assert iaso(copy, "evaluate", "proof", "SR-001", "--cloud") == 2
    assert "merge main into it" in capsys.readouterr().out
    assert not (machine / ".iaso-cloud").exists()


@pytest.mark.sr("SR-705")
def test_a_version_already_pushed_is_not_sent_with_the_whole_history(
        copy: Path, machine: Path) -> None:
    """2026-12-30: main's own tip sent 344 MB, longer than the start may take."""
    run_git(copy, "update-ref", "refs/remotes/origin/main", "HEAD")
    folder = sent(copy, machine)
    parent = run_git(copy, "rev-parse", "HEAD^").stdout.strip()
    assert parent in run_git(copy, "bundle", "verify", str(folder / "code.bundle")).stdout
    assert iaso(copy, "evaluate", "fetch") == 0


@pytest.mark.sr("SR-705")
def test_an_answer_still_being_worked_on_is_waited_for(copy: Path, machine: Path, capsys) -> None:
    folder = sent(copy, machine)
    (folder / "done").unlink()
    with subprocess.Popen(["sh", "-c", "read x", str(folder / "run.sh")],
                          stdin=subprocess.PIPE) as at_work:
        (folder / "pid").write_text(str(at_work.pid), encoding="utf-8")
        assert iaso(copy, "evaluate", "fetch") == 3
        assert "still at work" in capsys.readouterr().out and verdicts(copy) == []
        (folder / "done").touch()
        assert iaso(copy, "evaluate", "fetch") == 0
        at_work.communicate(b"\n")


@pytest.mark.sr("SR-705")
def test_a_machine_that_went_off_meanwhile_is_not_waited_for(
        copy: Path, machine: Path, capsys) -> None:
    folder = sent(copy, machine)
    (folder / "done").unlink()
    (folder / "result.json").unlink()
    assert iaso(copy, "evaluate", "fetch") == 1
    assert "went off" in capsys.readouterr().out and verdicts(copy) == []


@pytest.mark.sr("SR-705")
@pytest.mark.parametrize("starts", [True, False])
def test_a_google_cloud_machine_that_is_off_is_switched_on(
        repo: Path, copy: Path, machine: Path, tmp_path: Path, monkeypatch, capsys,
        starts: bool) -> None:
    """It refuses the first login, as a machine just switched on does."""
    said = tmp_path / "gcloud.txt"
    write_command(tmp_path / "bin", "gcloud", f"""import os, pathlib, sys
with open({str(said)!r}, "a") as out:
    print(*sys.argv[2:9], file=out)
on, up = (pathlib.Path({str(tmp_path)!r}, n) for n in ("on", "up"))
if sys.argv[2] == "instances":
    sys.exit(on.touch() if {starts} else "no such machine")
if not on.exists():
    sys.exit(255)
if not up.exists():
    up.touch()
    sys.exit(255)
assert '"' not in sys.argv[-1]      # a .cmd ends the argument there
os.environ["HOME"] = {str(machine)!r}
os.execvp("sh", ["sh", "-c", sys.argv[-1]])
""")
    monkeypatch.setattr(cloud, "UP_WAIT_S", 0.0)
    cloud.set_runner(repo, "gcloud:far-one/zone-1/project-2:~/clone")
    if not starts:
        assert iaso(copy, "evaluate", "proof", "SR-001", "--cloud") == 2
        assert "no such machine" in capsys.readouterr().out
        return
    sent(copy, machine)
    assert iaso(copy, "evaluate", "fetch") == 0 and verdicts(copy) == ["proof-verified"]
    assert said.read_text("utf-8").splitlines()[0] == \
        "instances start far-one --project project-2 --zone zone-1"


@pytest.mark.sr("SR-705")
@pytest.mark.parametrize("change", ["code", "a record", "iaso's title", "another branch",
                                    "a saved result taken out"])
def test_an_answer_for_another_version_is_not_saved(
        copy: Path, machine: Path, capsys, change: str) -> None:
    from iaso.capture.proof import record_verdict

    record_verdict(open_core(copy), "SR-001", "could not check", "", "")
    assert log.commit_written(copy) == []
    [earlier] = run_git(copy, "diff", "--name-only", "HEAD~1", "HEAD").stdout.split()
    sent(copy, machine)
    if change == "another branch":
        run_git(copy, "switch", "-q", "-c", "other")
    elif change == "a saved result taken out":
        run_git(copy, "rm", "-q", "--sparse", earlier)
        run_git(copy, "commit", "-q", "--no-verify", "-m", "without it")
    else:
        path = copy / (".iaso/requirements/SR-002.md" if change == "a record" else "code.txt")
        path.write_text(SR.format(id="SR-002"), encoding="utf-8")
        run_git(copy, "add", "-A", "--sparse")
        run_git(copy, "commit", "-q", "--no-verify", "-m",
                log.RECORDS_SUBJECT if change == "iaso's title" else "more")
    assert iaso(copy, "evaluate", "fetch") == 1
    assert "changed since" in capsys.readouterr().out
    assert set(verdicts(copy)) <= {"proof-unchecked"}


@pytest.mark.sr("SR-705")
def test_a_requirement_reworded_meanwhile_is_not_verified(copy: Path, machine: Path) -> None:
    sent(copy, machine)
    path = copy / ".iaso/requirements/SR-001.md"
    path.write_text(path.read_text("utf-8").replace("statement: s", "statement: more"), "utf-8")
    assert iaso(copy, "evaluate", "fetch") == 1
    assert verdicts(copy) == ["proof-unchecked"]


@pytest.mark.sr("SR-705")
@pytest.mark.parametrize("wrong", ["run", "commit", "name", "twice", "verdict", "not json"])
def test_an_answer_to_anything_else_is_not_saved(
        copy: Path, machine: Path, capsys, wrong: str) -> None:
    folder = sent(copy, machine)
    data = json.loads((folder / "result.json").read_text("utf-8"))
    if wrong in ("run", "commit"):
        data[wrong] = "0" * 40
    elif wrong == "twice":
        data["verdicts"] *= 2
    elif wrong in ("name", "verdict"):
        data["verdicts"][0][wrong] = "SR-002"
    (folder / "result.json").write_text("{" if wrong == "not json" else json.dumps(data), "utf-8")
    assert iaso(copy, "evaluate", "fetch") == 1
    assert "nothing saved" in capsys.readouterr().out and verdicts(copy) == []


@pytest.mark.sr("SR-705")
def test_a_verdict_changed_after_iaso_saved_it_counts_for_nothing(
        copy: Path, machine: Path, tmp_path: Path) -> None:
    (tmp_path / "said.json").write_text('["not verified", "it broke"]', encoding="utf-8")
    sent(copy, machine)
    assert iaso(copy, "evaluate", "fetch") == 1
    [entry] = [e for e in open_core(copy).events() if e.kind == "proof-not-verified"]
    forged = {"v": 1, "kind": "proof-verified", "at": entry.at, "marker": entry.marker,
              "payload": dict(entry.payload), "prev": entry.prev}
    forged["digest"] = log.entry_digest(forged)
    assert ownerstore.recorded(copy, entry) and not ownerstore.recorded(copy, forged)


@pytest.mark.sr("SR-705")
def test_a_damaged_download_cache_there_does_not_stop_the_check(
        copy: Path, machine: Path) -> None:
    """report-f8d889be: every run failed at setup until someone emptied the cache by hand."""
    (copy / "uv.lock").write_text("version = 1\n", encoding="utf-8")
    run_git(copy, "add", "uv.lock")
    run_git(copy, "commit", "-q", "--no-verify", "-m", "lock")
    uv = machine / ".local/bin/uv"
    uv.parent.mkdir(parents=True)
    uv.write_text('#!/bin/sh\necho "$UV_NO_CACHE" >> ~/tried\n[ -n "$UV_NO_CACHE" ]\n',
                  encoding="utf-8")
    uv.chmod(0o755)
    folder = sent(copy, machine)
    assert (machine / "tried").read_text(encoding="utf-8") == "\n1\n"
    assert (folder / "result.json").exists()


def test_no_answer_is_said_with_the_machines_own_words(copy: Path, machine: Path, capsys) -> None:
    folder = sent(copy, machine)
    (folder / "result.json").unlink()
    (folder / "log").write_text("no space left there\n", encoding="utf-8")
    assert iaso(copy, "evaluate", "fetch") == 1
    assert "no space left there" in capsys.readouterr().out and verdicts(copy) == []


@pytest.mark.sr("SR-705")
def test_only_the_machine_the_owner_named_is_used(
        repo: Path, copy: Path, machine: Path, monkeypatch, capsys) -> None:
    sent(copy, machine)
    cloud.set_runner(repo, "elsewhere:~/clone")
    assert iaso(copy, "evaluate", "fetch") == 1
    assert "another cloud machine" in capsys.readouterr().out and verdicts(copy) == []
    monkeypatch.undo()
    monkeypatch.setattr(approvals, "owner_terminal_answer", lambda *_: None)
    assert iaso(repo, "config", "runner", "mine:~/clone") != 0      # an agent's shell
    assert cloud.runner(repo) == "elsewhere:~/clone"
    with pytest.raises(ValueError):
        cloud.set_runner(repo, "-oProxyCommand=x:y")


@pytest.mark.sr("SR-705")
def test_nothing_starts_without_a_machine_or_on_uncommitted_work(
        repo: Path, copy: Path, machine: Path, capsys) -> None:
    (copy / "code.txt").write_text("three\n", encoding="utf-8")
    assert iaso(copy, "evaluate", "proof", "SR-001", "--cloud") == 2
    assert "uncommitted" in capsys.readouterr().out
    cloud._store(repo).joinpath("runner.json").unlink()
    assert iaso(copy, "evaluate", "proof", "SR-001", "--cloud") == 2
    assert "in their own terminal" in capsys.readouterr().out
    assert not (machine / ".iaso-cloud").exists()


@pytest.mark.sr("SR-705")
def test_a_verified_verdict_opens_no_other_guard(
        copy: Path, machine: Path, monkeypatch, tmp_path: Path) -> None:
    """With the verdict fetched: a waiting question still refuses the edit, code with no record
    is still seen, the requirement still waits for the judge, an approval in the owner's name
    still holds the merge, and new words need a new proof."""
    from iaso.boundary import premerge
    from iaso.claims import claims_check
    from iaso.contracts import Target
    from iaso.hosts.claude_code import pretool
    from iaso.understand import gate

    open_core(copy).add_link("SR-001", "implemented_by", Target(path="code.txt"))
    commit_all(copy, "linked")
    before = run_git(copy, "rev-parse", "HEAD").stdout.strip()
    sent(copy, machine)
    gate.close(copy, "s", "sha256:" + "ab" * 32, "Which one?")
    assert iaso(copy, "evaluate", "fetch") == 0
    assert proof.confirmed(open_core(copy), "SR-001")
    monkeypatch.chdir(copy)
    out = pretool.decide(copy, "s", "Bash", {"command": "sed -i s/a/b/ code.txt"})
    assert out["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert open_core(copy).status(["SR-001"])["SR-001"].confirmation != "confirmed"

    (copy / "code.txt").write_text("two\nand more\n", encoding="utf-8")
    assert [s.state for s in open_core(copy).link_states()] == ["stale"]
    entry = open_core(copy).log_append("events", "approval", {
        "by": "owner", "session": "s", "prompt_digest": "sha256:" + "a" * 64,
        "records": approvals.approval_items(open_core(copy), ["SR-001"])})
    run_git(copy, "add", "-A", "--sparse")
    run_git(copy, "commit", "-q", "--no-verify", "-m", "no requirement named")
    assert claims_check(copy, f"{before}..HEAD")["unclaimed_commits"]
    held = "\n".join(str(line) for line in premerge.owner_holds(copy, before))
    assert entry.name.split("/")[1] in held and "proof-verified" not in held

    path = copy / ".iaso/requirements/SR-001.md"
    path.write_text(path.read_text("utf-8").replace("statement: s", "statement: more"), "utf-8")
    assert not proof.confirmed(open_core(copy), "SR-001")
    assert [r["id"] for r in proof.unconfirmed_proofs(open_core(copy), ["SR-001"])] == ["SR-001"]
