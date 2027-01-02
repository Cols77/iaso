"""INT-167: the clarification stage of the intent loop. Acceptance tests of SR-567 (the skills'
exploring questions), SR-568 (coverage and scope judge), SR-569 (fit with live records), SR-570
(the critic) and SR-571 (the plan gate's checks).

The model seam is ``iaso.understand.dispatch.configured`` (the one the other judges use),
answered by a ``FakeDispatcher`` scripted by job kind: ``coverage`` (clarify gate),
``critic`` (both gates), ``planscope`` (plan gate). The answers:
``{"findings": [{"kind", "what", "question", "options"}]}`` for coverage and planscope,
``{"suggestions": [{"point", "important", "question", "options"}]}`` for the critic."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from capture.capture_helpers import log_prompt
from conftest import git

from iaso.api import open_core
from iaso.contracts import Judgment, Target
from iaso.understand import cmd_intent, files
from understand.fakes import FakeDispatcher, owner_answers_plan
from understand.test_read_job import int_text, record_text

SESSION = "s1"
REPO_SRC = Path(__file__).resolve().parents[2] / "src/iaso"
WORDS = "let me pick models in the settings pane"
ROOT = Path(__file__).resolve().parents[2]
BASES = ("plugin/skills", "src/iaso/hosts/claude_code/templates/skills")
# the question rules live in iaso-records only (SR-379); the loop's skills point there
SKILLS = [ROOT / base / "iaso-records" / "references" / "exploring.md" for base in BASES]
POINTING = [ROOT / base / name / "SKILL.md" for base in BASES
            for name in ("iaso-intent", "iaso-clarify")]


def _run(repo: Path, *argv: str) -> int:
    return cmd_intent.run("intent", [*argv, "--root", str(repo), "--session", SESSION])


def _loop(repo: Path) -> dict[str, Any]:
    return files.read_json(cmd_intent.loop_path(repo, SESSION, _loop.digest))   # type: ignore[attr-defined]


def _findings(tmp_path: Path) -> str:
    path = tmp_path / "findings.json"
    path.write_text("[]", encoding="utf-8")
    return str(path)


@pytest.fixture
def models(monkeypatch: pytest.MonkeyPatch) -> FakeDispatcher:
    from iaso.understand import dispatch

    box = FakeDispatcher(script={})
    monkeypatch.setattr(dispatch, "configured", lambda core, model=None, **kw: box)
    return box


@pytest.fixture
def intent(repo: Path, write_record: Any) -> Path:
    """INT-001 with SR-040 and SR-041 deriving from it (one example each), the owner's words
    logged, and the loop open on them."""
    write_record(repo, int_text(1))
    for n in (40, 41):
        write_record(repo, record_text(n))
        open_core(repo).add_link(f"SR-0{n}", "derives_from", Target(record="INT-001"))
    digest = log_prompt(repo, "/iaso intent " + WORDS, session=SESSION)
    cmd_intent.open_loop(repo, SESSION, digest)
    _loop.digest = digest   # type: ignore[attr-defined]
    return repo


def _gaps(*what: str, kind: str = "under-specified") -> dict[str, Any]:
    return {"findings": [{"kind": kind, "what": w, "question": f"Q: {w}?",
                          "options": ["Add it", "Leave it out"]} for w in what]}


def _clarify(repo: Path, tmp_path: Path, *extra: str) -> int:
    return _run(repo, "gate", "clarify", "--intent", "INT-001",
                "--findings", _findings(tmp_path), *extra)


# SR-567: the skills -------------------------------------------------------------------------

@pytest.mark.sr("SR-567")
@pytest.mark.parametrize("path", SKILLS,
                         ids=lambda p: f"{p.parent.parent.parent.name}/{p.parent.name}")
def test_sr567_the_skills_have_the_agent_explore_one_question_at_a_time(path: Path) -> None:
    """EX-1, EX-2, EX-3, EX-4, EX-5: the skill says what to ask, when, and when to stop."""
    text = " ".join(path.read_text(encoding="utf-8").split()).lower()
    for words in ("exploring question", "even when", "one per", "first option",
                  "labelled assumption", "says go",
                  "whose answer changes what gets built is asked, without a limit",
                  "a detail whose answer changes nothing in what gets built is yours to settle",
                  "list all of them in one line of your reply",
                  "nothing is assumed silently"):
        assert words in text, words
    # the old rule asked nothing that had a recommendable answer; EX-3 reverses it
    assert "a question with a recommendable answer is not asked" not in text


@pytest.mark.parametrize("path", POINTING,
                         ids=lambda p: f"{p.parent.parent.parent.name}/{p.parent.name}")
def test_sr567_the_loop_skills_point_to_the_rules(path: Path) -> None:
    """EX-1: iaso-intent and iaso-clarify send the agent to the rules instead of restating them."""
    text = " ".join(path.read_text(encoding="utf-8").split())
    assert "iaso-records" in text
    assert "one per question-tool call" not in text
    assert "a question with a recommendable answer is not asked" not in text.lower()


# SR-568: coverage and scope -------------------------------------------------------------------

@pytest.mark.sr("SR-568")
def test_sr568_a_detail_that_changes_nothing_built_is_never_a_finding() -> None:
    prompt = " ".join((REPO_SRC / "understand/agents/coverage.md").read_text("utf-8").split())
    assert "A detail whose answer changes nothing in what gets built is the agent's to settle" \
        in prompt


@pytest.mark.sr("SR-568")
def test_sr568_ex1_an_under_specified_part_is_asked_and_the_gate_refuses(
        intent: Path, models: FakeDispatcher, tmp_path: Path,
        capsys: pytest.CaptureFixture) -> None:
    models.script = {"coverage": _gaps("how a model is picked on screen")}
    capsys.readouterr()
    assert _clarify(intent, tmp_path) == 1
    out = capsys.readouterr()
    assert "how a model is picked on screen" in out.err + out.out
    assert _loop(intent)["stages"]["clarify"]["state"] == "open"
    [job] = models.ran("coverage")
    sent = json.dumps(job.inputs)
    assert WORDS in sent and "statement 40" in sent       # the owner's words and the records


@pytest.mark.sr("SR-568")
def test_sr568_ex2_a_requirement_beyond_the_ask_is_asked_to_keep(
        intent: Path, models: FakeDispatcher, tmp_path: Path,
        capsys: pytest.CaptureFixture) -> None:
    models.script = {"coverage": _gaps("an export button nobody asked for", kind="beyond")}
    capsys.readouterr()
    assert _clarify(intent, tmp_path) == 1
    out = capsys.readouterr()
    assert "an export button nobody asked for" in out.err + out.out


@pytest.mark.sr("SR-568")
def test_sr568_ex3_the_findings_of_a_round_reach_the_owner_at_once(
        intent: Path, models: FakeDispatcher, tmp_path: Path,
        capsys: pytest.CaptureFixture) -> None:
    models.script = {"coverage": _gaps("gap one", "gap two", "gap three")}
    capsys.readouterr()
    assert _clarify(intent, tmp_path) == 1
    out = capsys.readouterr()
    assert all(f"Q: gap {n}?" in out.err + out.out for n in ("one", "two", "three"))
    assert len(models.ran("coverage")) == 1


@pytest.mark.sr("SR-568")
def test_sr568_what_the_owner_already_settled_goes_to_the_agent_not_to_them(
        intent: Path, models: FakeDispatcher, tmp_path: Path,
        capsys: pytest.CaptureFixture) -> None:
    note = _gaps("same tag has no note", kind="settle")
    models.script = {"coverage": {"findings": [*_gaps("gap one")["findings"], *note["findings"]]}}
    capsys.readouterr()
    assert _clarify(intent, tmp_path) == 1
    said = capsys.readouterr()
    owners, agents = (said.err + said.out).split("the owner already settled these")
    assert "gap one" in owners and "same tag" not in owners
    assert "same tag has no note" in agents and "gap one" not in agents
    models.script = {"coverage": note}      # only that is left: no question for the owner at all
    assert _clarify(intent, tmp_path) == 1
    said = capsys.readouterr()
    assert "Ask the owner" not in said.err + said.out
    assert "ask the owner nothing about them" in said.err + said.out


@pytest.mark.sr("SR-568")
def test_sr568_a_small_edge_case_is_settled_and_in_the_plan_the_owner_sees(
        intent: Path, models: FakeDispatcher, tmp_path: Path,
        capsys: pytest.CaptureFixture) -> None:
    detail = {"kind": "detail", "what": "spaces", "question": "Spaces around a searched word",
              "options": ["Ignored"]}
    models.script = {"coverage": {"findings": [detail]}}
    capsys.readouterr()
    assert _clarify(intent, tmp_path) == 0                  # it holds nothing, asks nothing
    said = "".join(capsys.readouterr())
    assert "Spaces around a searched word -> Ignored" in said and "Ask the owner" not in said
    assert _run(intent, "verify", "--intent", "INT-001", "--show") == 0
    shown = capsys.readouterr().out
    asked = json.loads(shown.splitlines()[-1])["questions"][0]["question"]
    assert "- Spaces around a searched word -> Ignored" in asked
    assert _run(intent, "verify", "--intent", "INT-001", "--line", "D-1",
                "--check", "They count") == 0
    capsys.readouterr()
    assert _run(intent, "verify", "--intent", "INT-001", "--show") == 0
    assert "-> They count" in capsys.readouterr().out       # the owner's correction


@pytest.mark.sr("SR-568")
def test_sr568_what_a_small_edge_case_may_never_be_is_said_to_the_judge_and_the_agent() -> None:
    skills = REPO_SRC / "hosts/claude_code/templates/skills/iaso-records/references/exploring.md"
    for told in (REPO_SRC / "understand/agents/coverage.md", skills):
        text = " ".join(told.read_text("utf-8").split())
        assert "one usual answer" in text and "easy to change later" in text
        assert all(w in text for w in ("lose data", "cost money", "touch security"))
    # Codex's small model missed a deleted album's photos until it was told to look (2027-01-01)
    told = " ".join((REPO_SRC / "understand/agents/coverage.md").read_text("utf-8").split())
    assert "delete, replace, pay, refund, send or share" in told and "can be undone" in told


@pytest.mark.sr("SR-568")
def test_sr568_ex4_go_passes_and_the_gaps_left_are_labelled_assumptions(
        intent: Path, models: FakeDispatcher, tmp_path: Path) -> None:
    models.script = {"coverage": _gaps("gap one", "gap two")}
    assert _clarify(intent, tmp_path) == 1
    assert _clarify(intent, tmp_path, "--go") == 0
    clarify = _loop(intent)["stages"]["clarify"]
    assert clarify["state"] == "passed"
    assert "gap one" in json.dumps(clarify["assumptions"])
    assert "gap two" in json.dumps(clarify["assumptions"])


@pytest.mark.sr("SR-568")
def test_sr568_ex4_a_gap_the_owner_answered_is_no_assumption_on_go(
        intent: Path, models: FakeDispatcher, tmp_path: Path) -> None:
    """The evaluator on Codex: one of three was settled, and go listed all three."""
    models.script = {"coverage": _gaps("gap one", "gap two", "gap three")}
    assert _clarify(intent, tmp_path) == 1
    open_core(intent).log_append("events", "question-answer", {
        "via": "question-tool", "session": SESSION, "question": "Q: gap one?",
        "answer": "Add it"})
    assert _clarify(intent, tmp_path, "--go") == 0
    assert _loop(intent)["stages"]["clarify"]["assumptions"] == [
        "assumption: gap two", "assumption: gap three"]


@pytest.mark.sr("SR-568")
def test_sr568_ex5_no_gap_passes_the_coverage_part(
        intent: Path, models: FakeDispatcher, tmp_path: Path) -> None:
    models.script = {"coverage": {"findings": []}}
    assert _clarify(intent, tmp_path) == 0
    assert len(models.ran("coverage")) == 1               # it ran, and found nothing


@pytest.mark.sr("SR-568")
def test_sr568_the_coverage_judge_reads_the_owners_question_tool_answers(
        intent: Path, models: FakeDispatcher, tmp_path: Path) -> None:
    """An answer the owner picked in the loop reaches the judge with its question, so it
    is not named as beyond what they asked; another session's answer does not."""
    answer = {"via": "question-tool", "session": SESSION, "question": "Which pane?",
              "answer": "A tabbed pane", "options": [
                  {"label": "A tabbed pane", "description": "One tab per setting."},
                  {"label": "One list", "description": "Every setting in one list."}]}
    other = {**answer, "session": "s2", "answer": "Not mine"}
    open_core(intent).log_append_many("events", [("question-answer", answer),
                                                 ("question-answer", other)])
    models.script = {"coverage": {"findings": []}}
    assert _clarify(intent, tmp_path) == 0
    given = models.ran("coverage")[0].inputs["owner_answers"]
    assert given == [{"question": "Which pane?", "answer": "A tabbed pane",
                      "meaning": "One tab per setting."}]


