"""CAPTURE C2: iaso capture writes a whole read-back in one call (sp2 5.1, SR-034)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from capture_helpers import event_kinds, log_prompt, run, tree_bytes

from iaso.api import open_core

pytestmark = pytest.mark.sr("SR-235")

PROMPT = "please add multiply next to add; 2 times 3 is 6"
DOC = {
    "intent": {"quote": "add multiply next to add", "readback": "Add multiply beside add",
               "will": ["multiply(a, b) returns a * b"], "wont": ["no floats yet"],
               "assumptions": ["integers only, like add"]},
    "requirements": [{"title": "multiply returns the product",
                      "statement": "multiply(a, b) returns a * b",
                      "examples": [{"given": "a = 2 and b = 3", "when": "multiply runs",
                                    "then": "it returns 6", "quote": "2 times 3 is 6"},
                                   {"given": "a = 0", "when": "multiply runs",
                                    "then": "it returns 0"}],
                      "implemented_by": ["src/calc.py"]}],
    "decisions": [{"question": "Floats too?", "chosen": "integers only",
                   "alternatives": ["floats too"], "matters": True,
                   "recommended": "integers only", "decides": ["#1"]}],
}
SR_009 = """---
id: SR-009
title: add returns the sum
statement: add(a, b) returns a + b
examples:
- id: EX-1
  given: a = 1 and b = 2
  when: add runs
  then: it returns 3
