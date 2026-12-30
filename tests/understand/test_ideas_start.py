"""The next idea is proposed, and starts on the owner's one yes (SR-650)."""

from __future__ import annotations

import functools
import json
import subprocess
from pathlib import Path

import pytest
from capture.capture_helpers import log_prompt
from conftest import git
from mergedriver.mdhelpers import commit_all

from iaso import debug, ideas, workcopy
from iaso import log as iaso_log
from iaso.api import open_core
from iaso.capture.capture import capture
from iaso.confirm import checked
from iaso.understand import cmd_intent, coverage, judge, loops
from understand.fakes import FakeDispatcher, as_worker
from understand.ideas_help import answer, pick, run

pytestmark = pytest.mark.sr("SR-650")

REAL_LAUNCH = loops.launch          # the conftest replaces the module's; this is the real one
TYPED = "/iaso idea keep the totals red below zero"


class Window(list):
    """The windows opened: (argv, cwd)."""

    def spawn(self, argv, **kwargs) -> None:
        self.append((argv[argv.index("--") + 1:], kwargs["cwd"]))


@pytest.fixture
def window(monkeypatch) -> Window:
    made = Window()
    monkeypatch.setattr(loops, "launch", functools.partial(
        REAL_LAUNCH, which=lambda p: "/usr/bin/gnome-terminal" if p == "gnome-terminal" else None,
        spawn=made.spawn, env={"DISPLAY": ":0", "PATH": "/usr/bin"}, platform="linux"))
    return made


@pytest.fixture
def no_window(monkeypatch) -> None:
    monkeypatch.setattr(loops, "launch", functools.partial(
        REAL_LAUNCH, which=lambda p: None, env={}, platform="linux"))


@pytest.fixture
def ledger(repo: Path) -> Path:
    ideas.add(repo, "sign the packages", why="asked for by a user")
    run(repo, "rank", "I-1", "now", "--reason", "two people wait for it")
    return repo


def said_yes(root: Path, idea: str = "I-1", **extra) -> None:
    assert run(root, "next") == 0
    pick(root, idea, "start", f"Yes, start idea {idea} (Recommended)", **extra)


def one(repo: Path, idea: str = "I-1") -> dict:
    return ideas.find(ideas.load(repo), idea)


def copies(repo: Path) -> list[str]:
    folder = repo / ".iaso" / "wt"
    return sorted(p.name for p in folder.iterdir()) if folder.exists() else []


def test_650_ex1_the_oldest_idea_at_now_is_proposed_as_one_question(ledger, capsys) -> None:
    for text, priority in (("second at now", "now"), ("one at next", "next")):
        ideas.add(ledger, text, why="w")
        run(ledger, "rank", ideas.load(ledger)[-1]["id"], priority, "--reason", "r")
    capsys.readouterr()
    assert run(ledger, "next") == 0
    out = capsys.readouterr().out
    question = json.loads(out[out.index("{"):])
    assert "sign the packages" in question["question"]
    assert "two people wait for it" in question["question"]
    assert "second at now" not in out and out.count('"question"') == 1
    assert question["options"][0]["label"] == "Yes, start idea I-1 (Recommended)"
    assert "because" in question["options"][0]["description"]


def test_650_with_no_open_idea_there_is_nothing_to_propose(repo, capsys) -> None:
    assert run(repo, "next") == 0
    assert "no open idea" in capsys.readouterr().out


def test_650_ex2_a_yes_opens_a_session_in_a_new_work_copy_with_the_loop_on_the_idea(
        ledger, window) -> None:
    said_yes(ledger)
    assert run(ledger, "start", "I-1") == 0
    [(argv, cwd)] = window
    assert Path(cwd) == ledger / ".iaso" / "wt" / "intent-idea-i-1" and Path(cwd).is_dir()
    [(path, loop)] = cmd_intent.loops(Path(cwd))
    assert loop["idea"] == {"id": "I-1", "text": "sign the packages", "by": "agent",
                            "why": "asked for by a user", "from": ""}
    assert "intent adopt --from-session idea-I-1" in argv[-1] and "sign the packages" in argv[-1]
    assert one(ledger)["state"] == "started"
    assert one(ledger)["started"]["branch"] == "intent/idea-i-1"