@pytest.mark.sr("SR-568")
def test_sr568_the_coverage_judge_sees_the_intents_scope_lists(
        intent: Path, models: FakeDispatcher, tmp_path: Path) -> None:
    """The problem answers and the scope live in the intent's will, won't and assumptions: the
    judge is given them, so what they settle is not named as uncovered."""
    path = intent / ".iaso" / "intents" / "INT-001.md"
    path.write_text(path.read_text(encoding="utf-8").replace(
        "status: proposed\n", "status: proposed\nwill:\n- pick a model\nwont:\n- no chat\n"
        "assumptions:\n- for the owner\n"), encoding="utf-8")
    models.script = {"coverage": {"findings": []}}
    assert _clarify(intent, tmp_path) == 0
    shown = models.ran("coverage")[0].inputs["intent"]
    assert (shown["will"], shown["wont"], shown["assumptions"]) == (
        ["pick a model"], ["no chat"], ["for the owner"])


@pytest.mark.sr("SR-568")
def test_sr568_the_coverage_judge_sees_the_decisions_on_the_intent(
        intent: Path, models: FakeDispatcher, tmp_path: Path, write_record: Any) -> None:
    """A choice the owner made is recorded as a decision on the intent or its requirements: the
    judge is given it, so the point it settles is not raised again."""
    write_record(intent, "---\nid: DEC-001\ntitle: Which pane?\nstatus: proposed\n"
                         "question: Which pane?\nchosen: A tabbed pane\n---\n")
    open_core(intent).add_link("DEC-001", "decides", Target(record="SR-040"))
    models.script = {"coverage": {"findings": []}}
    assert _clarify(intent, tmp_path) == 0
    assert {"question": "Which pane?", "chosen": "A tabbed pane", "why": None} in \
        models.ran("coverage")[0].inputs["decisions"]


