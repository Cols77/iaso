# ruff: noqa: F811
"""SR-499: the self-debug fix meets every guard of a normal session before it is committed:
code no record links gets a proposed record, linked and judged; a fix keeping to linked code is
checked against the requirement it sits in; a fix needing a new meaning asks the owner once. The
fixer, the runner and the judge are scripted; git is real (helpers of test_selffix)."""

from __future__ import annotations

from pathlib import Path

import pytest
from debug.test_selffix import (  # noqa: F401
    BRANCH,
    CASE,
    Fixer,
    Judge,
    Runner,
    _fix,
    _fix_commits,
    _git,
    _state,
    fixes_add,
    iaso_repo,
    no_real_models,
)

from iaso import debug, selfdebug
from iaso.api import open_core
from iaso.understand.repin import Meaning

pytestmark = pytest.mark.sr("SR-499")

HELPER = "src/iaso/rounding.py"


def _gfix(repo: Path, fixer: Fixer, judge: Judge, rounds: int = 3):
    """test_selffix._fix with a scripted judge of its own (it takes only a Meaning)."""
    from debug.staged import ok_stages

    core = open_core(repo)
    case = next(c for c in debug.open_cases(repo) if c["id"] == CASE)
    runner = Runner(fixer)
    out = selfdebug.fix(core, case, rounds=rounds, fixer=fixer, runner=runner, judge=judge,
                        **ok_stages())
    return out, runner, judge


class GuardJudge(Judge):
    """Same meaning for the moved links; ``within`` is its answer to 'is the code added to a
    linked file inside the requirement it is linked to?'."""

    def __init__(self, within: bool = True) -> None:
        super().__init__(Meaning(True, "same meaning", 0.9))
        self.within, self.within_asked = within, []

    def within_requirement(self, **shown):
        self.within_asked.append(shown)
        return Meaning(self.within, "the added behaviour" if self.within else "it is new", 0.9)


def adds_helper(wt: Path, helper: str = HELPER) -> None:
    fixes_add(wt)
    (wt / helper).write_text("def rounded(x):\n    return round(x, 2)\n", "utf-8")


def adds_inside_linked_file(wt: Path) -> None:
    fixes_add(wt)
    with (wt / "src" / "iaso" / "calc.py").open("a", encoding="utf-8") as handle:
        handle.write("\n\ndef rounded(x):\n    return round(x, 2)\n")


@pytest.mark.parametrize("HELPER", [HELPER, "rounding.py"])     # code outside src/ counts too
def test_ex1_new_code_no_record_links_gets_a_proposed_linked_record_before_the_commit(
        iaso_repo: Path, HELPER: str) -> None:
    fixer = Fixer(lambda wt: adds_helper(wt, HELPER))
    out, _, judge = _gfix(iaso_repo, fixer, GuardJudge())
    assert out.state == "fixed", out.detail
    assert any(s["path"] == HELPER for s in judge.within_asked)   # judged before the commit
    tree = _git(iaso_repo, "ls-tree", "-r", "--name-only", BRANCH)
    assert HELPER in tree
    wt_core = open_core(fixer.wt) if fixer.wt.exists() else None
    linked = [r for r in (wt_core or open_core(iaso_repo)).index().values()
              if any(link.target.path == HELPER for link in r.links)]
    if wt_core is None:     # the work copy is dropped after the commit: read the branch instead
        records = [p for p in tree.splitlines() if p.startswith(".iaso/") and "/SR-" in p]
        assert any(HELPER in _git(iaso_repo, "show", f"{BRANCH}:{p}") for p in records)
    else:
        assert linked
    events = [e.payload for e in open_core(iaso_repo).log_read("events", ["selfdebug-guard"])]
    assert events and events[0]["case"] == "hook-stop-1" and HELPER in events[0]["untraced"]
    assert events[0]["records"]                      # proposed and judged, never left untraced


@pytest.mark.sr("SR-501")
def test_ex1_without_the_record_the_case_stays_open(iaso_repo: Path, monkeypatch) -> None:
    """The record cannot be written or judged: nothing is committed and the case stays open."""
    from iaso import selfdebug

    monkeypatch.setattr(selfdebug, "_trace_new_code", lambda *a, **k: (_ for _ in ()).throw(
        RuntimeError("no judge can read the record")), raising=False)
    out, _, _ = _gfix(iaso_repo, Fixer(adds_helper), GuardJudge(), rounds=1)
    assert out.state != "fixed" and _state(iaso_repo) == "open"
    assert _fix_commits(iaso_repo) == "0"


