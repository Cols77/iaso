"""SR-703 (INT-189): the two-week trial. Each of its four relaxed checks is tried with the trial
running, over, not turned on here, and switched off by the project; then what still holds."""

from __future__ import annotations

import json
import sys
from datetime import date, timedelta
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
from core.test_stage_wiring import SESSION, _denied, _edit, _low, _run, loop  # noqa: F401
from merge_helpers import commit, write
from mergedriver.mdhelpers import conflicted, ex, parse, record
from mergedriver.test_commit_hold import _adopted
from mergedriver.test_commit_hold import _git as _hooked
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

from iaso import links, stages, trial, trial_list
from iaso.api import open_core
from iaso.boundary import merge_report, premerge
from iaso.boundary.premerge import install_post_hook
from iaso.capture import proof
from iaso.capture.capture import capture
from iaso.guard import denied
from iaso.hosts.claude_code import pretool

pytestmark = pytest.mark.sr("SR-703")
RULES = trial.RULES
LIMIT = "only the pages visitors load"
LINK = "SR-001#1"


def _day(n: int) -> str:
    return (date.today() + timedelta(days=n)).isoformat()


@pytest.fixture
def running(monkeypatch: pytest.MonkeyPatch) -> None:
    """The trial's last day is a week ahead, this machine opted in and an Opus is at work."""
    _opt_in()
    _model("claude-opus-5-6")
    for name in ("IASO_SESSION_ID", "IASO_TRANSCRIPTS_DIR"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", SESSION)
    monkeypatch.setattr(trial, "UNTIL", _day(7))


def _opt_in() -> None:
    path = Path.home() / ".config" / "iaso" / "trial"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("on\n", encoding="utf-8")


def _model(name: str, agent: str = "") -> None:
    """The next reply of the session, or of its sub-agent, is ``name``'s, then a long result."""
    path = Path.home() / ".claude" / "projects" / "p" / SESSION
    path = path / "subagents" / f"agent-{agent}.jsonl" if agent else path.with_suffix(".jsonl")
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as file:
        for row in ({"type": "assistant", "message": {"model": name}},
                    {"type": "assistant", "message": {"model": "<synthetic>"}},
                    {"type": "user", "message": {"content": '"assistant" ' + "x" * 300_000}}):
            file.write(json.dumps(row) + "\n")


def _at_plan(root: Path) -> None:
    stages.set_stage(root, "INT-001", "clarify")
    stages.advance(root, "INT-001")


def _off(root: Path, *rules: str) -> None:
    """The project switches ``rules`` off (kept out of git, which a merge check would compare)."""
    write(root, ".iaso/config.yaml", "trial: {" + ", ".join(f"{r}: false" for r in rules) + "}\n")


# ---- one case per relaxed check: True when the check stopped the work or asked the owner -------


@pytest.fixture
def stops(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch, hook_input: Any):
    def links_(off: tuple[str, ...]) -> bool:
        root = request.getfixturevalue("project")
        _off(root, *off)
        start_turn(root)
        edit(root, "src/calc.py", CHANGED)
        return _block(run_stop(root, hook_input, verify=_verify())) is not None

    def stages_(off: tuple[str, ...]) -> bool:
        root = request.getfixturevalue("repo")
        _off(root, *off)
        _at_plan(root)
        return bool(_denied(_edit(root, "src/x.py")))

    def wording(off: tuple[str, ...]) -> bool:
        root = request.getfixturevalue("repo")
        _off(root, *off)
        return bool(_clash(root, monkeypatch, keeps=True))

    def readings(off: tuple[str, ...]) -> bool:
        root = request.getfixturevalue("world")
        _off(root, *off)
        _narrow(root)
        return bool(written(root))

    cases = {"links": links_, "stages": stages_, "wording": wording, "readings": readings}
    return lambda rule, off=(): cases[rule](off)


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
def test_every_check_is_back_the_day_after_the_end_date(
        rule: str, stops, running, monkeypatch: pytest.MonkeyPatch) -> None:
    """EX-9: with nothing run to bring it back."""
    monkeypatch.setattr(trial, "UNTIL", _day(-1))
    assert stops(rule)


@pytest.mark.parametrize("rule", RULES)
def test_a_machine_that_did_not_opt_in_is_unchanged(
        rule: str, stops, monkeypatch: pytest.MonkeyPatch) -> None:
    """EX-12"""
    monkeypatch.setattr(trial, "UNTIL", _day(7))
    assert stops(rule)


@pytest.mark.parametrize("rule", RULES)
@pytest.mark.parametrize("own", [True, False])
def test_a_project_switching_one_rule_off_brings_back_only_that_check(
        rule: str, own: bool, stops, running) -> None:
    """EX-10: its own check stops the work again; with the three others off it stays relaxed."""
    off = (rule,) if own else tuple(r for r in RULES if r != rule)
    assert stops(rule, off) is own


def test_the_last_day_still_counts_and_an_unreadable_date_does_not(
        running, repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    config = open_core(repo).config
    monkeypatch.setattr(trial, "UNTIL", _day(0))
    assert trial.on(config, "links")
    for bad in ("", "soon", "2027-13-40"):
        monkeypatch.setattr(trial, "UNTIL", bad)
        assert not trial.on(config, "links") and not trial.started()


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


def test_a_link_no_model_could_refresh_is_listed_and_lands(moved) -> None:
    """EX-2"""
    root, wt = moved
    _refresh(wt, None)
    quick, report, said = _landing(root)
    assert quick == report == 0, said
    assert said.count(f"moved link {LINK} -> src/mod.py: refresh tried") == 2, said


def test_a_link_nobody_tried_to_refresh_is_listed_and_lands(moved) -> None:
    quick, report, said = _landing(moved[0])
    assert quick == report == 0 and "no refresh recorded here" in said, said


def test_a_refresh_refused_on_meaning_holds_the_landing(moved) -> None:
    """EX-3"""
    root, wt = moved
    _refresh(wt, False)
    quick, report, said = _landing(root)
    assert quick == report == 1 and f"{LINK} -> src/mod.py" in said, said


def test_a_refused_link_still_holds_once_its_work_copy_is_gone(moved) -> None:
    root, wt = moved
    _refresh(wt, False)
    git(root, "worktree", "remove", "--force", str(wt))
    quick, report, said = _landing(root)
    assert quick == report == 1 and LINK in said, said


def test_a_refused_link_is_only_listed_when_main_comes_into_a_work_branch(moved) -> None:
    root, wt = moved
    _refresh(wt, False)
    git(wt, "checkout", "-q", "-b", "other", "main")
    git(wt, "merge", "-q", "--no-commit", "--no-ff", "--no-verify", "feat")
    quick = premerge.check(open_core(wt))
    assert quick.exit == 0 and "it will hold the landing" in "\n".join(quick.lines), quick.lines


def test_neither_a_refused_deletion_nor_a_failed_retry_releases_a_refused_link(moved) -> None:
    """EX-15: the attempts are refused or change nothing; an accepted refresh is the way out."""
    root, wt = moved
    _refresh(wt, False)
    (note,) = open_core(root).log_read("events", [trial_list.KIND])
    path = f".iaso/log/{note.name}"
    assert denied("Bash", {"command": f"rm {path}"})
    assert denied("Edit", {"file_path": str(root / path)})
    _refresh(wt, None)
    quick, report, said = _landing(root)
    assert quick == report == 1 and LINK in said, said
    git(root, "merge", "--abort")
    _refresh(wt, True)
    commit(wt, "refreshed")
    quick, report, said = _landing(root)
    assert quick == report == 0 and "moved link" not in said, said


def test_the_push_still_holds_on_a_listed_link(
        moved, landings, monkeypatch, capsys) -> None:  # noqa: F811
    """EX-13: also when the trial ends between the landing and the push."""
    root, wt = moved
    before = git(root, "rev-parse", "HEAD").strip()
    _refresh(wt, None)
    assert _landing(root)[:2] == (0, 0)
    premerge._note_passed(root)
    git(root, "-c", "iaso.mergeHold=false", "commit", "-q", "--no-verify", "-m", "land feat")
    premerge.run_post_commit(root)
    assert landings == [True]
    for until in (_day(7), _day(-1), ""):
        monkeypatch.setattr(trial, "UNTIL", until)
        code, said = _push(root, before, monkeypatch, capsys)
        assert code == 1 and LINK in said, said
        # what is wrong with it, and each way to fix it
        for words in ("target moved", "its last refresh failed: no model could judge",
                      f"iaso repin {LINK}", f"iaso relink {LINK}", f"iaso unlink {LINK}"):
            assert words in said, said


# ---- stages ------------------------------------------------------------------------------------


def _warning(got: dict) -> str:
    return str(got.get("hookSpecificOutput", {}).get("additionalContext") or "")


def test_a_source_file_is_refused_while_the_questions_are_open(
        repo: Path, tmp_path: Path, running) -> None:
    """EX-17: the edit, the file on disk and the gate, all as without the trial."""
    wt = tmp_path / "wt"
    write(repo, "src/x.py", "x = 1\n")
    commit(repo, "x")
    git(repo, "worktree", "add", "-q", "-b", "wt", str(wt))
    stages.set_stage(wt, "INT-001", "clarify")
    assert _denied(_edit(wt, "src/x.py"))
    assert _denied(pretool.decide(wt, SESSION, "Bash", {"command": "touch src/x.py"}))
    file = wt / "src/x.py"
    assert not file.stat().st_mode & 0o200
    file.chmod(0o644)
    file.write_text("x = 2\n", encoding="utf-8")
    with pytest.raises(stages.FrozenChanged):
        stages.advance(wt, "INT-001")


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
    shell = pretool.decide(wt, SESSION, "Bash", {"command": "touch .iaso/config.yaml"})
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
    assert _denied(pretool.decide(repo, SESSION, "Bash", {"command": f"touch src/x.py {path}"}))


@pytest.mark.parametrize("model", ["claude-sonnet-5-6", "claude-fable-5-2", ""])
def test_any_model_but_opus_is_refused_as_without_the_trial(
        model: str, repo: Path, tmp_path: Path, running) -> None:
    """EX-18: the edit, the shell and the file on disk; also when the model is not known."""
    wt = tmp_path / "wt"
    write(repo, "src/x.py", "x = 1\n")
    commit(repo, "x")
    git(repo, "worktree", "add", "-q", "-b", "wt", str(wt))
    _model(model) if model else next(Path.home().rglob(f"{SESSION}.jsonl")).unlink()
    _at_plan(wt)
    assert _denied(_edit(wt, "src/x.py"))
    assert _denied(pretool.decide(wt, SESSION, "Bash", {"command": "touch src/x.py"}))
    assert not (wt / "src/x.py").stat().st_mode & 0o200
    _model("claude-opus-5-6")     # the owner switches to Opus: from its first reply on it warns
    assert "INT-001 is at plan" in _warning(_edit(wt, "src/x.py"))
    write(wt, "src/x.py", "x = 2\n")
    _model("claude-sonnet-5-6")   # and back: refused again, but what Opus did holds no gate
    assert _denied(_edit(wt, "src/x.py"))
    assert stages.advance(wt, "INT-001") == "build"


def test_a_helper_is_judged_by_its_own_model(repo: Path, running) -> None:
    """EX-18"""
    _at_plan(repo)
    _model("claude-haiku-5-5", agent="a1")
    _model("claude-opus-5-6", agent="a2")
    edit_ = {"file_path": str(repo / "src/x.py")}
    for agent, refused in (("a1", True), ("a2", False), ("a3", True)):
        got = pretool.decide(repo, SESSION, "Edit", edit_, {"agent_id": agent})
        assert bool(_denied(got)) is refused, agent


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
    assert "SR-005" in "\n".join(trial_list.other_lines(core, [f".iaso/log/{entry.name}"]))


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


def test_an_early_clash_waits_only_when_the_statement_alone_differs(repo: Path) -> None:
    """DEC-1212: another example on each side is asked early, as before."""
    from iaso.awareness.early import _other_words

    path = ".iaso/requirements/SR-005.md"
    here = repo / path
    here.parent.mkdir(parents=True, exist_ok=True)
    seen = []
    for branch, examples in (("same", [ex(1)]), ("more", [ex(1), ex(2)])):
        git(repo, "checkout", "-q", "-b", branch, "main")
        write(repo, path, record(statement="Reports are sent by mail.", examples=examples))
        commit(repo, branch)
        other = open_core(repo).index()["SR-005"].hash
        git(repo, "checkout", "-q", "main")
        write(repo, path, record(statement="Reports are sent daily.", examples=[ex(1)]))
        core = open_core(repo)
        seen.append(_other_words(core, {"branch": branch}, {"path": path, "hash": other},
                                 core.index()["SR-005"]))
        here.unlink()
    assert seen == ["Reports are sent by mail.", ""]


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
    assert "still has a limit" in trial_list.other_lines(core, [path])[0]
    text = (world / path).read_text(encoding="utf-8")
    write(world, path, text.replace("Make pages load faster", "Make every page load faster"))
    (line,) = trial_list.other_lines(open_core(world), [path])
    assert "dropped a limit" in line and LIMIT in line
    assert trial_list.other_lines(open_core(world), []) == []


# ---- the trial's own limits --------------------------------------------------------------------


def _switch(until: str, more: str = "") -> str:
    return f'UNTIL = "{until}"   # the last day\n{more}'


@pytest.mark.parametrize(("before", "after", "held"), [
    ((None, ""), (_switch("2027-01-10"), ""), "until 2027-01-10"),
    ((_switch("2027-01-10"), ""), (_switch("2027-01-20"), ""), "until 2027-01-20"),
    ((_switch(""), ""), (_switch("2027-01-10"), ""), "until 2027-01-10"),
    ((_switch("2027-01-10"), ""), (_switch("2027-01-10", "on = True\n"), ""), "decides"),
    ((_switch(""), ""), (_switch("", "on = True\n"), ""), "decides"),
    ((_switch("2027-01-10"), ""), ("UNTIL = str(9999)\n", ""), "decides"),
    ((_switch(""), ""), ('UNTIL = "" or "2099-12-31"\n', ""), "decides"),
    ((_switch("2027-01-10"), ""), ('UNTIL = "2027-01-10"; UNTIL = "2099-12-31"\n', ""), "decides"),
    ((_switch("2027-01-10", "\n"), ""), (_switch("2027-01-10", 'UNTIL = "2099-12-31"\n'), ""),
     "decides"),
    ((_switch("2027-01-10"), "trial:\n"), (_switch("2027-01-10"), ""), "relax the links check"),
    ((_switch("2027-01-10"), "trial: {links: false}\n"), (_switch("2027-01-10"), ""),
     "relax the links check"),
    ((_switch("2027-01-10"), "trial: false\n"), (_switch("2027-01-10"), "trial: {links: false}\n"),
     "relax the stages check"),
    ((_switch("2027-01-10"), ""), (_switch("2027-01-05"), ""), ""),
    ((_switch("2027-01-10"), ""), (_switch(""), ""), ""),
    ((_switch("2027-01-10"), ""), (None, ""), ""),
    ((_switch("2027-01-10"), ""), (_switch("2027-01-10"), "trial: {links: false}\n"), ""),
    ((None, ""), (_switch(""), ""), "decides"),     # removed (free), then back in another form
])
def test_starting_or_extending_the_trial_is_held_and_ending_it_is_not(
        repo: Path, before, after, held: str) -> None:
    """EX-11"""
    def put(state: tuple[str | None, str]) -> None:
        for path, text in (("src/iaso/trial.py", state[0]), (".iaso/config.yaml", state[1])):
            write(repo, path, text or "")
            if text is None:
                (repo / path).unlink()
        write(repo, "notes.txt", f"{state}\n")

    put(before)
    commit(repo, "before")
    git(repo, "checkout", "-q", "-b", "feat")
    put(after)
    commit(repo, "after")
    git(repo, "checkout", "-q", "main")
    git(repo, "merge", "-q", "--no-commit", "--no-ff", "--no-verify", "feat")
    quick = premerge.check(open_core(repo))
    report = merge_report(open_core(repo), "HEAD", run_full=False)
    assert quick.trial_holds == report.trial_holds
    if held:
        assert held in "\n".join(quick.trial_holds) and quick.exit == report.exit == 1
        assert "only the owner decides this" in "\n".join(quick.lines)
    else:
        assert quick.trial_holds == ()
    git(repo, "merge", "--abort")       # the same change into a work branch is never held
    git(repo, "checkout", "-q", "-b", "work")
    git(repo, "merge", "-q", "--no-commit", "--no-ff", "--no-verify", "feat")
    assert premerge.check(open_core(repo)).trial_holds == ()


def test_a_package_in_the_switchs_place_is_held(repo: Path) -> None:
    write(repo, trial.FILE, _switch("2027-01-10"))
    commit(repo, "before")
    (repo / trial.FILE).unlink()
    write(repo, "src/iaso/trial/__init__.py", _switch("2099-12-31"))
    commit(repo, "after")
    assert "would take the place" in "\n".join(trial.holds(repo, "HEAD~1", "HEAD"))


def test_the_merge_that_starts_the_trial_waits_in_gits_own_hooks(tmp_path: Path) -> None:
    """Rehearses the landing: held as a fast-forward and as a merge, then finished once."""
    root = _adopted(tmp_path / "main")
    install_post_hook(root, sys.executable)
    write(root, "notes.txt", "base\n")
    commit(root, "base")
    _hooked(root, "checkout", "-q", "-b", "feat")
    write(root, trial.FILE, _switch("2027-01-10"))
    commit(root, "start the trial")
    _hooked(root, "checkout", "-q", "main")
    head = git(root, "rev-parse", "HEAD")
    for how in ("--ff", "--no-ff"):
        merged = _hooked(root, "merge", how, "--no-edit", "feat")
        said = merged.stdout + merged.stderr
        assert "would run until 2027-01-10" in said and "only the owner decides this" in said, said
        assert git(root, "rev-parse", "HEAD") == head
    done = _hooked(root, "-c", "iaso.mergeHold=false", "commit", "--no-edit")
    assert done.returncode == 0, done.stdout + done.stderr
    assert len(git(root, "rev-list", "--parents", "-n", "1", "HEAD").split()) == 3
    assert "merge-override" in [e.kind for e in open_core(root).events()]


def test_the_trial_is_not_running_in_the_code_as_built() -> None:
    """The date is written by the merge that lands the trial, in the form the hold reads."""
    text = (Path(__file__).resolve().parents[2] / trial.FILE).read_text(encoding="utf-8")
    assert trial._UNTIL.search(text) is not None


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
