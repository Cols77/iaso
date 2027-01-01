"""SR-721: a verdict of iaso's own that a computer the owner registered has signed counts here, and
no attempt to pass one off does. The other computer is another home directory."""

from __future__ import annotations

import base64
import getpass
import json
import shutil
import socket
from pathlib import Path

import pytest
import test_proof_origin
from merge_helpers import commit, git, repin_all, write
from test_proof_origin import _owes, _proof_payload, _script_writes

from iaso import approvals, guard, log, ownerstore, signing
from iaso.api import open_core
from iaso.boundary import premerge
from iaso.capture import proof
from iaso.understand import testchange

pytestmark = [pytest.mark.sr("SR-721"),
              pytest.mark.skipif(not shutil.which("ssh-keygen"), reason="needs ssh-keygen")]
owed = test_proof_origin.owed


@pytest.fixture(autouse=True)
def own_process(monkeypatch: pytest.MonkeyPatch) -> None:
    """A command the owner confirmed marks its whole process as theirs; here the tests share one."""
    monkeypatch.setattr(log, "OWNER_HOOK", False)


@pytest.fixture
def other(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """``other()``: work on the other computer until the test calls ``other.back()``."""
    here = Path.home()

    class Other:
        home = tmp_path / "laptop"

        def __call__(self) -> None:
            self.home.mkdir(exist_ok=True)
            monkeypatch.setenv("HOME", str(self.home))

        def back(self) -> None:
            monkeypatch.setenv("HOME", str(here))

        def key(self) -> str:
            self()
            key = signing.own_key()
            self.back()
            return key

    return Other()


def _signed(repo: Path, other, kind: str = proof.VERIFIED, payload: dict | None = None) -> str:
    """A verdict the other computer wrote and signed, here with no receipt; its path."""
    path = _script_writes(repo, kind, payload or _proof_payload(repo, kind))
    other()
    signing.sign(repo, path.removeprefix(".iaso/log/"), json.loads((repo / path).read_text()))
    other.back()
    _commit(repo)
    return path


def _commit(repo: Path) -> None:
    git(repo, "add", "-A", "-f")
    git(repo, "commit", "-q", "--no-verify", "--allow-empty", "-m", "signed\n\nSR: SR-001")


def _register(other, name: str = "laptop") -> None:
    assert signing.run("computers", ["add", name, *other.key().split()]) == 0


def _holds(repo: Path) -> list[str]:
    main = git(repo, "rev-parse", "main").strip()
    found = premerge.owner_holds(repo, main)
    assert premerge.owner_holds(repo, main, starts=[main], copy=False) == found      # a push
    return found


def test_it_counts_from_a_registered_computer_and_not_before_or_after(owed: Path, other) -> None:
    path = _signed(owed, other)
    assert log.verify_chain(open_core(owed).paths, "events") == []       # the log takes the file
    [line] = _holds(owed)
    mark = signing.fingerprint(base64.b64decode(other.key().split()[1]))
    assert _owes(owed) == ["SR-001"] and path in line and mark in line
    _register(other)
    assert _owes(owed) == [] and _holds(owed) == []
    assert signing.run("computers", ["remove", "laptop"]) == 0
    assert _owes(owed) == ["SR-001"] and len(_holds(owed)) == 1
    git(owed, "update-ref", "refs/remotes/origin/main", "HEAD")      # what has landed still counts
    assert _owes(owed) == []


@pytest.mark.parametrize("kind", ["intent-closed", testchange.VERDICT_KIND])
def test_a_close_and_a_reading_of_a_test_change_count_too(owed: Path, other, kind: str) -> None:
    payload = {"key": ["t", "a", "b"], "subject": "t", "verdict": "real", "probability": 0.99,
               "final": True, "head": git(owed, "rev-parse", "HEAD").strip(), "intent": "INT-001"}
    _signed(owed, other, kind, payload)
    [entry] = [e for e in open_core(owed).events() if e.kind == kind]
    assert not ownerstore.holds(owed, entry)
    _register(other)
    assert ownerstore.holds(owed, entry)


def test_a_changed_word_or_another_entrys_signature_counts_for_nothing(owed: Path, other) -> None:
    path = owed / _signed(owed, other)
    _register(other)
    entry = json.loads(path.read_text())
    entry["payload"]["where"] = "elsewhere.txt"
    entry["digest"] = log.entry_digest(entry)
    path.write_text(json.dumps(entry) + "\n")       # its signature, made for other words, stays
    _commit(owed)
    assert _owes(owed) == ["SR-001"] and len(_holds(owed)) == 1


def test_a_real_one_carried_into_another_project_counts_for_nothing(
        owed: Path, other, monkeypatch: pytest.MonkeyPatch) -> None:
    _signed(owed, other)
    _register(other)
    assert _owes(owed) == []
    monkeypatch.setattr(signing, "_project", lambda root: "0" * 40)
    assert _owes(owed) == ["SR-001"]


def test_a_key_of_the_scripts_own_counts_for_nothing(owed: Path, other) -> None:
    _register(other)
    other.home = other.home.with_name("script")
    _signed(owed, other)
    assert _owes(owed) == ["SR-001"] and len(_holds(owed)) == 1


def test_a_list_or_key_in_the_project_is_ignored(owed: Path, other) -> None:
    _signed(owed, other)
    key = other.key()
    mark = signing.fingerprint(base64.b64decode(key.split()[1]))
    for folder in (".config/iaso", ".iaso"):
        write(owed, f"{folder}/computers", f"{mark} {key} laptop\n")
    _commit(owed)
    assert _owes(owed) == ["SR-001"]


@pytest.mark.parametrize("kind, payload", [
    ("proof-confirmed", None), (proof.SANDBOX_ALLOWED, None),
    ("waiver", {"by": "owner"}), ("approval", {"by": "owner-answer", "records": []}),
    ("approval", {"by": "auto-model", "records": []}), ("intent-closed", {"by": "owner"})])
def test_neither_the_owners_word_nor_an_approval_counts_through_a_signature(
        owed: Path, other, monkeypatch: pytest.MonkeyPatch, kind: str, payload) -> None:
    _register(other)
    with monkeypatch.context() as forced:       # a signature iaso itself never makes
        forced.setattr(signing, "signable", lambda entry: True)
        path = _signed(owed, other, kind, payload)
    assert (owed / (path + ".sig")).is_file()
    [entry] = [e for e in open_core(owed).events() if path.endswith(e.name)]
    assert not ownerstore.holds(owed, entry) and len(_holds(owed)) == 1


def test_an_agent_cannot_change_the_list(monkeypatch: pytest.MonkeyPatch, other, capsys) -> None:
    key = other.key()
    monkeypatch.setattr(approvals, "owner_terminal_answer", lambda question: None)
    assert signing.run("computers", ["add", "laptop", *key.split()]) == 3
    assert "not an interactive terminal" in capsys.readouterr().out
    monkeypatch.setattr(approvals, "owner_terminal_answer", lambda question: "n")
    assert signing.run("computers", ["add", "laptop", *key.split()]) == 1
    assert signing.computers() == {}
    for command in (f"iaso computers add x {key}", "iaso computers remove x",
                    "echo x >> ~/.config/iaso/computers", "cat ~/.config/iaso/computer.key"):
        assert guard.denied_command(command), command
    assert guard.denied_command("iaso computers") is None
    assert guard.denied("Write", {"file_path": "/home/x/.config/iaso/computers"})


def test_the_owner_sees_the_same_mark_on_both_sides(
        monkeypatch: pytest.MonkeyPatch, other, capsys) -> None:
    other()
    assert signing.run("computers", []) == 0
    other.back()
    shown = capsys.readouterr().out
    line = next(x for x in shown.splitlines() if "computers add" in x)
    asked: list[str] = []
    monkeypatch.setattr(approvals, "owner_terminal_answer", lambda q: asked.append(q) or "y")
    words = line.split("computers add <name> ")[1].split()
    assert signing.run("computers", ["add", "my laptop", *words]) == 0
    [(mark, (name, _))] = signing.computers().items()
    assert mark in asked[0] and f"this computer: {mark}" in shown and name == "my laptop"
    assert signing.run("computers", ["add", "x", "ssh-rsa", words[1]]) == 2


def test_what_iaso_writes_is_signed_committed_and_names_nobody(owed: Path) -> None:
    proof.record_verdict(open_core(owed), "SR-001", "verified", "it works", "proof/run.txt")
    signed = [p for p in log.written_here(owed) if p.endswith(".sig")]
    assert len(signed) == 1
    repin_all(owed)
    commit(owed, "the evaluator's yes\n\nSR: SR-001")
    text = (owed / signed[0]).read_text()
    raw = base64.b64decode("".join(text.strip().splitlines()[1:-1]))
    for name in (getpass.getuser(), socket.gethostname()):
        assert name not in text and name.encode() not in raw and name not in signing.own_key()
    assert signing.key_path().stat().st_mode & 0o077 == 0
    # tidied away with its entry once that is replaced
    name = signed[0].removeprefix(".iaso/log/").removesuffix(".sig")
    assert signed[0] in log.archive(open_core(owed).paths, [name])


def test_without_ssh_keygen_the_verdict_stands_here_unsigned(
        owed: Path, monkeypatch: pytest.MonkeyPatch, capsys) -> None:
    def missing(*args, **kwargs):
        raise FileNotFoundError("ssh-keygen")

    monkeypatch.setattr(signing.subprocess, "run", lambda argv, **kw: missing()
                        if argv[0] == "ssh-keygen" else _RUN(argv, **kw))
    proof.record_verdict(open_core(owed), "SR-001", "verified", "it works", "proof/run.txt")
    assert _owes(owed) == [] and not [p for p in log.written_here(owed) if p.endswith(".sig")]
    assert signing.run("computers", []) == 0 and "signs nothing" in capsys.readouterr().out


_RUN = signing.subprocess.run


def test_an_old_yes_copied_behind_a_later_no_does_not_undo_it(owed: Path, other) -> None:
    path = owed / _signed(owed, other)
    _register(other)
    assert _owes(owed) == []
    later = path.with_name(path.name.replace("20271231T", "20281231T"))
    no = json.loads(path.read_text())
    no.update(kind=proof.NOT_VERIFIED, at="2028-06-01T00:00:00Z")
    no["digest"] = log.entry_digest({k: v for k, v in no.items() if k != "digest"})
    write(owed, f".iaso/log/{proof.NOT_VERIFIED}/20280601T000000.000001Z-{no['digest'][7:15]}.json",
          json.dumps(no) + "\n")
    _commit(owed)
    core = open_core(owed)
    assert proof.evaluator_said_no(core, core.index()["SR-001"])
    shutil.copy(path, later)
    shutil.copy(f"{path}.sig", f"{later}.sig")
    _commit(owed)
    core = open_core(owed)
    assert proof.evaluator_said_no(core, core.index()["SR-001"])
