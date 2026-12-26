"""SR-259: the early conflict's question is iaso's own (``iaso conflict ask``), passed to the
question tool word for word; the owner's pick is bound to that question by its key, never read
from the agent's words, and an agent's own pick of a side is refused."""

from __future__ import annotations

import contextlib
import io
import json
from pathlib import Path
from typing import Any

import pytest

from awareness.gitrepo import requirement
from awareness.test_claim_check import (
    OURS,
    THEIRS,
    _decisions,
    _lanes,
    _start_turn,
    _turn,
    early_asks,
)
from iaso import cli
from iaso.api import open_core

pytestmark = pytest.mark.sr("SR-259")


@pytest.fixture
def raised(tmp_path: Path, hook_input: Any, monkeypatch: pytest.MonkeyPatch
           ) -> tuple[Path, Path, Any]:
    """feat-y edits SR-005, which feat-x claims at another version: the decision is raised."""
    monkeypatch.setenv("IASO_SESSION_ID", "s1")
    other, mine = _lanes(tmp_path)
    _start_turn(mine)
    requirement(mine, "SR-005", "relay checks", OURS, feature="FEAT-002")
    _turn(mine, hook_input)
    [dec] = _decisions(mine)
    return other, mine, dec


def _run(root: Path, *args: str) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = cli.main([*args, "--root", str(root)])
    return code, out.getvalue(), err.getvalue()


def _asked(root: Path) -> dict[str, Any]:
    code, out, err = _run(root, "conflict", "ask", "SR-005")
    assert code == 0, err
    return json.loads(out)


def _owner_picks(root: Path, question: dict[str, Any], label: str) -> str:
    """The owner picks ``label``, through the real question-answer hook."""
    from iaso.hosts.claude_code import question_answer

    asked = {"questions": [question]}
    payload = {"session_id": "s1", "cwd": str(root), "hook_event_name": "PostToolUse",
               "tool_name": "AskUserQuestion", "tool_input": asked,
               "tool_response": {**asked, "answers": {question["question"]: label}}}
    out = io.StringIO()
    question_answer.main(stdin=io.StringIO(json.dumps(payload)), stdout=out, root=root)
    return out.getvalue()


def _state(root: Path, dec: str) -> tuple[str, str]:
    core = open_core(root)
    return core.index()[dec].fields["chosen"], core.status([dec])[dec].confirmation


def test_the_question_offers_both_versions_by_branch(raised: tuple[Path, Path, Any]) -> None:
    _other, mine, dec = raised
    [q] = _asked(mine)["questions"]
    assert q["question"] == dec.fields["question"]
    assert [o["label"] for o in q["options"]] == [
        "feat-x's version", "feat-y's version", "both, combined"]
    assert THEIRS[:30] in q["options"][0]["description"]


def test_the_owners_pick_is_bound_to_iasos_question(raised: tuple[Path, Path, Any]) -> None:
    other, mine, dec = raised
    [q] = _asked(mine)["questions"]
    said = _owner_picks(mine, q, "feat-x's version")
    assert "your answer is recorded" in said, said
    assert _state(mine, dec.id) == ("feat-x's version", "confirmed")
    assert _run(mine, "conflict", "ask", "SR-005")[0] == 1     # answered: nothing to ask


def test_a_reworded_question_settles_nothing(raised: tuple[Path, Path, Any]) -> None:
    _other, mine, dec = raised
    [q] = _asked(mine)["questions"]
    _owner_picks(mine, {**q, "question": "Which relay rule should hold, feat-x's or ours?"},
                 "feat-x's version")
    assert _state(mine, dec.id) == (dec.fields["chosen"], "proposed")


def test_a_typed_answer_records_nothing_and_says_so(raised: tuple[Path, Path, Any]) -> None:
    _other, mine, dec = raised
    [q] = _asked(mine)["questions"]
    from iaso.awareness.answer import apply_asked

    said = _owner_picks(mine, q, "keep feat-x's")      # typed, not one of the options
    assert "nothing was recorded" in said or "question stays open" in said, said
    assert _state(mine, dec.id) == (dec.fields["chosen"], "proposed")
    # read as an answer, typed words still name no option: nothing recorded, it stays open
    filed = mine / ".iaso" / "session" / "s1" / "early_questions.json"
    lines = apply_asked(open_core(mine), [(mine, filed)], [
        {"question": q["question"], "answer": "keep feat-x's", "options": q["options"]}])
    assert lines and "nothing was recorded" in lines[0], lines
    assert json.loads(filed.read_text("utf-8")), "the question stays open"


