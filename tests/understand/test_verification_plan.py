"""INT-177: verification is agreed before anything is built. Acceptance tests of SR-620 (the
verification plan before the plan gate), SR-622 (real-environment probes) and the coverage
judge's finding for unwritten assumptions (SR-621 EX-3).

The step is ``iaso intent verify --intent INT-###``: ``--show`` prints one line per requirement
and per assumption (``<ID>: <check> | by <tests|probe|evaluator|owner> | when <before planning|
at build|before landing>``) and marks the plan shown; ``--line ID --check --by --when`` changes
a line (the owner's change through the question tool); ``--probe-summary`` and
``--probe-output`` record a probe; ``--runs-on this-machine|cloud-vm|docker|unavailable`` says
where it can run; ``--ask-skip`` prints the question-tool JSON asking to skip a probe. An
assumption is a decision deriving from the intent that carries a check (``iaso decide --check``).
The plan gate, run with a plan file, refuses while the plan was not shown, a change since it was
shown is not shown, or a probe line has no result."""

# ruff: noqa: F811 - fixtures imported from the sibling test modules
from __future__ import annotations

import io
import json
import re
from pathlib import Path
from typing import Any

import pytest

from iaso.api import open_core
from iaso.capture import records
from iaso.hosts.claude_code import question_answer
from understand.fakes import FakeDispatcher, no_design, owner_answers_plan
from understand.test_clarification_stage import (  # noqa: F401 - the fixtures of the loop
    BOTH,
    SESSION,
    _clarify,
    _gaps,
    _loop,
    _run,
    intent,
    models,
)

LINE = re.compile(r"\| by (tests|probe|evaluator|owner) \| when (before planning|at build|"
                  r"before landing)")


@pytest.fixture
def assumption(intent: Path) -> str:
    """DEC-###: 'a pane draws in the terminal UI', recorded with its check."""
    got = records.decide(open_core(intent), "Does the pane draw in the terminal UI?", "yes",
                         ["no"], derives_from=["INT-001"],
                         check="draw the pane in a real terminal session")
    return got.id


def _verify(repo: Path, *argv: str) -> int:
    return _run(repo, "verify", "--intent", "INT-001", *argv)


def _gate(repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
          capsys: pytest.CaptureFixture) -> list[str]:
    """The plan gate's arguments with a plan covering every example, clarify having passed."""
    from iaso.browser import launch

    monkeypatch.setattr(launch, "_start", lambda root, token: "http://127.0.0.1:51820")
    monkeypatch.setattr(launch.webbrowser, "open", lambda url: True)
    assert _clarify(repo, tmp_path) == 0
    body = tmp_path / "preview.md"
    body.write_text("## Today and after landing\n\nToday nothing. After landing, it works.\n",
                    encoding="utf-8")
    plan = tmp_path / "plan.md"
    plan.write_text(BOTH, encoding="utf-8")
    flags = ["--intent", "INT-001", "--plan-file", str(plan), "--preview-file", str(body)]
    capsys.readouterr()
    assert _run(repo, "review-plan", *flags) == 0
    candidate = json.loads(capsys.readouterr().out)
    out = tmp_path / "plan-findings.json"
    out.write_text(json.dumps({"revision": candidate["revision"], "findings": []}))
    return ["gate", "plan", *flags, "--findings", str(out)]


@pytest.fixture
def gate(intent: Path, models: FakeDispatcher, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
         capsys: pytest.CaptureFixture) -> list[str]:
    args = _gate(intent, tmp_path, monkeypatch, capsys)
    models.script = {"planscope": {"findings": []}}
    return args


def _answer(root: Path, question: dict[str, Any], label: str) -> None:
    asked = {"questions": [question]}
    payload = {"session_id": SESSION, "cwd": str(root), "hook_event_name": "PostToolUse",
               "tool_name": "AskUserQuestion", "tool_input": asked,
               "tool_response": {**asked, "answers": {question["question"]: label}}}
    question_answer.main(stdin=io.StringIO(json.dumps(payload)), stdout=io.StringIO(),
                         root=root)