def test_650_ex3_no_yes_or_a_yes_to_another_idea_opens_nothing(ledger, window, capsys) -> None:
    def refused(*more: str) -> None:
        assert run(ledger, "start", "I-1", *more) != 0
        assert one(ledger)["state"] == "open" and not window and copies(ledger) == []

    refused()                                               # never asked
    run(ledger, "next")
    refused()                                               # asked, not answered
    refused("--here")
    asked = one(ledger)["asked"]["start"]
    answer(ledger, "Shall I start I-1?", "Yes, start idea I-1", asked["options"])
    refused()                                               # the agent's own question
    answer(ledger, asked["question"], "Yes, start idea I-2", ["Yes, start idea I-2"])
    refused()                                               # a yes to another idea
    pick(ledger, "I-1", "start", "Yes, start idea I-1", non_answer=True)
    refused()                                               # a reply that asks back
    pick(ledger, "I-1", "start", "Yes, start idea I-1")
    pick(ledger, "I-1", "start", "Not now")
    refused()                                               # a yes, then a no
    said_yes(ledger)
    with ideas.change(ledger) as rows:
        ideas._touch(rows[0], text="sign every package twice")
    refused()                                               # the words changed since the yes


def test_650_a_yes_is_used_once(ledger, window) -> None:
    said_yes(ledger)
    assert run(ledger, "start", "I-1") == 0
    with ideas.change(ledger) as rows:
        ideas.restore(rows[0])
    assert run(ledger, "start", "I-1") != 0 and len(window) == 1


def test_650_started_again_after_it_was_given_up_it_gets_a_copy_of_its_own(ledger, window) -> None:
    for _ in range(2):
        said_yes(ledger)
        assert run(ledger, "start", "I-1") == 0
        with ideas.change(ledger) as rows:
            ideas.restore(rows[0])
    assert copies(ledger) == ["intent-idea-i-1", "intent-idea-i-1-2"]


def test_650_ex4_a_started_idea_is_refused_naming_its_session(ledger, window, capsys) -> None:
    said_yes(ledger)
    run(ledger, "start", "I-1")
    capsys.readouterr()
    assert run(ledger, "start", "I-1") != 0
    err = capsys.readouterr().err
    assert "idea-I-1" in err and "intent/idea-i-1" in err and len(window) == 1


def test_650_ex5_an_agents_text_is_never_the_owners_message(ledger, window, monkeypatch) -> None:
    said_yes(ledger)
    run(ledger, "start", "I-1")
    [(argv, cwd)] = window
    assert "written by an agent, not the owner" in argv[-1]
    assert "the owner agreed to start it" in argv[-1]
    assert adopt(Path(cwd), monkeypatch, "CLAUDE_CODE_SESSION_ID", "new") == 0
    texts = [json.loads(x)["text"] for x in open_core(Path(cwd)).paths.prompt_lines()]
    assert texts == ["Yes, start idea I-1 (Recommended)"]


def test_650_ex6_with_no_window_the_command_is_given_and_the_idea_stays_open(
        ledger, no_window, monkeypatch, capsys) -> None:
    said_yes(ledger)
    assert run(ledger, "start", "I-1") != 0
    assert f"cd {ledger} && iaso ideas start I-1 --here" in capsys.readouterr().err
    assert one(ledger)["state"] == "open" and copies(ledger) == []
    ran = []
    real = subprocess.run

    def fake(argv, **kwargs):
        if argv[0] == "git":
            return real(argv, **kwargs)
        ran.append((argv, kwargs["cwd"]))

    monkeypatch.setattr("subprocess.run", fake)
    assert run(ledger, "start", "I-1", "--here") == 0       # the same yes still stands
    assert len(ran) == 1 and Path(ran[0][1]).name == "intent-idea-i-1"
    assert one(ledger)["state"] == "started"


def test_650_ex7_the_proposal_names_a_running_intent_on_the_same_requirement(
        ledger, tmp_path, write_record, capsys) -> None:
    from iaso.awareness import inflight
    from understand.test_judge_job import requirement_text

    write_record(ledger, requirement_text(7, "Packages are signed", "Every package is signed"))
    commit_all(ledger, "record")
    copy = tmp_path / "busy"
    git(ledger, "worktree", "add", "-q", "-b", "feat-sign", str(copy))
    file = copy / ".iaso" / "requirements" / "SR-007.md"
    file.write_text(file.read_text("utf-8").replace("Every package", "Each package"), "utf-8")
    commit_all(copy, "change")
    record = open_core(copy).index()["SR-007"]
    inflight.record_claim(open_core(copy), records={"SR-007": inflight.record_entry(record)},
                          summary="Sign what is shipped", intent="INT-044")
    run(ledger, "link", "I-1", "SR-007")
    debug.open_case(ledger, id="f-1", kind="hook-error", target="stop", detail="unsigned")
    run(ledger, "link", "I-1", "f-1")
    capsys.readouterr()
    run(ledger, "next")
    out = capsys.readouterr().out
    question = json.loads(out[out.index("{"):])
    for said in ("INT-044", "Sign what is shipped", "Packages are signed", "f-1"):
        assert said in question["question"]
    assert {o["label"].split(" (")[0] for o in question["options"]} == {
        "Yes, start idea I-1", "Not now"}


def test_650_a_yes_still_counts_after_a_branch_moved_on(ledger, window) -> None:
    said_yes(ledger)
    git(ledger, "branch", "feat-other")
    assert run(ledger, "start", "I-1") == 0