---
"""


@pytest.fixture
def calc(repo: Path) -> Path:
    (repo / "src").mkdir()
    (repo / "src" / "calc.py").write_text("def add(a, b):\n    return a + b\n",
                                          encoding="utf-8")
    return repo


def capture(repo: Path, doc: dict, *extra: str, tmp: Path | None = None) -> int:
    path = (tmp or repo) / "capture.json"
    path.write_text(json.dumps(doc), encoding="utf-8")
    return run(repo, "capture", "--file", str(path), *extra)


def test_capture_writes_int_sr_dec_linked_and_proposed(calc: Path, capsys) -> None:
    digest = log_prompt(calc, PROMPT)
    assert capture(calc, DOC, "--prompt", digest[:20]) == 0
    core = open_core(calc)
    index = core.index()
    assert {"INT-001", "SR-001", "DEC-001"} <= set(index)
    statuses = core.status()
    assert {statuses[i].confirmation for i in ("INT-001", "SR-001", "DEC-001")} == {"proposed"}
    sr = index["SR-001"]
    assert [e.id for e in sr.examples] == ["EX-1", "EX-2"]
    assert sr.fields["examples"][0]["quote"] == "2 times 3 is 6"
    kinds = {(lk.kind, lk.target.record or lk.target.path) for lk in sr.links}
    assert kinds == {("derives_from", "INT-001"), ("implemented_by", "src/calc.py")}
    dec = index["DEC-001"]
    assert {(lk.kind, lk.target.record) for lk in dec.links} == {
        ("derives_from", "INT-001"), ("decides", "SR-001")}
    assert all(s.state == "current" for s in core.link_states())
    assert index["INT-001"].fields["prompt"] == digest.removeprefix("sha256:")[:16]
    out = capsys.readouterr().out
    assert "INT-001 proposed" in out and "SR-001 proposed" in out and "DEC-001 proposed" in out


def test_quote_must_be_verbatim_in_prompt(calc: Path, capsys) -> None:
    digest = log_prompt(calc, "please add a multiplication next to add")
    before = tree_bytes(calc)
    assert capture(calc, DOC, "--prompt", digest) == 2
    assert "not a verbatim part" in capsys.readouterr().err
    assert tree_bytes(calc) == before
    assert event_kinds(calc) == []


def test_words_of_another_message_name_it_when_it_is_the_only_one(calc: Path, capsys) -> None:
    right = log_prompt(calc, PROMPT)
    wrong = log_prompt(calc, "now look at the speed of add")
    assert capture(calc, DOC, "--prompt", wrong) == 2
    assert f"--prompt {right}" in capsys.readouterr().err
    example = {**DOC, "intent": {**DOC["intent"], "quote": "the speed of add"}}
    assert capture(calc, example, "--prompt", wrong) == 2       # the words of an example
    assert f"--prompt {right}" in capsys.readouterr().err
    log_prompt(calc, PROMPT + ", and keep it short")            # two hold them: no guess
    assert capture(calc, DOC, "--prompt", wrong) == 2
    said = capsys.readouterr().err
    assert "not a verbatim part" in said and "another message" not in said
    assert capture(calc, {**DOC, "intent": {**DOC["intent"], "quote": "never said"}},
                   "--prompt", right) == 2
    assert "another message" not in capsys.readouterr().err


def test_a_decision_quoting_the_typed_message_names_it_so_the_judge_reads_it(
        calc: Path) -> None:
    """report-a707e125: the owner answered the same point twice, because the judge was never
    shown the message a decision quoted."""
    from iaso.understand.premise import premise_of

    assert capture(calc, DOC, "--prompt", log_prompt(calc, PROMPT)) == 0
    said = "keep integers only for now, floats can wait"
    doc = {"intent": "INT-001", "decisions": [
        {"question": "Floats now?", "chosen": "later", "alternatives": ["now"],
         "quote": "floats can wait"},
        {"question": "Which type?", "chosen": "integers", "quote": "Integers (Recommended)"}]}
    digest = log_prompt(calc, said)
    assert capture(calc, doc, "--prompt", digest) == 0
    core = open_core(calc)
    typed, picked = core.index()["DEC-002"], core.index()["DEC-003"]
    assert typed.fields["prompt"] == digest.removeprefix("sha256:")[:16]
    assert said in [m["text"] for m in premise_of(core, typed).messages]
    # words that are in no typed message (a picked option) are written, and tied to none
    assert "prompt" not in picked.fields
    assert said not in [m["text"] for m in premise_of(core, picked).messages]


def test_an_update_corrects_what_a_decision_recommended(calc: Path, capsys) -> None:
    """report-a707e125: the recommended line kept the old rule after the choice was corrected."""
    assert capture(calc, DOC, "--prompt", log_prompt(calc, PROMPT)) == 0
    fix = {"id": "DEC-001", "chosen": "whole numbers", "recommended": "whole numbers"}
    assert capture(calc, {"updates": [fix]}) == 0
    assert open_core(calc).index()["DEC-001"].fields["recommended"] == "whole numbers"
    assert capture(calc, {"updates": [{"id": "DEC-001", "recommended": "neither"}]}) == 2
    assert "recommended must be an option" in capsys.readouterr().err


def test_update_of_confirmed_record_says_unconfirmed(repo: Path, write_record,
                                                     capsys) -> None:
    from iaso.approvals import approve

    write_record(repo, SR_009)
    approve(open_core(repo), ["SR-009"])
    doc = {"updates": [{"id": "SR-009", "add_examples": [
        {"given": "a = -1 and b = 1", "when": "add runs", "then": "it returns 0"}]}]}
    assert capture(repo, doc) == 0
    core = open_core(repo)
    assert core.status(["SR-009"])["SR-009"].confirmation == "unconfirmed-edit"
    assert [e.id for e in core.index()["SR-009"].examples] == ["EX-1", "EX-2"]
    assert "SR-009 was confirmed; this edit needs the owner again" in capsys.readouterr().out


def test_an_assumption_an_update_leaves_out_is_named_and_goes_back(
        calc: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """numer-r, 2027-01-01: one new assumption sent alone took about 30 settled ones with it."""
    def held():
        return open_core(calc).index()["INT-001"].fields["assumptions"]

    assert capture(calc, DOC, "--prompt", log_prompt(calc, PROMPT)) == 0
    before = held()
    assert before and capture(calc, {"updates": [{"id": "INT-001", "assumptions": ["new"]}]}) == 0
    said = capsys.readouterr().out
    assert held() == ["new"] and f"INT-001 lost {len(before)} of its assumptions" in said
    assert all(a in said for a in before)
    assert capture(calc, {"updates": [
        {"id": "INT-001", "add_assumptions": [*before, "new"]}]}) == 0
    assert held() == ["new", *before] and "lost" not in capsys.readouterr().out


@pytest.mark.parametrize(("record", "key", "old", "new"), [
    ("INT-001", "will", ["add numbers", "print the sum"], ["print the sum"]),
    ("INT-001", "wont", ["no fractions", "no undo"], ["no undo"]),
    ("SR-009", "examples", [{"given": "a is 1", "when": "add runs", "then": "it returns 2"},
                            {"given": "a is 5", "when": "add runs", "then": "it returns 6"}],
     [{"given": "a is 5", "when": "add runs", "then": "it returns 6"}])])
def test_a_list_an_update_shortens_names_what_it_lost_and_a_rewording_does_not(
        calc: Path, write_record, capsys, record, key, old, new) -> None:
    write_record(calc, SR_009)
    assert capture(calc, DOC, "--prompt", log_prompt(calc, PROMPT)) == 0
    assert capture(calc, {"updates": [{"id": record, key: old}]}) == 0
    capsys.readouterr()
    assert capture(calc, {"updates": [{"id": record, key: new}]}) == 0
    said = capsys.readouterr().out
    gone = old[0]["given"] if key == "examples" else old[0]
    kept = new[0]["given"] if key == "examples" else new[0]
    assert f"{record} lost 1 of its {key}" in said and gone in said and kept not in said
    other = [{**new[0], "given": "a is 7"}] if key == "examples" else ["something else"]
    assert capture(calc, {"updates": [{"id": record, key: other}]}) == 0
    assert "lost" not in capsys.readouterr().out


GUARDS = {"clarify-gate": "kept", "records-per-change": "kept", "untraced-line": "kept",
          "judge": "kept", "proofs": "replaced by the evaluator's verdict",
          "merge-hold": "kept"}


@pytest.mark.sr("SR-496")
def test_an_agent_can_state_the_guards_of_a_new_path(calc: Path, write_record) -> None:
    """report-34b64388: the judge asked for a table that no capture could write."""
    from iaso import guards

    write_record(calc, SR_009)
    new = {**DOC["requirements"][0], "guards": GUARDS}
    doc = {**DOC, "requirements": [new], "updates": [{"id": "SR-009", "guards": GUARDS}]}
    assert capture(calc, doc) == 0
    index = open_core(calc).index()
    (made,) = [r for r in index.values() if r.kind == "requirement" and r.id != "SR-009"]
    for record in (made, index["SR-009"]):
        assert record.fields["guards"] == GUARDS and guards.missing(record) == []


@pytest.mark.sr("SR-496")
@pytest.mark.parametrize("table", [
    {"merge hold": "kept"}, {"judge": "yes"}, {"judge": "dropped"}, {"judge": "replaced by"},
    {"judge": ""}, ["judge"]])
def test_a_guard_table_that_says_nothing_real_is_refused(
        calc: Path, write_record, capsys, table) -> None:
    write_record(calc, SR_009)
    before = tree_bytes(calc / ".iaso" / "requirements")
    assert capture(calc, {"updates": [{"id": "SR-009", "guards": table}]}) == 2
    assert "guards" in capsys.readouterr().err
    assert tree_bytes(calc / ".iaso" / "requirements") == before


@pytest.mark.parametrize("flags", [(), ("--dry-run",)])
@pytest.mark.parametrize("bad", [
    {"decisions": [{**DOC["decisions"][0], "title": "one title that says far too much " * 3}]},
    {"requirements": [{**DOC["requirements"][0], "examples": [
        {"id": "first", "given": "a is 1", "when": "add runs", "then": "it returns 2"}]}]}])
def test_what_the_write_would_refuse_is_refused_before_the_first_record(
        calc: Path, capsys, bad, flags) -> None:
    """numer-u, 2027-01-02: a capture stopped at its third decision, after eight records."""
    before = set(open_core(calc).index())
    assert capture(calc, {**DOC, **bad}, *flags) == 2
    core = open_core(calc)
    assert set(core.index()) == before and not core.store.problems()
    assert capsys.readouterr().err


@pytest.mark.parametrize("flags", [(), ("--dry-run",)])
def test_a_stage_that_freezes_the_records_refuses_the_dry_run_too(
        calc: Path, capsys, flags) -> None:
    from iaso import stages

    stages.set_stage(calc, "INT-170", "build")
    assert capture(calc, DOC, *flags) == 2
    assert "freezes the intent records" in capsys.readouterr().err


def test_a_long_question_with_no_title_is_written_whole_as_the_dry_run_said(
        calc: Path, capsys) -> None:
    """SR-605: only a title the agent writes is held to the limit."""
    asked = "Which error is reported when the restart length is wrong and the solver is another?"
    item = {k: v for k, v in DOC["decisions"][0].items() if k != "title"}
    doc = {**DOC, "decisions": [{**item, "question": asked}]}
    assert capture(calc, doc, "--dry-run") == 0 and asked in capsys.readouterr().out
    assert capture(calc, doc) == 0
    assert asked in [r.title for r in open_core(calc).index().values()]


def test_dry_run_writes_nothing(calc: Path, capsys) -> None:
    before = tree_bytes(calc)
    assert capture(calc, DOC, "--dry-run") == 0
    out = capsys.readouterr().out
    assert "dry run: nothing written" in out
    assert tree_bytes(calc) == before
    assert event_kinds(calc) == []


def test_prints_what_it_wrote_and_no_intent_card(calc: Path, capsys) -> None:
    """INT-037: the owner reads the request's read-back card, not a second card of ids."""
    assert capture(calc, DOC) == 0
    out = capsys.readouterr().out
    assert "INT-001 proposed" in out and "SR-001 proposed" in out
    assert "▸ Intent" not in out and "say \"ok\"" not in out