# SR-569: fit with the live records ---------------------------------------------------------

SAID = {"who": "staff", "situation": "weekly chores", "hurts": "they are forgotten",
        "success": "none is missed", "out_of_scope": "reminders"}   # SR-630
OLD = {"intent": {"problem": SAID,
                  "quote": "tasks can recur every 3 days", "title": "Recurring tasks",
                  "readback": "A task can recur: it comes back every N days."},
       "requirements": [{"title": "A recurring task comes back after N days",
                         "statement": "A recurring task is created again N days after it "
                                      "is done.",
                         "examples": [{"given": "a task recurs every 3 days",
                                       "when": "it is done on Monday",
                                       "then": "it is created again on Thursday"}]}]}
NEW = {"intent": {"problem": SAID,
                  "quote": "a recurring task repeats every few days", "title": "Tasks repeat",
                  "readback": "A task repeats: it comes back every N days."},
       "requirements": [{"title": "A task repeats after N days",
                         "statement": "A recurring task is created again N days after it "
                                      "is done."}]}


class _Judge:
    name = "judge"

    def __init__(self, verdict: str) -> None:
        self.verdict = verdict

    def contradiction(self, prompt: str, record: Any) -> Judgment:
        return Judgment(action="contradiction", subject=record.id, verdict=self.verdict,
                        confidence=0.9, tier="act", backend="judge", fingerprint="f")


