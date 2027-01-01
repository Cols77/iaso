"""SR-631: the owner sees and answers a design sketch before the clarify gate; SR-632: it opens
the browser once and only the final design stays."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import pytest

from iaso import study
from iaso.api import open_core
from iaso.awareness import early
from iaso.browser import launch
from iaso.study import living
from iaso.understand import cmd_intent, coverage, files, sketch
from understand import test_intent_loop
from understand.fakes import agree_plan
from understand.test_intent_loop import DIGEST, SESSION, Target, _run, record_text

ASKS_SKETCH = True
intent = test_intent_loop.intent

BODY = """## Which loop

The pane loop.

## Change at a glance

```mermaid
flowchart LR
    Today --> After
```

## Cost and limits

One more step.

## Status

Drawn.
"""


@pytest.fixture
def loop(intent: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    urls: list[str] = []
    monkeypatch.setattr(launch, "_start", lambda root, token: "http://127.0.0.1:51820")
    monkeypatch.setattr(launch.webbrowser, "open", lambda url: urls.append(url) or True)
    monkeypatch.setattr(coverage, "judge", lambda *a, **k: [])
    monkeypatch.setattr(early, "intent_conflicts", lambda *a, **k: ([], []))   # SR-569's own
    findings = tmp_path / "findings.json"
    findings.write_text("[]", encoding="utf-8")
    body = tmp_path / "sketch.md"

    class Loop:
        root = intent
        opened = urls

        def gate(self, *extra: str) -> int:
            return _run(intent, "gate", "clarify", "--intent", "INT-001",
                        "--findings", str(findings), *extra)

        def draw(self, text: str = BODY) -> int:
            body.write_text(text, encoding="utf-8")
            return _run(intent, "sketch", "--intent", "INT-001", "--file", str(body),
                        "--reason", "it touches a pane")

        def state(self) -> dict[str, Any]:
            return files.read_json(cmd_intent.loop_path(intent, SESSION, DIGEST))

        def say(self, answer: str) -> None:
            open_core(intent).log_append("events", "question-answer", {
                "via": "question-tool", "session": SESSION, "answer": answer,
                "question": self.state()["sketch"]["question"], "options": []})

    return Loop()


def _grow(root: Path, write_record: Any) -> None:
    for n in (41, 42):
        write_record(root, record_text(n))
        open_core(root).add_link(f"SR-0{n}", "derives_from", Target(record="INT-001"))


@pytest.mark.sr("SR-631")
def test_ex1_three_requirements_need_a_sketch(loop, write_record, capsys):
    _grow(loop.root, write_record)
    assert loop.gate("--no-sketch", "it is small") != 0
    err = capsys.readouterr().err
    assert "no design sketch" in err and "3 requirements" in err


@pytest.mark.sr("SR-631")
def test_ex3_a_small_loop_passes_once_the_agent_said_why_there_is_none(loop, capsys):
    assert loop.gate() != 0
    assert "say in one line why" in capsys.readouterr().err
    assert loop.gate("--no-sketch", "one wording, no screen") == 0
    assert "no design sketch: one wording, no screen" in capsys.readouterr().out
    assert study.studies(loop.root) == [] and loop.opened == []


@pytest.mark.sr("SR-631")
def test_ex4_a_due_sketch_is_skipped_by_the_owners_yes_alone(loop, write_record, capsys):
    _grow(loop.root, write_record)

    def answered(said: str) -> None:
        open_core(loop.root).log_append("events", "question-answer", {
            "via": "question-tool", "session": SESSION, "answer": said, "options": [],
            "question": loop.state()["no_sketch"]["question"]})

    assert loop.gate("--no-sketch", "the owner wants none") != 0
    assert "only when the owner asked for none" in capsys.readouterr().err
    answered(sketch.SKIP_NO)
    assert loop.gate() != 0 and "no design sketch" in capsys.readouterr().err
    answered(sketch.SKIP_YES)
    assert loop.gate() == 0


@pytest.mark.sr("SR-631")
def test_ex5_a_benchmark_run_draws_none_and_waits_for_none(loop, write_record, monkeypatch):
    _grow(loop.root, write_record)
    monkeypatch.setenv("IASO_EVAL_SANDBOX", "1")
    assert loop.draw() == 0 and study.studies(loop.root) == []
    assert loop.gate() == 0


@pytest.mark.sr("SR-631")
def test_ex6_ex8_a_corrected_sketch_is_redrawn_and_each_answer_is_kept(loop, capsys):
    assert loop.draw() == 0
    out = capsys.readouterr().out
    assert "question tool" in out and 'design sketch 1 of "' in out and sketch.MATCHES in out
    loop.say("The pane goes on the left")
    assert loop.gate() != 0
    assert "The pane goes on the left" in capsys.readouterr().err
    assert loop.draw(BODY.replace("Today -->", "Left -->")) == 0
    assert loop.gate() != 0             # the answer to sketch 1 says nothing of sketch 2
    loop.say(sketch.MATCHES)
    assert loop.gate() == 0
    [page] = study.studies(loop.root)
    assert page["answers"] == [
        {"sketch": 1, "answer": "corrected", "said": "The pane goes on the left"},
        {"sketch": 2, "answer": "matches", "said": sketch.MATCHES}]


@pytest.mark.sr("SR-631")
def test_ex9_an_unanswered_sketch_holds_until_the_owners_go(loop, capsys):
    assert loop.draw() == 0
    assert loop.gate("--go") != 0       # nothing was put to the owner yet: a go releases nothing
    assert "sketch 1 is not answered" in capsys.readouterr().err
    assert loop.gate("--go") == 0


@pytest.mark.sr("SR-631")
@pytest.mark.parametrize(("said", "passes"), [
    (f"{sketch.MATCHES} (Recommended)", True), (f"{sketch.MATCHES} (but not the pane)", False)])
def test_the_mark_an_agent_puts_on_an_option_is_not_a_correction(loop, said, passes):
    """Live, 2027-01-01: the agent recommended "It matches", the owner picked it, and the gate
    asked for a new drawing for good."""
    assert loop.draw() == 0
    loop.say(said)
    assert (loop.gate() == 0) is passes


@pytest.mark.sr("SR-631")
def test_ex10_a_rejected_sketch_asks_why_and_waits_for_the_next(loop, capsys):
    assert loop.draw() == 0
    loop.say(sketch.REJECTED)
    assert loop.gate() != 0
    assert "ask the owner why" in capsys.readouterr().err
    assert loop.draw(BODY.replace("After", "Another way")) == 0
    assert loop.gate() != 0 and "sketch 2 is not answered" in capsys.readouterr().err
    loop.say(sketch.MATCHES)
    assert loop.gate() == 0


@pytest.mark.sr("SR-631")
def test_a_sketch_without_the_fixed_sections_is_refused(loop, capsys):
    assert loop.draw("A few words.") != 0
    assert "Change at a glance" in capsys.readouterr().err
    assert study.studies(loop.root) == []


@pytest.mark.sr("SR-632")
def test_ex1_the_browser_opens_on_the_first_sketch_only(loop):
    assert loop.draw() == 0 and len(loop.opened) == 1
    assert loop.draw(BODY.replace("After", "Later")) == 0
    assert len(loop.opened) == 1
    [page] = study.studies(loop.root)
    assert page["stage"] == "sketch" and "Later" in page["body"]


@pytest.mark.sr("SR-632")
def test_ex5_only_the_final_design_is_left_for_git(loop, tmp_path, monkeypatch):
    """The draft is drawn twice, planned, then the loop closes without a delivery comparison."""
    assert loop.draw() == 0 and loop.draw(BODY.replace("After", "Later")) == 0
    loop.say(sketch.MATCHES)
    assert loop.gate() == 0
    findings, plan = tmp_path / "f.json", tmp_path / "preview.md"
    findings.write_text("[]", encoding="utf-8")
    plan.write_text(BODY + f"\n## {living.CHANGED}\n\nThe plan.\n", encoding="utf-8")
    agree_plan(loop.root, SESSION)
    assert _run(loop.root, "gate", "plan", "--intent", "INT-001", "--findings", str(findings),
                "--preview-file", str(plan)) == 0
    seen = subprocess.run(["git", "status", "--porcelain", "-uall"], cwd=loop.root,
                          capture_output=True, text=True, check=True).stdout
    assert "studies/draft-" not in seen and len(loop.opened) == 1
    from iaso.capture import proof

    monkeypatch.setattr(cmd_intent, "_owed", lambda *a: [])
    monkeypatch.setattr(cmd_intent, "_untraced_source", lambda *a: [])
    monkeypatch.setattr(proof, "unverified", lambda *a: [])
    ident = loop.state()["preview_loop"]
    assert _run(loop.root, "done", "--intent", "INT-001") == 0
    [page] = study.studies(loop.root)
    assert page["slug"] == living.final(ident) and page["stage"] == "delivery"
    assert [a["answer"] for a in page["answers"]] == ["matches"]
    assert "worktree" not in page and "session" not in page


@pytest.mark.sr("SR-632")
def test_the_draft_follows_a_loop_taken_over_by_another_checkout(loop, tmp_path):
    assert loop.draw() == 0
    ident, other = loop.state()["preview_loop"], tmp_path / "other"
    subprocess.run(["git", "init", "-q", str(other)], check=True)
    living.carry(loop.root, other, ident)
    assert "Today --> After" in study.get(other, living.draft(ident))["body"]


def _types(loop: Any, text: str, at: str = "", **reading: Any) -> None:
    """The owner types ``text``; the reader found ``reading`` in it."""
    from capture.capture_helpers import log_prompt

    from iaso.understand import read
    from understand.fakes import as_worker
    from understand.test_read_apply import write_applied

    digest = log_prompt(loop.root, text, session=SESSION, at=at or cmd_intent._now())
    core = open_core(loop.root)
    job = read.build(core, SESSION, message={"digest": digest, "text": text})
    [item] = [q for q in job.inputs["questions"] if q["kind"] == "sketch"]
    with as_worker(loop.root, SESSION):
        applied = read.apply(core, job, {"entries": [{
            "id": item["id"], "answer": "change", "evidence": text, "confidence": 0.95,
            **reading}]})
    write_applied(core, applied)


@pytest.mark.sr("SR-335")
@pytest.mark.parametrize("reading", [{"option": sketch.MATCHES}, {"answer": "accepted"}])
def test_a_plain_yes_typed_in_a_message_answers_the_sketch(loop, reading):
    """Live, 2026-12-31: "Yes, the sketch matches" was typed, and the question came back."""
    assert loop.draw() == 0
    _types(loop, "Yes, the sketch matches", **reading)
    assert loop.gate() == 0
    [page] = study.studies(loop.root)
    assert [a["answer"] for a in page["answers"]] == ["matches"]


@pytest.mark.sr("SR-335")
@pytest.mark.parametrize("reading", [
    {"answer": "open"}, {"option": sketch.MATCHES, "confidence": 0.3},
    {"option": None, "delegated": True}, {"option": sketch.MATCHES, "evidence": "never said"}])
def test_an_unclear_typed_answer_leaves_the_sketch_question_open(
        loop, capsys, reading):
    assert loop.draw() == 0
    _types(loop, "hm, go on maybe", **reading)
    capsys.readouterr()
    assert loop.gate() != 0
    assert "sketch 1 is not answered" in capsys.readouterr().err


@pytest.mark.sr("SR-335")
def test_a_typed_correction_counts_and_the_latest_answer_wins(loop, capsys):
    assert loop.draw() == 0
    _types(loop, "The pane goes on the left", option=None)
    assert loop.gate() != 0 and "The pane goes on the left" in capsys.readouterr().err
    assert loop.draw(BODY.replace("Today -->", "Left -->")) == 0
    assert loop.gate() != 0             # typed about sketch 1: it says nothing of sketch 2
    loop.say("Not yet")
    _types(loop, "It matches after all", at="2999-01-01T00:00:00Z", option=sketch.MATCHES)
    assert loop.gate() == 0


def test_where_the_owner_is_not_asked_no_message_is_read_for_the_sketch(loop, monkeypatch):
    from iaso import levels

    assert loop.draw() == 0
    monkeypatch.setattr(levels, "level", lambda *a, **k: levels.WARN)
    assert sketch.open_item(open_core(loop.root), SESSION) == []


@pytest.mark.sr("SR-635")
def test_ex1_a_sketch_names_no_record(loop, capsys):
    """The evaluator, 2026-12-31: a page for someone who never heard of iaso named INT-002 and
    ended with "Written from: INT-002, SR-003"."""
    assert loop.draw(BODY.replace("Drawn.", "INT-001 waits; it touches no other.")) != 0
    assert "it names INT-001" in capsys.readouterr().err
    assert loop.draw() == 0
    [page] = study.studies(loop.root)
    assert page["records"] and "Written from" not in page["body"]
