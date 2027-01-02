"""Recipes (``iaso.recipes``): one file sets a loop's levels, models and steps, and the question a
loop opens with offers the owner's own."""

# ruff: noqa: F811 - fixtures imported from the sibling test modules
from __future__ import annotations

import json
import os
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from core.test_levels import clean, machine  # noqa: F401

from iaso import levels, recipes
from iaso.api import open_core
from iaso.capture import proof
from iaso.understand import cmd_intent, files, loops, modelmenu, profile
from understand.test_intent_loop import DIGEST, NO_GAP, SESSION, WORDS, _findings, _run, _say
from understand.test_intent_loop import intent as intent  # noqa: PLC0414 - the fixture
from understand.test_profile import _answer
from understand.test_profile import opened as opened  # noqa: PLC0414 - the fixture

GATE = ("--intent", "INT-001", "--findings")


def _save(name: str, text: str) -> Path:
    path = recipes.folder() / f"{name}.toml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _ask_again(repo: Path, capsys: pytest.CaptureFixture[str], *argv: str) -> dict:
    capsys.readouterr()
    assert _run(repo, "open", "--wait", "--ask-again", *argv) == 0
    return json.loads(capsys.readouterr().out.splitlines()[0])


@pytest.fixture
def picked(opened: tuple, hook_input: Any, write_record: Any, monkeypatch: pytest.MonkeyPatch,
           capsys: pytest.CaptureFixture[str]) -> Any:
    """``picked(text)``: the owner saved that recipe as careful and picked it for the open loop."""
    repo, path, _ = opened
    monkeypatch.setattr(levels, "SESSION", SESSION)

    def pick(text: str) -> tuple[Path, Path, str]:
        _save("careful", text)
        said = _answer(repo, hook_input, _ask_again(repo, capsys), "careful")
        return repo, path, said
    return pick


@pytest.fixture
def skipping(picked: Any, intent: Path) -> Any:
    """``skipping(step)``: the loop on INT-001 whose recipe skips it."""
    def skip(step: str) -> tuple[Path, Path]:
        cmd_intent.loop_path(intent, SESSION, DIGEST).unlink()      # the fixture's own loop
        return picked(f'levels = "preset: trial"\nskip = ["{step}"]\n')[:2]
    return skip


