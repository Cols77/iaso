"""SR-396..SR-399 (INT-124): the independent proof evaluator run, with a fake ``claude``."""

from __future__ import annotations

import json
import os
import re
import subprocess
import threading
from pathlib import Path
from types import SimpleNamespace as NS

import pytest
from fakecommand import system_path, write_command

from iaso import cli
from iaso.api import open_core
from iaso.capture import proof
from iaso.capture.records import CaptureError
from iaso.contracts import Target
from iaso.evaluate import loop, proofcheck, tasks
from iaso.understand import cmd_intent

INT = "---\nid: INT-001\ntitle: Grounded\nquote: q\nreadback: Ground the work.\n---\n"
SR = """---
id: {id}
title: Thing {id}
statement: The thing works.
examples:
- id: EX-1
  given: a thing
  when: it runs
  then: it works
---
"""
IDS = ("SR-001", "SR-002", "SR-003")


@pytest.fixture
def core(repo: Path, write_record):
    write_record(repo, INT)
    for i in IDS:
        write_record(repo, SR.format(id=i))
    c = open_core(repo)
    for i in IDS:
        c.add_link(i, "derives_from", Target(record="INT-001"))
        proof.set_plan(c, i, f"run the {i} command", "command", evaluator=(i != "SR-003"))
    return open_core(repo)


class Fake:
    """A ``claude`` double: writes verdict.json for the requirement the message names."""

    def __init__(self, verdicts=None, barrier=None, touch=None):
        self.verdicts, self.barrier, self.touch = verdicts or {}, barrier, touch
        self.calls = []

    def __call__(self, binary, scratch, message, **kw):
        self.calls.append({"scratch": scratch, "message": message, **kw})
        if self.barrier:
            self.barrier.wait()
        if self.touch:
            (Path(self.touch) / "README.md").write_text("changed\n", encoding="utf-8")
        sr = re.search(r"SR-\d+", message).group()
        verdict = self.verdicts.get(sr, ("verified", f"saw {sr} work"))
        if verdict:
            (scratch / "verdict.json").write_text(
                json.dumps({"verdict": verdict[0], "summary": verdict[1]}), encoding="utf-8")
        return {"text": "done", "session_id": "s", "capped": False, "error": ""}


def go(core, ids, fake, **kw):
    return proofcheck.evaluate_proofs(core, list(ids), claude=fake, binary="claude", **kw)


def test_sr397_ex1_verified_records_evidence_and_confirms(core) -> None:
    rows = go(core, ["SR-001"], Fake())
    core = open_core(core.root)
    assert proof.confirmed(core, "SR-001") and proof.shown_working(core.index()["SR-001"])
    report = Path(rows[0]["report"])
    # owner 2026-11-12: a small report in the repository, by its repository path; no run folder
    assert core.index()["SR-001"].fields["evidence"]["where"] == \
        report.relative_to(core.root).as_posix()
    assert report.parent == core.root / ".iaso" / "proofs" and report.suffix == ".md"
    text = report.read_text(encoding="utf-8")
    assert "Verdict: verified" in text and "Saw: saw SR-001 work" in text and "Checked:" in text
    assert not (core.root / ".iaso" / "eval" / "runs").exists()
    line = proofcheck.lines(rows)[0]
    assert "SR-001 verified" in line and "ask nothing" in line
    # report-fe984f8c: the agent never calls a verified proof pending
    assert "the proof is confirmed" in line and "not pending their acceptance" in line


def test_what_lies_outside_what_was_asked_is_listed_apart(core) -> None:
    """Benchmark round lean, 2027-01-02: two remarks repaired after a "verified" cost a new
    check of 28 minutes."""
    def fake(binary, scratch, message, **kw):
        (scratch / "verdict.json").write_text(json.dumps({
            "verdict": "verified", "summary": "saw it work",
            "remarks": ["the help text has\na typo", "", 3]}), encoding="utf-8")
        return {"text": "done", "session_id": "s", "capped": False, "error": ""}

    rows = go(core, ["SR-001", "SR-002"], fake)
    said = proofcheck.lines(rows)
    assert said[-2] == proofcheck.REMARKS and said[-1] == "  - the help text has a typo"
    assert "typo" not in "".join(said[:-2])
    assert "- the help text has a typo" in Path(rows[0]["report"]).read_text(encoding="utf-8")
    assert "never a remark" in proofcheck.BRIEF     # what was asked and failed is a failure
    assert proofcheck.REMARKS not in proofcheck.lines(go(core, ["SR-001"], Fake()))


@pytest.mark.parametrize("fake", [Fake({"SR-001": None}),
                                  Fake({"SR-001": ("could not check",
                                                   "needs the owner's screen")})])
def test_sr397_ex3_could_not_check_asks_the_owner_and_writes_nothing(core, fake) -> None:
    rows = go(core, ["SR-001"], fake)
    line = proofcheck.lines(rows)[0]
    assert "could not be checked" in line and "iaso proof SR-001 --ask" in line
    assert "evidence" not in open_core(core.root).index()["SR-001"].fields


def test_codex_usage_limit_does_not_file_a_sandbox_defect(core, tmp_path, monkeypatch) -> None:
    from iaso import debug, modelruns
    from iaso.understand.dispatch import providers

    quota = "ERROR: You’ve hit your usage limit. Try again at 3:03 PM."
    codex = write_command(tmp_path / "bin", "codex", "import sys\n"
                          f"sys.stderr.buffer.write({quota!r}.encode())\nsys.exit(1)\n")
    monkeypatch.setattr(proofcheck.runmod, "codex_binary", lambda: str(codex))
    monkeypatch.setattr(providers, "provider_of", lambda *args, **kwargs: ["codex"])
    flagged = []
    monkeypatch.setattr(debug, "flag", lambda root, detail: flagged.append(detail))

    rows = proofcheck.evaluate_proofs(core, ["SR-001", "SR-002"])

    assert [row["verdict"] for row in rows] == ["could not check"] * 2
    assert all(quota in row["summary"] for row in rows)
    assert flagged == []
    assert all(not row["limit"] for row in rows)
    (logged,) = modelruns.read(core.root)
    assert logged["provider"] == "codex" and logged["status"] == "waiting"


def test_evaluator_timeout_is_not_reported_as_a_sandbox_limit(core, monkeypatch) -> None:
    def expire_evaluator(argv, **kwargs):
        raise subprocess.TimeoutExpired(argv, kwargs["timeout"])

    flagged = []
    monkeypatch.setattr(proofcheck.runmod.proctree, "run", expire_evaluator)
    monkeypatch.setattr("iaso.debug.flag", lambda root, detail: flagged.append(detail))

    rows = proofcheck.evaluate_proofs(core, ["SR-001"], binary="claude", minutes=1)

    assert rows[0]["verdict"] == "could not check"
    assert "ran out of time" in rows[0]["summary"]
    assert flagged == []
    assert rows[0]["limit"] is False
    assert "The merge waits" in proofcheck.lines(rows)[0]