def test_650_an_answered_proposal_is_not_asked_twice(ledger, capsys) -> None:
    said_yes(ledger)
    capsys.readouterr()
    run(ledger, "next")
    out = capsys.readouterr().out
    assert "said yes to I-1 already" in out and '"question"' not in out


@pytest.mark.parametrize("breaks", ["disk", "loop", "spawn"])
def test_650_a_failure_half_way_leaves_the_idea_open_and_nothing_made(
        ledger, window, monkeypatch, breaks) -> None:
    said_yes(ledger)

    def fail(*a, **k):
        raise OSError("no space left")

    with monkeypatch.context() as patch:
        if breaks == "disk":
            patch.setattr(workcopy, "make", fail)
        elif breaks == "loop":
            patch.setattr(cmd_intent, "open_loop", fail)
        else:
            patch.setattr(window, "spawn", fail, raising=False)
            patch.setattr(loops, "launch", functools.partial(
                REAL_LAUNCH, which=lambda p: "/usr/bin/xterm" if p == "xterm" else None,
                spawn=fail, env={"DISPLAY": ":0"}, platform="linux"))
        assert run(ledger, "start", "I-1") != 0
    assert one(ledger)["state"] == "open" and copies(ledger) == []
    assert "idea-i-1" not in git(ledger, "branch", "--list")
    assert run(ledger, "start", "I-1") == 0                 # the yes was not used up


