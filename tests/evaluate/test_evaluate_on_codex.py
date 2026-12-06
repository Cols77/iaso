"""INT-143, SR-466: from a Codex session the proof evaluator and ``iaso evaluate`` run on Codex.

Fake ``codex`` and ``claude`` commands only (never a real run): each start is logged with its
argv, its stdin and the files of its working folder, so a test says which provider ran."""

from __future__ import annotations

import json
import stat
import sys
from pathlib import Path

import pytest
from understand.providers_helpers import write_yaml

from iaso.api import open_core
from iaso.capture import proof
from iaso.contracts import Target
from iaso.evaluate import owner as ownermod
from iaso.evaluate import proofcheck, run
from iaso.evaluate.tasks import Task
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

FAKE_CODEX = '''#!{python}
import json, os, sys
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
        script = bin_dir / "codex"
        script.write_text(FAKE_CODEX.format(python=sys.executable, answers=str(answers),
                                            log=str(bin_dir / "codex.log")), encoding="utf-8")
        script.chmod(script.stat().st_mode | stat.S_IEXEC)
    if claude:
        script = bin_dir / "claude"
        script.write_text(f"#!{sys.executable}\nimport sys\n"
                          f"open({str(bin_dir / 'claude.log')!r}, 'a').write('started\\n')\n"
                          "sys.stderr.write('claude must not start in this test')\nsys.exit(1)\n",
                          encoding="utf-8")
        script.chmod(script.stat().st_mode | stat.S_IEXEC)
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
    monkeypatch.setenv("PATH", str(bin_dir) + ":/usr/bin:/bin")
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
    assert claude_starts(codex_session) == 0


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
    assert "build it" in starts[0]["stdin"] and "3 by 3, always" in starts[1]["stdin"]


@pytest.mark.sr("SR-466")
def test_ex2_the_scratch_repository_is_set_up_for_codex(built, codex_session, tmp_path) -> None:
    install(codex_session, claude=False)
    run.run_task(built, a_task(tmp_path), model="haiku", owner=Owner(False),
                 runs_dir=tmp_path / "runs", limits={"exchanges": 3})
    (start,) = codex_starts(codex_session)
    assert ".codex" in start["files"] and "AGENTS.md" in start["files"]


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
    assert "network_access=true" in flags and str(tmp_path / "codex") in flags
    assert "danger-full-access" not in Path(proofcheck.__file__).read_text(encoding="utf-8")


@pytest.mark.sr("SR-466")
@pytest.mark.parametrize("marked, refused, held", [
    ("1", True, True), ("1", False, False), ("", True, False)])
def test_only_a_really_held_case_session_adds_no_sandbox_of_its_own(
        monkeypatch, tmp_path, marked, refused, held) -> None:
    monkeypatch.setenv(run.EVALUATOR_SANDBOX, marked)
    monkeypatch.setenv("HOME", str(tmp_path / ("missing" if refused else ".")))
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
