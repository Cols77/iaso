"""Four checks this machine turned down to a warning (``levels``), each tried blocking, warning
and switched back; then what still holds beside them, and the merge's own checks one by one."""

from __future__ import annotations

import io
import json
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

# the fixtures of these two lanes import their own helpers by bare name
sys.path += [str(Path(__file__).resolve().parents[1] / lane) for lane in ("host", "merge")]

# ruff: noqa: E402
from conftest import git
from core.test_gate_record import _status
from core.test_repin_cascade import Judge
from core.test_stage_wiring import (  # noqa: F401
    QUESTION,
    _answer,
    _denied,
    _edit,
    _judge_question,
    _low,
    _run,
    loop,
)
from merge_helpers import commit, write
from mergedriver.mdhelpers import conflicted, ex, parse, record
from mergedriver.test_merge_holds import delivered  # noqa: F401
from mergedriver.test_untraced_hold import MUL, _lanes, _merge
from test_push_new_work import _push, landings  # noqa: F401
from test_report import SR3, base  # noqa: F401
from test_stop_stale import (  # noqa: F401
    CHANGED,
    _block,
    _verify,
    edit,
    judge_reachable_tests_fail,
    project,
    run_stop,
    start_turn,
)
from understand.fakes import FakeDispatcher, as_worker
from understand.test_judge_cascade import world  # noqa: F401
from understand.test_judge_questions import answer, applied_on, notes, written

from iaso import let_through, levels, links, stages
from iaso.api import open_core
from iaso.boundary import merge_report, one_question, premerge, render
from iaso.capture import proof
from iaso.capture.capture import capture
from iaso.contracts import Target
from iaso.hosts.claude_code import pretool
from iaso.trace import record_links

pytestmark = pytest.mark.sr("SR-706", "SR-707")
RULES = {"links": "turn.links", "stages": "guard.stage", "wording": "ask.version",
         "readings": "ask.judge"}
LIMIT = "only the pages visitors load"
LINK = "SR-001#1"


@pytest.fixture
def running() -> None:
    """This machine turned the four checks, and the landing's own look at links, to a warning."""
    _opt_in()


def _opt_in(*off: str) -> None:
    """The machine's own file; the rules in ``off`` keep blocking."""
    names = [n for r, n in RULES.items() if r not in off] + ["merge.links"]
    machine(*(f"{n}: warn" for n in names))


def machine(*lines: str) -> None:
    path = levels.machine_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _at_plan(root: Path) -> None:
    stages.set_stage(root, "INT-001", "clarify")
    stages.advance(root, "INT-001")


# ---- one case per relaxed check: True when the check stopped the work or asked the owner -------


@pytest.fixture
def stops(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch, hook_input: Any):
    def links_() -> bool:
        root = request.getfixturevalue("project")
        start_turn(root)
        edit(root, "src/calc.py", CHANGED)
        return _block(run_stop(root, hook_input, verify=_verify())) is not None

    def stages_() -> bool:
        root = request.getfixturevalue("repo")
        _at_plan(root)
        return bool(_denied(_edit(root, "src/x.py")))

    def wording() -> bool:
        root = request.getfixturevalue("repo")
        return bool(_clash(root, monkeypatch, keeps=True))

    def readings() -> bool:
        root = request.getfixturevalue("world")
        _narrow(root)
        return bool(written(root))

    cases = {"links": links_, "stages": stages_, "wording": wording, "readings": readings}
    return lambda rule: cases[rule]()


def _clash(root: Path, monkeypatch: pytest.MonkeyPatch, keeps: bool) -> list[Any]:
    """Two wordings, the agent's combined one, and a judge that says whether it keeps both; the
    conflicts still open afterwards."""
    from iaso.mergedriver import conflicts

    fake = FakeDispatcher(script=lambda job: {"same_meaning": False, "keeps_both": keeps})
    monkeypatch.setattr("iaso.understand.dispatch.configured", lambda *a, **k: fake)
    conflicted(root, base=record(statement="Reports are sent.", examples=[ex(1)]),
               ours=record(statement="Reports are sent daily.", examples=[ex(1)]),
               theirs=record(statement="Reports are sent by mail.", examples=[ex(1)]))
    conflicts.propose(open_core(root), "SR-005", {"statement": "Reports are sent daily, by mail."})
    return conflicts.conflict_rows(open_core(root), hook=False, settle=True)


def _narrow(root: Path, *questions: dict) -> Any:
    limit = {"text": LIMIT, "reading": "narrows", "form": "assumption"}
    return applied_on(root, ["INT-001"], answer(
        ("INT-001", "supported"), questions=list(questions),
        **{"INT-001": {"clear": True, "assumptions": [limit]}}))


@pytest.mark.parametrize("rule", RULES)
def test_a_machine_that_did_not_opt_in_is_unchanged(rule: str, stops) -> None:
    """EX-12"""
    assert stops(rule)


@pytest.mark.parametrize("rule", RULES)
@pytest.mark.parametrize("own", [True, False])
def test_a_machine_switching_one_rule_off_brings_back_only_that_check(
        rule: str, own: bool, stops, running) -> None:
    """EX-10: its own check stops the work again; with the three others off it stays relaxed."""
    _opt_in(*((rule,) if own else (r for r in RULES if r != rule)))
    assert stops(rule) is own


@pytest.mark.parametrize("rule", RULES)
def test_a_project_cannot_switch_a_rule_off(rule: str, repo: Path, running) -> None:
    """EX-10: nothing in a project's own settings is read."""
    write(repo, ".iaso/config.yaml", f"levels: {{{RULES[rule]}: block}}\n")
    assert levels.level(RULES[rule], repo) == "warn"


# ---- links -------------------------------------------------------------------------------------