@pytest.mark.sr("SR-713")
def test_sr713_a_skipped_proof_is_never_taken_as_shown(
        skipping: Any, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    repo, _path = skipping("proof")
    low = _findings(tmp_path)
    assert _run(repo, "gate", "clarify", *GATE, low) == 0
    capsys.readouterr()
    assert _run(repo, "gate", "plan", *GATE, low) == 0
    assert "the proof is skipped" in capsys.readouterr().out    # the agent is told as it builds
    shown = ["SR-040", "--evidence", "README.md", "--summary", "it ran", "--passed"]
    assert proof.run("proof", [*shown, "--root", str(repo)]) != 0       # nor is one recorded
    assert "the proof is skipped" in "".join(capsys.readouterr())
    assert _run(repo, "done", "--intent", "INT-001") == 0
    assert "every proof shown" not in (out := capsys.readouterr().out) and "proof (skipped)" in out
    core = open_core(repo)
    assert proof.not_shown(core, ["SR-040"])                    # still owed at the merge
    kinds = {e.kind: e.payload for e in core.events()}
    assert "intent-closed" not in kinds                         # what the merge check reads
    assert "proof (skipped)" in kinds["intent-done"]["let_through"]


@pytest.mark.sr("SR-713")
def test_sr713_ex2_a_skipped_plan_review_goes_on_to_building_and_shows_as_skipped(
        skipping: Any, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    repo, path = skipping("plan")
    low = _findings(tmp_path)
    capsys.readouterr()
    assert _run(repo, "gate", "clarify", *GATE, low) == 0
    assert "skipped" in capsys.readouterr().out
    data = files.read_json(path)
    assert data["step"] == "build" and data["stages"]["plan"]["state"] == "skipped"
    assert not cmd_intent._passed(data, "plan")
    (row,) = [r for r in loops.intent_rows(repo, {}, datetime.now(UTC)) if r["intent"] == "INT-001"]
    assert {s["name"]: s["gate"] for s in row["steps"]} == {
        "clarify": "passed", "plan": "skipped", "build": "open", "proven": "to come"}
    assert row["done"] == ["clarify"]
    assert _run(repo, "gate", "plan", *GATE, low) == 0          # asked anyway: still skipped
    assert files.read_json(path)["stages"]["plan"]["state"] == "skipped"
    assert _run(repo, "done", "--intent", "INT-001") == 0
    kinds = {e.kind: e.payload for e in open_core(repo).events()}
    assert "plan (skipped)" in kinds["intent-done"]["let_through"]
    assert "intent-closed" not in kinds


@pytest.mark.sr("SR-713")
def test_sr713_ex2_the_work_copys_lock_moves_on_to_building_too(
        skipping: Any, tmp_path: Path) -> None:
    from conftest import git

    from iaso import stages

    repo, _path = skipping("plan")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "records", "--no-verify")
    copy = tmp_path / "copy"
    git(repo, "worktree", "add", "-q", "-b", "intent/x", str(copy))
    assert _run(copy, "adopt") == 0
    assert _run(copy, "gate", "clarify", *GATE, _findings(tmp_path)) == 0
    assert stages.current(copy, "INT-001") == "build"


@pytest.mark.sr("SR-713")
def test_sr713_ex1_a_recipe_sets_one_check_and_the_readers_model_and_leaves_the_rest(
        picked: Any) -> None:
    machine("preset: trial")
    repo, _path, said = picked('levels = "gate.probe: block"\n'
                               '[models]\nreader = "claude-code:opus"\n')
    assert "careful" in said and "gate.probe stops" in said and "reader on claude-code:opus" in said
    assert levels.level("gate.probe", repo) == "block"
    assert levels.level("gate.findings", repo) == "warn"        # the machine's default
    assert modelmenu.pick("reader", repo) == ("claude-code", "opus")
    assert modelmenu.pick("fixer", repo) is None
    assert modelmenu.pick("reader") is None                     # this loop's alone
    from iaso.understand.dispatch import providers

    assert providers.resolve(open_core(repo), SESSION, "reader")[0][0] == "claude-code"


@pytest.mark.sr("SR-713")
@pytest.mark.parametrize(("text", "named"), [
    ('levels = "preset: trial\\nguard.stgae: off"', "guard.stgae"),             # EX-3
    ('levels = "preset: trial\\nguard.owner-words: off"', "guard.owner-words"),  # EX-4
    ('levels = "merge.owner-words: warn"', "merge.owner-words"),
    ('skip = ["clarify"]', "clarify"),
    ('modles = "x"', "modles"),
    ('[models]\nraeder = "claude-code:opus"', "raeder"),
    ('[models]\nreader = "claude-code:opsu"', "claude-code:opsu"),
    ('skip = "plan"', "skip"),
    ("levels = = 1", "line 1"),
])
def test_sr713_ex3_ex4_a_recipe_with_a_wrong_line_is_refused_and_relaxes_nothing(
        opened: tuple, hook_input: Any, capsys: pytest.CaptureFixture[str],
        monkeypatch: pytest.MonkeyPatch, text: str, named: str) -> None:
    repo, path, asked = opened
    monkeypatch.setattr(levels, "SESSION", SESSION)
    _save("wrong", text)
    before = files.read_json(path)
    capsys.readouterr()
    assert _run(repo, "open", "--wait", "--ask-again", "--profile", "wrong") != 0
    assert named in capsys.readouterr().err
    assert named in _answer(repo, hook_input, asked, "wrong")   # typed by the owner
    assert files.read_json(path)["levels"] == before["levels"]
    assert "recipe" not in files.read_json(path)
    assert levels.level("gate.probe", repo) == levels.level("guard.owner-words", repo) == "block"
    labels = [o["label"] for o in _ask_again(repo, capsys)["questions"][0]["options"]]
    assert "wrong" not in labels


@pytest.mark.sr("SR-713")
def test_sr713_ex5_a_recipe_written_for_an_evaluation_opens_a_loop_too(picked: Any) -> None:
    """The benchmark's own form, as its recipes are written, with the settings a run needs."""
    repo, path, said = picked("""# As landing, with links out of date let through.
agent = "claude-sonnet-5-6"
effort = "medium"
iaso = true
levels = \"\"\"
preset: landing
merge.links: off
snapshot: on
\"\"\"
[models]
judge = "openrouter:perplexity/pplx-decider-v1.3:free"
""")
    assert "merge.links is off" in said and "Made for claude-sonnet-5-6 medium" in said
    held = files.read_json(path)
    assert {k: held["levels"][k] for k in ("preset", "merge.links", "snapshot")} == {
        "preset": "landing", "merge.links": "off", "snapshot": "on"}
    assert modelmenu.pick("judge", repo) == ("openrouter", "perplexity/pplx-decider-v1.3:free")


@pytest.mark.sr("SR-713")
@pytest.mark.parametrize("text", ["iaso = false", "iaso = false\nnotes = true"])
def test_sr713_an_evaluations_arm_without_iaso_is_no_loop(text: str) -> None:
    _save("none", text)
    assert recipes.owners() == ([], [])
    with pytest.raises(recipes.Unreadable, match="only the benchmark"):
        recipes.find("none")


@pytest.mark.sr("SR-713")
def test_sr713_an_every_check_line_leaves_the_owners_words_guarded(picked: Any) -> None:
    repo, _path, _ = picked('levels = "*: off"\n')
    assert levels.level("gate.probe", repo) == "off"
    assert levels.level("guard.owner-words", repo) == "block"


@pytest.mark.sr("SR-713")
def test_sr713_a_recipe_changed_after_the_pick_changes_nothing(picked: Any) -> None:
    repo, _path, _ = picked('levels = "gate.probe: warn"\n')
    _save("careful", 'levels = "*: off"\nskip = ["proof"]\n')
    levels.forget()
    assert levels.level("gate.probe", repo) == "warn"
    assert levels.level("gate.findings", repo) == "block"
    assert levels.loop_recipe(repo)["skip"] == []


@pytest.mark.sr("SR-713")
def test_sr713_a_recipes_own_levels_reach_the_merge_of_its_branch(
        picked: Any) -> None:
    from conftest import git

    repo, path, _ = picked('levels = "preset: trial\\nmerge.tests: block"\n')
    git(repo, "checkout", "-q", "-b", "intent/x")
    git(repo, "config", "branch.intent/x.iasoloop", profile._id(files.read_json(path)))
    levels.forget()
    assert levels.level("merge.links", repo) == "warn"
    assert levels.level("merge.tests", repo) == "block"
    assert levels.level("merge.owner-words", repo) == "block"


@pytest.mark.sr("SR-714")
def test_sr714_ex1_the_machines_default_is_picked_and_no_page_opens(
        opened: tuple, hook_input: Any, capsys: pytest.CaptureFixture[str],
        monkeypatch: pytest.MonkeyPatch) -> None:
    import webbrowser

    monkeypatch.setattr(webbrowser, "open", lambda *_a, **_k: pytest.fail("a page opened"))
    repo, path, _ = opened
    machine("preset: trial")
    asked = _ask_again(repo, capsys)
    first = asked["questions"][0]["options"][0]["label"]
    assert first == "Hints only (Recommended)"
    _answer(repo, hook_input, asked, first)
    assert files.read_json(path)["levels"]["preset"] == "trial"


@pytest.mark.sr("SR-714")
def test_sr714_ex2_the_next_loop_offers_the_owners_saved_recipe(
        opened: tuple, capsys: pytest.CaptureFixture[str]) -> None:
    repo, _path, _ = opened
    machine("preset: trial")
    _save("careful", 'levels = "preset: landing"\nskip = ["plan"]\nagent = "claude-haiku-5-5"\n')
    (question,) = _ask_again(repo, capsys)["questions"]
    assert [o["label"] for o in question["options"]] == [
        "Hints only (Recommended)", "careful", "Stop only at the merge",
        "Quick questions and stop at the merge"]
    assert question["question"].endswith("type its name: Every check stops.")
    does = question["options"][1]["description"]
    assert "Skips the plan review" in does and "Made for claude-haiku-5-5" in does
    assert "Stop only at the merge" in does


@pytest.mark.sr("SR-714")
def test_sr714_more_recipes_than_the_question_holds_are_named_in_it(
        opened: tuple, capsys: pytest.CaptureFixture[str]) -> None:
    repo, _path, _ = opened
    machine("preset: trial")
    for n, name in enumerate(("oldest", "older", "newer", "newest")):
        os.utime(_save(name, ""), (n, n))
    (question,) = _ask_again(repo, capsys, "--profile", "older")["questions"]
    assert [o["label"] for o in question["options"]] == [
        "older (Recommended)", "Hints only", "newest", "newer"]
    assert "oldest, Stop only at the merge, Quick questions" in question["question"]
    assert question["question"].endswith("Every check stops.")


@pytest.mark.sr("SR-714")
def test_sr714_a_typed_name_picks_that_recipe(
        opened: tuple, hook_input: Any, capsys: pytest.CaptureFixture[str]) -> None:
    repo, path, _ = opened
    _save("careful", 'levels = "preset: landing"\n')
    _answer(repo, hook_input, _ask_again(repo, capsys), "Careful")
    assert files.read_json(path)["levels"]["recipe"] == "careful"


@pytest.mark.sr("SR-714")
@pytest.mark.parametrize("known", [True, False])
def test_sr714_a_recipe_changed_or_made_after_the_question_is_not_taken(
        opened: tuple, hook_input: Any, capsys: pytest.CaptureFixture[str], known: bool) -> None:
    repo, path, asked = opened
    if known:
        _save("careful", 'levels = "preset: landing"\n')
        asked = _ask_again(repo, capsys)
    _save("careful", 'levels = "*: off"\nskip = ["proof"]\n')
    assert "changed since" in _answer(repo, hook_input, asked, "careful")
    data = files.read_json(path)
    assert "preset" not in data["levels"] and "recipe" not in data


@pytest.mark.sr("SR-714")
def test_sr714_ex3_with_nobody_there_the_machines_default_holds(
        repo: Path, engine_standins: Any, capsys: pytest.CaptureFixture[str],
        monkeypatch: pytest.MonkeyPatch) -> None:
    from iaso.understand import worker

    machine("preset: trial")
    _save("careful", 'levels = "*: block"\n')
    engine_standins.dispatcher.script = {"clarify": NO_GAP}
    digest = _say(repo, "/iaso intent " + WORDS)
    worker.run_once(open_core(repo), SESSION)
    capsys.readouterr()
    assert _run(repo, "open", "--wait", "--timeout", "5") == 0
    assert "How strictly" not in capsys.readouterr().out
    assert not files.read_json(cmd_intent.loop_path(repo, SESSION, digest)).get("levels")
    monkeypatch.setattr(levels, "SESSION", SESSION)
    assert levels.level("guard.stage", repo) == "warn"