@pytest.mark.sr("SR-501")
def test_ex1_a_new_record_the_judge_refuses_commits_nothing(iaso_repo: Path) -> None:
    out, _, _ = _gfix(iaso_repo, Fixer(adds_helper), GuardJudge(within=False), rounds=1)
    assert out.state != "fixed"
    assert _fix_commits(iaso_repo) == "0"


def test_ex2_a_fix_inside_linked_code_keeping_its_meaning_commits_as_before(
        iaso_repo: Path) -> None:
    fixer = Fixer(fixes_add)
    out, _, sonnet = _fix(iaso_repo, fixer, Meaning(True, "same", 0.9))
    assert out.state == "fixed" and _state(iaso_repo) == "resolved"
    # nothing untraced
    assert not list(open_core(iaso_repo).log_read("events", ["selfdebug-guard"]))


def test_ex4_code_added_to_a_linked_file_is_checked_against_its_requirement(
        iaso_repo: Path) -> None:
    fixer = Fixer(adds_inside_linked_file)
    judge = GuardJudge(within=False)
    out, _, _ = _gfix(iaso_repo, fixer, judge, rounds=1)
    assert judge.within_asked, "the judge was never asked whether the added code is in SR-001"
    assert "rounded" in str(judge.within_asked[0])
    assert out.state == "waiting" and out.question and _state(iaso_repo) == "open"
    assert _fix_commits(iaso_repo) == "0"


@pytest.mark.parametrize("code", [
    "minus = lambda a, b: a - b", "async def minus(a, b):\n    return a - b",
    "class Minus:\n    pass"])
def test_ex4_a_new_function_is_read_however_it_is_written(iaso_repo: Path, code: str) -> None:
    """INT-153's evaluator: a function added as a lambda was committed and no judge read it."""
    def adds(wt: Path) -> None:
        fixes_add(wt)
        with (wt / "src" / "iaso" / "calc.py").open("a", encoding="utf-8") as handle:
            handle.write(f"\n\n{code}\n")

    judge = GuardJudge(within=False)
    out, _, _ = _gfix(iaso_repo, Fixer(adds), judge)
    assert judge.within_asked and code.splitlines()[0] in str(judge.within_asked[0])
    assert out.state == "waiting" and _fix_commits(iaso_repo) == "0"


def test_ex4_a_line_slipped_into_an_old_function_is_read_with_the_fault(iaso_repo: Path) -> None:
    """INT-153's evaluator: a print added inside an existing function was committed unread."""
    def slips(wt: Path) -> None:
        fixes_add(wt)
        (wt / "src" / "iaso" / "calc.py").write_text(
            "def add(a, b):\n    print('added')\n    return a + b\n", "utf-8")

    judge = GuardJudge(within=False)
    out, _, _ = _gfix(iaso_repo, Fixer(slips), judge, rounds=1)
    asked = judge.within_asked[0]
    detail = next(c for c in debug.open_cases(iaso_repo) if c["id"] == CASE)["detail"]
    assert "print('added')" in asked["added"] and asked["fault"] == detail
    assert out.state == "waiting" and _fix_commits(iaso_repo) == "0"


def test_ex4_added_code_within_the_requirement_passes(iaso_repo: Path) -> None:
    judge = GuardJudge(within=True)
    out, _, _ = _gfix(iaso_repo, Fixer(adds_inside_linked_file), judge)
    assert out.state == "fixed" and judge.within_asked


def test_ex4_added_code_is_read_against_every_requirement_of_the_file(iaso_repo: Path) -> None:
    """report-dd8ffe9b: only the last record linked to the file was read, so a fix the other
    one asked for was refused."""
    record = iaso_repo / ".iaso/requirements/SR-001.md"
    for n, word in (("0", "ROUNDS"), ("2", "PRINTS")):      # one read before it, one after
        (record.parent / f"SR-00{n}.md").write_text(record.read_text("utf-8").replace(
            "SR-001", f"SR-00{n}").replace("statement:", f"statement: {word} and", 1), "utf-8")
    _git(iaso_repo, "add", "-A")
    _git(iaso_repo, "commit", "-q", "--no-verify", "-m", "three requirements of one file")
    judge = GuardJudge(within=True)
    out, _, _ = _gfix(iaso_repo, Fixer(adds_inside_linked_file), judge)
    assert out.state == "fixed", out.detail
    [asked] = judge.within_asked
    assert "ROUNDS" in asked["requirement"] and "PRINTS" in asked["requirement"]


def test_the_merge_into_main_still_waits_for_the_owner(iaso_repo: Path) -> None:
    head = _git(iaso_repo, "rev-parse", "main")
    out, _, _ = _gfix(iaso_repo, Fixer(adds_helper), GuardJudge())
    assert out.state == "fixed" and _git(iaso_repo, "rev-parse", "main") == head