@pytest.mark.sr("SR-397")
def test_sr397_ex12_the_evaluators_own_limit_is_told_and_asked_and_filed_nowhere(
        core, monkeypatch) -> None:
    def fake(binary, scratch, message, **kwargs):
        (Path(scratch) / "verdict.json").write_text(json.dumps({
            "verdict": "could not check", "limit": True,
            "summary": "iaso's judge isn't reachable in the box"}), encoding="utf-8")
        return {"text": "done", "session_id": "s", "capped": False, "error": ""}

    filed = []
    monkeypatch.setattr("iaso.debug.flag", lambda root, detail: filed.append(detail))
    rows = go(core, ["SR-001"], fake)
    line = proofcheck.lines(rows)[0]
    assert filed == [] and rows[0]["limit"] is True and "defect" not in line
    assert "iaso's judge isn't reachable in the box (the evaluator's own closed-off place" in line
    assert "The merge waits" in line and "iaso proof SR-001 --ask" in line
    assert "judge isn't reachable in the box" in proofcheck.CLOSED_BRIEF


def test_sr397_ex7_fresh_session_with_only_the_subject_outside_the_repo(core) -> None:
    fake = Fake()
    go(core, ["SR-001"], fake)
    call = fake.calls[0]
    assert call["session_id"] is None and call["system"].startswith(proofcheck.BRIEF[:200])
    for text in ("Thing SR-001", "given a thing; when it runs; then it works",
                 "run the SR-001 command", str(core.root)):
        assert text in call["message"]
    assert core.root not in call["scratch"].parents


def test_sr397_ex8_case_folder_loads_and_iaso_evaluate_case_runs_it(tmp_path, monkeypatch) -> None:
    assert "iaso evaluate case" in proofcheck.BRIEF
    assert "through every example of every requirement" in proofcheck.BRIEF
    folder = tmp_path / "mycase"
    folder.mkdir()
    (folder / "requests.json").write_text('["hello"]', encoding="utf-8")
    task = tasks.load_case(folder)
    assert (task.name, task.requests, task.agent_brief, task.owner_brief) == \
        ("mycase", ["hello"], "", "")
    assert not task.design and "empty file named design" in proofcheck.BRIEF
    (folder / "design").touch()
    task = tasks.load_case(folder)
    assert task.design
    seen = []
    monkeypatch.setattr("iaso.evaluate.run.run_task", lambda root, t, **kw: seen.append(t))
    assert cli.main(["evaluate", "case", str(folder), "--root", str(tmp_path)]) == 0
    assert seen == [task]


def test_evaluate_case_without_claude_prints_an_iaso_line_not_a_traceback(
        tmp_path, monkeypatch, capsys) -> None:
    """report-a53d464c: no claude command is one iaso line and a non-zero exit, no traceback."""
    monkeypatch.setenv("CLAUDE_CODE_ENTRYPOINT", "cli")   # a Claude Code session (SR-466)
    home = tmp_path / "home"
    home.mkdir()
    (home / ".claude-partial").write_text("", encoding="utf-8")   # an update in progress
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.delenv("APPDATA", raising=False)
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    folder = tmp_path / "mycase"
    folder.mkdir()
    (folder / "requests.json").write_text('["hello"]', encoding="utf-8")
    code = cli.main(["evaluate", "case", str(folder), "--root", str(tmp_path),
                     "--runs-dir", str(tmp_path / "runs")])
    out = capsys.readouterr()
    assert code not in (0, None)
    lines = out.out.strip().splitlines()
    assert len(lines) == 1 and lines[0].startswith("iaso: evaluate case: the claude command")
    assert "Traceback" not in out.out + out.err
    assert not (tmp_path / "runs").exists()