def _show(repo: Path, answer: str = "Yes, check it this way") -> int:
    """``verify --show`` and the owner's answer to the question it made."""
    code = _verify(repo, "--show")
    owner_answers_plan(repo, SESSION, answer=answer)
    return code


# SR-620 -----------------------------------------------------------------------------------

@pytest.mark.sr("SR-620")
def test_sr620_ex1_the_owner_sees_one_line_per_requirement_and_assumption(
        intent: Path, assumption: str, capsys: pytest.CaptureFixture) -> None:
    assert _show(intent) == 0
    out = capsys.readouterr().out
    shown = [ln for ln in out.splitlines() if ln.startswith(("SR-040", "SR-041", assumption))]
    assert len(shown) == 3 and all(LINE.search(ln) for ln in shown), out


@pytest.mark.sr("SR-620")
def test_sr620_ex2_a_check_changed_to_a_probe_before_planning_holds_the_gate_until_it_ran(
        intent: Path, gate: list[str], tmp_path: Path, capsys: pytest.CaptureFixture) -> None:
    assert _verify(intent, "--line", "SR-040", "--check", "see the pane in a real terminal",
                   "--by", "probe", "--when", "before planning") == 0
    assert _show(intent) == 0
    shown = [ln for ln in capsys.readouterr().out.splitlines() if ln.startswith("SR-040")]
    assert "by probe | when before planning" in shown[0]
    assert _run(intent, *gate) == 1
    err = capsys.readouterr().err
    assert "SR-040" in err and "probe" in err
    shot = tmp_path / "pane.txt"
    shot.write_text("colours drew\n", encoding="utf-8")
    assert _verify(intent, "--line", "SR-040", "--probe-summary", "colours drew",
                   "--probe-output", str(shot)) == 0
    assert _show(intent) == 0
    # another check again: what the first one saw says nothing about it
    assert _verify(intent, "--line", "SR-040", "--check", "see it in a 40x10 terminal") == 0
    capsys.readouterr()
    assert _show(intent) == 0
    assert "colours drew" not in capsys.readouterr().out
    assert _run(intent, *gate) == 1
    assert "SR-040: the probe before planning has no recorded result" in capsys.readouterr().err
    assert _verify(intent, "--line", "SR-040", "--check", "see it in a 40x10 terminal",
                   "--probe-summary", "it fits", "--probe-output", str(shot)) == 0
    assert _show(intent) == 0
    assert _run(intent, *gate) == 0


@pytest.mark.sr("SR-620")
def test_sr620_ex3_a_plan_never_shown_refuses_the_plan_gate(
        intent: Path, gate: list[str], capsys: pytest.CaptureFixture) -> None:
    assert _run(intent, *gate) == 1
    err = capsys.readouterr().err
    assert "verification plan" in err and "not agreed" in err
    assert _loop(intent)["stages"]["plan"]["state"] == "open"


@pytest.mark.sr("SR-620")
def test_sr620_ex4_a_shown_plan_with_every_change_passes_with_no_approval_question(
        intent: Path, gate: list[str], capsys: pytest.CaptureFixture) -> None:
    assert _show(intent) == 0
    assert _verify(intent, "--line", "SR-041", "--by", "evaluator", "--when",
                   "before landing") == 0
    assert _run(intent, *gate) == 1                 # the change was made after the owner saw it
    assert "verification plan" in capsys.readouterr().err
    assert _show(intent) == 0
    capsys.readouterr()
    assert _run(intent, *gate) == 0
    assert "approve" not in capsys.readouterr().out.lower()   # no separate approval question
    assert _loop(intent)["stages"]["plan"]["state"] == "passed"


# SR-622 -----------------------------------------------------------------------------------

def _probe_line(repo: Path, line: str, *extra: str) -> None:
    assert _verify(repo, "--line", line, "--check", "see it in the real environment",
                   "--by", "probe", "--when", "before planning", *extra) == 0