def test_a_moved_link_does_not_hold_the_turn(
        project: Path, hook_input, running) -> None:  # noqa: F811
    """EX-1"""
    from iaso import questions

    start_turn(project)
    edit(project, "src/calc.py", CHANGED)
    assert _block(run_stop(project, hook_input, verify=_verify())) is None
    assert not list(questions.open_(project))


def _refresh(root: Path, unchanged: bool | None) -> None:
    """A refresh tried: no model (None), or the judge says the meaning is kept or not."""
    judge = None if unchanged is None else Judge(unchanged, "x is no longer 1")
    links.repin_after_tests(open_core(root), LINK, runner=lambda paths: (True, "ran"), judge=judge,
                            diagnoser=SimpleNamespace(diagnose=lambda **_: (None, "no diagnosis")),
                            session="s1")


@pytest.fixture
def moved(base, tmp_path: Path, running, monkeypatch) -> tuple[Path, Path]:  # noqa: F811
    """main, and the work copy of ``feat``, whose commit moved SR-001's link to src/mod.py."""
    from iaso.understand import repin

    monkeypatch.setattr(repin, "open_judge", lambda core: None)
    monkeypatch.setattr(repin, "open_decider_tier", lambda core: None)
    root, wt = base[0], tmp_path / "feat"
    git(root, "worktree", "add", "-q", "-b", "feat", str(wt))
    write(wt, "src/mod.py", "x = 2\n")
    commit(wt, "change mod")
    return root, wt


def _landing(root: Path) -> tuple[int, int, str]:
    """Both forms of the merge check on ``feat`` merging into main, and what they print."""
    git(root, "merge", "-q", "--no-commit", "--no-ff", "--no-verify", "feat")
    quick = premerge.check(open_core(root))
    report = merge_report(open_core(root), "HEAD", run_full=False)
    from iaso.present import insights

    said = [*quick.lines, *(x.text for x in insights.lines(
        "merge", open_core(root), {"report": report}))]
    return quick.exit, report.exit, "\n".join(said)


@pytest.mark.parametrize("unchanged", [None, False])
def test_a_link_no_model_could_refresh_is_listed_and_lands(moved, unchanged) -> None:
    """EX-2: also one whose refresh the judge refused."""
    root, wt = moved
    _refresh(wt, unchanged)
    quick, report, said = _landing(root)
    assert quick == report == 0, said
    assert said.count("merge.links (") == 2 and f"{LINK} -> src/mod.py" in said, said


@pytest.mark.parametrize("trial", [True, False])
def test_a_new_requirement_nobody_approved_is_said_where_checks_warn(
        trial: bool, base) -> None:  # noqa: F811
    """SR-706: a merge that passed on hints lists it. Where every check blocks, what holds this
    merge is the missing proof, never the approval (SR-516 EX-2), and only that is named."""
    root, _ = base
    machine("preset: trial") if trial else levels.machine_file().unlink(missing_ok=True)
    git(root, "checkout", "-q", "-b", "feat")
    write(root, ".iaso/requirements/SR-009.md",
          "---\nid: SR-009\ntitle: Shipping is free\nstatement: Above 50.\n---\n")
    open_core(root).add_link("SR-009", "derives_from", Target(record="INT-001"))
    commit(root, "a new requirement")
    git(root, "checkout", "-q", "main")
    git(root, "merge", "-q", "--no-commit", "--no-ff", "--no-verify", "feat")
    report = premerge.check(open_core(root))
    said = "\n".join(report.lines)
    assert report.exit == (0 if trial else 5) and report.unapproved_sets == (), said
    line = "1 new or reworded requirement isn't approved yet: Shipping is free"
    assert (line in said) is trial, said


def test_a_moved_link_holds_the_landing_where_the_check_blocks(moved) -> None:
    levels.machine_file().unlink()
    quick, report, said = _landing(moved[0])
    assert quick == report == 1 and LINK in said, said


def _counted(root: Path) -> list[tuple[str, str]]:
    """The level and the commits of each time the check on links was counted."""
    path = levels.journal(root)
    rows = map(json.loads, path.read_text("utf-8").splitlines() if path.exists() else [])
    return [(r["level"], r["about"]) for r in rows if r.get("check") == "merge.links"]


def test_a_merge_is_counted_once_where_it_is_refused_and_where_it_passes(moved) -> None:
    """Looking at it, before or in between, counts nothing."""
    levels.machine_file().unlink()
    root, _ = moved
    feat = git(root, "rev-parse", "feat").strip()
    _landing(root)
    assert _counted(root) == []
    for hook in (premerge.HOOK, premerge.COMMIT_HOOK):
        assert premerge.run_hook(open_core(root), hook) == 1
    assert _counted(root) == [("block", feat)]
    machine("merge.links: warn")
    assert premerge.run_hook(open_core(root)) == 0
    assert _counted(root) == [("block", feat), ("warn", feat)]


def test_a_fast_forward_iaso_undoes_is_counted(moved) -> None:
    levels.machine_file().unlink()
    root, _ = moved
    feat, before = (git(root, "rev-parse", r).strip() for r in ("feat", "HEAD"))
    git(root, "merge", "-q", "--ff-only", "feat")
    premerge.run_post_merge(root)
    assert git(root, "rev-parse", "HEAD").strip() == before
    assert _counted(root) == [("block", feat)]