def test_decides_kind_checked_before_anything_is_written(calc: Path, capsys) -> None:
    """report-4f4168c4: a decision that decides another decision is refused with one iaso
    line (exit 2) before any record is written or any ID used."""
    assert capture(calc, DOC) == 0
    capsys.readouterr()
    before = tree_bytes(calc)
    events = event_kinds(calc)
    doc = {"intent": "INT-001",
           "decisions": [{"question": "Which provider runs background jobs?",
                          "chosen": "the settings decide", "decides": ["DEC-001"]}]}
    assert capture(calc, doc) == 2
    err = capsys.readouterr().err
    assert "DEC-001" in err and "Traceback" not in err
    assert tree_bytes(calc) == before
    assert event_kinds(calc) == events
    assert "DEC-002" not in open_core(calc).index()


def test_bad_document_writes_nothing(calc: Path) -> None:
    before = tree_bytes(calc)
    bad = {**DOC, "requirements": [{**DOC["requirements"][0],
                                    "implemented_by": ["src/missing.py"]}]}
    assert capture(calc, bad) == 2
    assert capture(calc, {"requirements": DOC["requirements"]}) == 2  # no intent
    assert tree_bytes(calc) == before


def test_escalated_intent_lists_its_members(calc: Path) -> None:
    doc = {**DOC, "intent": {**DOC["intent"], "mode": "escalated"}}
    assert capture(calc, doc) == 0
    core = open_core(calc)
    assert core.index()["INT-001"].fields["members"] == ["SR-001", "DEC-001"]
    assert all(s.state == "current" for s in core.link_states())