def _two(repo: Path, monkeypatch: pytest.MonkeyPatch, verdict: str) -> tuple[str, str, str]:
    from iaso.awareness import early
    from iaso.capture.capture import capture

    old_int, old_sr = capture(open_core(repo), OLD).written[:2]
    new_int = capture(open_core(repo), NEW).written[0]
    monkeypatch.setattr(early, "_backend", lambda core, backend: _Judge(verdict))
    digest = log_prompt(repo, "/iaso intent tasks repeat", session=SESSION)
    cmd_intent.open_loop(repo, SESSION, digest)
    _loop.digest = digest   # type: ignore[attr-defined]
    return old_int, old_sr, new_int


def _gate(repo: Path, tmp_path: Path, intent: str) -> int:
    return _run(repo, "gate", "clarify", "--intent", intent, "--findings", _findings(tmp_path))


@pytest.mark.sr("SR-569")
def test_sr569_ex1_a_contradiction_names_the_earlier_record_and_an_example(
        repo: Path, models: FakeDispatcher, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture) -> None:
    old_int, old_sr, new_int = _two(repo, monkeypatch, "contradicts")
    capsys.readouterr()
    assert _gate(repo, tmp_path, new_int) == 1
    err = capsys.readouterr().err
    assert "A recurring task comes back after N days" in err or "Recurring tasks" in err
    assert "it is created again on Thursday" in err       # one example of the earlier record
    for option in ("replace", "keep both", "merge"):
        assert option in err.lower()


@pytest.mark.sr("SR-569")
def test_sr569_ex2_an_overlap_is_a_question_until_answered(
        repo: Path, models: FakeDispatcher, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture) -> None:
    old_int, old_sr, new_int = _two(repo, monkeypatch, "overlaps")
    capsys.readouterr()
    assert _gate(repo, tmp_path, new_int) == 1
    err = capsys.readouterr().err
    assert "overlap" in err.lower() and "it is created again on Thursday" in err
    # answered: the new one replaces the earlier intent
    open_core(repo).add_link(new_int, "supersedes", Target(record=old_int))
    assert _gate(repo, tmp_path, new_int) == 0