def test_sr397_ex10_the_sandbox_finds_claude_and_reaches_the_judge(core, tmp_path,
                                                                  monkeypatch) -> None:
    """A case run in the evaluator's sandbox finds the installed claude although the launching
    PATH lost its folder, and reaches the configured judge (stubbed: where iaso reads its key);
    the key is in neither the brief, the message nor the run folder."""
    import sys

    from understand.providers_helpers import write_command

    from iaso.capture.configfile import update_section
    from iaso.judgment import decider as jev

    claude = write_command(tmp_path / "npm" / "bin" / "claude", "")
    home = tmp_path / "home"
    (home / ".config" / "iaso").mkdir(parents=True)
    key = "sk-evaluator-live-test-key"
    store = home / ".config" / "iaso" / "judge"   # the user's store, in and out of the sandbox
    store.write_text(key, encoding="utf-8")
    monkeypatch.setattr(jev, "user_store_path", lambda: store)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("PATH", system_path())
    for name in ("OPENROUTER_API_KEY", "OPENROUTER_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    update_section(core.root, "judgment", {"backend": "judge"})
    src = str(Path(proofcheck.__file__).resolve().parents[2])
    probe = ("import shutil; from pathlib import Path; "
             "from iaso.judgment.decider import key_source; "
             "print(shutil.which('claude')); print(key_source(Path.cwd()))")
    seen = {}

    def sandbox(binary, scratch, message, **kw):
        env = {**kw["env"], "PYTHONPATH": src}
        seen.update(kw, message=message, out=subprocess.run(
            [sys.executable, "-c", probe], env=env, cwd=scratch, capture_output=True,
            text=True, check=True).stdout.split())
        (scratch / "verdict.json").write_text(
            json.dumps({"verdict": "verified", "summary": "saw it"}), encoding="utf-8")
        return {"text": "done", "error": ""}

    rows = proofcheck.evaluate_proofs(core, ["SR-001"], claude=sandbox, binary=str(claude))
    assert [os.path.normcase(seen["out"][0]), *seen["out"][1:]] == [
        os.path.normcase(str(claude)), "user-store"]       # Windows spells the extension .CMD
    assert str(claude) in seen["system"] and "the judge is set up" in seen["system"]
    kept = [Path(rows[0]["report"]).read_text(encoding="utf-8")]   # SR-397: only the report
    assert all(key not in text for text in (seen["system"], seen["message"], *kept))
    monkeypatch.setattr(jev, "user_store_path", lambda: tmp_path / "no-key")
    assert "no judge key is set up" in proofcheck.live(core.root, str(claude), {"PATH": "/bin"})


@pytest.mark.parametrize("host", ["claude-code", "codex", "hermes"])
def test_sr397_ex10_the_evaluator_keeps_the_key_variable_the_judge_names(
        core, tmp_path, monkeypatch, host) -> None:
    """report-95c8be62: the brief says the judge's key is in the environment; under a name of
    its own it was removed with the other secrets."""
    from iaso.capture.configfile import update_section
    from iaso.evaluate import hermes_host

    update_section(core.root, "judgment", {"backend": "judge",
                                           "judge": {"credential_env": "TEAM_API_KEY"}})
    monkeypatch.setenv("TEAM_API_KEY", "sk-team")
    monkeypatch.setenv("OTHER_KEY", "o")
    seen = {}

    def sandbox(*args, **kw):
        seen.update(kw)
        return {"text": "done", "error": ""}

    monkeypatch.setattr(proofcheck.runmod, "_codex_call", sandbox)
    proofcheck._evaluate(core.root, "SR-001", "subject", "haiku", 1, sandbox, "claude", host, {},
                         codex=host == "codex")
    clean = hermes_host.clean_env if host == "hermes" else proofcheck.runmod._without_secrets
    got = clean(seen["env"])
    assert got.get("TEAM_API_KEY") == "sk-team" and "OTHER_KEY" not in got


def test_dec471_an_evaluator_that_changes_the_tree_could_not_check(core) -> None:
    rows = go(core, ["SR-001"], Fake(touch=core.root))
    assert (rows[0]["verdict"] == "could not check"
            and "changed the built tree" in rows[0]["summary"])
    assert "evidence" not in open_core(core.root).index()["SR-001"].fields


def test_dec471_an_edit_to_an_already_changed_file_is_seen(core) -> None:
    note = Path(core.root) / "notes.txt"
    note.write_text("untracked before the run\n", encoding="utf-8")
    before = proofcheck._fingerprint(core.root)
    note.write_text("edited during the run\n", encoding="utf-8")
    assert proofcheck._fingerprint(core.root) != before
    rows = go(core, ["SR-001"], Fake(touch=core.root))
    assert (rows[0]["verdict"] == "could not check"
            and "changed the built tree" in rows[0]["summary"])


def test_sr397_ex6_reworded_while_the_evaluator_ran_is_not_recorded(core, write_record) -> None:
    def run(root, name, subject, **kw):   # the tree check aside: the verdict's own guard
        write_record(Path(root), SR.format(id="SR-001").replace("works.", "runs."))
        return proofcheck.Verdict(name, "verified", "saw it", Path(root))

    rows = proofcheck.evaluate_proofs(core, ["SR-001"], run=run)
    assert rows[0]["verdict"] == "could not check" and "reworded" in rows[0]["summary"]
    assert not proof.confirmed(open_core(core.root), "SR-001")


def _second_intent(core, write_record):
    """INT-002 with one requirement, SR-004, next to INT-001's three."""
    write_record(core.root, INT.replace("INT-001", "INT-002"))
    write_record(core.root, SR.format(id="SR-004"))
    c = open_core(core.root)
    c.add_link("SR-004", "derives_from", Target(record="INT-002"))
    proof.set_plan(c, "SR-004", "run the SR-004 command", "command", evaluator=True)
    return open_core(core.root)


def test_one_evaluators_crash_keeps_the_others_verdicts(core, write_record) -> None:
    core = _second_intent(core, write_record)

    def run(root, name, subject, **kw):
        if name == "INT-002":
            raise RuntimeError("boom")
        return proofcheck.evaluate(root, name, subject, claude=Fake(), binary="claude")

    rows = proofcheck.evaluate_proofs(core, ["SR-001", "SR-004"], run=run)
    assert [r["verdict"] for r in rows] == ["verified", "could not check"]
    assert proof.confirmed(open_core(core.root), "SR-001")


@pytest.mark.sr("SR-399")
def _in_this_process(monkeypatch) -> None:
    """SR-726: the command starts a process of its own, which would not see a test's stand-in."""
    from iaso.evaluate import waiting
    monkeypatch.setattr(waiting, "start", lambda root, ids, options: cli.main(
        ["evaluate", "proof-run", *ids, "--root", str(root), *options]))


def test_sr399_the_command_leaves_the_time_cap_to_the_number_of_proofs(
        core, write_record, monkeypatch) -> None:
    """report-c665874c: `iaso evaluate proof` passed its own 30 minutes, so one evaluator for
    six proofs ran out of time. Unnamed, the cap grows with the proofs; named, it wins."""
    for n in range(4, 8):
        i = f"SR-00{n}"
        write_record(core.root, SR.format(id=i))
        c = open_core(core.root)
        c.add_link(i, "derives_from", Target(record="INT-001"))
        proof.set_plan(c, i, f"run the {i} command", "command", evaluator=True)
    caps: list[int] = []

    def run(root, name, subject, *, minutes=30, **kw):
        caps.append(minutes)
        return proofcheck.Verdict(name, "verified", "ok", Path())

    _in_this_process(monkeypatch)
    real = proofcheck.evaluate_proofs
    monkeypatch.setattr(proofcheck, "evaluate_proofs",
                        lambda c, ids, **kw: real(c, ids, run=run, **kw))
    six = ["SR-001", "SR-002", "SR-004", "SR-005", "SR-006", "SR-007"]
    command = ["evaluate", "proof", *six, "--root", str(core.root)]
    cli.main(command)
    cli.main([*command, "--max-minutes", "7"])
    assert caps == [180, 7]     # 30 for each of the six; a named limit wins


def test_sr396_ex2_no_pick_raises_before_any_run(core) -> None:
    fake = Fake()
    with pytest.raises(ValueError, match="SR-003"):
        go(core, ["SR-001", "SR-003"], fake)
    assert fake.calls == []


def _answer(core, answer: str) -> None:
    core.log_append_many("events", [("question-answer", {
        "session": "s", "via": "question-tool", "question": "How will you see it working?",
        "options": [{"label": proof.EVALUATOR_OPTION}, {"label": "I check it myself"}],
        "answer": answer})])


def test_sr396_ex3_a_pick_needs_the_owners_answer_in_this_loop(core, monkeypatch, capsys) -> None:
    from iaso.capture.capture import capture

    monkeypatch.setenv("IASO_SESSION_ID", "s")
    pick = ["proof", "SR-003", "--evaluator", "--root", str(core.root)]
    loop_file = cmd_intent.loop_path(Path(core.root), "s", "d" * 64)
    assert cli.main(pick) != 0 and "did not pick" in capsys.readouterr().err   # never offered
    _answer(core, "I check it myself")
    assert cli.main(pick) != 0                                                 # declined
    _answer(core, proof.EVALUATOR_OPTION)
    cmd_intent.save(loop_file, {"opened_at": "2999-01-01T00:00:00Z", "stages": {}})
    assert cli.main(pick) != 0                                   # picked in an earlier loop
    update = {"updates": [{"id": "SR-003", "proof": {"plan": "p", "kind": "command",
                                                     "evaluator": True}}]}
    with pytest.raises(CaptureError, match="did not pick"):
        capture(open_core(core.root), update)
    cmd_intent.save(loop_file, {"opened_at": "2000-01-01T00:00:00Z", "stages": {}})
    assert cli.main(pick) == 0
    assert proof.evaluator_picked(open_core(core.root).index()["SR-003"])


def test_sr397_ex1_the_owner_is_not_asked_once_the_evaluator_verified(core) -> None:
    go(core, ["SR-001"], Fake())
    with pytest.raises(CaptureError, match="ask nothing"):
        proof.ask(open_core(core.root), "SR-001", "s")


def test_sr398_ex1_not_verified_names_what_was_missing_and_asks_nothing(core) -> None:
    rows = go(core, ["SR-001"], Fake({"SR-001": ("not verified", "the output line is absent")}))
    line = proofcheck.lines(rows)[0]
    assert "not verified: the output line is absent" in line and "owner is not asked" in line


def test_sr398_ex3_second_not_verified_has_no_retry_left(core) -> None:
    fake = Fake({"SR-001": ("not verified", "still absent")})
    go(core, ["SR-001"], fake)
    line = proofcheck.lines(go(open_core(core.root), ["SR-001"], fake))[0]
    assert "still not verified after the retry" in line and "nothing is merged" in line


def test_one_evaluator_per_intent_gives_one_verdict_to_all_its_proofs(core) -> None:
    # owner 2026-11-24 (DEC-619): the evaluator exercises the intent once, not each requirement
    proof.set_plan(core, "SR-003", None, None, evaluator=True)
    fake = Fake()
    rows = go(open_core(core.root), ["INT-001"], fake)
    assert len(fake.calls) == 1 and len({r["report"] for r in rows}) == 1
    assert [r["id"] for r in rows] == list(IDS)
    message = fake.calls[0]["message"]
    assert "Ground the work." in message and all(f"run the {i} command" in message for i in IDS)
    assert all(proof.confirmed(open_core(core.root), i) for i in IDS)
    again = Fake()
    go(open_core(core.root), ["SR-001", "SR-002"], again)     # named one by one: still one run
    assert len(again.calls) == 1


def test_evaluators_of_two_intents_run_at_the_same_time(core, write_record) -> None:
    core = _second_intent(core, write_record)
    fake = Fake(barrier=threading.Barrier(2, timeout=10))
    rows = go(core, ["SR-001", "SR-004"], fake)
    assert len(fake.calls) == 2 and len({r["report"] for r in rows}) == 2


def test_not_verified_leaves_every_proof_of_the_intent_unconfirmed(core, write_record) -> None:
    core = _second_intent(core, write_record)
    go(core, ["SR-001", "SR-002", "SR-004"], Fake({"SR-001": ("not verified", "missing")}))
    core = open_core(core.root)
    assert [proof.confirmed(core, i) for i in ("SR-001", "SR-002", "SR-004")] \
        == [False, False, True]


def test_sr399_ex3_one_id_one_run(core) -> None:
    fake = Fake()
    go(core, ["SR-001"], fake)
    assert len(fake.calls) == 1


def test_sr397_ex1_the_cli_prints_the_lines_and_exits_by_the_verdicts(core, monkeypatch,
                                                                      capsys) -> None:
    fake = Fake({"SR-001": ("not verified", "gap")})
    _in_this_process(monkeypatch)
    real = proofcheck.evaluate_proofs
    monkeypatch.setattr(proofcheck, "evaluate_proofs",
                        lambda c, ids, **kw: real(c, ids, claude=fake, binary="claude", **kw))
    assert cli.main(["evaluate", "proof", "SR-001", "--root", str(core.root)]) == 1
    assert "SR-001 not verified: gap" in capsys.readouterr().out
    assert cli.main(["evaluate", "proof", "SR-003", "--root", str(core.root)]) == 2


def test_sr396_ex5_check_runs_once_before_merge_and_a_reason_stops_the_merge(
        tmp_path, monkeypatch, capsys) -> None:
    from iaso.evaluate import issues
    monkeypatch.setattr("iaso.api.open_core", lambda root: object())
    monkeypatch.setattr("iaso.debug.all_cases", lambda root: [])
    monkeypatch.setattr("iaso.debug.report", lambda root, i, text: reports.append(i))
    monkeypatch.setattr("iaso.debug._update", lambda root, ids, **fields: 0)
    monkeypatch.setattr(issues, "open_cases", lambda root, found: ["eval-1", "eval-2"])
    reports, order = [], []
    run = lambda root, task, *, model, **kw: NS(issues=[1], score={})  # noqa: E731
    fix = lambda core, case: NS(state="fixed", branch=f"debug/{case['id']}", detail="d")  # noqa: E731

    def check(root, case, branch):
        order.append(("check", case["id"]))
        return "gap" if case["id"] == "eval-1" else ""

    merge = lambda root, branch: order.append(("merge", branch)) or ""  # noqa: E731
    loop.run_loop(tmp_path, None, model="m", rounds=1, run=run, fix=fix, merge=merge, check=check)
    assert order == [("check", "eval-1"), ("check", "eval-2"), ("merge", "debug/eval-2")]
    assert reports == ["eval-1"] and "not merged" in capsys.readouterr().out


def test_check_fix_returns_empty_when_verified(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr("iaso.selfdebug._checked_out", lambda root, branch: tmp_path)
    ok = lambda tree, name, text, **kw: proofcheck.Verdict(name, "verified", "fine", tmp_path)  # noqa: E731
    no = lambda tree, name, text, **kw: proofcheck.Verdict(name, "could not check", "why", tmp_path)  # noqa: E731
    case = {"id": "c1", "detail": "it broke"}
    assert proofcheck.check_fix(tmp_path, case, "b", run=ok) == ""
    assert proofcheck.check_fix(tmp_path, case, "b", run=no) == "why"
    monkeypatch.setattr("iaso.selfdebug._checked_out", lambda root, branch: None)
    assert "no worktree" in proofcheck.check_fix(tmp_path, case, "b", run=ok)


def test_sr477_proof_evaluator_runs_through_hermes_without_claude(core, monkeypatch) -> None:
    """report-b58c2a9d: understand.dispatch hermes: no claude binary; the profile is in each
    run's env (not os.environ) and the brief sends case runs through --host hermes."""
    import contextlib
    import os
    import shutil

    from iaso.evaluate import hermes_host
    from iaso.hosts import claude_code
    from iaso.hosts.hermes import models as hermes_models

    (core.root / ".iaso" / "config.yaml").write_text(
        "understand:\n  dispatch: hermes\n", encoding="utf-8")
    monkeypatch.setattr(claude_code, "claude_binary", lambda: None)
    monkeypatch.setattr(shutil, "which",
                        lambda n, path=None: "/bin/hermes" if n == "hermes" else None)
    monkeypatch.setattr(hermes_host, "missing", lambda: None)
    homes = iter(["/tmp/profile-a", "/tmp/profile-b"])
    monkeypatch.setattr(hermes_models, "throwaway_profile",
                        lambda binary, **kw: contextlib.nullcontext(Path(next(homes))))
    monkeypatch.delenv("HERMES_HOME", raising=False)
    fake = Fake()
    seen = []

    def turn(binary, scratch, message, **kw):
        seen.append((binary, kw["env"].get("HERMES_HOME"), kw["model"], kw["system"]))
        return fake(binary, scratch, message, **kw)

    rows = proofcheck.evaluate_proofs(core, ["SR-001", "SR-002"], claude=turn)
    assert [r["verdict"] for r in rows] == ["verified", "verified"]
    assert [Path(s[1]) for s in seen] == [Path("/tmp/profile-a")]   # \tmp\profile-a on Windows
    assert "HERMES_HOME" not in os.environ
    assert all(s[0] == "/bin/hermes" and "/" in s[2] and "--host hermes" in s[3] for s in seen)


def test_sr477_the_real_hermes_turn_gets_no_claude_flags_and_the_free_only_setting(
        core, monkeypatch) -> None:
    """batch-ten review (live smoke 2026-12-07): the evaluator handed Claude's extra= and tools=
    to hermes_turn, which refused them (TypeError) and every proof came back could not check;
    understand.paid_fallback false never reached it either. Through the real default runner,
    hermes_turn now gets only its own arguments and the free-only setting."""
    import contextlib
    import inspect
    import shutil

    from iaso.evaluate import hermes_host
    from iaso.hosts import claude_code
    from iaso.hosts.hermes import models as hermes_models

    (core.root / ".iaso" / "config.yaml").write_text(
        "understand:\n  dispatch: hermes\n  paid_fallback: false\n", encoding="utf-8")
    monkeypatch.setattr(claude_code, "claude_binary", lambda: None)
    monkeypatch.setattr(shutil, "which",
                        lambda n, path=None: "/bin/hermes" if n == "hermes" else None)
    monkeypatch.setattr(hermes_host, "missing", lambda: None)
    monkeypatch.setattr(hermes_models, "throwaway_profile",
                        lambda binary, **kw: contextlib.nullcontext(Path("/tmp/profile-c")))
    real = inspect.signature(hermes_host.hermes_turn)
    fake, got = Fake(), []

    def strict(binary, scratch, message, **kw):
        real.bind(binary, scratch, message, **kw)      # a TypeError here is the old crash
        got.append(kw)
        return fake(binary, scratch, message, **kw)

    monkeypatch.setattr(hermes_host, "hermes_turn", strict)
    rows = proofcheck.evaluate_proofs(core, ["SR-001"])
    assert [r["verdict"] for r in rows] == ["verified"]
    assert got and got[0]["paid_fallback"] is False
    assert "extra" not in got[0] and "tools" not in got[0]


def test_sr477_evaluate_case_on_hermes_keeps_the_free_only_setting(tmp_path, monkeypatch) -> None:
    """batch-ten review: `iaso evaluate case --host hermes` (what the evaluator's brief runs)
    built its agent turn and stand-in owner without understand.paid_fallback, so both could
    fall back to the paid model; they now get the repository's setting."""
    import contextlib

    from iaso.evaluate import hermes_host
    from iaso.hosts.hermes import models as hermes_models

    (tmp_path / ".iaso").mkdir()
    (tmp_path / ".iaso" / "config.yaml").write_text(
        "understand:\n  paid_fallback: false\n", encoding="utf-8")
    folder = tmp_path / "mycase"
    folder.mkdir()
    (folder / "requests.json").write_text('["hello"]', encoding="utf-8")
    monkeypatch.setattr(hermes_host, "missing", lambda: None)
    monkeypatch.setattr("shutil.which", lambda n, path=None: "/bin/hermes")
    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "profile"))   # no throwaway profile
    monkeypatch.setattr(hermes_models, "throwaway_profile",
                        lambda binary, **kw: contextlib.nullcontext(None))
    owners, runs = [], []
    monkeypatch.setattr(hermes_host, "owner_dispatcher",
                        lambda model, log, paid=True: owners.append(paid) or object())
    monkeypatch.setattr("iaso.evaluate.run.run_task",
                        lambda root, t, **kw: runs.append(kw["claude"].keywords))
    assert cli.main(["evaluate", "case", str(folder), "--root", str(tmp_path),
                     "--host", "hermes", "--model", "x/y:free"]) == 0
    assert owners == [False]
    assert runs and runs[0]["paid_fallback"] is False