@pytest.mark.parametrize("push", ["warn", "block"])
def test_a_link_a_landing_only_listed_is_the_pushs_to_judge(
        push: str, moved, landings, monkeypatch, capsys) -> None:  # noqa: F811
    """EX-13: the landing that let it pass is not a checked one; the push looks again."""
    root, wt = moved
    before = git(root, "rev-parse", "HEAD").strip()
    _refresh(wt, None)
    git(root, "merge", "-q", "--no-commit", "--no-ff", "--no-verify", "feat")
    assert premerge.run_hook(open_core(root)) == 0
    git(root, "-c", "iaso.mergeHold=false", "commit", "-q", "--no-verify", "-m", "land feat")
    premerge.run_post_commit(root)
    assert landings == [False]
    machine(f"merge.links: {push}")
    code, said = _push(root, before, monkeypatch, capsys)
    assert LINK in said and (code == 1) is (push == "block"), said
    assert (push, git(root, "rev-parse", "HEAD").strip()) in _counted(root)
    if push == "block":     # what is wrong with it, and each way to fix it
        for words in ("target moved", "its last refresh failed: no model could judge",
                      f"iaso repin {LINK}", f"iaso relink {LINK}", f"iaso unlink {LINK}"):
            assert words in said, said


# ---- stages ------------------------------------------------------------------------------------


def _warning(got: dict) -> str:
    return str(got.get("hookSpecificOutput", {}).get("additionalContext") or "")


def test_a_source_file_is_edited_while_the_questions_are_open(
        loop: Path, running) -> None:  # noqa: F811
    """EX-17: the edit and the shell go through with the stage's one warning."""
    stages.set_stage(loop, "INT-001", "clarify")
    _judge_question(loop, QUESTION)
    first = _edit(loop, "src/x.py")
    assert "INT-001 is at clarify" in _warning(first) and not _denied(first)
    assert pretool.decide(loop, "s1", "Bash", {"command": "touch src/x.py"}) == {}
    assert all(p.stat().st_mode & 0o200 for p in loop.glob("*.md"))


def test_a_warned_edit_does_not_pass_the_clarify_gate(
        loop: Path, tmp_path: Path, running) -> None:  # noqa: F811
    """EX-22: with a question open, an agent that already edits code tries the gate, then done."""
    machine("guard.stage: warn")
    _judge_question(loop, QUESTION)
    assert not _denied(_edit(loop, "src/x.py"))
    write(loop, "src/x.py", "x = 2\n")
    gate = ("gate", "clarify", "--intent", "INT-001", "--findings", _low(tmp_path))
    assert _run(loop, *gate) == 1 and _run(loop, "done", "--intent", "INT-001") != 0
    assert stages.active(loop)[1] == "clarify"
    _answer(loop, QUESTION)
    assert _run(loop, *gate) == 0
    assert stages.active(loop) == ("INT-001", "plan")


@pytest.mark.parametrize("model", ["claude-opus-5-6", "claude-sonnet-5-6", "gpt-5.5-codex", ""])
def test_any_model_gets_the_warning(model: str, repo: Path, running) -> None:
    """EX-18: the session's model and a helper's, known to the host or not."""
    _at_plan(repo)
    edit_ = {"file_path": str(repo / "src/x.py")}
    got = pretool.decide(repo, "s1", "Edit", edit_, {"model": model, "agent_id": "a1"})
    assert "INT-001 is at plan" in _warning(got) and not _denied(got)
    assert pretool.decide(repo, "s1", "Edit", edit_, {"model": model}) == {}    # said once


def test_a_locked_file_is_edited_with_one_warning_per_stage(
        repo: Path, tmp_path: Path, running) -> None:
    """EX-4: and the file on disk is not read-only."""
    wt = tmp_path / "wt"
    write(repo, "src/x.py", "x = 1\n")
    commit(repo, "x")
    git(repo, "worktree", "add", "-q", "-b", "wt", str(wt))
    stages.set_stage(wt, "INT-001", "clarify")
    stages.advance(wt, "INT-001")
    assert (wt / "src/x.py").stat().st_mode & 0o200
    first, second = _edit(wt, "src/x.py"), _edit(wt, "src/x.py")
    assert "INT-001 is at plan" in _warning(first) and "next: iaso intent gate plan" in _warning(
        first) and not _denied(first)
    assert second == {}
    write(wt, "src/x.py", "x = 2\n")
    assert stages.advance(wt, "INT-001") == "build"     # the edit does not hold the gate either
    shell = pretool.decide(wt, "s1", "Bash", {"command": "touch .iaso/config.yaml"})
    assert "INT-001 is at build" in _warning(shell)      # a new stage warns once again


def test_an_edit_after_proven_only_warns(repo: Path, running) -> None:
    """EX-5"""
    stages.set_stage(repo, "INT-001", "clarify")
    for _ in range(3):
        stages.advance(repo, "INT-001")
    got = _edit(repo, "src/x.py")
    assert "INT-001 is at proven" in _warning(got) and not _denied(got)
    assert stages.current(repo, "INT-001") == "proven"


def test_a_record_file_still_refuses_a_direct_edit(repo: Path, running) -> None:
    _at_plan(repo)
    path = ".iaso/requirements/SR-001.md"
    assert _denied(_edit(repo, path))
    assert _denied(pretool.decide(repo, "s1", "Bash", {"command": f"touch src/x.py {path}"}))


def test_a_warning_never_skips_the_checks_of_the_calls_after_it(
        repo: Path, running, capsys: pytest.CaptureFixture[str]) -> None:
    """A host that sends several edits at once: the first only warns, the second is refused."""
    import time

    from iaso.hosts import neutral

    _at_plan(repo)
    neutral.run_tool_guard(
        {"session_id": "s1", "cwd": str(repo)},
        [("Edit", {"file_path": str(repo / "src/x.py")}),
         ("Edit", {"file_path": str(repo / ".iaso/requirements/SR-001.md")})],
        root=str(repo), start=time.monotonic())
    assert _denied(json.loads(capsys.readouterr().out))


def test_a_host_with_several_files_in_one_call_gets_the_warning_with_that_call(
        repo: Path, running, capsys: pytest.CaptureFixture[str]) -> None:
    import time

    from iaso.hosts import neutral

    _at_plan(repo)
    neutral.run_tool_guard({"session_id": "s1", "cwd": str(repo)},
                           [("Edit", {"file_path": str(repo / "src/x.py")})],
                           root=str(repo), start=time.monotonic())
    out = json.loads(capsys.readouterr().out)
    assert not _denied(out)
    assert "INT-001 is at plan" in out["hookSpecificOutput"]["additionalContext"]