@pytest.mark.sr("SR-622")
def test_sr622_ex1_the_plan_gate_refuses_until_the_probe_result_is_recorded(
        intent: Path, assumption: str, gate: list[str], tmp_path: Path,
        capsys: pytest.CaptureFixture) -> None:
    _probe_line(intent, assumption)
    assert _show(intent) == 0
    assert _run(intent, *gate) == 1
    assert assumption in capsys.readouterr().err
    out = tmp_path / "terminal.txt"
    out.write_text("pane drew\n", encoding="utf-8")
    assert _verify(intent, "--line", assumption, "--probe-summary", "pane drew",
                   "--probe-output", str(out)) == 0
    assert _show(intent) == 0
    assert _run(intent, *gate) == 0


@pytest.mark.sr("SR-622")
def test_sr622_ex2_a_probe_on_an_os_this_machine_lacks_runs_elsewhere_or_the_loop_stops(
        intent: Path, assumption: str, gate: list[str], tmp_path: Path,
        capsys: pytest.CaptureFixture) -> None:
    _probe_line(intent, assumption, "--runs-on", "unavailable")
    assert _show(intent) == 0
    assert _run(intent, *gate) == 1                  # nothing real to run on: stopped
    assert assumption in capsys.readouterr().err
    out = tmp_path / "docker.txt"
    out.write_text("windows image ran it\n", encoding="utf-8")
    assert _verify(intent, "--line", assumption, "--runs-on", "docker", "--probe-summary",
                   "ran in a windows image", "--probe-output", str(out)) == 0
    assert _show(intent) == 0
    assert _run(intent, *gate) == 0


@pytest.mark.sr("SR-622")
def test_sr622_ex3_only_the_owners_yes_skips_a_probe(
        intent: Path, assumption: str, gate: list[str], capsys: pytest.CaptureFixture) -> None:
    _probe_line(intent, assumption)
    capsys.readouterr()
    assert _verify(intent, "--line", assumption, "--ask-skip", "--reason", "needs a paid VM",
                   "--cost", "ten euros", "--unchecked", "the colours") == 0
    question = json.loads(capsys.readouterr().out)["questions"][0]
    for words in ("needs a paid VM", "ten euros", "the colours"):
        assert words in question["question"]
    yes, no = (o["label"] for o in question["options"][:2])
    _answer(intent, question, no)
    assert _show(intent) == 0
    assert _run(intent, *gate) == 1
    _answer(intent, question, yes)
    assert _show(intent) == 0
    assert _run(intent, *gate) == 0


@pytest.mark.sr("SR-622")
def test_sr622_ex4_the_plan_line_shows_what_the_probe_saw_with_its_output_linked(
        intent: Path, assumption: str, tmp_path: Path, capsys: pytest.CaptureFixture) -> None:
    out = tmp_path / "terminal.txt"
    out.write_text("pane drew\n", encoding="utf-8")
    _probe_line(intent, assumption, "--probe-summary", "the pane drew in colour",
                "--probe-output", str(out))
    capsys.readouterr()
    assert _show(intent) == 0
    line, = [ln for ln in capsys.readouterr().out.splitlines() if ln.startswith(assumption)]
    assert "the pane drew in colour" in line and str(out) in line


@pytest.mark.sr("SR-622")
def test_sr622_ex4_the_question_to_the_owner_links_what_the_probe_printed(
        intent: Path, assumption: str, tmp_path: Path, capsys: pytest.CaptureFixture) -> None:
    out = tmp_path / "terminal.txt"
    out.write_text("pane drew\n", encoding="utf-8")
    _probe_line(intent, assumption, "--probe-summary", "it drew", "--probe-output", str(out))
    capsys.readouterr()
    assert _verify(intent, "--show") == 0
    asked = json.loads(capsys.readouterr().out.splitlines()[-1])["questions"][0]["question"]
    assert f"seen: it drew (what it printed: {out})" in asked