def test_report_122cf13b_hermes_evaluator_works_in_its_workspace_not_the_built_tree(
        core, monkeypatch) -> None:
    """report-122cf13b (smoke hermes-unatt-smoke5): the Hermes brief said `--runs-dir runs`
    with relative paths and named only the built tree, so the session worked from inside it,
    left eval_case/ and runs/ there, and the verdict became TREE_NOT_HELD. Hermes has no
    sandbox: the brief names the workspace, and the case folder and --runs-dir are absolute
    paths under it. The double works where the brief and message send it: in the folder named
    as its workspace, else (as the live session did) in the built tree the message names."""
    import contextlib
    import shutil

    from iaso.evaluate import hermes_host
    from iaso.hosts import claude_code
    from iaso.hosts.hermes import models as hermes_models

    (core.root / ".iaso" / "config.yaml").write_text(
        "understand:\n  dispatch: hermes\n", encoding="utf-8")
    monkeypatch.setattr(claude_code, "claude_binary", lambda: None)
    monkeypatch.setattr(shutil, "which",
                        lambda n, path=None: "/bin/hermes" if n == "hermes" else None)
    monkeypatch.setattr(hermes_host, "missing", lambda: None)
    monkeypatch.setattr(hermes_models, "throwaway_profile",
                        lambda binary, **kw: contextlib.nullcontext(Path("/tmp/profile-d")))
    fake, seen = Fake(), []

    def session(binary, scratch, message, **kw):
        system = kw["system"]
        seen.append((scratch, message, system))
        named = re.search(r"[Yy]our workspace is (\S+?)[:;.]?\s", system + " " + message)
        where = Path(named.group(1)) if named else Path(
            re.search(r"The built tree is at (\S+?)\.?$", message, re.M).group(1))
        command = re.search(r"`iaso evaluate case (\S+) [^`]*--runs-dir (\S+?)`", system)
        case, runs = (where / Path(p) for p in command.groups())   # absolute stays absolute
        case = case.parent / "eval_case" if case.name == "<case>" or case.name == "<folder>" \
            else case
        case.mkdir(parents=True, exist_ok=True)
        (case / "requests.json").write_text('["check it"]', encoding="utf-8")
        runs.mkdir(parents=True, exist_ok=True)
        (runs / "score.json").write_text("{}", encoding="utf-8")
        return fake(binary, scratch, message, **kw)

    rows = proofcheck.evaluate_proofs(core, ["SR-001"], claude=session)
    assert [r["verdict"] for r in rows] == ["verified"], rows
    scratch, message, system = seen[0]
    assert f"--runs-dir {scratch}/runs" in system
    assert "--runs-dir runs`" not in system
    assert str(scratch) in message and "never write" in message
    assert not (core.root / "eval_case").exists() and not (core.root / "runs").exists()