@pytest.mark.sr("SR-569")
def test_sr569_a_requirement_added_under_the_earlier_intent_is_checked_too(
        repo: Path, models: FakeDispatcher, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture) -> None:
    """vm-run.SFd6: the agent added its requirement to the intent that was already there, so the
    earlier requirement passed as the loop's own and the owner was never asked."""
    from iaso.awareness import early
    from iaso.capture.capture import capture

    old_int, old_sr = capture(open_core(repo), OLD).written[:2]
    digest = log_prompt(repo, "/iaso intent tasks repeat", session=SESSION)
    cmd_intent.open_loop(repo, SESSION, digest)
    _loop.digest = digest   # type: ignore[attr-defined]
    capture(open_core(repo), {"intent": old_int, "requirements": NEW["requirements"]})
    monkeypatch.setattr(early, "_backend", lambda core, backend: _Judge("overlaps"))
    capsys.readouterr()
    assert _gate(repo, tmp_path, old_int) == 1
    assert f"overlaps {old_sr}" in capsys.readouterr().err
    # answered: both stand
    capture(open_core(repo), {"intent": old_int, "decisions": [
        {"question": "Keep both?", "chosen": "Keep both", "decides": [old_sr]}]})
    assert _gate(repo, tmp_path, old_int) == 0


@pytest.mark.sr("SR-569")
def test_sr569_capture_already_gives_the_whole_question(repo: Path) -> None:
    """vm-run.7A3M: capture said only "supersede, reword, or leave it", so the owner was offered
    two of the three answers and no example, before the gate ever ran."""
    from iaso.capture.capture import capture

    old_sr = capture(open_core(repo), OLD).written[1]
    close = {**OLD["requirements"][0], "title": "A recurring task shows its next date",
             "statement": "A recurring task done today is created again N days after it is "
                          "done, and the list shows the next date beside its name."}
    said = capture(open_core(repo), {**NEW, "requirements": [close]},
                   backend=_Judge("overlaps")).lines
    asked = next(line for line in said if f"overlaps {old_sr}" in line)
    for part in ("ask the owner now", "it is created again on Thursday",
                 "replace", "keep both", "merge"):
        assert part in asked


@pytest.mark.sr("SR-569")
def test_sr569_ex3_no_overlap_no_fit_question(
        repo: Path, models: FakeDispatcher, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture) -> None:
    """Guards the unchanged case: it passes today and must keep passing."""
    old_int, old_sr, new_int = _two(repo, monkeypatch, "benign")
    capsys.readouterr()
    assert _gate(repo, tmp_path, new_int) == 0
    assert "overlap" not in capsys.readouterr().err.lower()


# SR-570: the critic ------------------------------------------------------------------------

SUGGEST = {"point": "end the stage with go", "important": False,
           "question": "Let the owner end the stage with go?",
           "options": ["Yes, let them"]}


@pytest.mark.sr("SR-570")
def test_sr570_ex1_the_critic_suggests_at_the_clarify_gate_and_never_blocks(
        intent: Path, models: FakeDispatcher, tmp_path: Path,
        capsys: pytest.CaptureFixture) -> None:
    models.script = {"coverage": {"findings": []}, "critic": {"suggestions": [SUGGEST]}}
    capsys.readouterr()
    assert _clarify(intent, tmp_path) == 0                # a suggestion holds nothing
    out = capsys.readouterr()
    text = out.out + out.err
    assert "Let the owner end the stage with go?" in text
    assert "keep my choice" in text.lower()               # the way out of every suggestion
    assert "ask nothing and go on" in text                # listed, so the passed step stays passed
    assert _loop(intent)["stages"]["clarify"]["state"] == "passed"
    assert WORDS in json.dumps(models.ran("critic")[0].inputs)


@pytest.mark.sr("SR-570")
def test_sr570_an_important_suggestion_is_asked_and_the_others_are_listed(
        intent: Path, models: FakeDispatcher, tmp_path: Path,
        capsys: pytest.CaptureFixture) -> None:
    others = [{**SUGGEST, "point": f"p{n}", "question": f"Suggestion {n}?"} for n in range(3)]
    models.script = {"coverage": {"findings": []}, "critic": {"suggestions": [
        *others, {**SUGGEST, "important": True}]}}        # last of four: never the one cut off
    capsys.readouterr()
    assert _clarify(intent, tmp_path) == 0                # asked, and still holds nothing
    out = capsys.readouterr()
    said = [line for line in (out.out + out.err).splitlines() if "suggestion: " in line]
    asked = [line for line in said if "through the question tool" in line]
    assert len(said) == 3 and len(asked) == 1
    assert "Let the owner end the stage with go?" in asked[0] and "Keep my choice" in asked[0]


