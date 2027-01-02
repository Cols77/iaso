"""INT-143, SR-466: from a Codex session the proof evaluator and ``iaso evaluate`` run on Codex.

Fake ``codex`` and ``claude`` commands only (never a real run): each start is logged with its
argv, its stdin and the files of its working folder, so a test says which provider ran."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
from fakecommand import system_path
from understand.providers_helpers import write_command, write_yaml

from iaso.api import open_core
from iaso.capture import proof
from iaso.contracts import Target
from iaso.evaluate import owner as ownermod
from iaso.evaluate import proofcheck, run
from iaso.evaluate.tasks import Task
from iaso.hosts.claude_code import ask_gate
from iaso.understand.dispatch import providers

INT = "---\nid: INT-001\ntitle: Grounded\nquote: q\nreadback: Ground the work.\n---\n"
SR = """---
id: SR-001
title: Thing
statement: The thing works.
examples:
- id: EX-1
  given: a thing
  when: it runs
  then: it works
---
"""

FAKE_CODEX = '''import json, os, sys
argv = sys.argv[1:]
stdin = sys.stdin.read()
here = os.getcwd()
where = argv[argv.index("-C") + 1] if "-C" in argv else here
log = {{"argv": argv, "stdin": stdin, "cwd": where, "files": sorted(os.listdir(where))}}
open({log!r}, "a").write(json.dumps(log) + "\\n")
answers = json.load(open({answers!r}))
schema = {{}}
if "--output-schema" in argv:
    schema = json.load(open(argv[argv.index("--output-schema") + 1]))
if "asks" in schema.get("properties", {{}}):
    queue = answers.setdefault("owner", [])
    given = queue.pop(0) if queue else {{"asks": False, "answer": ""}}
    json.dump(answers, open({answers!r}, "w"))
    reply = json.dumps(given)
else:
    reply = "done"
    with open(os.path.join(where, "verdict.json"), "w") as out:
        json.dump({{"verdict": "verified", "checked": "ran it", "summary": "saw it work"}}, out)
if "-o" in argv:
    open(argv[argv.index("-o") + 1], "w").write(reply)
print(reply)
'''


def install(bin_dir: Path, *, codex: bool = True, claude: bool = True,
            owner: list[dict] | None = None) -> Path:
    bin_dir.mkdir(parents=True, exist_ok=True)
    answers = bin_dir / "answers.json"
    answers.write_text(json.dumps({"owner": owner or []}), encoding="utf-8")
    if codex:
        write_command(bin_dir / "codex", FAKE_CODEX.format(
            answers=str(answers), log=str(bin_dir / "codex.log")))
    if claude:
        write_command(bin_dir / "claude", "import sys\n"
                      f"open({str(bin_dir / 'claude.log')!r}, 'a').write('started\\n')\n"
                      "sys.stderr.write('claude must not start in this test')\nsys.exit(1)\n")
    return bin_dir


def codex_starts(bin_dir: Path) -> list[dict]:
    log = bin_dir / "codex.log"
    return [json.loads(x) for x in log.read_text("utf-8").splitlines()] if log.is_file() else []


def claude_starts(bin_dir: Path) -> int:
    log = bin_dir / "claude.log"
    return len(log.read_text("utf-8").splitlines()) if log.is_file() else 0


@pytest.fixture
def codex_session(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A Codex setup: the marker, the owner's `understand.dispatch: codex`, fake commands."""
    for name in ("IASO_FAKE_DISPATCH", "CLAUDE_PROJECT_DIR", "CLAUDE_CODE_ENTRYPOINT"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("IASO_HOME", str(tmp_path / "home"))
    monkeypatch.setenv(providers.MARKER, "codex")
    write_yaml(tmp_path / "home" / "config.yaml", {"understand": {"dispatch": "codex"}})
    bin_dir = tmp_path / "bin"
    monkeypatch.setenv("PATH", str(bin_dir) + os.pathsep + system_path())
    return bin_dir


@pytest.fixture
def built(repo: Path, write_record) -> Path:
    write_record(repo, INT)
    write_record(repo, SR)
    core = open_core(repo)
    core.add_link("SR-001", "derives_from", Target(record="INT-001"))
    proof.set_plan(core, "SR-001", "run the command", "command", evaluator=True)
    return repo


class Owner:
    def __init__(self, asks_first: bool) -> None:
        self.todo, self.calls = [asks_first], 0

    def answer(self, brief, request, reply):
        self.calls += 1
        asks = self.todo.pop(0) if self.todo else False
        return {"asks": asks, "answer": "3 by 3, always"}


def a_task(tmp_path: Path) -> Task:
    (tmp_path / "checks").mkdir(exist_ok=True)
    return Task("case", "agent", "owner", ["build it"], tmp_path / "checks")


@pytest.mark.sr("SR-466")
def test_ex1_proof_evaluator_gives_its_verdict_on_a_fresh_codex_session(
        built, codex_session, tmp_path) -> None:
    install(codex_session)
    rows = proofcheck.evaluate_proofs(open_core(built), ["SR-001"])
    assert [r["verdict"] for r in rows] == ["verified"], rows
    assert Path(rows[0]["report"]).is_file()           # the report is recorded
    starts = codex_starts(codex_session)
    assert len(starts) == 1 and "resume" not in starts[0]["argv"]    # one fresh session
    # report-3f272f4d on Codex: a plain check runs on a copy, not in a case's empty repository
    assert "run a case only when the proof is about how an agent" in starts[0]["stdin"]
    assert claude_starts(codex_session) == 0


_CODEX_WRITE_ERROR = 'Error: Failed to write last message file "/tmp/iaso-proof.txt"'
_CODEX_QUOTA_CAUSE = "Quota exceeded (os error 122)"
_CODEX_QUOTA = f"{_CODEX_WRITE_ERROR}\n\nCaused by:\n    {_CODEX_QUOTA_CAUSE}"
_CODEX_TOKENS = "tokens used\n28,016"
_CODEX_INDENTED_TOKENS = "tokens used\n    28,016"
_CODEX_DENIAL = "Error: sandbox denied the write"


def test_codex_storage_diagnostic_rejects_quota_when_stdout_reports_sandbox_denial() -> None:
    assert run._codex_storage_diagnostic(_CODEX_DENIAL, _CODEX_QUOTA_CAUSE) == ""


@pytest.mark.parametrize("stdout, stderr, limited", [
    pytest.param(_CODEX_QUOTA, _CODEX_TOKENS, False, id="quota-on-stdout"),
    pytest.param(_CODEX_QUOTA, _CODEX_INDENTED_TOKENS, False,
                 id="quota-on-stdout-with-indented-token-count"),
    pytest.param(_CODEX_WRITE_ERROR,
                 f"{_CODEX_TOKENS}\n\nCaused by:\n    {_CODEX_QUOTA_CAUSE}", False,
                 id="quota-diagnostic-split-after-header"),
    pytest.param(_CODEX_QUOTA_CAUSE,
                 f"{_CODEX_WRITE_ERROR}\n\nCaused by:\n{_CODEX_TOKENS}", False,
                 id="quota-diagnostic-split-before-cause"),
    pytest.param("The evaluator could not write verdict.json.",
                 f"{_CODEX_TOKENS}\n{_CODEX_QUOTA}", False, id="quota-on-stderr"),
    pytest.param(_CODEX_DENIAL, _CODEX_QUOTA_CAUSE, True, id="stdout-denial-with-stderr-quota"),
    pytest.param(_CODEX_DENIAL,
                 f'{_CODEX_WRITE_ERROR.replace("/tmp/", "/tmp/" + "x" * 300)}'
                 f"\n\nCaused by:\n    {_CODEX_QUOTA_CAUSE}\n{_CODEX_INDENTED_TOKENS}", True,
                 id="stdout-denial-with-complete-stderr-quota"),
    pytest.param(_CODEX_QUOTA, f"{_CODEX_DENIAL}\n{_CODEX_INDENTED_TOKENS}", True,
                 id="stderr-denial"),
    pytest.param(f"```\n{_CODEX_QUOTA}\n```", f"{_CODEX_TOKENS}\n{_CODEX_DENIAL}", True,
                 id="quoted-quota"),
    pytest.param(f"{_CODEX_DENIAL}\n{_CODEX_QUOTA}", _CODEX_TOKENS, True,
                 id="stdout-denial"),
    pytest.param(f"```\n{_CODEX_QUOTA}\n```", _CODEX_INDENTED_TOKENS, True,
                 id="quoted-quota-without-diagnostic"),
    pytest.param(_CODEX_QUOTA_CAUSE, _CODEX_TOKENS, True, id="bare-quota-on-stdout"),
    pytest.param(f"```\n{_CODEX_QUOTA_CAUSE}\n```",
                 f"{_CODEX_WRITE_ERROR}\n\nCaused by:\n{_CODEX_TOKENS}", True,
                 id="quoted-split-quota-cause"),
])
def test_codex_proof_classifies_split_stream_storage_failure(
        built, codex_session, monkeypatch, stdout, stderr, limited) -> None:
    from iaso import debug

    codex_session.mkdir()
    write_command(codex_session / "codex",
                  f"import sys\nprint({stdout!r})\nsys.exit({stderr!r})\n")
    flags = []
    monkeypatch.setattr(debug, "flag", lambda root, detail: flags.append(detail))

    (row,) = proofcheck.evaluate_proofs(open_core(built), ["SR-001"])

    assert row["verdict"] == "could not check"
    assert row["limit"] is limited, row["summary"]
    assert bool(flags) is limited
    if _CODEX_DENIAL in stdout or _CODEX_DENIAL in stderr:
        assert _CODEX_DENIAL in row["summary"]
    if not limited:
        assert "ran out of disk space" in row["summary"]
        assert "Quota exceeded (os error 122)" in row["summary"]


@pytest.mark.sr("SR-466")
def test_ex1_the_evaluator_never_borrows_claude_when_codex_cannot_run_it(
        built, codex_session) -> None:
    install(codex_session, codex=False)                 # codex is not installed
    rows = proofcheck.evaluate_proofs(open_core(built), ["SR-001"])
    assert rows[0]["verdict"] == "could not check"
    assert "codex" in rows[0]["summary"].lower()        # the cause names Codex
    assert claude_starts(codex_session) == 0


@pytest.mark.sr("SR-466")
def test_ex2_a_question_in_a_codex_case_is_answered_by_the_owner_on_a_codex_model(
        codex_session, tmp_path) -> None:
    from iaso.config import Config, model_of

    install(codex_session, claude=False, owner=[{"asks": True, "answer": "3 by 3, always"}])
    got = ownermod.ScriptedOwner().answer("The board is 3 by 3.", "build it", "How big?")
    assert got == {"asks": True, "answer": "3 by 3, always"}
    (start,) = codex_starts(codex_session)
    assert start["argv"][start["argv"].index("-m") + 1] == model_of(Config(), "haiku", "codex")


@pytest.mark.sr("SR-466")
def test_ex2_the_answer_is_the_next_message_of_the_codex_turn(
        built, codex_session, tmp_path) -> None:
    install(codex_session, claude=False)
    result = run.run_task(built, a_task(tmp_path), model="haiku", owner=Owner(True),
                          runs_dir=tmp_path / "runs", limits={"exchanges": 3})
    turns = [json.loads(x) for x in
             (result.run_dir / "transcript.jsonl").read_text("utf-8").splitlines()]
    assert [t["source"] for t in turns if t["role"] == "owner"] == ["script", "scripted-owner"]
    starts = codex_starts(codex_session)
    assert len(starts) == 2
    # the message alone: with instructions in front of it a typed /iaso intent opened no loop
    assert [s["stdin"].strip() for s in starts] == ["build it", "3 by 3, always"]
    assert all(any(a.startswith("developer_instructions=") and ask_gate.STAND_IN_NAME in a
                   for a in s["argv"]) for s in starts)


@pytest.mark.sr("SR-466")
def test_ex2_the_scratch_repository_is_set_up_for_codex(built, codex_session, tmp_path) -> None:
    install(codex_session, claude=False)
    run.run_task(built, a_task(tmp_path), model="haiku", owner=Owner(False),
                 runs_dir=tmp_path / "runs", limits={"exchanges": 3})
    (start,) = codex_starts(codex_session)
    assert ".codex" in start["files"] and "AGENTS.md" in start["files"]
    assert ".agents" in start["files"]
    # Codex runs no hook of a folder it does not trust
    trusted = next(a for a in start["argv"] if a.startswith("projects="))
    assert trusted.endswith('={trust_level="trusted"}}') and "scratch" in trusted


@pytest.mark.sr("SR-466")
def test_a_codex_case_has_the_loops_instructions(tmp_path) -> None:
    """With the hooks alone a live loop ran without them, and its agent made the steps up."""
    root = run.scratch_repo(tmp_path, agent="codex")
    skill = (root / ".agents/skills/iaso-intent/SKILL.md").read_text(encoding="utf-8")
    assert "iaso intent gate plan" in skill and "{iaso}" not in skill
    assert (root / ".agents/skills/iaso-records/references/exploring.md").is_file()


@pytest.mark.sr("SR-463")
def test_a_provider_that_cannot_evaluate_is_not_replaced_by_claude(monkeypatch, tmp_path) -> None:
    from iaso.evaluate import proofcheck
    from iaso.understand.dispatch import providers

    monkeypatch.setattr(providers, "provider_of", lambda *a, **k: ["hermes"])
    got = proofcheck.evaluate(tmp_path, "SR-1", "subject")
    assert got.verdict == "could not check" and "hermes" in got.summary


@pytest.mark.sr("SR-466")
def test_the_codex_evaluators_sandbox_is_contained(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "codex"))
    flags = " ".join(run.codex_contained())
    assert "network_access=true" in flags
    assert json.dumps(str(tmp_path / "codex"))[1:-1] in flags   # as the flag escapes it
    assert "danger-full-access" not in Path(proofcheck.__file__).read_text(encoding="utf-8")