class _Judge:
    name = "fake"

    def __init__(self, verdict: str) -> None:
        self.verdict = verdict

    def contradiction(self, prompt, record):
        from iaso.contracts import Judgment

        return Judgment(action="contradiction", subject=record.id, verdict=self.verdict,
                        confidence=0.9, tier="act", backend="fake", fingerprint="f")


def _relay_doc(statement: str, **extra) -> dict:
    return {"intent": {"quote": "x", "readback": "relay"},
            "requirements": [{"title": statement, "statement": statement, **extra}]}


@pytest.mark.sr("SR-237")
def test_capture_names_the_requirement_a_new_one_contradicts(calc: Path) -> None:
    """SR-165 EX-2: 'never relays the choice' next to 'relays the choice'."""
    from iaso.capture.capture import capture as run

    core = open_core(calc)
    first = run(core, _relay_doc("The agent relays the choice the owner made"),
                backend=_Judge("benign"))
    second = run(open_core(calc), _relay_doc("The agent never relays the choice the owner made"),
                 backend=_Judge("contradicts"))
    old, new = first.written[1], second.written[1]
    assert any(f"{new} contradicts {old}" in line and f'"supersedes": ["{old}"]' in line
               for line in second.lines)


@pytest.mark.sr("SR-237")
def test_capture_supersedes_adds_the_link_and_names_nothing_for_it(calc: Path) -> None:
    from iaso.capture.capture import CaptureError
    from iaso.capture.capture import capture as run

    first = run(open_core(calc), _relay_doc("The agent relays the choice the owner made"))
    old = first.written[1]
    second = run(open_core(calc), _relay_doc("The agent never relays the choice",
                                             supersedes=[old]), backend=_Judge("contradicts"))
    new = second.written[1]
    links = open_core(calc).index()[new].links
    assert [(link.kind, link.target.record) for link in links
            if link.kind == "supersedes"] == [("supersedes", old)]
    assert not any("contradicts" in line for line in second.lines)
    with pytest.raises(CaptureError):
        run(open_core(calc), _relay_doc("another", supersedes=["INT-999"]))