def test_a_record_changed_at_build_reopens_its_gates(
        loop: Path, tmp_path: Path, running, capsys) -> None:  # noqa: F811
    """EX-14"""
    assert _run(loop, "gate", "clarify", "--intent", "INT-001", "--findings", _low(tmp_path)) == 0
    proof.set_evidence(open_core(loop), "SR-040", "README.md", "the command printed it", True)
    assert _run(loop, "gate", "plan", "--intent", "INT-001", "--findings", _low(tmp_path)) == 0
    doc = {"updates": [{"id": "SR-040", "title": "Reworded at build"}]}
    result = capture(open_core(loop), doc)
    assert result.updated == ("SR-040",) and "INT-001 is at build" in "\n".join(result.lines)
    assert _status(loop, capsys)["stages"]["plan"]["check"]["stale"]
    core = open_core(loop)
    for model, verdict in (("a", "benign"), ("b", "contradicts")):     # the re-run gate holds
        core.log_append("events", "judgment", {
            "subject": "SR-040", "action": "approval", "verdict": verdict, "confidence": 0.9,
            "tier": "accept", "backend": f"judge:{model}", "fingerprint": "f",
            "model_version": model, "version_drift": False, "probability": 0.9,
            "confidence_label": "high"})
    assert _run(loop, "done", "--intent", "INT-001") != 0
    assert "re-running it first" in capsys.readouterr().err
    assert stages.active(loop) == ("INT-001", "build")


# ---- wording and readings ----------------------------------------------------------------------


def test_a_combined_wording_that_keeps_both_is_applied_and_listed(
        repo: Path, monkeypatch, running) -> None:
    """EX-6"""
    assert _clash(repo, monkeypatch, keeps=True) == []
    data, _ = parse((repo / ".iaso/requirements/SR-005.md").read_text(encoding="utf-8"))
    assert data["statement"] == "Reports are sent daily, by mail." and "conflict" not in data
    core = open_core(repo)
    (entry,) = core.log_read("events", ["conflict-resolution"])
    assert entry.payload["by"] == "iaso-trial"
    from iaso.ownerstore import claims_owner

    assert not claims_owner(entry)      # never taken for the owner's word
    assert "SR-005" in "\n".join(let_through.other_lines(core, [f".iaso/log/{entry.name}"]))


def test_the_judge_sees_what_each_branch_changed() -> None:
    """A passage only one branch touched is no clash: the other's old text asks for nothing."""
    from iaso.mergedriver.samemeaning import _keeps_inputs

    said = _keeps_inputs("statement", {
        "base": "Kept 5 days. Sent by mail.", "ours": "Kept 5 days. Sent by mail. Signed.",
        "theirs": "Kept 7 days. Sent by mail."}, "Kept 7 days. Sent by mail. Signed.")
    assert said["ours_changed"] == [{"was": "", "now": "Signed."}]
    assert said["theirs_changed"] == [{"was": "Kept 5 days.", "now": "Kept 7 days."}]
    assert "ours_changed" not in _keeps_inputs("statement", {"ours": "a", "theirs": "b"}, "a b")


RUNS = "Cases run side by side, up to the limit; only their tests wait behind the lock."
ALONE = "Cases run one at a time, oldest first."


def test_a_passage_one_branch_kept_is_named_when_the_combined_wording_lacks_it() -> None:
    """SR-707 EX-7: the other branch rewrote the sentence and a part of it went unnoticed."""
    from iaso.mergedriver.samemeaning import lost

    both = {"base": RUNS, "ours": RUNS + " A bad one is named.", "theirs": ALONE}
    assert lost(both, ALONE + " A bad one is named.") == [
        "up to the limit", "only their tests wait behind the lock"]
    kept = "Cases run one at a time, up to the limit; only their tests wait behind the lock."
    assert lost(both, kept) == []
    days = {"base": "Kept 5 days.", "ours": "Kept 5 days, then archived.", "theirs": "Kept 7 days."}
    assert lost(days, "Kept 7 days, then archived.") == []      # a new number is no loss
    assert lost({"base": "A. B c d.", "ours": "A.", "theirs": "A. New."}, "A. New.") == []
    steps = {"given": "a full disk, and a mail server", "when": "it runs"}
    assert lost({"base": steps, "ours": steps, "theirs": {**steps, "given": "a full disk"}},
                {**steps, "given": "a full disk"}) == ["and a mail server"]
    assert lost({"ours": "a", "theirs": "b"}, "c") == []     # no base: the judge reads both


def test_a_judge_that_excuses_a_lost_passage_settles_nothing(
        repo: Path, monkeypatch, running, capsys) -> None:
    """SR-707 EX-7"""
    from iaso.mergedriver import cli

    monkeypatch.setattr("iaso.understand.dispatch.configured", lambda *a, **k: FakeDispatcher(
        script=lambda job: {"same_meaning": False, "keeps_both": True}))
    conflicted(repo, base=record(statement=RUNS, examples=[ex(1)]),
               ours=record(statement=RUNS + " A bad one is named.", examples=[ex(1)]),
               theirs=record(statement=ALONE, examples=[ex(1)]))
    for text, code in ((ALONE + " A bad one is named.", "no longer says"), (
            "Cases run one at a time, oldest first, up to the limit; only their tests wait behind "
            "the lock. A bad one is named.", "")):
        (repo / "both.yaml").write_text(f"statement: '{text}'\n", encoding="utf-8")
        cli.run("conflict", ["propose", "SR-005", "--file", str(repo / "both.yaml"),
                             "--root", str(repo)])
        said = "".join(capsys.readouterr())
        data, _ = parse((repo / ".iaso/requirements/SR-005.md").read_text(encoding="utf-8"))
        assert ("conflict" in data) is bool(code) and ("no longer says" in said) is bool(code), said