@pytest.mark.sr("SR-466")
@pytest.mark.parametrize("marked, refused, held", [
    ("1", True, True), ("1", False, False), ("", True, False)])
def test_only_a_really_held_case_session_adds_no_sandbox_of_its_own(
        monkeypatch, tmp_path, marked, refused, held) -> None:
    monkeypatch.setenv(run.EVALUATOR_SANDBOX, marked)
    home = str(tmp_path / ("missing" if refused else "."))
    monkeypatch.setenv("HOME", home)
    monkeypatch.setenv("USERPROFILE", home)   # Path.home() on Windows
    assert run.inside_evaluator_sandbox() is held
    assert list(tmp_path.iterdir()) == [] or not refused


@pytest.mark.sr("SR-467")
def test_the_scripted_owner_and_evaluation_turns_are_in_the_model_log(tmp_path) -> None:
    from iaso import modelruns

    class Fake:
        name, model = "codex", "gpt-6-luna"

        def run(self, job, **kw):
            return {"asks": False, "answer": ""}

    ownermod.ScriptedOwner(dispatcher=Fake(), root=tmp_path).answer("b", "r", "x")
    scratch = tmp_path / "scratch"
    run._log_turn((tmp_path, scratch), "t-turn-1", "codex", "gpt-6-luna", "")
    assert [(r["kind"], r["provider"], r["model"]) for r in modelruns.read(tmp_path)] == [
        ("scripted owner", "codex", "gpt-6-luna"), ("evaluation turn", "codex", "gpt-6-luna")]
    assert [r["kind"] for r in modelruns.read(scratch)] == ["evaluation turn"]