@pytest.mark.sr("SR-622")
def test_sr622_ex1_a_summary_without_its_captured_output_does_not_open_the_gate(
        intent: Path, assumption: str, gate: list[str], tmp_path: Path,
        capsys: pytest.CaptureFixture) -> None:
    _probe_line(intent, assumption, "--probe-summary", "pane drew")
    assert _show(intent) == 0
    assert _run(intent, *gate) == 1
    err = capsys.readouterr().err
    assert assumption in err and "--probe-output" in err
    assert _verify(intent, "--line", assumption, "--probe-output", str(tmp_path / "none")) != 0


@pytest.mark.sr("SR-620")
def test_sr620_a_check_after_landing_needs_a_reason_the_owner_sees(
        intent: Path, assumption: str, capsys: pytest.CaptureFixture) -> None:
    after = ("--when", "after landing")
    assert _verify(intent, "--line", "SR-040", *after) != 0
    assert "--reason" in capsys.readouterr().err
    assert _verify(intent, "--line", assumption, *after, "--reason", "later") != 0
    assert "before landing" in capsys.readouterr().err
    assert _verify(intent, "--line", "SR-040", *after, "--reason", "only main reloads it") == 0
    capsys.readouterr()
    assert _verify(intent, "--show") == 0
    *shown, asked = capsys.readouterr().out.splitlines()
    assert any("when after landing | why not before: only main reloads it" in ln for ln in shown)
    assert "after it lands) - why not before: only main reloads it" in \
        json.loads(asked)["questions"][0]["question"]


# SR-621 EX-3: the coverage judge names a hidden assumption --------------------------------

@pytest.mark.sr("SR-621")
def test_sr621_ex3_the_judge_names_an_assumption_nobody_wrote_down(
        intent: Path, models: FakeDispatcher, tmp_path: Path,
        capsys: pytest.CaptureFixture) -> None:
    models.script = {"coverage": _gaps("the terminal draws colours", kind="assumption")}
    assert _clarify(intent, tmp_path) == 1
    err = capsys.readouterr().err
    assert "[assumption] the terminal draws colours" in err
    schema = json.loads((Path(__file__).resolve().parents[2] / "src" / "iaso" / "understand"
                         / "schemas" / "coverage.json").read_text(encoding="utf-8"))
    assert "assumption" in schema["properties"]["findings"]["items"]["properties"]["kind"]["enum"]


# the live-flow gaps: assumptions, environment probes and the question tool -----------------

@pytest.mark.sr("SR-620")
def test_sr620_a_plan_shown_but_not_put_to_the_owner_in_the_question_tool_refuses_the_gate(
        intent: Path, gate: list[str], capsys: pytest.CaptureFixture) -> None:
    assert _verify(intent, "--show") == 0
    assert _run(intent, *gate) == 1
    assert "question tool" in capsys.readouterr().err
    assert _show(intent) == 0       # the answer must come after the last --show
    assert _run(intent, *gate) == 0
    assert _verify(intent, "--line", "SR-041", "--by", "owner") == 0
    assert _verify(intent, "--show") == 0
    assert _run(intent, *gate) == 1  # a re-shown plan needs the owner's answer again


@pytest.mark.sr("SR-620")
def test_sr620_ex5_a_plan_too_long_to_ask_is_agreed_by_a_yes_to_the_agents_short_question(
        intent: Path, gate: list[str], capsys: pytest.CaptureFixture) -> None:
    long = "run the whole suite and read what it printed " * 50
    short = "13 things to check, listed above, all by tests. Is this how to check them?"
    assert _verify(intent, "--line", "SR-040", "--check", long) == 0
    capsys.readouterr()
    assert _verify(intent, "--show") == 0
    out = capsys.readouterr().out
    assert long.strip() in out and "--ask" in out and '"questions"' not in out
    assert _run(intent, *gate) == 1
    assert "--ask" in capsys.readouterr().err
    assert _verify(intent, "--show", "--ask", short) == 0
    *_plan, asked = capsys.readouterr().out.splitlines()
    assert json.loads(asked)["questions"][0]["question"] == short
    assert _run(intent, *gate) == 1             # not answered yet
    owner_answers_plan(intent, SESSION)
    assert _run(intent, *gate) == 0