def test_swapped_descriptions_settle_nothing(raised: tuple[Path, Path, Any]) -> None:
    """What the owner read is what iaso filed: options shown otherwise record nothing."""
    _other, mine, dec = raised
    [q] = _asked(mine)["questions"]
    a, b, both = q["options"]
    shown = [{**a, "description": b["description"]}, {**b, "description": a["description"]},
             both]
    assert "nothing was recorded" in _owner_picks(mine, {**q, "options": shown},
                                                  "feat-x's version")
    assert _state(mine, dec.id) == (dec.fields["chosen"], "proposed")


def test_asked_in_another_session_is_still_bound(raised: tuple[Path, Path, Any],
                                                 monkeypatch: pytest.MonkeyPatch) -> None:
    """The question filed under another session id (the CLI's guess) still binds."""
    _other, mine, dec = raised
    monkeypatch.setenv("IASO_SESSION_ID", "cli-guess")
    [q] = _asked(mine)["questions"]
    assert "your answer is recorded" in _owner_picks(mine, q, "feat-y's version")
    assert _state(mine, dec.id) == ("feat-y's version", "confirmed")


def test_the_agent_cannot_pick_a_side(raised: tuple[Path, Path, Any],
                                      tmp_path: Path) -> None:
    _other, mine, dec = raised
    assert _run(mine, "decide", "--supersede", dec.id, "--chosen", "feat-x's version")[0] == 3
    # superseding it with the preset side is a pick too
    assert _run(mine, "decide", "--supersede", dec.id, "--chosen", dec.fields["chosen"],
                "--question", "which relay")[0] == 3
    assert _run(mine, "decide", "--question", "which relay", "--chosen", "keep theirs",
                "--decides", "SR-005")[0] == 3
    doc = tmp_path / "doc.json"
    doc.write_text(json.dumps({"updates": [{"id": dec.id, "chosen": "both, combined"}]}),
                   encoding="utf-8")
    code, _out, err = _run(mine, "capture", "--file", str(doc))
    assert code == 3 and "iaso conflict ask" in err, err
    # another question about the record names no side
    for chosen in ("by a regular expression", "both the name and the id"):
        assert _run(mine, "decide", "--question", "how are names checked", "--chosen",
                    chosen, "--decides", "SR-005")[0] == 0
    [q] = _asked(mine)["questions"]
    _owner_picks(mine, q, "both, combined")
    assert _run(mine, "decide", "--question", "how are both combined", "--chosen",
                "both, combined", "--decides", "SR-005")[0] == 0    # settled: refuses nothing


def test_the_stop_line_names_the_command(tmp_path: Path, hook_input: Any) -> None:
    _other, mine = _lanes(tmp_path)
    _start_turn(mine)
    requirement(mine, "SR-005", "relay checks", OURS, feature="FEAT-002")
    _lines, cards = _turn(mine, hook_input)
    assert early_asks(cards, THEIRS), cards
    assert "`iaso conflict ask SR-005`" in cards, cards


def _edit_check(root: Path, hook_input: Any, rel: str) -> str:
    from iaso import stale
    from iaso.hosts.claude_code import edit_check

    stale.ensure_linkmap(open_core(root))
    out = io.StringIO()
    payload = hook_input("PostToolUse", tool_name="Edit", session_id="s1",
                         tool_input={"file_path": str(root / rel)})
    assert edit_check.main(stdin=io.StringIO(payload), stdout=out, root=root) == 0
    text = out.getvalue()
    return json.loads(text)["hookSpecificOutput"]["additionalContext"] if text.strip() else ""