@pytest.mark.sr("SR-463")
def test_a_used_up_codex_limit_is_the_reported_cause_not_the_noise_after_it() -> None:
    said = ("ERROR: You've hit your usage limit. Try again at 8:15 PM.\n"
            "ERROR codex_core::session: failed to record rollout items: thread x not found\n"
            "tokens used\n76,628\n")
    assert run._codex_cause(said).startswith("ERROR: You've hit your usage limit")
    assert run._codex_cause("boom\n") == "boom"


@pytest.mark.sr("SR-466")
def test_only_new_empty_sandbox_folders_are_removed_from_the_temporary_folder(tmp_path) -> None:
    (tmp_path / ".codex").mkdir()                       # there before: never touched
    absent = run.sandbox_leftovers(tmp_path)
    (tmp_path / ".git").mkdir()                         # left empty by the sandbox
    (tmp_path / ".agents").mkdir()
    (tmp_path / ".agents" / "kept").write_text("x", encoding="utf-8")
    run.remove_leftovers(absent)
    assert sorted(p.name for p in tmp_path.iterdir()) == [".agents", ".codex"]


@pytest.mark.sr("SR-466")
def test_ex2_the_stand_in_owner_reaches_its_model_from_behind_a_proxy(
        monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("HTTPS_PROXY", "http://user:secret@proxy:3128")
    flags = " ".join(run._codex_stand_in(tmp_path, {}))
    passed = flags.split(".env_vars=")[1]
    assert '"HTTPS_PROXY"' in passed and '"https_proxy"' in passed
    assert "secret" not in flags                       # by name: never on the command line


@pytest.mark.sr("SR-466")
def test_a_verdict_followed_by_a_stray_newline_mark_still_counts(tmp_path) -> None:
    file = tmp_path / "verdict.json"
    good = json.dumps({"verdict": "verified", "checked": "make check", "summary": "11 passed"})
    file.write_text(good + "\\n", encoding="utf-8")        # backslash and n, not a line break
    assert proofcheck._read_verdict(tmp_path) == ("verified", "11 passed", "make check", False)
    file.write_text(good[:-5], encoding="utf-8")            # cut short: no verdict
    assert proofcheck._read_verdict(tmp_path)[0] == "could not check"


@pytest.mark.sr("SR-466")
def test_the_evaluator_names_no_model_for_its_cases() -> None:
    """2027-01-02: it chose the largest one itself, and two cases used up five hours of Codex."""
    assert "Name no model for a case or its owner unless" in proofcheck.BRIEF