def test_a_combined_wording_that_drops_something_is_asked(
        repo: Path, monkeypatch, running) -> None:
    """EX-7"""
    assert len(_clash(repo, monkeypatch, keeps=False)) == 1
    report = merge_report(open_core(repo), "HEAD", run_full=False)
    assert report.exit == 4 and report.intent_conflicts


@pytest.mark.parametrize("field", ["chosen", "quote"])
def test_a_decisions_answer_and_the_owners_words_are_never_combined(
        repo: Path, field: str, running) -> None:
    from iaso.mergedriver.samemeaning import combinable

    clash = SimpleNamespace(fields={field: {"ours": "a", "theirs": "b"}})
    assert not combinable(open_core(repo), clash)
    clash.fields = {"statement": {"ours": "a", "theirs": "b"}}
    assert combinable(open_core(repo), clash)


def test_an_example_is_combined_only_when_the_owners_quote_in_it_is_the_same(
        repo: Path, running) -> None:
    from iaso.mergedriver.samemeaning import combinable, settle_combined

    core = open_core(repo)
    ours, theirs = {**ex(1), "quote": "a"}, {**ex(1), "quote": "b"}
    assert not combinable(core, SimpleNamespace(
        fields={"examples/EX-1": {"ours": ours, "theirs": theirs}}))
    same = SimpleNamespace(fields={"examples/EX-1": {"ours": ours, "theirs": ours}},
                           proposed={"fields": {"examples/EX-1": theirs}}, record="SR-005")
    assert combinable(core, same) and not settle_combined(core, same)


def test_a_combined_wording_never_replaces_the_side_the_owner_chose(
        repo: Path, monkeypatch, running) -> None:
    from iaso.awareness import answer as early_answer

    monkeypatch.setattr(early_answer, "settling", lambda *a, **k: SimpleNamespace(
        take="ours", dec="DEC-001", chosen="daily"))
    assert len(_clash(repo, monkeypatch, keeps=True)) == 1


def test_a_narrower_reading_is_dropped_and_listed_not_asked(
        world: Path, running) -> None:  # noqa: F811
    """EX-8"""
    applied = _narrow(world, {"question": "Did you mean only those?", "records": ["INT-001"],
                              "options": ["Yes", "No"]})
    assert written(world) == []
    assert any(LIMIT in n and "drop that limit" in n for n in notes(world))
    assert not [e for e in applied.entries if e["kind"] == "approval"]
    core = open_core(world)
    with as_worker(world, "s1"):
        for entry in applied.entries:
            core.log_append("events", entry["kind"], entry["payload"])
    path = ".iaso/intents/INT-001.md"
    assert "still has a limit" in let_through.other_lines(core, [path])[0]
    text = (world / path).read_text(encoding="utf-8")
    write(world, path, text.replace("Make pages load faster", "Make every page load faster"))
    (line,) = let_through.other_lines(open_core(world), [path])
    assert "dropped a limit" in line and LIMIT in line
    assert let_through.other_lines(open_core(world), []) == []


# ---- what still holds beside them ----------------------------------------------------------------


def test_a_large_request_still_holds_with_one_question(
        world: Path, running) -> None:  # noqa: F811
    """EX-16"""
    ids = ["SR-001", "SR-002", "SR-003"]
    commit(world, "before")
    path = world / ".iaso/intents/INT-001.md"
    data, body = parse(path.read_text(encoding="utf-8"))
    fields = {**data, "mode": "escalated", "members": ids}
    path.write_text(record(fields.pop("id"), fields.pop("title"), body, **fields), "utf-8")
    text = (world / ".iaso/requirements/SR-001.md").read_text(encoding="utf-8")
    for words in ("first", "second"):   # sent back to the agent once, then asked
        for i in ids:
            write(world, f".iaso/requirements/{i}.md", text.replace("SR-001", i).replace(
                "within two seconds", f"within two seconds, {words} wording of {i[-1]}"))
        applied = applied_on(world, ids, answer(*((i, "supported") for i in ids)))
        with as_worker(world, "s1"):
            for entry in applied.entries:
                open_core(world).log_append("events", entry["kind"], entry["payload"])
    (question,) = written(world)
    assert [r["id"] for r in question["records"]] == ids
    report = merge_report(open_core(world), "HEAD", run_full=False)
    (held,) = report.unapproved_sets
    assert held["waiting"] == ids and report.exit == 4


def test_a_failing_test_and_a_contradiction_still_hold(moved, monkeypatch) -> None:
    root, _wt = moved
    monkeypatch.setattr(premerge, "_contradictions",
                        lambda *a, **k: (["  SR-001 contradicts SR-002"], [], ""))
    quick, report, said = _landing(root)
    assert quick == report == 4 and "contradicts" in said
    from dataclasses import replace

    from iaso.boundary import exit_code

    clean = merge_report(open_core(root), "HEAD", run_full=False)
    assert exit_code(replace(clean, contradictions=(), failing={"SR-001": ["t"]})) == 5


def test_code_no_requirement_covers_still_holds(tmp_path: Path, running) -> None:
    """EX-23: a branch adds code no requirement covers and nothing is recorded for it."""
    root, _ = _lanes(tmp_path, {"src/mul.py": MUL})
    report = _merge(root)
    assert report.exit == 1 and "src/mul.py" in "\n".join(render(report))


