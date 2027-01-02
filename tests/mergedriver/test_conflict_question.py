"""Case report-cee7804c: a conflict a merge left in a worktree is settled by the owner's
question-tool answer, applied in that worktree even when the session's hook runs in main."""

from __future__ import annotations

import io
import json
from pathlib import Path

import pytest

from iaso.api import open_core
from iaso.hosts.claude_code import question_answer
from iaso.mergedriver import conflicts, open_conflicts
from mergedriver.mdhelpers import (
    THEIRS_STATEMENT,
    conflicted,
    events,
    ex,
    make_repo,
    parse,
    record,
    run_git,
)

pytestmark = pytest.mark.sr("SR-211")
SR = ".iaso/requirements/SR-005.md"


@pytest.fixture
def held(tmp_path: Path) -> tuple[Path, Path, dict]:
    """main, and a worktree whose SR-005 holds a conflict; the question asked there."""
    root = make_repo(tmp_path / "main")
    feat = tmp_path / "feat"
    run_git(root, "worktree", "add", "-q", "-b", "feat-x", str(feat))
    conflicted(feat)
    return root, feat, conflicts.ask(open_core(feat), "IC-001", "worktree-session")


def _answer(root: Path, hook_input, asked: dict, answer: str) -> None:
    question = asked["questions"][0]["question"]
    payload = hook_input("PostToolUse", tool_name="AskUserQuestion", tool_input=asked,
                         tool_response={"answers": {question: answer}})
    assert question_answer.main(stdin=io.StringIO(payload), stdout=io.StringIO(),
                                root=root) == 0


def test_the_answer_heard_in_main_settles_the_worktrees_conflict(held, hook_input) -> None:
    root, feat, asked = held
    assert [o["label"] for o in asked["questions"][0]["options"]] == [
        "Keep main's version", "Keep feat-x's version", "Both"]
    assert "SR-005" not in asked["questions"][0]["question"]
    _answer(root, hook_input, asked, "Keep feat-x's version")
    data = parse((feat / SR).read_text(encoding="utf-8"))[0]
    assert data["statement"] == THEIRS_STATEMENT and "conflict" not in data
    (entry,) = events(feat, "conflict-resolution")
    assert (entry["ic"], entry["take"], entry["by"]) == ("IC-001", "theirs", "owner")
    assert conflicts.pending(feat, "worktree-session") == []
    assert events(root, "conflict-resolution") == []


def test_the_owners_own_words_choose_nothing(held, hook_input) -> None:
    root, feat, asked = held
    _answer(root, hook_input, asked, "Both")      # no combined version is proposed
    assert len(open_conflicts(open_core(feat))) == 1
    asked = conflicts.ask(open_core(feat), "IC-001", "worktree-session")
    _answer(root, hook_input, asked, "let me think about it")
    assert len(open_conflicts(open_core(feat))) == 1
    assert events(feat, "conflict-resolution") == []


def test_a_pending_entry_cannot_point_another_question_at_the_conflict(held, hook_input) -> None:
    root, feat, asked = held
    other = {"questions": [{**asked["questions"][0], "question": "Which colour?"}]}
    from iaso.understand import files
    from iaso.understand.judge import question_key

    files.write_json_atomic(
        files.session_dir(feat, "worktree-session") / conflicts.QUESTIONS_FILE,
        [{"key": question_key("Which colour?"), "ic": "IC-001"}])
    _answer(root, hook_input, other, "Keep feat-x's version")
    assert len(open_conflicts(open_core(feat))) == 1


def _proposed(feat: Path) -> dict:
    """The agent proposed a combined version and recommends it; the question asked again."""
    core = open_core(feat)
    fields = dict.fromkeys(conflicts.find(core, "IC-001").fields,
                           "the relay keeps both wordings")
    conflicts.propose(core, "IC-001", fields, take="combined", why="both hold")
    return conflicts.ask(open_core(feat), "IC-001", "worktree-session")