@pytest.mark.sr("SR-620")
def test_sr620_attempt_an_old_yes_to_the_same_short_question_agrees_to_no_changed_plan(
        intent: Path, gate: list[str], capsys: pytest.CaptureFixture,
        monkeypatch: pytest.MonkeyPatch) -> None:
    from iaso.understand import cmd_intent

    ask = ("--show", "--ask", "Is this how to check them?")
    assert _verify(intent, *ask) == 0
    owner_answers_plan(intent, SESSION)
    assert _verify(intent, *ask) == 0           # shown again unchanged: the yes stands
    assert _run(intent, *gate) == 0
    assert _verify(intent, "--line", "SR-041", "--by", "owner") == 0
    monkeypatch.setattr(cmd_intent, "_now", lambda: "2099-01-01T00:00:00Z")
    assert _verify(intent, *ask) == 0
    assert _run(intent, *gate) == 1
    assert "has not answered" in capsys.readouterr().err
    assert _verify(intent, "--show", "--ask", "x" * 1801) != 0


@pytest.mark.sr("SR-621")
def test_sr621_a_labelled_assumption_of_the_intent_has_a_line_in_the_plan(
        intent: Path, capsys: pytest.CaptureFixture) -> None:
    core = open_core(intent)
    records.rewrite(core, core.index()["INT-001"],
                    {"assumptions": [{"id": "A1", "text": "red is legible"}]})
    capsys.readouterr()
    assert _verify(intent, "--show") == 0
    assert any(ln.startswith("INT-001/A1: red is legible") for ln in
               capsys.readouterr().out.splitlines())


@pytest.mark.sr("SR-622")
def test_sr622_an_assumption_marked_as_environment_dependent_needs_a_probe_result(
        intent: Path, gate: list[str], tmp_path: Path, capsys: pytest.CaptureFixture) -> None:
    assert _verify(intent, "--line", "SR-040", "--env") == 0
    assert _verify(intent, "--line", "SR-040", "--by", "tests", "--when", "at build") == 0
    assert _show(intent) == 0
    assert _run(intent, *gate) == 1                     # the mark holds whatever it was set to
    assert "SR-040" in capsys.readouterr().err
    shot = tmp_path / "ui.txt"
    shot.write_text("drew\n", encoding="utf-8")
    assert _verify(intent, "--line", "SR-040", "--probe-summary", "drew",
                   "--probe-output", str(shot)) == 0
    assert _show(intent) == 0
    assert _run(intent, *gate) == 0


@pytest.mark.sr("SR-622")
def test_sr622_each_assumption_is_said_to_need_the_real_environment_or_not_before_the_gate(
        intent: Path, assumption: str, gate: list[str], capsys: pytest.CaptureFixture) -> None:
    """An evaluated loop planned 'the terminal draws colours' as a test at build, unquestioned."""
    assert _show(intent) == 0
    assert _run(intent, *gate) == 1
    err = capsys.readouterr().err
    assert f"{assumption}: say whether" in err and "SR-040: say whether" not in err
    assert _verify(intent, "--line", assumption, "--no-env") == 0
    assert _run(intent, *gate) == 1                     # the owner has not seen that yet
    capsys.readouterr()
    assert _show(intent) == 0
    assert "needs no real environment" in capsys.readouterr().out
    assert _run(intent, *gate) == 0
    assert _verify(intent, "--line", assumption, "--env") == 0
    assert _show(intent) == 0
    assert _run(intent, *gate) == 1 and "probe" in capsys.readouterr().err