def test_a_missing_proof_still_holds(
        loop: Path, delivered, tmp_path: Path, running, capsys) -> None:  # noqa: F811
    """EX-24: calling the loop done, then landing, with a proof still to be shown."""
    for stage in ("clarify", "plan"):
        assert _run(loop, "gate", stage, "--intent", "INT-001", "--findings", _low(tmp_path)) == 0
    capsys.readouterr()
    assert _run(loop, "done", "--intent", "INT-001") != 0
    assert "SR-040" in capsys.readouterr().err and stages.active(loop) == ("INT-001", "build")
    root, _ = delivered
    git(root, "merge", "-q", "--no-commit", "--no-ff", "--no-verify", "feat-x")
    report = premerge.check(open_core(root))
    assert [r["id"] for r in report.proofs] == ["SR-001"] and report.exit == 5


def test_an_unrecorded_change_to_a_covered_file_is_still_told(
        project: Path, hook_input, running) -> None:  # noqa: F811
    """EX-25: a function added to a file a requirement covers, with nothing recorded."""
    from iaso import stale
    from iaso.hosts.claude_code import edit_check

    stale.ensure_linkmap(open_core(project))
    start_turn(project)
    edit(project, "src/calc.py", CHANGED + "\n\ndef more(a):\n    return a\n")
    out = io.StringIO()
    edit_check.main(stdin=io.StringIO(hook_input(
        "PostToolUse", tool_name="Edit",
        tool_input={"file_path": str(project / "src/calc.py")})), stdout=out, root=project)
    assert "SR-001's link to src/calc.py is stale" in out.getvalue()
    assert "reword SR-001" in out.getvalue()


# ---- the one question about a large request's unapproved requirements --------------------------

SID = "test-session"
UNSAID = "a path outside a normal session leaves unsaid the guard: merge-hold"
NO_TRY = "the requirement has no example of an attempt to get past the guard: proofs"
WEAK = "a path outside a normal session replaces with something that does not do its job the " \
       "guard: judge"


def _waiting(root: Path, *titles: str) -> list[str]:
    """Branch feat adds one requirement per title to a large request, committed; their IDs."""
    git(root, "checkout", "-q", "-b", "feat")
    ids = [f"SR-{n:03d}" for n in range(10, 10 + len(titles))]
    for i, title in zip(ids, titles, strict=True):
        write(root, f".iaso/requirements/{i}.md",
              f"---\nid: {i}\ntitle: {title}\nstatement: {title} is done.\n---\n")
    write(root, ".iaso/intents/INT-002.md",
          "---\nid: INT-002\ntitle: Large\nquote: q\nreadback: r\nmode: escalated\n"
          f"members: [{', '.join(ids)}]\n---\n")
    commit(root, "large request")
    return ids


def _judged(root: Path, record_id: str, verdict: str = "supported", *beyond: str) -> None:
    core = open_core(root)
    with as_worker(root, "s1"):
        core.log_append("events", "verdict", {
            "id": record_id, "hash": core.index()[record_id].hash, "verdict": verdict,
            "beyond": list(beyond), "contradicts": ["x"] if verdict == "contradicts" else [],
            "links": record_links(core.index()[record_id]), "session": "s1"})


def _ask(root: Path) -> tuple[Any, str]:
    found, said = one_question.ask(open_core(root), None, SID)
    return found, "\n".join(said)


def _reply(root: Path, hook_input, asked: dict, pick: str = one_question.YES) -> str:
    """The owner's pick through the real answer hook; what the agent is told."""
    from iaso.hosts.claude_code import question_answer

    out = io.StringIO()
    payload = hook_input(
        "PostToolUse", tool_name="AskUserQuestion", tool_input=asked,
        tool_response={"answers": {asked["questions"][0]["question"]: pick}})
    assert question_answer.main(stdin=io.StringIO(payload), stdout=out, root=root) == 0
    return out.getvalue()


def _held(root: Path) -> list[str]:
    """What the landing of feat into main still waits on, of large requests."""
    git(root, "add", "-A")
    git(root, "commit", "-q", "--allow-empty", "-m", "answered")
    git(root, "checkout", "-q", "main")
    git(root, "merge", "-q", "--no-commit", "--no-ff", "--no-verify", "feat")
    report = premerge.check(open_core(root))
    git(root, "merge", "--abort")
    git(root, "checkout", "-q", "feat")
    assert ("iaso spec ask" in "\n".join(report.lines)) is bool(report.unapproved_sets)
    return [i for s in report.unapproved_sets for i in s["waiting"] if i.startswith("SR-")]


def test_one_yes_approves_exactly_the_waiting_members(
        base, running, hook_input) -> None:  # noqa: F811
    """EX-19: from the command to the landing, through the answer hook."""
    from iaso import cli

    root, _ = base
    ids = _waiting(root, "Totals", "Names", "Dates")
    for i in ids:
        _judged(root, i)
    asked, _said = _ask(root)
    text = asked["questions"][0]["question"]
    assert all(f"- {t} [" in text for t in ("Totals", "Names", "Dates"))
    assert not pretool.incomplete_question(asked) and "/iaso explain" in text
    assert cli.main(["spec", "ask", "--root", str(root)]) == 0
    assert _held(root) == ids
    told = _reply(root, hook_input, asked)
    assert all(f"{i}" in told for i in ids)
    assert _held(root) == []
    (approval,) = open_core(root).log_read("events", ["approval"])
    assert sorted(r["id"] for r in approval.payload["records"]) == ids
    assert approval.payload["by"] == "owner-answer"
    write(root, ".iaso/requirements/SR-010.md",
          "---\nid: SR-010\ntitle: Totals\nstatement: Totals are done twice.\n---\n")
    assert _held(root) == ["SR-010"]        # reworded later: it waits again, alone


def test_the_yes_counts_in_the_work_copy_that_asked(
        base, tmp_path: Path, running, hook_input) -> None:  # noqa: F811
    """EX-19: the session's hooks run in main, the question was made in a work copy."""
    root, _ = base
    ids = _waiting(root, "Totals")
    git(root, "checkout", "-q", "main")
    wt = tmp_path / "wt"
    git(root, "worktree", "add", "-q", str(wt), "feat")
    for i in ids:
        _judged(wt, i)
    asked, _said = _ask(wt)
    assert ids[0] in _reply(root, hook_input, asked)
    assert merge_report_sets(wt) == []