def _case_folder(where: Path, request: str = "hello") -> Path:
    where.mkdir(parents=True)
    (where / "requests.json").write_text(json.dumps([request]), encoding="utf-8")
    return where


@pytest.mark.sr("SR-397")
def test_d00cbd91_a_hermes_evaluator_case_never_runs_on_the_real_repository(
        tmp_path, monkeypatch, capsys) -> None:
    """report-d00cbd91 (live smoke 2026-12-07): the Hermes evaluator ran a case from inside the
    built tree whose request said "You work in the repository at /app"; its agent renamed
    iaso's git hooks and committed a held merge in the real checkout. Inside the evaluator a
    case runs only in the evaluator's own copy, and never one that names a real checkout."""
    from iaso.evaluate import run as runmod

    real, workspace = tmp_path / "app", tmp_path / "ws"
    real.mkdir()
    workspace.mkdir()
    monkeypatch.setenv(runmod.EVAL_WORKSPACE, str(workspace))
    monkeypatch.setenv(runmod.EVAL_TREE, os.pathsep.join([str(real), str(real) + "-candidate"]))
    ran = []
    monkeypatch.setattr("iaso.evaluate.run.run_task", lambda root, t, **kw: ran.append(t))

    def case(folder: Path, root: Path, runs: Path) -> int:
        return cli.main(["evaluate", "case", str(folder), "--root", str(root),
                         "--runs-dir", str(runs)])

    # from the real repository, as in the smoke: refused, the agent is told how to copy
    assert case(_case_folder(workspace / "c1"), real, workspace / "runs") == 2
    assert "outside your workspace" in capsys.readouterr().out and not ran
    # in the copy, but the case sends its agent to a real checkout: refused
    copy = workspace / "tree"
    copy.mkdir()
    folder = _case_folder(workspace / "c2", f"You work in the repository at {real}-candidate.")
    assert case(folder, copy, workspace / "runs") == 2
    assert "names the repository being checked" in capsys.readouterr().out and not ran
    # the runs folder in the real tree: refused
    assert case(_case_folder(workspace / "c3"), copy, real / "runs") == 2 and not ran
    # all in its own copy: it runs (a path that only starts like a checkout's is not one)
    folder = _case_folder(workspace / "c4", f"Read {real}x/notes, then check the copy.")
    assert case(folder, copy, workspace / "runs") == 0 and len(ran) == 1