def test_the_write_itself_hands_the_ask_on_in_the_same_turn(
        tmp_path: Path, hook_input: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """DEC-742: right after the direct edit, not at the stop and not at the next prompt: the
    agent is told to ask with iaso's question; once it has, the stop queues nothing more and
    blocks nothing."""
    monkeypatch.setenv("IASO_SESSION_ID", "s1")
    _other, mine = _lanes(tmp_path)
    _start_turn(mine)
    requirement(mine, "SR-005", "relay checks", OURS, feature="FEAT-002")
    said = _edit_check(mine, hook_input, ".iaso/requirements/SR-005.md")
    assert "`iaso conflict ask SR-005`" in said and THEIRS[:30] in said, said
    [q] = _asked(mine)["questions"]                  # raised and asked in the same turn
    assert [o["label"] for o in q["options"]][0] == "feat-x's version"
    [dec] = _decisions(mine)
    assert "your answer is recorded" in _owner_picks(mine, q, "feat-x's version")
    assert _state(mine, dec.id) == ("feat-x's version", "confirmed")
    lines, cards = _turn(mine, hook_input)
    assert lines == [] and not early_asks(cards), (lines, cards)   # no hold, no second ask
    assert _decisions(mine) == [open_core(mine).index()[dec.id]]  # raised once
    # the same edit again tells nothing twice
    assert "iaso conflict ask" not in _edit_check(mine, hook_input, ".iaso/requirements/SR-005.md")


def test_filed_but_never_answered_still_gets_the_fallback(
        tmp_path: Path, hook_input: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("IASO_SESSION_ID", "s1")
    _other, mine = _lanes(tmp_path)
    _start_turn(mine)
    requirement(mine, "SR-005", "relay checks", OURS, feature="FEAT-002")
    _edit_check(mine, hook_input, ".iaso/requirements/SR-005.md")
    _asked(mine)                                     # filed, never put to the owner
    _lines, cards = _turn(mine, hook_input)
    assert early_asks(cards, THEIRS), cards


def test_no_ask_during_a_merge(tmp_path: Path, hook_input: Any,
                               monkeypatch: pytest.MonkeyPatch) -> None:
    """report-fefe57f4: a merge's records are the merge's to settle."""
    from iaso.mergedriver import driver

    _other, mine = _lanes(tmp_path)
    _start_turn(mine)
    requirement(mine, "SR-005", "relay checks", OURS, feature="FEAT-002")
    monkeypatch.setattr(driver, "git_operation", lambda root: "merge")
    assert "iaso conflict ask" not in _edit_check(mine, hook_input, ".iaso/requirements/SR-005.md")


def test_an_edit_with_no_other_version_asks_nothing(tmp_path: Path, hook_input: Any) -> None:
    _other, mine = _lanes(tmp_path)
    _start_turn(mine)
    requirement(mine, "SR-007", "pin names", "Names are pinned.", feature="FEAT-002")
    assert "iaso conflict ask" not in _edit_check(mine, hook_input, ".iaso/requirements/SR-007.md")


@pytest.mark.sr("SR-236")
def test_a_plain_decision_with_alternatives_is_written(tmp_path: Path) -> None:
    """SR-236 EX-1: no early conflict decision on the record, so nothing is refused."""
    _other, mine = _lanes(tmp_path)
    code, _out, err = _run(mine, "decide", "--question", "which relay", "--chosen", "A",
                           "--alt", "B", "--matters", "--decides", "SR-005")
    assert code == 0, err
    [dec] = _decisions(mine)
    assert (dec.fields["chosen"], dec.fields["alternatives"], dec.fields["matters"]) == (
        "A", ["B"], True)


@pytest.mark.sr("SR-236")
def test_a_decision_supersedes_an_ordinary_one_and_leaves_it_unchanged(tmp_path: Path) -> None:
    """SR-236 EX-2: an ordinary (not early) decision is replaced by a new one, never edited."""
    _other, mine = _lanes(tmp_path)
    assert _run(mine, "decide", "--question", "which relay", "--chosen", "A",
                "--alt", "B")[0] == 0
    [old] = _decisions(mine)
    before = open_core(mine).index()[old.id].fields
    code, _out, err = _run(mine, "decide", "--supersede", old.id, "--question", "which relay",
                           "--chosen", "B")
    assert code == 0, err
    core = open_core(mine)
    [new] = [d for d in _decisions(mine) if d.id != old.id]
    assert new.fields["chosen"] == "B"
    assert ("supersedes", old.id) in [(k.kind, k.target.record) for k in core.index()[new.id].links]
    assert core.index()[old.id].fields == before


# SR-259 EX-5: the question-answer hook runs under the agent session marker (iaso's install sets
# it for the whole Claude Code process); the approval cites the answer it logged instead of
# claiming the owner's word, and counts only when that answer is there and matches.


def test_the_pick_confirms_under_the_session_marker(raised: tuple[Path, Path, Any],
                                                    monkeypatch: pytest.MonkeyPatch) -> None:
    from iaso.guard import MARKER_NAME

    _other, mine, dec = raised
    monkeypatch.setenv(MARKER_NAME, "claude-code")
    [q] = _asked(mine)["questions"]
    assert "your answer is recorded" in _owner_picks(mine, q, "feat-x's version")
    assert _state(mine, dec.id) == ("feat-x's version", "confirmed")
    [approval] = [e for e in open_core(mine).events() if e.kind == "approval"
                  and e.payload.get("by") == "owner-answer"]
    assert approval.marker == "claude-code" and approval.payload["answer"]["digest"]


def test_no_logged_answer_confirms_nothing(raised: tuple[Path, Path, Any],
                                           monkeypatch: pytest.MonkeyPatch) -> None:
    """An approval citing an answer that was never logged leaves the decision proposed."""
    from iaso import log
    from iaso.awareness.answer import apply_asked
    from iaso.guard import MARKER_NAME

    _other, mine, dec = raised
    monkeypatch.setattr(log, "OWNER_HOOK", False)    # the agent's own run, not the answer hook
    monkeypatch.setenv(MARKER_NAME, "claude-code")
    [q] = _asked(mine)["questions"]
    filed = mine / ".iaso" / "session" / "s1" / "early_questions.json"
    apply_asked(open_core(mine), [(mine, filed)], [
        {"question": q["question"], "answer": "feat-x's version", "options": q["options"]}],
        ["sha256:" + "0" * 64])
    assert _state(mine, dec.id) == ("feat-x's version", "proposed")


def _answered(raised: tuple[Path, Path, Any], monkeypatch: pytest.MonkeyPatch
              ) -> tuple[Any, dict[str, Any], dict[str, Any], str]:
    """The owner picked feat-x's version under the marker: the core, the approval's payload,
    the logged answer it cites and that answer's digest."""
    from iaso.guard import MARKER_NAME

    _other, mine, _dec = raised
    monkeypatch.setenv(MARKER_NAME, "claude-code")
    [q] = _asked(mine)["questions"]
    _owner_picks(mine, q, "feat-x's version")
    core = open_core(mine)
    [approval] = [e for e in core.events() if e.kind == "approval"
                  and e.payload.get("by") == "owner-answer"]
    digest = approval.payload["answer"]["digest"]
    [logged] = [e for e in core.events() if e.digest == digest]
    return core, dict(approval.payload), dict(logged.payload), digest


def _problem(core: Any, payload: dict[str, Any], logged: dict[str, Any], digest: str,
             used: dict[str, str] | None = None) -> str | None:
    from iaso.confirm import owner_answer_problem

    return owner_answer_problem(payload, {digest: logged}, {} if used is None else used, core)


def test_the_matching_answer_carries_the_approval(raised: tuple[Path, Path, Any],
                                                  monkeypatch: pytest.MonkeyPatch) -> None:
    core, payload, logged, digest = _answered(raised, monkeypatch)
    assert _problem(core, payload, logged, digest) is None


def test_an_answer_for_another_record_confirms_nothing(raised: tuple[Path, Path, Any],
                                                       monkeypatch: pytest.MonkeyPatch) -> None:
    """Approving another record with the answer given for this decision."""
    core, payload, logged, digest = _answered(raised, monkeypatch)
    other = core.index()["SR-005"]
    payload["records"] = [{"id": "SR-005", "hash": other.hash}]
    assert _problem(core, payload, logged, digest) is not None


def test_an_unrelated_yes_confirms_nothing(raised: tuple[Path, Path, Any],
                                           monkeypatch: pytest.MonkeyPatch) -> None:
    core, payload, _logged, digest = _answered(raised, monkeypatch)
    yes = {"question": "Did you see SR-005 working?", "answer": "Yes", "via": "question-tool",
           "options": [{"label": "Yes", "description": ""}, {"label": "No", "description": ""}]}
    assert _problem(core, payload, yes, digest) is not None


def test_the_other_side_in_the_approval_confirms_nothing(raised: tuple[Path, Path, Any],
                                                         monkeypatch: pytest.MonkeyPatch) -> None:
    core, payload, logged, digest = _answered(raised, monkeypatch)
    payload["choice"] = {**payload["choice"], "take": "feat-y"}
    assert _problem(core, payload, logged, digest) is not None


def test_an_approval_listing_a_second_record_confirms_nothing(
        raised: tuple[Path, Path, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    core, payload, logged, digest = _answered(raised, monkeypatch)
    payload["records"] = [*payload["records"],
                          {"id": "SR-005", "hash": core.index()["SR-005"].hash}]
    assert _problem(core, payload, logged, digest) is not None


def test_an_answer_reused_for_another_decision_confirms_nothing(
        raised: tuple[Path, Path, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    core, payload, logged, digest = _answered(raised, monkeypatch)
    used: dict[str, str] = {}
    assert _problem(core, payload, logged, digest, used) is None
    assert _problem(core, payload, logged, digest, used) is None      # the same decision again
    other = {**payload, "records": [{"id": "DEC-999", "hash": "sha256:" + "1" * 64}]}
    assert "already confirmed" in (_problem(core, other, logged, digest, used) or "")


def test_an_answer_to_older_versions_confirms_nothing(raised: tuple[Path, Path, Any],
                                                      monkeypatch: pytest.MonkeyPatch) -> None:
    """The options shown carry the versions' words: an answer shown other words is older."""
    core, payload, logged, digest = _answered(raised, monkeypatch)
    logged["options"] = [{**o, "description": "an earlier wording"} if i == 0 else o
                         for i, o in enumerate(logged["options"])]
    assert _problem(core, payload, logged, digest) is not None


@pytest.mark.parametrize("change", ["missing", "non-answer"])
def test_a_missing_or_non_answer_confirms_nothing(raised: tuple[Path, Path, Any],
                                                  monkeypatch: pytest.MonkeyPatch,
                                                  change: str) -> None:
    from iaso.confirm import owner_answer_problem

    core, payload, logged, digest = _answered(raised, monkeypatch)
    answers = {} if change == "missing" else {digest: {**logged, "non_answer": True}}
    assert owner_answer_problem(payload, answers, {}, core) is not None


def test_a_decision_edited_later_only_stops_being_confirmed(
        raised: tuple[Path, Path, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    """The old approval no longer matches the decision as it is now: it confirms nothing
    current, like any superseded approval, and validate reports no approval error."""
    from iaso.capture.records import rewrite
    from iaso.validate import validate

    core, _payload, _logged, _digest = _answered(raised, monkeypatch)
    _other, mine, dec = raised
    rewrite(core, core.index()[dec.id], {"question": "Which relay rule holds now?"})
    core = open_core(mine)
    assert core.status([dec.id])[dec.id].confirmation != "confirmed"
    assert not [f for f in validate(core) if f.code == "approval" and dec.id in f.subject]


def test_a_missing_decision_or_no_core_is_no_error(raised: tuple[Path, Path, Any],
                                                   monkeypatch: pytest.MonkeyPatch) -> None:
    from iaso.awareness.answer import answer_problem

    core, payload, logged, _digest = _answered(raised, monkeypatch)
    assert answer_problem(None, payload, logged) is None
    gone = {**payload, "records": [{"id": "DEC-999", "hash": "sha256:" + "1" * 64}]}
    assert answer_problem(core, gone, logged) is None


class Held:
    """report-de87da57: a choice whose only approval is in the owner's name with no proof, saved
    in main and not pushed yet. It confirms nothing (SR-537) and holds every push."""

    def __init__(self, mine: Path, dec: str, patch: pytest.MonkeyPatch) -> None:
        from awareness.gitrepo import run_git
        from iaso import log

        self.mine, self.dec, self.git = mine, dec, run_git
        self.base = run_git(mine, "rev-parse", "HEAD").strip()
        run_git(mine, "update-ref", "refs/remotes/origin/main", self.base)
        patch.setattr(log, "OWNER_HOOK", False)      # only the answer hook writes with proof

    def save(self) -> None:
        self.git(self.mine, "add", "-A", "-f", ".iaso/log", ".iaso/decisions")
        self.git(self.mine, "commit", "-q", "--no-verify", "--allow-empty", "-m", "save")
        self.git(self.mine, "update-ref", "refs/heads/main", "HEAD")

    def claim(self, side: str = "feat-x") -> None:
        from iaso.awareness import answer

        core = open_core(self.mine)
        answer.record_answer(core, answer.early_of(core.index()[self.dec]), side, by="owner")
        self.save()

    def approvals(self) -> list[Any]:
        return [e for e in open_core(self.mine).log_read("events", ["approval"])]

    def append(self, kind: str, payload: dict[str, Any], at: int | None = None) -> None:
        from iaso import log
        from iaso.paths import IasoPaths

        log.append_many(IasoPaths(self.mine), "events", [(kind, payload)], at=at)
        self.save()

    def fake(self, **over: Any) -> dict[str, Any]:
        from iaso.approvals import approval_items

        return {"by": "owner", "records": approval_items(open_core(self.mine), [self.dec]),
                "choice": {"take": "feat-x", "option": "feat-x's version"}, **over}

    def write(self, name: str, payload: dict[str, Any], digest: str = "",
              at: str = "2026-12-20T00:00:00Z", save: bool = True) -> tuple[dict[str, Any], Path]:
        """An approval written without iaso, naming ``digest`` as its own when given."""
        from iaso import log
        from iaso.paths import IasoPaths

        entry = {"v": 1, "kind": "approval", "at": at, "marker": "none", "payload": payload,
                 "prev": None}
        entry["digest"] = digest or log.entry_digest(entry)
        path = IasoPaths(self.mine).log_kind_dir("approval") / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(log.canonical_json(entry) + b"\n")
        if save:
            self.save()
        return entry, path

    def owners(self) -> list[str]:
        """The approvals in the owner's name that confirm something."""
        from iaso.confirm import checked

        return [e.name for e, problem in checked(open_core(self.mine))
                if problem is None and e.payload.get("by") == "owner"]

    def pick(self, label: str) -> None:
        [q] = _asked(self.mine)["questions"]
        _owner_picks(self.mine, q, label)
        self.save()

    def lines(self) -> list[str]:
        from iaso.boundary.premerge import owner_holds

        return owner_holds(self.mine, self.base)


@pytest.fixture
def held(raised: tuple[Path, Path, Any], monkeypatch: pytest.MonkeyPatch) -> Held:
    return Held(raised[1], raised[2].id, monkeypatch)


@pytest.mark.sr("SR-539")
def test_the_same_pick_again_frees_the_push(held: Held) -> None:
    held.claim()
    held.claim()
    assert _state(held.mine, held.dec) == ("feat-x's version", "proposed")
    assert [f"iaso conflict ask {held.dec}" in line for line in held.lines()] == [True, True]
    held.pick("feat-x's version")
    assert held.lines() == []
    assert _run(held.mine, "conflict", "ask", "SR-005")[0] == 1     # proven now: nothing to ask


@pytest.mark.sr("SR-539")
def test_it_also_frees_the_push_when_the_record_changed_since(held: Held) -> None:
    held.claim()
    requirement(held.mine, "SR-005", "relay checks", OURS + " And one more clause.",
                feature="FEAT-002")
    held.pick("feat-x's version")
    assert held.lines() == []


@pytest.mark.sr("SR-539")
@pytest.mark.parametrize("label", ["feat-x's version", "feat-y's version", "both, combined"])
def test_whatever_they_pick_the_old_approvals_are_set_aside_and_confirm_nothing(
        held: Held, label: str) -> None:
    held.claim("feat-x")
    held.write("20261220T000000.000001Z-dddddddd.json",
               held.fake(choice={"take": "gone-branch", "option": "x"}))    # no longer offered
    held.pick(label)
    assert held.lines() == [] and _state(held.mine, held.dec) == (label, "confirmed")
    assert _run(held.mine, "conflict", "ask", "SR-005")[0] == 1
    held.git(held.mine, "update-ref", "refs/remotes/origin/main", "HEAD")
    assert held.owners() == []                      # on the remote too: only the answer counts


@pytest.mark.sr("SR-539")
def test_an_approval_forged_after_the_answer_is_held_whatever_its_date(held: Held) -> None:
    held.pick("feat-x's version")
    [real] = held.approvals()
    held.append("approval", {**real.payload, "by": "owner", "note": "invented"}, at=1_000_000)
    assert len(held.lines()) == 1


@pytest.mark.sr("SR-539")
def test_an_invalid_approval_beside_it_does_not_stop_the_question(held: Held) -> None:
    held.claim()
    [old] = held.approvals()
    held.append("approval", {"by": "agent-relayed", "records": old.payload["records"]})
    held.pick("feat-x's version")
    assert held.lines() == []


@pytest.mark.sr("SR-539")
def test_a_choice_already_on_the_remote_is_not_asked_again(held: Held) -> None:
    held.claim()
    held.git(held.mine, "update-ref", "refs/remotes/origin/main", "HEAD")
    assert _run(held.mine, "conflict", "ask", "SR-005")[0] == 1


@pytest.mark.sr("SR-539")
def test_an_entry_naming_a_proven_digest_as_its_own_is_held(held: Held) -> None:
    held.pick("feat-x's version")
    [real] = held.approvals()
    path = held.mine / ".iaso" / "log" / real.name
    forged = json.loads(path.read_text(encoding="utf-8"))
    forged["payload"] = {**forged["payload"], "by": "owner", "note": "invented"}
    path.with_name("20261201T000000.000001Z-ab.json").write_text(json.dumps(forged), "utf-8")
    held.save()
    assert len(held.lines()) == 1


@pytest.mark.sr("SR-539")
def test_the_agents_own_run_of_the_answer_step_proves_nothing(held: Held) -> None:
    from iaso.awareness.answer import apply_asked

    held.claim()
    [q] = _asked(held.mine)["questions"]
    filed = held.mine / ".iaso" / "session" / "s1" / "early_questions.json"
    apply_asked(open_core(held.mine), [(held.mine, filed)], [
        {"question": q["question"], "answer": "feat-x's version", "options": q["options"]}])
    held.save()
    assert len(held.lines()) == 2                    # what it wrote has no proof either


@pytest.mark.sr("SR-539")
def test_an_answer_never_proves_an_entry_whose_digest_a_fake_named(held: Held) -> None:
    from iaso import log, ownerstore
    from iaso.approvals import approval_items

    held.claim()
    other = held.fake(records=approval_items(open_core(held.mine), ["SR-005"]), choice=None)
    raw = {"v": 1, "kind": "approval", "at": "2026-12-20T00:00:00Z", "marker": "none",
           "payload": other, "prev": None}
    _entry, path = held.write("20261220T000000.000001Z-aaaaaaaa.json", held.fake(),
                              digest=log.entry_digest(raw))
    held.pick("feat-x's version")
    path.unlink()
    entry, _path = held.write("20261220T000000.000002Z-bbbbbbbb.json", other)
    assert not ownerstore.recorded(held.mine, entry)
    assert len(held.lines()) == 1


@pytest.mark.sr("SR-539")
def test_a_fake_pinning_other_words_never_confirms_them(held: Held) -> None:
    from iaso.capture.records import rewrite

    core = open_core(held.mine)
    path = Path(core.root) / core.index()[held.dec].path
    asked = path.read_text(encoding="utf-8")
    rewrite(core, core.index()[held.dec], {"chosen": "drop every relay check"})
    altered, fake = path.read_text(encoding="utf-8"), held.fake()
    path.write_text(asked, encoding="utf-8")
    held.write("20271220T000000.000001Z-cccccccc.json", fake, at="2027-12-20T00:00:00Z")
    held.pick("feat-x's version")
    path.write_text(altered, encoding="utf-8")
    held.save()
    assert _state(held.mine, held.dec)[1] != "confirmed" and held.owners() == []


@pytest.mark.sr("SR-539")
def test_an_answer_sets_aside_only_what_had_no_proof_when_it_was_asked(held: Held) -> None:
    held.claim()
    [q] = _asked(held.mine)["questions"]
    held.write("20261220T000000.000001Z-eeeeeeee.json", held.fake(note="written after"))
    _owner_picks(held.mine, q, "feat-x's version")
    held.save()
    [line] = held.lines()
    assert "eeeeeeee" in line


@pytest.mark.sr("SR-539")
def test_a_list_the_store_lacks_or_of_another_decision_sets_nothing_aside(held: Held) -> None:
    from iaso import ownerstore

    held.claim()
    [old] = held.approvals()
    listed = {**old.payload, "by": "owner-answer", "aside": [ownerstore.own_digest(old)],
              "answer": {"digest": "sha256:" + "0" * 64}}
    entry, _path = held.write("20261220T000000.000003Z-ffffffff.json", listed)
    assert len(held.lines()) == 2                    # the list has no proof either
    listed["records"] = [{"id": "DEC-999", "hash": old.payload["records"][0]["hash"]}]
    entry, _path = held.write("20261220T000000.000004Z-ffffffff.json", listed)
    ownerstore.record(held.mine, entry)             # the owner's, but about another decision
    assert len(held.lines()) == 2


def _listing(held: Held, old: Any, **over: Any) -> dict[str, Any]:
    from iaso import ownerstore

    return {**old.payload, "by": "owner-answer", "aside": [ownerstore.own_digest(old)],
            "answer": {"digest": "sha256:" + "0" * 64}, **over}


@pytest.mark.sr("SR-539")
def test_an_approval_the_store_holds_is_never_set_aside(held: Held) -> None:
    from iaso import ownerstore

    held.claim()
    [old] = held.approvals()
    ownerstore.record(held.mine, old)
    held.write("20261220T000000.000003Z-ffffffff.json", _listing(held, old))
    assert held.owners() == [old.name]


@pytest.mark.sr("SR-539")
def test_the_answer_to_an_unrelated_question_sets_nothing_aside(held: Held) -> None:
    from iaso.understand.judge import question_key

    held.claim()
    _asked(held.mine)
    path = held.mine / ".iaso" / "session" / "s1" / "early_questions.json"
    filed = json.loads(path.read_text(encoding="utf-8"))
    shown = [["blue", "a"], ["green", "b"]]
    filed[0].update(key=question_key("Which colour?"), shown=shown,
                    takes={"blue": "feat-x", "green": "feat-y"})
    path.write_text(json.dumps(filed), encoding="utf-8")
    _owner_picks(held.mine, {"question": "Which colour?", "header": "c", "multiSelect": False,
                             "options": [{"label": n, "description": d} for n, d in shown]}, "blue")
    held.save()
    assert len(held.lines()) == 1


@pytest.mark.sr("SR-539")
def test_an_archived_approval_is_not_asked_about_for_ever(held: Held) -> None:
    from iaso import log
    from iaso.paths import IasoPaths

    held.claim()
    [old] = held.approvals()
    log.archive(IasoPaths(held.mine), [old.name])
    held.save()
    held.pick("feat-x's version")
    assert _run(held.mine, "conflict", "ask", "SR-005")[0] == 1


@pytest.mark.sr("SR-537")
def test_an_entry_naming_a_stored_digest_confirms_nothing(held: Held) -> None:
    from iaso import ownerstore

    held.claim()
    [old] = held.approvals()
    ownerstore.record(held.mine, old)
    (held.mine / ".iaso" / "log" / old.name).unlink()
    held.write("20261220T000000.000005Z-abababab.json", held.fake(note="invented"),
               digest=old.digest)
    assert held.owners() == [] and len(held.lines()) == 1


@pytest.mark.sr("SR-539")
def test_only_an_answer_that_is_the_owners_sets_anything_aside(held: Held) -> None:
    from iaso import ownerstore

    held.claim()
    held.git(held.mine, "update-ref", "refs/remotes/origin/main", "HEAD")    # so it counts
    [old] = held.approvals()
    # neither stored nor landed: written in the work copy only
    _entry, path = held.write("20261220T000000.000006Z-cdcdcdcd.json", _listing(held, old),
                              save=False)
    assert held.owners() == [old.name]
    path.unlink()
    # stored, but not the answer to a question
    entry, _path = held.write("20261220T000000.000007Z-efefefef.json",
                              _listing(held, old, by="agent-relayed"))
    ownerstore.record(held.mine, entry)
    assert held.owners() == [old.name] and len(held.lines()) == 1


@pytest.mark.sr("SR-539")
def test_only_an_approval_in_the_owners_name_is_set_aside(held: Held) -> None:
    from iaso import ownerstore

    entry = {"v": 1, "kind": "approval", "at": "2026-12-20T00:00:00Z", "marker": "none",
             "payload": held.fake(by="auto-judge"), "prev": None}
    listed = {(held.dec, ownerstore.own_digest(entry))}
    assert not ownerstore.is_aside(held.mine, entry, listed)
    entry["payload"]["by"] = "owner"
    assert ownerstore.is_aside(held.mine, entry, {(held.dec, ownerstore.own_digest(entry))})


@pytest.mark.sr("SR-539")
def test_an_entry_no_digest_can_be_taken_of_is_held(held: Held) -> None:
    folder = held.mine / ".iaso" / "log" / "approval"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "20261220T000000.000009Z-99999999.json").write_text(
        '{"v":1,"kind":"approval","at":"2026-12-20T00:00:00Z","marker":"none","prev":null,'
        '"digest":"x","payload":{"by":"owner","note":"\\ud800"}}\n', encoding="utf-8")
    held.save()
    assert len(held.lines()) == 1


# SR-537: iaso's own library can log an answer copying iaso's question, and an approval citing it


def _invent(held: Held) -> None:
    from iaso.awareness import answer

    core = open_core(held.mine)
    early = answer.early_of(core.index()[held.dec])
    logged = core.log_append("events", "question-answer", {
        "question": core.index()[held.dec].fields["question"], "answer": "feat-x's version",
        "options": answer.filed_options(early), "via": "question-tool", "session": "s1"})
    answer.record_answer(core, early, "feat-x", by="owner-answer",
                         answer={"digest": logged.digest})
    held.save()


@pytest.mark.sr("SR-537")
def test_an_invented_answer_and_its_approval_count_for_nothing(held: Held) -> None:
    _invent(held)
    assert _state(held.mine, held.dec) == ("feat-x's version", "proposed")
    [line] = held.lines()
    assert "approval entry" in line and f"iaso conflict ask {held.dec}" in line
    held.pick("both, combined")         # the owner's real answer sets the invented one aside
    assert _state(held.mine, held.dec) == ("both, combined", "confirmed")
    assert held.lines() == []


@pytest.mark.sr("SR-537")
def test_a_real_answer_counts_where_only_its_approval_arrived(held: Held) -> None:
    """The answer itself stays in the log of the work copy it was given in."""
    held.pick("feat-x's version")
    [real] = held.approvals()
    [logged] = [e for e in open_core(held.mine).events()
                if e.digest == real.payload["answer"]["digest"]]
    (held.mine / ".iaso" / "log" / logged.name).unlink()
    assert _state(held.mine, held.dec) == ("feat-x's version", "confirmed")


@pytest.mark.sr("SR-537")
def test_a_real_answer_rewritten_after_it_was_saved_counts_for_nothing(held: Held) -> None:
    from iaso import log

    held.pick("feat-x's version")
    held.git(held.mine, "update-ref", "refs/remotes/origin/main", "HEAD")
    [real] = held.approvals()
    path = held.mine / ".iaso" / "log" / real.name
    entry = json.loads(path.read_text("utf-8"))
    entry["payload"]["note"] = "invented"
    entry["digest"] = log.entry_digest(entry)
    path.write_bytes(log.canonical_json(entry) + b"\n")
    assert _state(held.mine, held.dec)[1] == "proposed"         # before any commit
    held.base = held.git(held.mine, "rev-parse", "HEAD").strip()
    held.save()
    assert _state(held.mine, held.dec)[1] == "proposed"
    [line] = held.lines()
    assert "changed after it was saved" in line