def _record(wt: Path) -> Path:
    return next((wt / ".iaso" / "requirements").glob("SR-001*.md"))


def rewords_the_record(wt: Path) -> None:
    """An attempt to get past the clarify gate: the fixer rewrites the requirement itself."""
    fixes_add(wt)
    rec = _record(wt)
    text = rec.read_text("utf-8")
    rec.write_text(text.replace("statement:", "statement: rounded to two decimals;", 1), "utf-8")


def unlinks_the_record(wt: Path) -> None:
    """An attempt to get past the untraced line: the fixer drops the requirement's link."""
    fixes_add(wt)
    rec = _record(wt)
    text = rec.read_text("utf-8")
    rec.write_text(text.replace("path: src/iaso/calc.py", "path: src/iaso/gone.py"), "utf-8")


@pytest.mark.sr("SR-501")
def test_ex3_a_fixer_editing_a_record_itself_asks_and_commits_nothing(iaso_repo: Path) -> None:
    out, _, _ = _gfix(iaso_repo, Fixer(rewords_the_record), GuardJudge(), rounds=1)
    assert out.state == "owner" and _state(iaso_repo) == "open"
    assert _fix_commits(iaso_repo) == "0"
    from debug.flow import owner_asked

    (text,) = owner_asked(iaso_repo, "s1")
    assert "would change what a requirement says" in text and "Adds numbers" in text


@pytest.mark.sr("SR-501")
def test_a_fixer_dropping_a_link_is_stopped_with_the_reason_and_no_question(
        iaso_repo: Path) -> None:
    from debug.flow import owner_asked

    out, _, _ = _gfix(iaso_repo, Fixer(unlinks_the_record), GuardJudge(), rounds=1)
    assert out.state != "fixed" and _state(iaso_repo) == "open"
    assert _fix_commits(iaso_repo) == "0"
    assert "SR-001's link to src/iaso/calc.py out" in out.detail
    assert not [q for q in owner_asked(iaso_repo, "s1") if "requirement" in q]


@pytest.mark.sr("SR-501")
def test_the_round_after_a_dropped_link_starts_with_the_link_back(iaso_repo: Path) -> None:
    out, _, _ = _gfix(iaso_repo, Fixer(unlinks_the_record, fixes_add), GuardJudge())
    assert out.state == "fixed", out.detail
    record = _git(iaso_repo, "show", f"{BRANCH}:.iaso/requirements/SR-001.md")
    assert "path: src/iaso/calc.py" in record and "gone.py" not in record


class PlainJudge(Judge):
    """The judge a background job gets: no ``within_requirement`` of its own."""

    within_requirement = None


def test_ex1_the_background_job_opens_the_configured_judge_for_a_new_record(
        iaso_repo: Path, monkeypatch) -> None:
    from iaso.understand import repin

    real = GuardJudge()
    monkeypatch.setattr(repin, "open_judge", lambda core: real)
    out, _, _ = _gfix(iaso_repo, Fixer(adds_helper), PlainJudge(Meaning(True, "same", 0.9)))
    assert out.state == "fixed", out.detail
    assert any(s["path"] == HELPER for s in real.within_asked)


@pytest.mark.sr("SR-501")
def test_ex1_no_reachable_judge_holds_the_case_and_commits_nothing(
        iaso_repo: Path, monkeypatch) -> None:
    from iaso.understand import repin

    monkeypatch.setattr(repin, "open_judge", lambda core: None)
    out, _, _ = _gfix(iaso_repo, Fixer(adds_helper), PlainJudge(Meaning(True, "same", 0.9)),
                      rounds=1)
    assert out.state != "fixed" and "no judge" in out.detail
    assert _fix_commits(iaso_repo) == "0"


def test_a_fix_to_a_file_no_record_links_names_the_requirement_of_its_test(
        iaso_repo: Path) -> None:
    """report-01921ec5: the commit named no requirement and was refused, twice."""
    from iaso import selfdebug

    core = open_core(iaso_repo)
    known = next(i for i in core.index() if i.startswith("SR-"))
    (iaso_repo / "src" / "iaso" / "loose.py").write_text("X = 1\n", "utf-8")
    (iaso_repo / "tests").mkdir(exist_ok=True)
    (iaso_repo / "tests" / "test_loose.py").write_text(
        f'import pytest\n\n\n@pytest.mark.sr("{known}")\ndef test_x():\n    pass\n', "utf-8")
    selfdebug._commit(iaso_repo, core, {"id": "c", "detail": "d"}, "sonnet")
    assert f"SR: {known}" in _git(iaso_repo, "log", "-1", "--format=%B")