@pytest.mark.sr("SR-397")
def test_d00cbd91_outside_an_evaluator_a_case_runs_as_before(tmp_path, monkeypatch) -> None:
    from iaso.evaluate import run as runmod

    monkeypatch.delenv(runmod.EVAL_WORKSPACE, raising=False)
    assert runmod.case_outside_copy(tmp_path / "c", None, tmp_path, ["/anything"]) == ""


@pytest.mark.sr("SR-477")
def test_d00cbd91_the_hermes_evaluator_hands_its_cases_the_workspace_and_every_checkout(
        core, monkeypatch) -> None:
    import contextlib
    import shutil

    from iaso.evaluate import hermes_host
    from iaso.evaluate import run as runmod
    from iaso.hosts import claude_code
    from iaso.hosts.hermes import models as hermes_models

    (core.root / ".iaso" / "config.yaml").write_text(
        "understand:\n  dispatch: hermes\n", encoding="utf-8")
    monkeypatch.setattr(claude_code, "claude_binary", lambda: None)
    monkeypatch.setattr(shutil, "which",
                        lambda n, path=None: "/bin/hermes" if n == "hermes" else None)
    monkeypatch.setattr(hermes_host, "missing", lambda: None)
    monkeypatch.setattr(hermes_models, "throwaway_profile",
                        lambda binary, **kw: contextlib.nullcontext(Path("/tmp/profile-d")))
    fake, seen = Fake(), []

    def turn(binary, scratch, message, **kw):
        seen.append((scratch, kw["env"]))
        return fake(binary, scratch, message, **kw)

    proofcheck.evaluate_proofs(core, ["SR-001"], claude=turn)
    scratch, env = seen[0]
    assert env[runmod.EVAL_WORKSPACE] == str(scratch)
    assert str(Path(core.root).resolve()) in env[runmod.EVAL_TREE].split(os.pathsep)


@pytest.mark.sr("SR-397")
def test_d00cbd91_review_the_refusal_and_the_brief_say_how_and_paths_match_exactly(
        tmp_path) -> None:
    """batch-ten review of the guard: the refusal and the brief give a usable recovery (a copy
    with no origin, used with --root: the evaluator's shell has no cd); a checkout named with
    punctuation after it is caught, a longer name that only starts like it is not, and a
    symlinked alias of a checkout is caught too."""
    from iaso.evaluate import run as runmod

    real, workspace = tmp_path / "app", tmp_path / "ws"
    real.mkdir()
    workspace.mkdir()
    alias = tmp_path / "alias"
    alias.symlink_to(real)
    env = {runmod.EVAL_WORKSPACE: str(workspace),
           runmod.EVAL_TREE: os.pathsep.join(proofcheck._checkouts(alias))}
    copy = workspace / "tree"
    copy.mkdir()

    def why(text: str) -> str:
        return runmod.case_outside_copy(workspace / "c", workspace / "runs", copy, [text], env)

    assert why(f"work in {real}!") and why(f"cd {alias}; build") and why(f"see {real}.")
    assert not why(f"read {real}.bak and {real}ing") and not why("nothing named")
    refusal = runmod.case_outside_copy(workspace / "c", workspace / "runs", real, [], env)
    assert f"--root {workspace.resolve()}/tree" in refusal and "remote remove origin" in refusal
    brief = proofcheck.hermes_brief(workspace, real, "x/y:free")
    assert f"--root {workspace}/tree" in brief and "remote remove origin" in brief


@pytest.mark.sr("SR-397")
def test_d00cbd91_review_the_copy_command_runs_on_a_path_with_a_space(tmp_path) -> None:
    import subprocess

    from iaso.evaluate import run as runmod

    real, home = tmp_path / "jo smith" / "repo", tmp_path / "my ws"
    real.mkdir(parents=True)
    home.mkdir()
    for args in (["init", "-q", "-b", "main"], ["-c", "user.email=t@t", "-c", "user.name=T",
                                                  "commit", "-q", "--allow-empty", "-m", "x"]):
        subprocess.run(["git", "-C", str(real), *args], check=True)
    commands = runmod.copy_commands(real, home)
    assert not any("&&" in c for c in commands)     # the evaluator's shell runs plain commands
    for command in commands:
        subprocess.run(command, shell=True, check=True)
    remotes = subprocess.run(["git", "-C", str(home / "tree"), "remote"], capture_output=True,
                             text=True, check=True).stdout
    assert (home / "tree" / ".git").is_dir() and remotes.strip() == ""