def test_an_answer_that_applied_nothing_still_closes_the_question(held, hook_input) -> None:
    """SR-212: any answer closes the question; the conflict itself stays open."""
    root, feat, asked = held
    _answer(root, hook_input, asked, "Both")      # no combined version is proposed
    assert conflicts.pending(feat, "worktree-session") == []
    assert len(open_conflicts(open_core(feat))) == 1


def _said(root: Path, hook_input, question: str, options: list, answer: str,
          header: str = "") -> str:
    payload = hook_input("PostToolUse", tool_name="AskUserQuestion",
                         tool_input={"questions": [{"question": question, "options": options,
                                                    "header": header}]},
                         tool_response={"answers": {question: answer}})
    out = io.StringIO()
    assert question_answer.main(stdin=io.StringIO(payload), stdout=out, root=root) == 0
    return out.getvalue()


def _combined(feat: Path, text: str) -> None:
    core = open_core(feat)
    conflicts.propose(core, "IC-001",
                      dict.fromkeys(conflicts.find(core, "IC-001").fields, text),
                      take="combined", why="both hold")


def test_a_replaced_proposal_is_never_applied_from_the_old_question(held, hook_input) -> None:
    root, feat, _ = held
    _combined(feat, "first wording")
    asked = conflicts.ask(open_core(feat), "IC-001", "worktree-session")
    _combined(feat, "second wording the owner never saw")
    _answer(root, hook_input, asked, "Both (Recommended)")
    assert len(open_conflicts(open_core(feat))) == 1
    assert conflicts.pending(feat, "worktree-session") == []


def test_an_answer_the_pending_question_refused_is_not_applied_by_name(
        held, hook_input) -> None:
    root, feat, _ = held
    core = open_core(feat)
    asked = conflicts.ask(core, "IC-001", "worktree-session")
    _combined(feat, "a wording")     # the filed question is out of date, its text the same
    _answer(feat, hook_input, asked, "Keep main's version")
    assert len(open_conflicts(open_core(feat))) == 1


def test_the_recommended_combined_pick_heard_in_main_settles_the_worktrees_conflict(
        held, hook_input) -> None:
    root, feat, _ = held
    asked = _proposed(feat)
    _answer(root, hook_input, asked, "Both (Recommended)")
    assert open_conflicts(open_core(feat)) == ()
    (entry,) = events(feat, "conflict-resolution")
    assert (entry["ic"], entry["take"], entry["by"]) == ("IC-001", "combined", "owner")
    assert conflicts.pending(feat, "worktree-session") == []


@pytest.mark.parametrize("question, options", [
    ("IC-001: main and feat-x disagree. Which holds?", None),      # other words
    ("Is IC-001's branch rebased on both?", [{"label": "Both"}]),   # an unrelated question
])
def test_another_question_naming_the_conflict_applies_nothing_and_says_so(
        held, hook_input, question: str, options: list | None) -> None:
    root, feat, asked = held
    said = _said(root, hook_input, question, options or asked["questions"][0]["options"], "Both")
    assert "no answer was applied to IC-001" in said
    assert len(open_conflicts(open_core(feat))) == 1
    assert len(conflicts.pending(feat, "worktree-session")) == 1     # a mention closes nothing


def test_other_options_under_the_same_words_apply_nothing(held, hook_input) -> None:
    root, feat, asked = held
    changed = [{**o, "description": "something else"}
               for o in asked["questions"][0]["options"]]
    said = _said(root, hook_input, asked["questions"][0]["question"], changed,
                 "Keep main's version")
    assert "not applied" in said and len(open_conflicts(open_core(feat))) == 1