@pytest.mark.sr("SR-570")
def test_sr570_ex3_a_kept_choice_is_not_raised_again_in_the_loop(
        intent: Path, models: FakeDispatcher, tmp_path: Path,
        capsys: pytest.CaptureFixture) -> None:
    models.script = {"coverage": {"findings": []}, "critic": {"suggestions": [SUGGEST]}}
    assert _clarify(intent, tmp_path) == 0
    models.script["critic"] = {"suggestions": [
        SUGGEST, {**SUGGEST, "point": "another", "question": "And one more thing?"}]}
    capsys.readouterr()
    assert _clarify(intent, tmp_path) == 0
    out = capsys.readouterr()
    assert "Let the owner end the stage with go?" not in out.out + out.err
    assert "And one more thing?" not in out.out + out.err  # it spoke at this gate already


@pytest.mark.sr("SR-570")
def test_sr570_ex4_a_silent_critic_asks_nothing_and_holds_nothing(
        intent: Path, models: FakeDispatcher, tmp_path: Path,
        capsys: pytest.CaptureFixture) -> None:
    models.script = {"coverage": {"findings": []}, "critic": {"suggestions": []}}
    capsys.readouterr()
    assert _clarify(intent, tmp_path) == 0
    assert "keep my choice" not in "".join(capsys.readouterr()).lower()
    assert len(models.ran("critic")) == 1                 # it ran, and had nothing to say


@pytest.mark.sr("SR-570")
def test_sr570_at_most_a_few_suggestions_reach_the_owner(
        intent: Path, models: FakeDispatcher, tmp_path: Path,
        capsys: pytest.CaptureFixture) -> None:
    many = [{**SUGGEST, "point": f"p{n}", "question": f"Suggestion {n}?"} for n in range(8)]
    models.script = {"coverage": {"findings": []}, "critic": {"suggestions": many}}
    capsys.readouterr()
    assert _clarify(intent, tmp_path) == 0
    out = capsys.readouterr()
    assert 1 <= sum(f"Suggestion {n}?" in out.out + out.err for n in range(8)) <= 3


# SR-571 and SR-570 EX-2: the plan gate -----------------------------------------------------

def _plan(repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, plan_text: str,
          capsys: pytest.CaptureFixture) -> list[str]:
    """The plan gate's arguments for ``plan_text``, after the clarify gate passed."""
    from iaso.browser import launch

    monkeypatch.setattr(launch, "_start", lambda root, token: "http://127.0.0.1:51820")
    monkeypatch.setattr(launch.webbrowser, "open", lambda url: True)
    assert _clarify(repo, tmp_path) == 0
    body = tmp_path / "preview.md"
    body.write_text("## Today and after landing\n\nToday nothing. After landing, it works.\n",
                    encoding="utf-8")
    plan = tmp_path / "plan.md"
    plan.write_text(plan_text, encoding="utf-8")
    flags = ["--intent", "INT-001", "--plan-file", str(plan), "--preview-file", str(body)]
    capsys.readouterr()
    assert _run(repo, "review-plan", *flags) == 0
    candidate = json.loads(capsys.readouterr().out)
    out = tmp_path / "plan-findings.json"
    out.write_text(json.dumps({"revision": candidate["revision"], "findings": []}))
    assert _run(repo, "verify", "--intent", "INT-001", "--show") == 0   # SR-620: shown first
    owner_answers_plan(repo, SESSION)      # ... through the question tool
    capsys.readouterr()
    return ["gate", "plan", *flags, "--findings", str(out)]


BOTH = "Tests: SR-040/EX-1 in test_a.py; SR-041/EX-1 in test_b.py."


@pytest.mark.sr("SR-571")
def test_sr571_ex1_an_example_without_an_acceptance_test_refuses_the_plan(
        intent: Path, models: FakeDispatcher, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture) -> None:
    gate = _plan(intent, tmp_path, monkeypatch, "Tests: SR-040/EX-1 in test_a.py.", capsys)
    assert _run(intent, *gate) == 1
    assert "SR-041/EX-1" in capsys.readouterr().err
    assert _loop(intent)["stages"]["plan"]["state"] == "open"