@pytest.mark.sr("SR-621")
def test_sr621_the_coverage_judge_is_given_the_assumptions_already_written_down(
        intent: Path, assumption: str, models: FakeDispatcher, tmp_path: Path) -> None:
    """Without them it named the same assumption again at every round of a live loop."""
    core = open_core(intent)
    records.rewrite(core, core.index()["INT-001"],
                    {"assumptions": [{"id": "A1", "text": "red is legible"}]})
    models.script = {"coverage": {"findings": []}}
    assert _clarify(intent, tmp_path) == 0
    given = models.ran("coverage")[0].inputs
    assert "red is legible" in str(given["intent"]["assumptions"])
    assert "Does the pane draw in the terminal UI?" in [d["question"] for d in given["decisions"]]


@pytest.mark.sr("SR-620")
def test_sr620_the_plan_gate_run_without_a_plan_file_still_needs_the_verification_plan(
        intent: Path, gate: list[str], tmp_path: Path, capsys: pytest.CaptureFixture) -> None:
    bare = ["gate", "plan", "--intent", "INT-001", "--findings", str(tmp_path / "none.json")]
    (tmp_path / "none.json").write_text("[]", encoding="utf-8")
    assert _run(intent, *bare) == 1
    assert "verification plan" in capsys.readouterr().err
    assert _show(intent) == 0
    no_design(intent)       # where no reviewed brief is asked for
    assert _run(intent, *bare) == 0


@pytest.mark.sr("SR-621")
def test_sr621_done_refuses_an_assumption_listed_on_the_intent_until_its_result_is_recorded(
        intent: Path, capsys: pytest.CaptureFixture) -> None:
    core = open_core(intent)
    records.rewrite(core, core.index()["INT-001"],
                    {"assumptions": [{"id": "A1", "text": "red is legible"}]})
    unchecked = "INT-001/A1: assumption unchecked"
    assert _run(intent, "done", "--intent", "INT-001") == 1
    assert unchecked in capsys.readouterr().err
    assert _verify(intent, "--line", "INT-001/A1", "--saw", "read it on a dark terminal") == 0
    assert _run(intent, "done", "--intent", "INT-001") == 1     # its proofs are still owed
    assert unchecked not in capsys.readouterr().err


@pytest.mark.sr("SR-621")
def test_sr621_a_probe_result_or_a_decision_result_settles_the_assumption_at_done(
        intent: Path, assumption: str, capsys: pytest.CaptureFixture) -> None:
    unchecked = f"{assumption}: assumption unchecked"
    assert _run(intent, "done", "--intent", "INT-001") == 1
    assert unchecked in capsys.readouterr().err
    records.record_result(open_core(intent), assumption, "the pane drew")
    assert _run(intent, "done", "--intent", "INT-001") == 1
    assert unchecked not in capsys.readouterr().err


@pytest.mark.sr("SR-620")
def test_sr620_only_the_owners_yes_to_the_plan_itself_passes_the_gate(
        intent: Path, assumption: str, gate: list[str], capsys: pytest.CaptureFixture) -> None:
    """A live loop passed on an answer to 'Is this the right way to check it?': the owner never
    saw the plan. A change they ask for holds the gate until the changed plan is put to them."""
    assert _verify(intent, "--line", assumption, "--no-env") == 0
    capsys.readouterr()
    assert _verify(intent, "--show") == 0
    asked = json.loads(capsys.readouterr().out.splitlines()[-1])["questions"][0]
    index = open_core(intent).index()
    for words in (index["SR-040"].title, index["SR-041"].title, "Does the pane draw",
                  "draw the pane in a real terminal session", "automated tests", "is built"):
        assert words in asked["question"], words
    assert "SR-040" not in asked["question"]            # the owner's words, no record IDs
    prose = {**asked, "question": "Is this the right way to check it?"}
    _answer(intent, prose, asked["options"][0]["label"])
    assert _run(intent, *gate) == 1
    assert "word for word" in capsys.readouterr().err
    _answer(intent, asked, "Change a check")
    assert _run(intent, *gate) == 1
    assert "Change a check" in capsys.readouterr().err
    assert _verify(intent, "--line", "SR-041", "--by", "evaluator") == 0
    assert _show(intent) == 0
    assert _run(intent, *gate) == 0