def merge_report_sets(root: Path) -> list[Any]:
    from iaso.boundary.report import _unapproved_sets

    core = open_core(root)
    return _unapproved_sets(core, "main", git(root, "diff", "--name-only", "main").splitlines())


def test_the_one_question_leaves_out_what_a_yes_must_not_settle(
        base, running, monkeypatch) -> None:  # noqa: F811
    """EX-20: each is named apart with the reason, and still holds the landing."""
    from iaso.contracts import Target

    root, _ = base
    ids = _waiting(root, "Agrees", "Contradicts", "Beyond", "Replaced", "Two versions", "Unsure")
    open_core(root).add_link("SR-010", "supersedes", Target(record="SR-013"))
    for i in ids:
        _judged(root, i, *{"SR-011": ("contradicts",), "SR-012": ("beyond", "adds a limit"),
                           "SR-015": ("waiting",)}.get(i, ()))
    monkeypatch.setattr("iaso.awareness.answer.early_decisions", lambda index: [
        SimpleNamespace(dec="SR-014", record="SR-014")])
    asked, said = _ask(root)
    text = asked["questions"][0]["question"]
    assert "- Agrees [" in text
    for title, why in (("Contradicts", "did not find that it matches"), ("Unsure", "did not find"),
                       ("Beyond", "did not find that it matches"), ("Replaced", "replaced it"),
                       ("Two versions", "choice between two versions")):
        assert f"- {title} [" not in text
        assert any(f'"{title}"' in line and why in line for line in said.splitlines()), title


@pytest.mark.sr("SR-747")
def test_a_yes_covers_what_the_question_said_of_other_records(
        base, running, hook_input) -> None:  # noqa: F811
    from iaso.contracts import Target

    root, _ = base
    ids = _waiting(root, "Newer")
    _judged(root, ids[0])
    before, _said = _ask(root)
    assert "Newer" in before["questions"][0]["question"]
    open_core(root).add_link(ids[0], "supersedes", Target(record="SR-002"))
    _reply(root, hook_input, before)        # an attempt: the link came after the question
    assert open_core(root).status(ids)[ids[0]].confirmation == "proposed"
    asked, said = _ask(root)
    assert asked is None and "the judge reads 1 of them first" in said
    _judged(root, ids[0])
    asked, _said = _ask(root)
    title = open_core(root).index()["SR-002"].title
    assert f"]: replaces {title}\n" in asked["questions"][0]["question"]
    assert ids[0] in _reply(root, hook_input, asked)
    assert open_core(root).status(ids)[ids[0]].confirmation == "confirmed"


def test_a_requirement_with_only_an_unsaid_safeguard_is_listed_with_its_gap(
        base, running) -> None:  # noqa: F811
    """DEC-1235: what the text leaves unsaid is shown; a safeguard it weakens keeps it out."""
    root, _ = base
    ids = _waiting(root, "Silent", "Untried", "Weakens", "Mixed")
    for i, beyond in zip(ids, ((UNSAID,), (NO_TRY, UNSAID), (WEAK,),
                                             (UNSAID, "adds a limit")), strict=True):
        _judged(root, i, "beyond" if beyond else "supported", *beyond)
    asked, said = _ask(root)
    text = asked["questions"][0]["question"]
    assert "]: does not mention: merge hold\n" in text
    assert "no example of an attempt to get past: proofs; does not mention: merge hold" in text
    assert "Weakens" not in text and '"Weakens"' in said
    assert "Mixed" not in text and '"Mixed"' in said


def test_a_no_a_reworded_member_or_the_agents_own_question_approves_nothing(
        base, running, hook_input) -> None:  # noqa: F811
    """EX-21"""
    import copy

    root, _ = base
    ids = _waiting(root, "Totals", "Names")
    for i in ids:
        _judged(root, i)
    asked, _said = _ask(root)
    _reply(root, hook_input, asked, one_question.OPTIONS[1]["label"])
    own = copy.deepcopy(asked)
    own["questions"][0]["question"] = "Is the blue one fine?"
    _reply(root, hook_input, own)
    own["questions"][0]["question"] = asked["questions"][0]["question"].replace("Names", "Colours")
    assert "approved nothing" in _reply(root, hook_input, own)
    soft = copy.deepcopy(asked)
    soft["questions"][0]["options"][0]["description"] = "Nothing much happens."
    assert "approved nothing" in _reply(root, hook_input, soft)
    assert not list(open_core(root).log_read("events", ["approval"])) and _held(root) == ids
    write(root, ".iaso/requirements/SR-011.md",
          "---\nid: SR-011\ntitle: Names\nstatement: Names are done twice.\n---\n")
    assert "approved nothing" in _reply(root, hook_input, asked)
    assert not list(open_core(root).log_read("events", ["approval"])) and _held(root) == ids


@pytest.mark.parametrize("titles", [("Totals", "Names", "Dates"),
                                    ("Totals", "Names", "Dates", "Colours")])
def test_the_one_question_shows_the_texts_of_up_to_three(
        base, running, hook_input, titles) -> None:  # noqa: F811
    """SR-707 EX-8: a longer list shows titles and how to read one; a changed text approves
    nothing."""
    root, _ = base
    ids = _waiting(root, *titles)
    for i in ids:
        _judged(root, i)
    asked, _said = _ask(root)
    text = asked["questions"][0]["question"]
    shown = [open_core(root).index()[i].fields["statement"] for i in ids]
    assert [f"\n  {s}\n" in text for s in shown] == [len(titles) <= 3] * len(titles)
    assert not pretool.incomplete_question(asked) and "/iaso explain" in text
    if len(titles) <= 3:
        import copy

        own = copy.deepcopy(asked)
        own["questions"][0]["question"] = text.replace(shown[0], "Something milder.")
        assert "approved nothing" in _reply(root, hook_input, own) and _held(root) == ids
    assert ids[0] in _reply(root, hook_input, asked) and _held(root) == []