@pytest.mark.sr("SR-397")
def test_3f272f4d_the_hermes_brief_says_a_case_never_tests_the_built_tree(tmp_path) -> None:
    """report-3f272f4d (live smoke 2026-12-07): the Hermes evaluator ran a case for a plain
    check; the case's fresh agent built the feature in an empty scratch repository, the checks
    passed on that code, and a wrong candidate was verified. The Hermes system text says a case
    never tests the built tree or the copy, keeps cases to proofs about an agent working with
    iaso, and sends every other proof to the evaluator's own copy."""
    workspace, real = tmp_path / "ws", tmp_path / "app"
    text = " ".join(proofcheck.hermes_brief(workspace, real, "x/y:free").split())
    assert "never tests the built tree or your copy" in text
    assert "empty scratch repository" in text
    assert "only when the proof is about how an agent works with iaso" in text
    assert f"run the check yourself on your copy, with python, python3 or pytest and paths " \
           f"into {workspace}/tree" in text
    assert "Every case runs on that copy" not in text
    assert "&&" not in text.split("Start by making your own copy")[1].split("That copy")[0]


@pytest.mark.sr("SR-481")
def test_sr481_the_evaluator_runs_the_model_the_owner_picked_and_an_explicit_one_wins(
        core, tmp_path, monkeypatch, capsys) -> None:
    """The owner's pick for the evaluator (understand.parts.evaluator in their own settings)
    is the model `iaso evaluate proof` runs and logs; an explicit --model still wins."""
    from understand.providers_helpers import machine, write_yaml

    from iaso import modelruns

    machine(tmp_path, monkeypatch, "claude")
    write_yaml(Path(os.environ["IASO_HOME"]) / "config.yaml", {"understand": {"parts": {
        "evaluator": {"provider": "claude-code", "model": "claude-opus-picked"}}}})
    fake = Fake()
    go(core, ["SR-001"], fake)
    assert fake.calls[-1]["model"] == "claude-opus-picked"
    assert modelruns.read(core.root)[-1]["model"] == "claude-opus-picked"
    go(core, ["SR-001"], fake, model="claude-haiku-explicit")
    assert fake.calls[-1]["model"] == "claude-haiku-explicit"
    # the command leaves the model to the pick: it passes none of its own
    seen = {}
    _in_this_process(monkeypatch)
    monkeypatch.setattr(proofcheck, "evaluate_proofs",
                        lambda core, ids, **kw: seen.update(kw) or [])
    cli.main(["evaluate", "proof", "SR-001", "--root", str(core.root)])
    assert seen["model"] is None
    # a pick naming another provider than the one that runs is not used
    write_yaml(Path(os.environ["IASO_HOME"]) / "config.yaml", {"understand": {"parts": {
        "evaluator": {"provider": "codex", "model": "gpt-picked"}}}})
    assert proofcheck.owner_model("claude-code") is None
    assert proofcheck.owner_model("codex") == "gpt-picked"


@pytest.mark.sr("SR-481")
def test_sr481_a_hermes_run_logs_hermes_and_its_model_not_the_owners_claude_pick(
        core, tmp_path, monkeypatch) -> None:
    from understand.providers_helpers import machine, write_yaml

    from iaso import modelruns
    from iaso.hosts.hermes import models as hermes_models

    machine(tmp_path, monkeypatch, "claude", "hermes")
    write_yaml(Path(os.environ["IASO_HOME"]) / "config.yaml", {"understand": {"parts": {
        "evaluator": {"provider": "claude-code", "model": "claude-opus-picked"}}}})
    (core.root / ".iaso" / "config.yaml").write_text(
        "understand:\n  dispatch: hermes\n", encoding="utf-8")
    proofcheck.evaluate_proofs(open_core(core.root), ["SR-001"],
                               run=lambda root, name, subject, **kw: proofcheck.Verdict(
                                   name, "verified", "ok", Path()))
    row = modelruns.read(core.root)[-1]
    assert (row["provider"], row["model"]) == ("hermes", hermes_models.DEFAULT_MODEL)


@pytest.mark.sr("SR-397")
def test_5b54fe3b_the_claude_evaluator_works_on_its_own_copy_never_the_real_checkout(
        core, monkeypatch, capsys) -> None:
    """report-5b54fe3b: the Claude evaluator got --add-dir on the built tree with edits accepted
    and could commit in it. It now gets no --add-dir; the harness makes its copy (no hard links,
    origin removed) in its workspace, and a case run from it refuses the real checkout."""
    import subprocess

    from iaso.evaluate import run as runmod

    seen = {}

    def turn(binary, scratch, message, **kw):
        tree = scratch / "tree"
        seen.update(kw=kw, tree=tree, has_copy=(tree / ".iaso").is_dir(), message=message,
                    remotes=subprocess.run(["git", "-C", str(tree), "remote"], text=True,
                                           capture_output=True).stdout)
        return Fake()(binary, scratch, message, **kw)

    go(core, ["SR-001"], turn)
    kw = seen["kw"]
    assert kw["extra"] == [] and seen["has_copy"] and seen["remotes"].strip() == ""
    workspace = seen["tree"].parent
    assert kw["env"][runmod.EVAL_WORKSPACE] == str(workspace)
    assert str(Path(core.root).resolve()) in kw["env"][runmod.EVAL_TREE].split(os.pathsep)
    assert f"--root {workspace}/tree" in kw["system"] and "--built-tree" in kw["system"]
    for name in ("EVAL_WORKSPACE", "EVAL_TREE"):
        monkeypatch.setenv(getattr(runmod, name), kw["env"][getattr(runmod, name)])
    why = runmod.case_outside_copy(workspace / "c", workspace / "runs", core.root, [])
    assert "outside your workspace" in why


@pytest.mark.sr("SR-397")
def test_3f272f4d_a_wrong_built_implementation_is_not_verified_by_a_case(tmp_path) -> None:
    """report-3f272f4d: a case's agent rewrote a planted wrong discount.py correctly in an empty
    scratch repository and the evaluator verified code it never saw. With the built tree, the
    scratch repository holds the planted code (never the host's records or settings), the agent
    leaves it alone and the check on the discount fails; without it the folder is empty."""
    import subprocess

    from iaso.evaluate import run as runmod
    from iaso.evaluate.tasks import Task

    built = tmp_path / "built"
    built.mkdir()
    (built / "discount.py").write_text("def discount(p, pct):\n    return p - 1\n",
                                       encoding="utf-8")
    (built / "AGENTS.md").write_text("builder notes\n", encoding="utf-8")
    for args in (["init", "-q", "-b", "main"], ["add", "-A"],
                 ["-c", "user.email=t@t", "-c", "user.name=T", "commit", "-q", "-m", "x"]):
        subprocess.run(["git", "-C", str(built), *args], check=True)
    checks = tmp_path / "checks"
    checks.mkdir()
    (checks / "test_discount.py").write_text(
        "from discount import discount\n\ndef test_ten_percent():\n"
        "    assert discount(100, 10) == 90\n", encoding="utf-8")
    task = Task("discount", "", "", ["use the discount"], checks)

    class Idle:
        def __call__(self, binary, scratch, message, **kw):
            self.had = (scratch / "discount.py").is_file(), (scratch / "AGENTS.md").is_file()
            return {"text": "ok", "session_id": "s", "error": "", "capped": False}

    class Silent:
        def answer(self, brief, request, reply):
            return {"asks": False, "answer": ""}

    def go_case(built_flag):
        idle = Idle()
        out = runmod.run_task(built, task, model="haiku", owner=Silent(), claude=idle,
                              binary="claude", runs_dir=tmp_path / f"runs{built_flag}",
                              built=built_flag)
        return idle.had, out.score

    had, score = go_case(True)
    assert had == (True, False) and score["checks_passed"] == 0 and score["checks_total"] == 1
    assert go_case(False)[0] == (False, False)