@pytest.mark.sr("SR-237")
def test_ex1_a_capture_names_by_title_what_it_replaces_or_rewords(calc: Path) -> None:
    from iaso.capture.capture import capture as run

    old = run(open_core(calc), _relay_doc("The agent relays the choice the owner made")).written[1]
    title = open_core(calc).index()[old].title
    said = run(open_core(calc), {"updates": [
        {"id": old, "title": "The owner chooses alone", "statement": "The agent relays nothing"}]})
    assert f"{old} reworded ({title})" in said.lines    # the title it had
    third = run(open_core(calc), _relay_doc("The agent never relays it", supersedes=[old]))
    assert f"{third.written[1]} replaces {old} (The owner chooses alone)" in third.lines


@pytest.mark.sr("SR-383")
def test_a_captured_decision_supersedes_the_decisions_it_names(calc: Path) -> None:
    """report-5a256391: a decision's supersedes was dropped without a word."""
    from iaso.capture.capture import CaptureError
    from iaso.capture.capture import capture as run

    def doc(question: str, chosen: str, **extra: object) -> dict:
        return {"intent": {"quote": "q", "readback": "r"},
                "decisions": [{"question": question, "chosen": chosen,
                               "alternatives": ["none"], **extra}]}

    asked = "Which store keeps the owner answers?"
    first, old = run(open_core(calc), doc(asked, "the log")).written
    second, other = run(open_core(calc), doc("How long are drawings kept?", "a year",
                                             decides=[first])).written
    with pytest.raises(CaptureError):
        run(open_core(calc), doc(asked, "another", supersedes=[first]))
    dry = run(open_core(calc), doc(asked, "the tool", supersedes=[old, other]), dry_run=True)
    assert f"{old} would be superseded" in dry.lines
    third, new = run(open_core(calc), doc(asked, "the tool", supersedes=[old, other])).written
    core = open_core(calc)
    assert _live(core, "decision") == [new]
    assert core.index()[old].fields["chosen"] == "the log"
    # each link of both is carried over once, whatever its kind
    assert sorted((k.kind, k.target.record) for k in core.index()[new].links) == sorted([
        ("supersedes", old), ("supersedes", other), ("derives_from", third),
        ("derives_from", first), ("derives_from", second), ("decides", third),
        ("decides", first)])


@pytest.mark.sr("SR-383")
def test_a_carried_link_already_there_under_another_kind_is_kept(calc: Path) -> None:
    """One old decision derives from an intent the other one decides: both links stay."""
    from iaso.capture.capture import capture as run

    first, sr = run(open_core(calc), _cover_doc("Drawings are kept a year")).written
    a = run(open_core(calc), {"intent": first, "decisions": [
        {"question": "Where do drawings go?", "chosen": "a shelf", "decides": [sr]}]}).written[0]
    b = run(open_core(calc), {"intent": {"quote": "q", "readback": "r"}, "decisions": [
        {"question": "Who signs invoices?", "chosen": "nobody", "decides": [first]}]}).written[1]
    new = run(open_core(calc), {"intent": {"quote": "q", "readback": "r"}, "decisions": [
        {"question": "Is paper needed at all?", "chosen": "no", "supersedes": [a, b]}]}).written[1]
    links = {(k.kind, k.target.record) for k in open_core(calc).index()[new].links}
    assert {("derives_from", first), ("decides", first), ("decides", sr)} <= links