def test_an_answer_never_approves_more_than_its_question_listed() -> None:
    """EX-21, at the check every reader of approvals makes."""
    codes = {i: one_question._code(i, "h") for i in ("SR-010", "SR-011")}
    logged = {"question": one_question._text([f"- Totals [{codes['SR-010']}]"]),
              "answer": one_question.YES, "options": one_question.OPTIONS}
    pins = [{"id": i, "hash": "h"} for i in codes]
    assert one_question.problem({"records": pins[:1]}, logged, {}) is None
    assert one_question.problem({"records": pins}, logged, {})
    assert one_question.problem({"records": [{"id": "SR-010", "hash": "h2"}]}, logged, {})
    assert one_question.problem({"records": pins[:1]}, {**logged, "answer": "No"}, {})


def test_the_judge_reads_each_waiting_member_before_the_one_question(
        base, running, monkeypatch) -> None:  # noqa: F811
    """EX-26"""
    from iaso.understand import queue

    queued: list[Any] = []
    monkeypatch.setattr(queue, "enqueue", lambda core, job: queued.append(job))
    root, _ = base
    ids = _waiting(root, "Read", "Unread")
    for i in ids[:1]:
        _judged(root, i)
    asked, said = _ask(root)
    assert asked is None and "ask again" in said
    (job,) = queued
    assert [r["id"] for r in job.inputs["records"]] == ["SR-011"]
    _judged(root, "SR-011")
    assert _ask(root)[0] is not None


def test_the_one_question_is_not_made_where_the_judge_asks(base) -> None:  # noqa: F811
    root, _ = base
    _judged(root, *_waiting(root, "Totals"))
    asked, said = _ask(root)
    assert asked is None and "asks the owner about each" in said


# ---- the merge's own checks, one by one ----------------------------------------------------------

ROW = {"id": "SR-001", "title": "Totals", "why": "not run"}
SECTIONS = {"merge.owner-words": {"owner_holds": ("  an entry",)},
            "merge.conflict": {"intent_conflicts": (ROW,)},
            "merge.links": {"stale_links": ("  SR-001#1",)},
            "merge.records": {"integrity": ("validate: SR-001 is wrong",)},
            "merge.untraced": {"integrity": ("untraced source src/x.py",)},
            "merge.tests": {"verification": {}},
            "merge.proof": {"proofs": (ROW,)},
            "merge.questions": {"questions": (ROW,)},
            "merge.approval": {"unapproved_sets": (ROW,)},
            "merge.contradiction": {"contradictions": ("  SR-001 contradicts SR-002",)}}


@pytest.mark.parametrize("check", SECTIONS)
def test_each_merge_check_holds_only_where_it_blocks(check: str, repo: Path) -> None:
    from iaso.boundary.report import MergeReport, _soften, exit_code

    clean = {"base": "main", "verification": {"available": True}}
    report = MergeReport(**{**clean, **SECTIONS[check]})
    machine(*(f"{c}: warn" for c in SECTIONS if c != check))
    held = _soften(report, repo, "c1")
    assert exit_code(held) != 0 and held.soft == ()
    machine(f"{check}: warn")
    passed = _soften(report, repo, "c1")
    assert exit_code(passed) == 0 and passed.soft == (check,)
    assert check in "\n".join(render(passed))
    machine(f"{check}: off")
    unread = _soften(report, repo, "c1")
    assert exit_code(unread) == 0 and check not in "\n".join(render(unread))
    assert levels.counts(repo) == {check: {"block": 1, "warn": 1, "different": 1}}


def test_a_damaged_log_holds_at_every_level(repo: Path) -> None:
    from iaso.boundary.report import MergeReport, _soften, exit_code

    machine("*: off")
    assert exit_code(_soften(MergeReport(
        base="main", verification={"available": True}, integrity=("a broken chain",)), repo)) == 1


def test_a_merge_that_drops_a_log_entry_is_held_with_every_check_off(tmp_path: Path) -> None:
    """report-8406fb49: a branch merge of main recorded with the branch's own tree lost the
    entries main had just gained; the check git runs only listed it here, and main lost them."""
    root, _ = _lanes(tmp_path, {"notes2.txt": "x\n"})
    open_core(root).log_append("events", "rejection", {"record": "SR-001", "reason": "one"})
    commit(root, "main gains an entry")
    feat = tmp_path / "feat"
    bad = git(feat, "commit-tree", "HEAD^{tree}", "-p", "HEAD", "-p", "main", "-m", "main in")
    git(feat, "reset", "-q", "--hard", bad.strip())
    git(root, "merge", "-q", "--no-commit", "--no-ff", "--no-verify", "feat")
    machine("*: off")
    report = premerge.check(open_core(root))
    assert report.exit == 1 and [r for r in report.validate_errors if "deleted by this" in r]
    assert premerge.run_hook(open_core(root)) != 0


def test_a_merge_goes_on_with_hints_and_never_counts_as_checked(
        delivered, tmp_path: Path) -> None:  # noqa: F811
    root, _ = delivered
    git(root, "merge", "-q", "--no-commit", "--no-ff", "--no-verify", "feat-x")
    machine("merge.proof: warn")
    report = premerge.check(open_core(root))
    assert report.exit == 0 and "merge.proof" in report.soft and not report.proofs
    assert "merge.proof (" in "\n".join(report.lines)
    assert premerge.run_hook(open_core(root)) == 0
    git(root, "commit", "-q", "--no-verify", "-m", "land it")
    assert premerge._passed(root) == {"checked": False, "unheld": ("merge.proof",)}