def test_an_error_in_the_other_checkout_loses_no_answer(
        held, hook_input, monkeypatch: pytest.MonkeyPatch) -> None:
    root, _, asked = held

    def broken(*args, **kw):
        raise OSError("disk gone")

    monkeypatch.setattr(conflicts, "apply_choice", broken)
    one = asked["questions"][0]
    said = _said(root, hook_input, one["question"], one["options"], "Keep main's version",
                 one["header"])
    assert "disk gone" in said
    assert events(root, "question-answer")



def test_the_agents_plain_wording_filed_first_applies_the_pick(held, hook_input) -> None:
    """DEC-685: asked in plain words, filed first."""
    root, feat, _ = held
    options = [{"label": o["label"], "description": "in plain words"}
               for o in conflicts.question_of(conflicts.find(open_core(feat), "IC-001"))[
                   "options"]]
    asked = conflicts.ask(open_core(feat), "IC-001", "worktree-session",
                          question="Which wording of the relay should hold?",
                          options=json.dumps(options))
    own = conflicts.question_of(conflicts.find(open_core(feat), "IC-001"))["options"]
    assert [o["description"] for o in asked["questions"][0]["options"]] == [
        f"in plain words. {o['description']}" for o in own]      # SR-744: iaso's account stays
    _answer(root, hook_input, asked, "Keep feat-x's version")
    assert open_conflicts(open_core(feat)) == ()


@pytest.mark.parametrize("question, labels, why", [
    ("Which holds for IC-001?", None, "no record id"),
    (None, ["Keep main's version", "Neither"], "exactly these labels"),
])
def test_a_wording_with_an_id_or_other_labels_is_refused(held, question, labels, why) -> None:
    _, feat, _ = held
    options = json.dumps([{"label": x, "description": "d"} for x in labels]) if labels else None
    with pytest.raises(conflicts.ConflictError, match=why):
        conflicts.ask(open_core(feat), "IC-001", "worktree-session", question=question,
                      options=options)


def test_a_title_in_an_unfiled_question_is_said(held, hook_input) -> None:
    root, feat, asked = held
    title = conflicts.find(open_core(feat), "IC-001").title
    said = _said(feat, hook_input, f"{title}: which holds?", asked["questions"][0]["options"],
                 "Both")
    assert "no answer was applied to IC-001" in said


def _worded(feat: Path, **kw) -> dict:
    return conflicts.ask(open_core(feat), "IC-001", "worktree-session",
                         question="Which wording of the relay should hold?", **kw)


def test_iasos_own_facts_follow_the_agents_words(held) -> None:
    _, feat, _ = held
    asked = _worded(feat)["questions"][0]["question"]
    title = conflicts.find(open_core(feat), "IC-001").title
    assert asked.startswith("Which wording of the relay should hold?")
    assert title in asked and "[main: " in asked


@pytest.mark.parametrize("change", [{"header": "Other"}, {"multiSelect": True}])
def test_a_changed_frame_applies_nothing(held, hook_input, change: dict) -> None:
    root, feat, _ = held
    asked = _worded(feat)
    shown = {"questions": [{**asked["questions"][0], **change}]}
    _answer(root, hook_input, shown, "Keep main's version")
    assert len(open_conflicts(open_core(feat))) == 1


def test_the_same_words_are_filed_for_one_conflict_only(held) -> None:
    _, feat, _ = held
    asked = _worded(feat)["questions"][0]["question"]
    from iaso.understand import files
    from iaso.understand.judge import question_key

    files.write_json_atomic(files.session_dir(feat, "other") / conflicts.QUESTIONS_FILE,
                            [{"key": question_key(asked), "ic": "IC-999"}])
    with pytest.raises(conflicts.ConflictError, match="already filed for IC-999"):
        _worded(feat)