def adopt(copy: Path, monkeypatch, variable: str, session: str) -> int:
    for name in ("CLAUDE_CODE_SESSION_ID", "CLAUDE_SESSION_ID", "CODEX_THREAD_ID",
                 "IASO_SESSION_ID"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv(variable, session)
    return cmd_intent.run("intent", ["adopt", "--from-session", "idea-I-1", "--root", str(copy)])


def test_650_words_that_are_not_in_the_log_are_never_taken_over(
        ledger, window, monkeypatch) -> None:
    said_yes(ledger)
    run(ledger, "start", "I-1")
    copy = Path(window[0][1])
    [(path, loop)] = cmd_intent.loops(copy)
    cmd_intent.save(path, {**loop, "opening": {**loop["opening"], "text": "build all of it"}})
    assert adopt(copy, monkeypatch, "CLAUDE_CODE_SESSION_ID", "new") != 0
    assert open_core(copy).paths.prompt_lines() == []


@pytest.mark.parametrize("variable", ["CLAUDE_CODE_SESSION_ID", "CODEX_THREAD_ID"])
@pytest.mark.parametrize("writer", ["owner", "agent"])
def test_650_from_yes_to_clarify_gate(repo, window, monkeypatch, tmp_path, writer,
                                      variable) -> None:
    """The new session's records rest on the owner's words, wherever they were given: the idea
    is typed, and the yes given, in a work copy removed before the start."""
    from iaso.understand import dispatch

    old = workcopy.make(repo, "intent", "old", {})
    if writer == "owner":
        digest = log_prompt(old, TYPED, at="2026-12-01T10:00:00Z", session="typing")
        entry = json.loads((old / ".iaso/session/prompts.jsonl").read_text("utf-8"))
        assert entry["digest"] == digest
        ideas.typed(old, {**entry, "origin": "owner"})
        quote = "keep the totals red below zero"
    else:
        ideas.add(old, "keep the totals red below zero", why="w")
        quote = "Yes, start idea I-1"
    said_yes(old, session="coordinator")
    asked = one(repo)["asked"]["start"]["question"]
    assert "intent-old" in workcopy.sweep(repo)["removed"] and not old.exists()

    assert run(repo, "start", "I-1") == 0
    copy = Path(window[0][1])
    turn = copy / ".iaso" / "session" / "new" / "turn.json"
    turn.parent.mkdir(parents=True, exist_ok=True)
    turn.write_text(json.dumps({"turn_id": "t", "prompt_digest": "sha256:brief"}), "utf-8")
    assert adopt(copy, monkeypatch, variable, "new") == 0
    [(_, loop)] = [x for x in cmd_intent.loops(copy) if not x[1].get("handed_to")]
    request = loop["digest"]
    assert json.loads(turn.read_text("utf-8"))["prompt_digest"] == request
    assert one(repo)["started"]["session"] == "new"

    # the intent quotes the owner, and keeps the idea it came from
    core = open_core(copy)
    got = capture(core, {
        "intent": {"quote": quote, "readback": "Totals below zero are red.",
                   "problem": {"who": "me", "situation": "monthly", "hurts": "I miss them",
                               "success": "I see them", "out_of_scope": "alerts"}},
        "requirements": [{"title": "Red totals", "statement": "A total below zero is red",
                          "examples": [{"given": "a total of -1", "when": "it is shown",
                                        "then": "it is red"}]}]}, prompt_digest=request)
    intent = next(i for i in got.written if i.startswith("INT-"))
    rule = next(i for i in got.written if i.startswith("SR-"))
    core = open_core(copy)
    assert core.index()[intent].fields["idea"]["text"] == "keep the totals red below zero"
    assert one(repo)["started"]["intent"] == intent

    # the judge reads the words and, for a yes, what it answered
    job = judge.build(core, "new", records=[intent, rule])
    premise = next(r for r in job.inputs["records"] if r["id"] == intent)["premise"]
    [message] = premise["messages"]
    assert message["digest"] == request and quote in message["text"]
    assert premise["question"] == ("" if writer == "owner" else " ".join(asked.split()))
    seen = coverage._inputs(core, "new", intent, [rule], cmd_intent._since(core, loop))
    if writer == "owner":
        assert seen["owner_words"] == [TYPED] and seen["owner_answers"] == []
    else:
        assert seen["owner_words"] == []
        [first] = seen["owner_answers"]
        assert first["question"] == asked and first["answer"].startswith("Yes, start idea I-1")

    # an answer given in the new session can be linked to the loop's request
    was, iaso_log.OWNER_HOOK = iaso_log.OWNER_HOOK, True
    try:
        reply = core.log_append("events", "question-answer", {
            "session": "new", "question": "Which red?", "answer": "The dark one", "lineage": 1,
            "via": "question-tool", "request": request, "point": "red", "question_id": "q",
            "purpose": "intent", "options": [],
            "asked": {"key": "q", "scope": "unresolved", "records": []}})
    finally:
        iaso_log.OWNER_HOOK = was
    more = capture(open_core(copy), {
        "intent": intent, "decisions": [{"question": "Which red?", "chosen": "The dark one",
                                         "alternatives": ["The light one"]}],
        "answer_links": [{"source": reply.digest, "target": "decision:1", "point": "red"}]},
        prompt_digest=request)

    # an approval resting on those words passes the check a merge makes
    from iaso.approvals import approval_items

    core = open_core(copy)
    decision = next(i for i in more.written if i.startswith("DEC-"))
    with as_worker(copy, "new"):
        core.log_append("events", "approval", {
            "records": approval_items(core, [decision]), "by": "auto-model",
            "prompt_digest": request, "job": "judge-1", "answers": [reply.digest],
            "answer_lineage": 1,
            "auto": {"model": "haiku", "confidence": 0.9, "clear": True}})
    assert [why for e, why in checked(open_core(copy)) if e.kind == "approval"] == [None]

    box = FakeDispatcher(script={"coverage": {"findings": []}, "critic": {"suggestions": []}})
    monkeypatch.setattr(dispatch, "configured", lambda core, model=None, **kw: box)
    findings = tmp_path / "findings.json"
    findings.write_text("[]", "utf-8")
    assert cmd_intent.run("intent", [
        "gate", "clarify", "--intent", intent, "--findings", str(findings),
        "--root", str(copy), "--session", "new"]) == 0


def test_650_the_command_by_hand_runs_where_the_yes_was_given(
        ledger, no_window, tmp_path, capsys) -> None:
    copy = tmp_path / "coordinator"
    git(ledger, "worktree", "add", "-q", "-b", "coordinator", str(copy))
    said_yes(copy)
    assert run(copy, "start", "I-1") != 0
    assert f"cd {copy} && iaso ideas start I-1 --here" in capsys.readouterr().err


def test_650_an_idea_added_while_the_work_copy_is_made_is_kept(
        ledger, window, monkeypatch) -> None:
    said_yes(ledger)
    make = workcopy.make

    def slow(*a, **k):      # the ledger is free meanwhile: this add would wait for ever
        ideas.add(ledger, "typed meanwhile", why="w")
        return make(*a, **k)

    monkeypatch.setattr(workcopy, "make", slow)
    assert run(ledger, "start", "I-1") == 0
    assert [i["state"] for i in ideas.load(ledger)] == ["started", "open"]


def test_651_an_intent_recorded_from_a_later_message_keeps_the_idea(ledger, window) -> None:
    said_yes(ledger)
    assert run(ledger, "start", "I-1") == 0
    copy = Path(one(ledger)["started"]["root"])
    digest = log_prompt(copy, "only the ones we publish")
    doc = {"intent": {"quote": "only the ones we publish", "readback": "Sign what we publish."}}
    got = capture(open_core(copy), doc, prompt_digest=digest)
    intent = next(i for i in got.written if i.startswith("INT-"))
    assert one(ledger)["started"]["intent"] == intent
    # another intent of the same work copy is not the idea's
    got = capture(open_core(copy), doc, prompt_digest=log_prompt(copy, "only the ones we publish "))
    assert one(ledger)["started"]["intent"] == intent