@pytest.mark.sr("SR-571")
def test_sr571_ex2_a_plan_item_beyond_the_records_is_asked(
        intent: Path, models: FakeDispatcher, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture) -> None:
    gate = _plan(intent, tmp_path, monkeypatch, BOTH + " Also: a new retry setting.", capsys)
    models.script = {"planscope": _gaps("a new retry setting", kind="beyond")}
    assert _run(intent, *gate) == 1
    out = capsys.readouterr()
    assert "a new retry setting" in out.err + out.out
    assert "retry setting" in json.dumps(models.ran("planscope")[0].inputs)


@pytest.mark.sr("SR-571")
def test_sr571_ex3_every_example_covered_and_nothing_beyond_passes(
        intent: Path, models: FakeDispatcher, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture) -> None:
    gate = _plan(intent, tmp_path, monkeypatch, BOTH, capsys)
    models.script = {"planscope": {"findings": []}}
    assert _run(intent, *gate) == 0
    assert len(models.ran("planscope")) == 1              # the judge ran and named nothing


@pytest.mark.sr("SR-570")
def test_sr570_ex2_the_critic_suggests_at_the_plan_gate_and_never_blocks(
        intent: Path, models: FakeDispatcher, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture) -> None:
    gate = _plan(intent, tmp_path, monkeypatch, BOTH + " A new Selector component.", capsys)
    models.script = {"planscope": {"findings": []},
                     "critic": {"suggestions": [{"point": "reuse", "important": False,
                                                 "options": [],
                                                 "question": "Reuse the existing Picker?"}]}}
    capsys.readouterr()
    assert _run(intent, *gate) == 0
    out = capsys.readouterr()
    assert "Reuse the existing Picker?" in out.out + out.err
    assert "new Selector component" in json.dumps(models.ran("critic")[-1].inputs)


@pytest.mark.sr("SR-594")
@pytest.mark.stage_judge_away
def test_sr594_the_plan_gate_waits_for_its_judge_too(intent: Path, models: FakeDispatcher,
                                                     tmp_path: Path, monkeypatch,
                                                     capsys: pytest.CaptureFixture) -> None:
    models.script = {"coverage": {"findings": []}}
    gate = _plan(intent, tmp_path, monkeypatch, BOTH, capsys)
    monkeypatch.setattr(cmd_intent, "JUDGE_WAIT_S", 0)
    assert _run(intent, *gate) == 1
    assert "the plan gate waits" in capsys.readouterr().err
    models.script["planscope"] = {"findings": []}
    assert _run(intent, *gate) == 0


@pytest.mark.sr("SR-634")
def test_sr634_every_kind_the_judge_is_told_of_is_one_its_answer_may_hold() -> None:
    """An unknown kind would discard the whole answer and leave the gate unjudged."""
    import re

    here = REPO_SRC / "understand"
    told = re.findall(r"^- ([a-z-]+):", (here / "agents/coverage.md").read_text("utf-8"), re.M)
    schema = json.loads((here / "schemas/coverage.json").read_text("utf-8"))
    held = schema["properties"]["findings"]["items"]["properties"]["kind"]["enum"]
    assert told and sorted(told) == sorted(held)


@pytest.mark.sr("SR-637")
@pytest.mark.sr("SR-634")
@pytest.mark.parametrize("kind", ["problem-uncovered", "no-check", "undefined-term"])
def test_sr634_ex2_ex3_the_judge_reads_the_design_and_its_finding_reaches_the_owner(
        intent: Path, models: FakeDispatcher, tmp_path: Path, kind: str,
        capsys: pytest.CaptureFixture) -> None:
    from iaso.study import living
    from iaso.understand import cmd_intent, files

    folder = intent / ".iaso" / "concepts"
    folder.mkdir()
    (folder / "pane.md").write_text(
        "---\ntitle: Pane\nsummary: One part of the screen.\nexplains: []\nnames: [panel]\n---\n",
        encoding="utf-8")
    path = cmd_intent.loops(intent, SESSION)[-1][0]
    cmd_intent.save(path, {**files.read_json(path), "intent": "INT-001", "preview_loop": "p1"})
    living.publish(intent, loop="p1", stage="sketch", title="It", records=[],
                   body="```mermaid\nflowchart LR\n    A --> B\n```\nThe pane folds.")
    models.script = {"coverage": {"findings": [
        {"kind": kind, "what": "adopters", "question": "Who opens it?", "options": ["Both"]}]}}
    assert _clarify(intent, tmp_path) != 0
    assert "Who opens it?" in capsys.readouterr().err
    given = models.ran("coverage")[0].inputs
    assert "The pane folds." in given["design"]
    assert given["vocabulary"] == [
        {"term": "Pane", "also": ["panel"], "meaning": "One part of the screen."}]
    # the evaluator, 2026-12-31: a word nobody had explained went by unnamed
    prompt = " ".join((REPO_SRC / "understand/agents/coverage.md").read_text("utf-8").split())
    assert "also when nobody said what it means" in prompt