def test_the_agents_words_asked_without_iasos_versions_say_so(held, hook_input) -> None:
    """report-10c942cb (IC-027): the coordinator filed its words, then asked them without the
    two versions iaso put under them; nothing applies, and the line says what was left out
    instead of claiming the question was never filed."""
    root, feat, _ = held
    asked = _worded(feat)["questions"][0]
    said = _said(root, hook_input, "Which wording of the relay should hold?", asked["options"],
                 "Keep feat-x's version", asked["header"])
    assert "without the two versions" in said and "not filed" not in said
    assert len(open_conflicts(open_core(feat))) == 1
    _answer(root, hook_input, {"questions": [asked]}, "Keep feat-x's version")
    assert open_conflicts(open_core(feat)) == ()      # asked as filed, it applies


def test_a_mapping_field_is_shown_in_words() -> None:
    """report-10c942cb: IC-027's proof plan reached the owner as a Python dict."""
    shown = conflicts.show_value("proof", {"plan": "tests pass", "evaluator": True})
    assert shown == "plan: tests pass; evaluator: yes"


def _long(feat: Path, ours: str, theirs: str, shared: int) -> dict:
    """SR-005 in conflict on one word, or many, before a long text both versions share."""
    rest = " ".join(f"shared{n}" for n in range(shared))
    conflicted(feat, **{side: record(statement=f"The relay {words} {rest}.", examples=[ex(1)])
                        for side, words in (("ours", ours), ("theirs", theirs),
                                            ("base", "waits"))})
    return conflicts.question_of(conflicts.find(open_core(feat), "IC-001"))


@pytest.mark.sr("SR-744")
def test_a_long_shared_text_is_shortened_in_sight_and_the_pick_still_counts(
        held, hook_input) -> None:
    """The host refuses a question of about 2,000 characters: iaso shortens what both versions
    share and says so, never a word they differ in."""
    from iaso.present import owner_text

    root, feat, _ = held
    asked = _long(feat, "stops", "goes on", 400)["question"]
    assert "[main: stops | feat-x: goes on]" in asked and "shared399." in asked
    assert "words both versions share" in asked and "shared200" not in asked
    asked = _worded(feat)
    assert len(asked["questions"][0]["question"]) <= owner_text.ASKABLE
    _answer(root, hook_input, asked, "Keep feat-x's version")
    assert open_conflicts(open_core(feat)) == ()


@pytest.mark.sr("SR-744")
def test_a_question_too_long_to_be_shown_whole_is_not_filed(held) -> None:
    root, feat, _ = held
    ours, theirs = (" ".join(f"{side}{n}" for n in range(150)) for side in ("left", "right"))
    own = _long(feat, ours, theirs, 3)
    assert "left149" in own["question"]         # every differing word stays
    assert all(len(o["description"]) < 500 for o in own["options"])
    assert "the rest stands in the question" in own["options"][0]["description"]
    for file in (feat / ".iaso/session").glob(f"*/{conflicts.QUESTIONS_FILE}"):
        file.unlink()
    with pytest.raises(conflicts.ConflictError, match="too long to be shown whole"):
        conflicts.ask(open_core(feat), "IC-001", "worktree-session")
    assert conflicts.pending(feat, "worktree-session") == []


@pytest.mark.sr("SR-744")
def test_a_question_filed_before_iaso_said_what_each_option_does_is_asked_again(
        held, hook_input) -> None:
    root, feat, _ = held
    asked = _worded(feat)
    [file] = (feat / ".iaso/session").glob(f"*/{conflicts.QUESTIONS_FILE}")
    filed = json.loads(file.read_text("utf-8"))
    for shown, option in zip(filed[0]["shown"][3], asked["questions"][0]["options"],
                             strict=True):
        shown[1] = option["description"] = "in plain words"
    file.write_text(json.dumps(filed), encoding="utf-8")
    one = asked["questions"][0]
    said = _said(root, hook_input, one["question"], one["options"], "Keep feat-x's version",
                 one["header"])
    assert len(open_conflicts(open_core(feat))) == 1
    assert "Nothing was decided" in said and "iaso conflict ask IC-001" in said
    _answer(root, hook_input, _worded(feat), "Keep feat-x's version")
    assert open_conflicts(open_core(feat)) == ()