def _cover_doc(statement: str) -> dict:
    return {"intent": {"quote": "q", "readback": "r"},
            "requirements": [{"title": statement, "statement": statement}]}


def _live(core, kind: str) -> list[str]:
    from iaso.query import superseded_ids

    gone = superseded_ids(core.index())
    return [r.id for r in core.index().values() if r.kind == kind and r.id not in gone]


@pytest.mark.sr("SR-383")
def test_restated_requirement_supersedes_and_adds_no_near_duplicate(calc: Path) -> None:
    """SR-383 EX-1."""
    from iaso.capture.capture import capture as run

    plan = "The agent shows the owner the plan"
    old = run(open_core(calc), _cover_doc(f"{plan} each turn")).written[1]
    new = run(open_core(calc), _cover_doc(f"{plan} every turn")).written[1]
    core = open_core(calc)
    assert _live(core, "requirement") == [new]
    assert [(k.kind, k.target.record) for k in core.index()[new].links
            if k.kind == "supersedes"] == [("supersedes", old)]


@pytest.mark.sr("SR-383")
@pytest.mark.parametrize("old,new", [
    ("A refund above fifty euros does wait for owner approval",
     "A refund above fifty euros does not wait for owner approval"),
    ("A refund above fifty euros does wait for owner approval",
     "A refund above fifty euros does never wait for owner approval"),
    ("A refund above 50 euros waits for owner approval",
     "A refund above 500 euros waits for owner approval"),
    ("A refund above 50 euros waits for owner approval",
     "A refund below 50 euros waits for owner approval"),
    ("Orders ship before payment clears", "Orders ship after payment clears"),
    ("A refund above 50 and below 90 euros waits", "A refund above 90 and below 50 euros waits"),
    ("Drawings of a closed customer order stay in the archive folder for 30 days",
     "Drawings of a closed customer order stay in the archive folder for 30 years"),
])
def test_the_opposite_or_another_number_never_replaces_a_requirement(
        calc: Path, old: str, new: str) -> None:
    """The word overlap leaves out "not", "above", "after" and numbers, so a requirement was
    silently superseded by its opposite (found on iaso-lens, 2026-12-30)."""
    from iaso.capture.capture import capture as run

    def doc(statement: str) -> dict:
        return {"intent": {"quote": "q", "readback": "r"},
                "requirements": [{"title": "Refund approval", "statement": statement}]}

    first = run(open_core(calc), doc(old)).written[1]
    done = run(open_core(calc), doc(new))
    assert sorted(_live(open_core(calc), "requirement")) == sorted([first, done.written[1]])
    assert [line for line in done.lines if first in line and "both are kept" in line]


@pytest.mark.sr("SR-383")
@pytest.mark.parametrize("old,new", [
    ("A refund above fifty euros waits for owner approval",
     "Every refund above 50 euros waits for the approval of the owner"),
    ("Orders don't ship before payment clears", "Orders do not ship before the payment clears"),
])
def test_a_plain_rewording_still_replaces_the_requirement(
        calc: Path, old: str, new: str) -> None:
    from iaso.capture.capture import capture as run

    run(open_core(calc), _cover_doc(old))
    second = run(open_core(calc), _cover_doc(new)).written[1]
    assert _live(open_core(calc), "requirement") == [second]


@pytest.mark.sr("SR-383")
def test_restated_decision_is_edited_not_duplicated(calc: Path) -> None:
    """SR-383 EX-1 (decision)."""
    from iaso.capture.capture import capture as run

    def doc(chosen: str) -> dict:
        return {"intent": {"quote": "q", "readback": "r"},
                "decisions": [{"question": "Which store keeps the owner answers?",
                               "chosen": chosen, "alternatives": ["none"]}]}

    first = run(open_core(calc), doc("the log"))
    dec = first.written[1]
    run(open_core(calc), doc("the question tool"))
    core = open_core(calc)
    assert _live(core, "decision") == [dec]
    assert core.index()[dec].fields["chosen"] == "the question tool"