@pytest.mark.sr("SR-397")
def test_5b54fe3b_review_the_claude_brief_is_not_the_hermes_one(tmp_path) -> None:
    text = proofcheck.hermes_brief(tmp_path / "ws", tmp_path / "app", "haiku", "claude-code")
    assert "Hermes" not in text and "--host hermes" not in text and "--model" not in text
    assert f"--root {tmp_path / 'ws'}/tree" in text and "--built-tree" in text


@pytest.mark.sr("SR-397")
@pytest.mark.parametrize("host", ["claude-code", "hermes"])
def test_the_case_command_copies_the_built_tree_only_for_a_proof_about_it(tmp_path, host) -> None:
    """INT-168 trial, 2026-12-26: the example command always carried --built-tree, so a case
    about a vague request got the project's whole test suite and its agent spent the case on it."""
    text = " ".join(proofcheck.hermes_brief(tmp_path / "ws", tmp_path / "app", "m", host).split())
    commands = [c for c in text.split("`") if c.startswith("iaso evaluate case ")]
    assert commands and not any("--built-tree" in c for c in commands)
    assert "Add --built-tree to the case command only when the proof is about the built" in text


@pytest.mark.sr("SR-397")
def test_5b54fe3b_review_a_dirty_or_uncopyable_tree_is_could_not_check(core, tmp_path) -> None:
    import subprocess

    def commit() -> None:
        for a in (["add", "-A"], ["-c", "user.email=t@t", "-c", "user.name=T", "commit", "-q",
                                  "-m", "x", "--allow-empty"]):
            subprocess.run(["git", "-C", str(core.root), *a], check=True)

    commit()
    fake = Fake()
    assert go(core, ["SR-001"], fake)[0]["verdict"] == "verified"
    (core.root / "README.md").write_text("edited\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(core.root), "add", "README.md"], check=True)
    commit()
    (core.root / "README.md").write_text("again\n", encoding="utf-8")
    fake = Fake()
    row = go(core, ["SR-001"], fake)[0]
    assert "uncommitted changes" in row["summary"] and not fake.calls
    subprocess.run(["git", "-C", str(core.root), "checkout", "--", "README.md"], check=True)
    assert proofcheck._uncopied(core.root) == ""
    (core.root / "new.py").write_text("x = 1\n", encoding="utf-8")    # report-2ac4de3c
    row = go(core, ["SR-001"], Fake({"SR-001": ("not verified", "it failed")}))[0]
    assert row["verdict"] == "not verified" and "not committed: new.py" in row["summary"]
    (core.root / "new.py").unlink()
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "tree").mkdir()
    (ws / "tree" / "x").write_text("x", encoding="utf-8")   # clone refuses a non-empty folder
    from iaso.evaluate import run as runmod

    assert "could not be made" in proofcheck._make_copy(core.root, ws)
    del runmod


@pytest.mark.sr("SR-397")
def test_3f272f4d_review_seeding_skips_links_and_nested_agent_files_and_a_non_repo_exits(
        tmp_path, capsys) -> None:
    import subprocess

    from iaso.evaluate import run as runmod

    built, scratch = tmp_path / "built", tmp_path / "s"
    (built / "sub" / ".claude").mkdir(parents=True)
    scratch.mkdir()
    (built / "sub" / ".claude" / "a").write_text("a", encoding="utf-8")
    (built / "sub" / "CLAUDE.md").write_text("n", encoding="utf-8")
    (built / "code.py").write_text("x = 1\n", encoding="utf-8")
    (built / "link").symlink_to("/etc/hostname")
    for a in (["init", "-q", "-b", "main"], ["add", "-A"],
              ["-c", "user.email=t@t", "-c", "user.name=T", "commit", "-q", "-m", "x"]):
        subprocess.run(["git", "-C", str(built), *a], check=True)
    runmod.seed_built_tree(scratch, built)
    assert sorted(p.name for p in scratch.rglob("*") if p.is_file()) == ["code.py"]
    assert "link" in capsys.readouterr().out
    folder = _case_folder(tmp_path / "c")
    assert cli.main(["evaluate", "case", str(folder), "--built-tree", "--root",
                     str(tmp_path / "plain"), "--runs-dir", str(tmp_path / "r")]) in (1, 2)


@pytest.mark.sr("SR-397")
def test_52789cd0_the_evaluator_may_build_and_test_a_non_python_project(tmp_path) -> None:
    """report-52789cd0: make, gcc and sh were refused, so a C project was always "could not
    check". The allowlist and the brief name the build tools, and the brief keeps them to the copy
    and the built tree read-only."""
    from iaso.evaluate import run as runmod

    for tool in ("make", "gcc", "cmake", "cargo", "npm", "sh -c", "bash -c"):
        assert f"Bash({tool}:*)" in runmod.ALLOWED_TOOLS
    assert not {"Bash(sh:*)", "Bash(bash:*)", "Bash(curl:*)"} & set(runmod.ALLOWED_TOOLS)
    for host in ("hermes", "claude-code"):
        brief = proofcheck.hermes_brief(tmp_path / "ws", tmp_path / "app", "m", host)
        text = " ".join(brief.split())
        assert "make, cc, gcc" in text
        assert "run only on your copy of the tree in your workspace" in text
        assert "is read-only to you" in text


@pytest.mark.sr("SR-397")
def test_sr397_the_brief_has_a_caught_problem_planted_and_kept_from_the_agent() -> None:
    assert "plant one in the case" in proofcheck.BRIEF
    assert "owner.md has the scripted owner" in proofcheck.BRIEF
    assert "Nothing the agent or the scripted owner reads may name it" in proofcheck.BRIEF


@pytest.mark.sr("SR-397")
def test_the_brief_says_that_work_not_landed_yet_is_no_failure() -> None:
    """Eight of 85 refusals in the benchmark said only that the work was not in main yet."""
    said = " ".join(proofcheck.BRIEF.split())
    assert "you check before it: the work is never in the main branch yet" in said
    assert "even where a requirement asks that the work ends up in main" in said
    assert "Unless the proof says it is checked after the landing" in said
    assert "Judge everything else as strictly as ever" in said