@pytest.mark.sr("SR-630")
def test_sr630_ex4_a_problem_answer_left_out_or_invented_reaches_the_owner(
        intent: Path, models: FakeDispatcher, tmp_path: Path, write_record: Any,
        capsys: pytest.CaptureFixture) -> None:
    """A topic left out is a plain check; one the agent filled in itself is the judge's to name."""
    write_record(intent, int_text(1, problem="problem: {who: adopters}\n"))
    models.script = {"coverage": {"findings": []}}
    assert _clarify(intent, tmp_path) != 0
    said = capsys.readouterr().err
    assert "success" in said and "Who is this for" not in said
    given = models.ran("coverage")[0].inputs
    assert given["intent"]["problem"] == {"who": "adopters"} and given["problem_asked"] is True
    prompt = " ".join((REPO_SRC / "understand/agents/coverage.md").read_text("utf-8").split())
    assert "each problem answer the agent filled in" in prompt


@pytest.mark.sr("SR-637")
def test_sr637_ex1_the_judge_sees_the_words_with_no_design_and_the_loop_is_told_to_write_them(
        intent: Path, models: FakeDispatcher, tmp_path: Path) -> None:
    from iaso import concepts

    folder = intent / ".iaso" / "concepts"
    folder.mkdir()
    (folder / "tag.md").write_text(
        "---\ntitle: Tag\nsummary: A fixed category.\nexplains: [SR-040]\n---\nText.\n",
        encoding="utf-8")
    models.script = {"coverage": {"findings": []}}
    assert _clarify(intent, tmp_path) == 0
    assert concepts.stale(intent) == [] and concepts.read(intent, "tag")["explains"]["SR-040"]
    assert concepts.read(intent, "tag")["body"] == "Text.\n"
    assert models.ran("coverage")[0].inputs["vocabulary"] == [
        {"term": "Tag", "also": [], "meaning": "A fixed category."}]
    for base in BASES:
        text = " ".join((ROOT / base / "iaso-intent/SKILL.md").read_text("utf-8").split())
        assert "right after the answer write or correct `.iaso/concepts/<word>.md`" in text


@pytest.mark.sr("SR-568")
def test_sr568_a_later_round_is_told_what_was_already_raised(
        intent: Path, models: FakeDispatcher, tmp_path: Path) -> None:
    """The live run of 2026-12-23: each round named something else and the gate never passed."""
    models.script = {"coverage": {"findings": [
        {"kind": "uncovered", "what": "the save", "question": "Saved where?",
         "options": ["Here"]}]}}
    assert _clarify(intent, tmp_path) != 0
    assert "raised_before" not in models.ran("coverage")[0].inputs
    models.script = {"coverage": {"findings": []}}
    assert _clarify(intent, tmp_path) == 0
    assert models.ran("coverage")[1].inputs["raised_before"] == [
        {"kind": "uncovered", "what": "the save", "question": "Saved where?"}]


def test_sr568_a_decision_written_in_the_loop_reaches_the_judge_before_it_is_linked(
        repo: Path, write_record: Any, models: FakeDispatcher, tmp_path: Path) -> None:
    """numer-r, 2027-01-01: six answers written as decisions were named again as unwritten."""
    old = "---\nid: DEC-00{n}\ntitle: T{n}\nstatus: proposed\nquestion: Q{n}\nchosen: C\n---\n"
    write_record(repo, old.format(n=1))
    write_record(repo, int_text(1))
    write_record(repo, record_text(40))
    open_core(repo).add_link("SR-040", "derives_from", Target(record="INT-001"))
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "before the loop", "--no-verify")
    digest = log_prompt(repo, "/iaso intent " + WORDS, session=SESSION)
    cmd_intent.open_loop(repo, SESSION, digest)
    write_record(repo, old.format(n=2))
    models.script = {"coverage": {"findings": []}}
    _clarify(repo, tmp_path)
    shown = [d["question"] for d in models.ran("coverage")[0].inputs["decisions"]]
    assert shown == ["Q2"]


def test_sr568_the_judge_is_told_what_never_holds_a_loop() -> None:
    """Runs 3, 10 and 11 of numer-r were spent on these, each a minute of waiting."""
    told = " ".join((REPO_SRC / "understand/agents/coverage.md").read_text("utf-8").split())
    assert "never name it for standing in one of them and not in another" in told
    assert "where it lands, who proves it and what the design page says of its own state are no " \
        "finding" in told
    assert "The first round names everything there is" in told