@pytest.mark.sr("SR-383")
def test_uncovered_topic_still_creates_a_record(calc: Path) -> None:
    """SR-383 EX-2."""
    from iaso.capture.capture import capture as run

    run(open_core(calc), _cover_doc("The agent shows the owner the plan each turn"))
    run(open_core(calc), _cover_doc("Backups of the log run nightly"))
    assert len(_live(open_core(calc), "requirement")) == 2


def test_an_intent_named_inside_the_intent_is_refused_with_the_form_to_write(
        calc: Path, capsys) -> None:
    digest = log_prompt(calc, PROMPT)
    assert capture(calc, DOC, "--prompt", digest) == 0
    before = tree_bytes(calc / ".iaso" / "intents"), tree_bytes(calc / ".iaso" / "requirements")
    more = [{"title": "power raises", "statement": "power(a, b) returns a ** b",
             "examples": [{"given": "2 and 3", "when": "power runs", "then": "it returns 8"}]}]
    capsys.readouterr()
    for intent in ({"id": "INT-001"}, {"id": "INT-001", "quote": "add multiply next to add"}):
        assert capture(calc, {"intent": intent, "requirements": more}, "--prompt", digest) == 2
        said = capsys.readouterr().err
        assert '"intent": "INT-001"' in said and '"updates": [{"id": "INT-001"' in said
    assert capture(calc, {"intent": {"id": "INT-077"}, "requirements": more}) == 2
    said = capsys.readouterr().err
    assert "no intent INT-077" in said and "updates" not in said    # not the same hint
    assert before == (tree_bytes(calc / ".iaso" / "intents"),
                      tree_bytes(calc / ".iaso" / "requirements"))
    assert capture(calc, {"intent": "INT-001", "requirements": more}, "--prompt", digest) == 0
    links = [lk.target.record for lk in open_core(calc).index()["SR-002"].links]
    assert links == ["INT-001"]


@pytest.mark.parametrize(("part", "named"), [
    ({"intent": {**DOC["intent"], "wants": ["x"]}}, "intent takes"),
    ({"requirements": [{**DOC["requirements"][0], "rationale": "x"}]}, "requirements[0] takes"),
    ({"requirements": [{**DOC["requirements"][0], "id": "SR-009"}]}, "SR-009 exists already"),
    ({"requirements": [{"title": "t", "examples": [{"given": "a", "then": "b", "expect": "c"}]}]},
     "requirements[0].examples[0] takes"),
    ({"requirements": [{**DOC["requirements"][0], "proof": {"plan": "p", "command": "c"}}]},
     "requirements[0].proof takes"),
    ({"decisions": [{**DOC["decisions"][0], "reason": "x"}]}, "decisions[0] takes"),
])
def test_a_key_iaso_does_not_read_is_named_not_dropped(calc: Path, write_record, capsys,
                                                       part: dict, named: str) -> None:
    write_record(calc, SR_009)
    assert capture(calc, {**DOC, **part}) == 2
    assert named in capsys.readouterr().err
    assert set(open_core(calc).index()) == {"SR-009"}


def test_a_requirement_added_with_a_change_of_its_intent_starts_current(calc: Path) -> None:
    """Only the new one: what stood before the change keeps its notice."""
    digest = log_prompt(calc, PROMPT)
    assert capture(calc, DOC, "--prompt", digest) == 0
    assert capture(calc, {
        "intent": "INT-001",
        "requirements": [{"title": "power raises", "statement": "power(a, b) returns a ** b",
                          "examples": [{"given": "2 and 3", "when": "power runs",
                                        "then": "it returns 8"}]}],
        "updates": [{"id": "INT-001", "will": ["multiply(a, b) returns a * b",
                                               "power(a, b) returns a ** b"]},
                    {"id": "SR-001", "title": "multiply gives the product"}]},
        "--prompt", digest) == 0
    core = open_core(calc)

    def to_intent(rid: str) -> list[str]:
        return [s.state for s in core.link_states([rid]) if s.link.target.record == "INT-001"]

    assert to_intent("SR-002") == ["current"] and to_intent("SR-001") == ["stale"]
