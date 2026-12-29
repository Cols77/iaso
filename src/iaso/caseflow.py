"""INT-184: what decides whether a debug case gets a fixer, and what follows a failed round.

``check`` tries the case on today's main before any diagnosis (SR-653), ``set_aside`` gives each
verdict but ``fixable`` its own next step (SR-654), ``same_failure`` tells when two rounds failed
the same way (SR-655) and ``ask_stopped`` makes the one question about the cases iaso stopped on
(SR-656). The rounds themselves are ``selfdebug.fix``."""

from __future__ import annotations

import datetime
import re
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any

from iaso import casestate, debug
from iaso.paths import state_dir

Runner = Callable[[list[str]], tuple[bool, str]]
VERDICTS = ("fixable", "several", "elsewhere", "requirement", "evidence")
PARK = "Leave them parked"
NO_LARGER = "a larger model: none is reachable here"
OPTIONS_MAX, SHOWN_MAX = 3, 8


def _git(cwd: Path, *args: str, check: bool = True) -> str:
    from iaso.selfdebug import _git as run

    return run(cwd, *args, check=check).strip()


# --- the check (SR-653) -----------------------------------------------------------------


def older_open(root: Path, case_id: str) -> dict[str, str]:
    """The older cases still open that are no copy themselves: ``{id: what failed}``."""
    rows, written = debug.open_cases(root), debug._written(root)
    when = {str(r["id"]): debug.opened(r, written) for r in rows}
    return {str(r["id"]): str(r.get("detail") or "")[:120] for r in rows
            if not (r.get("duplicate_of") or r.get("offered"))
            and when[str(r["id"])] < when.get(case_id, 0)}


def recorded(core: Any, row: dict[str, Any]) -> bool | None:
    """Whether a case whose failing step iaso can repeat by itself still fails on main; None
    when the case records no such step."""
    target = str(row.get("target") or "")
    if row.get("kind") == "validate":
        from iaso.validate import validate

        return any(f.severity == "error" and f.subject == target and f.message == row["detail"]
                   for f in validate(core))
    if row.get("kind") == "stale-refused":
        return any(s.link.id == target and s.state != "current" for s in core.link_states())
    return None


def _filed_at(wt: Path, main: str, row: dict[str, Any]) -> str:
    """Main's commit when the case was filed, or ``""`` when that is not known."""
    if not row.get("opened"):
        return ""
    when = datetime.datetime.fromtimestamp(float(row["opened"]), datetime.UTC).isoformat()
    return _git(wt, "rev-list", "-1", "--first-parent", f"--before={when}", main, check=False)


def tried_at(wt: Path, rev: str, retry: dict[str, str], runner: Runner) -> bool | None:
    """Whether the case's own test passes on ``rev``; None when it could not be run there."""
    from iaso import selfdebug

    _git(wt, "checkout", "-q", "--detach", rev)
    put(wt, retry)
    try:
        ok, said = runner([retry["test"]])
    finally:
        selfdebug._undo(wt)
    return None if getattr(said, "late", False) or getattr(said, "other", False) else ok


def put(wt: Path, retry: dict[str, str]) -> bool:
    """The case's own test in the copy, unless the file there already holds it; whether it was
    written."""
    file, name = wt / retry["test"].split("::")[0], retry["test"].split("::")[-1].split("[")[0]
    if file.exists() and re.search(rf"def {re.escape(name)}\b", file.read_text("utf-8")):
        return False
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(retry["text"], "utf-8")
    return True


def test_of(wt: Path, test: str) -> dict[str, str] | None:
    """``{test, text}`` of a test an agent named, when it is a test file of this copy."""
    name = Path(test.split("::")[0])
    good = bool(test) and not name.is_absolute() and ".." not in name.parts \
        and name.parts[:1] == ("tests",) and name.name.startswith("test_")
    file = wt / name
    if not good or not file.is_file() or file.is_symlink():
        return None
    return {"test": test, "text": file.read_text("utf-8")}


def _fixing_commit(wt: Path, old: str, main: str, passes: Callable[[str], bool | None]) -> str:
    """The first commit of main between ``old`` (fails) and ``main`` (passes) that passes."""
    revs = _git(wt, "rev-list", "--first-parent", "--reverse", f"{old}..{main}").split()
    low, high = 0, len(revs) - 1        # revs[high] is main, which passes
    while low < high:
        mid = (low + high) // 2
        got = passes(revs[mid])
        if got is None:
            return ""                   # a commit it cannot run on: no commit is named
        low, high = (low, mid) if got else (mid + 1, high)
    return revs[high][:9] if revs else ""


def check(wt: Path, main: str, row: dict[str, Any], retry: dict[str, str] | None, why: str,
          runner: Runner) -> dict[str, Any]:
    """``{happens: yes|no|cannot, why, commit}``: the case's test run on today's ``main`` and,
    when it passes there, on main as it was when the case was filed: only a test that failed
    then shows that the defect is gone. The copy is back on its branch after."""
    if retry is None:
        return {"happens": "cannot", "why": why or "no step to try was found"}
    test, branch = retry["test"], _git(wt, "branch", "--show-current")
    try:
        now = tried_at(wt, main, retry, runner)
        if now is None:
            return {"happens": "cannot", "why": f"{test} could not be run"}
        if not now:
            return {"happens": "yes", "why": f"{test} fails on today's main"}
        old = _filed_at(wt, main, row)
        if not old or old == main or tried_at(wt, old, retry, runner) is not False:
            return {"happens": "cannot",
                    "why": f"{test} passes today, and nothing shows it failed when filed"}
        return {"happens": "no", "why": f"{test} failed when it was filed and passes now",
                "commit": _fixing_commit(wt, old, main,
                                         lambda rev: tried_at(wt, rev, retry, runner))}
    finally:
        _git(wt, "checkout", "-q", branch, check=False)     # refused only in a session's copy


# --- the diagnosis's verdict (SR-654) ---------------------------------------------------


def verdict_of(said: dict[str, Any]) -> str:
    """The diagnosis's verdict when it is a usable one, else ``""`` (it is asked again)."""
    verdict = str(said.get("verdict") or "")
    needs = {"several": "parts", "elsewhere": "waits_on", "requirement": "behaviour",
             "evidence": "missing"}.get(verdict)
    if verdict not in VERDICTS or (needs and not said.get(needs)):
        return ""
    return "" if verdict == "several" and len(said["parts"]) < 2 else verdict


def set_aside(root: Path, case: dict[str, Any], said: dict[str, Any]) -> tuple[str, str]:
    """Give a case that cannot be fixed here its next step: ``(owner|aside, the step in
    words)``."""
    case_id, verdict = str(case["id"]), said["verdict"]
    if verdict == "several":
        parts = []
        for n, part in enumerate(said["parts"], 1):
            new = f"part{n}-{case_id}"      # an older case of the same symptom keeps its own id
            parts.append(debug.open_case(
                root, id=new, kind="part", target=case_id, detail=str(part),
                log=str(case.get("log") or ""), session=case.get("session"),
                by="diagnosis") or new)
        on, words = {"kind": "parts", "what": parts}, f"its parts: {', '.join(parts)}"
    elif verdict == "elsewhere":
        what = str(said["waits_on"]).strip()
        kind = "case" if any(r["id"] == what for r in debug.all_cases(root)) else \
            "branch" if _git(root, "rev-parse", "-q", "--verify", f"refs/heads/{what}",
                             check=False) else "tool"
        on, words = {"kind": kind, "what": what}, what
    elif verdict == "evidence":
        on, words = {"kind": "evidence", "what": str(said["missing"])}, \
            f"more evidence: {said['missing']}"
    else:
        return "owner", _ask_behaviour(root, case, str(said["behaviour"]))
    debug._update(root, [case_id], on=on, waiting=words)
    return "aside", f"not fixable here: it waits on {words}"


def _ask_behaviour(root: Path, case: dict[str, Any], behaviour: str) -> str:
    text = (f"A fault in IASO can only be fixed by changing how it behaves: {behaviour}. "
            "Should that behaviour change?")
    asked = {
        "question": text,
        "options": [{"label": "Keep the behaviour (Recommended)",
                     "description": "The fault stays listed and nothing is changed. Recommended: "
                                    "a fix repairs a fault; a new behaviour comes through an "
                                    "intent loop of yours."},
                    {"label": "Open an intent loop on it",
                     "description": "You decide the new behaviour in an intent loop; the fault "
                                    "stays until then."}]}
    debug._update(root, [str(case["id"])], waiting="", asked=ask_of(asked, "park"))
    return f"not fixable here: one question asked: {text}"


def ask_of(question: dict[str, Any], other: str) -> dict[str, Any]:
    """What the case keeps of a question about it: its words, and what an answer other than an
    intent loop does (``park``, ``again`` or ``drop``)."""
    return {"question": question["question"], "options": question["options"], "other": other}


def answered(root: Path, case: dict[str, Any], label: str, digest: str) -> None:
    """The owner answered the question a case asked: it waits for the owner no more."""
    case_id = str(case["id"])
    base = {"asked": None, "stage": "", "consumed": [*(case.get("consumed") or ()), digest]}
    if label.startswith(("Open an intent loop", "Change it")):
        debug._update(root, [case_id], **base, on={"kind": "owner", "what": "the behaviour"},
                      waiting="the owner's own change of the behaviour")
    elif case["asked"].get("other") == "again":
        debug.release(root, case_id, **base, cause=case.get("cause"), tried=[
            *(case.get("tried") or ()), "the owner keeps the behaviour: fix it without a change "
                                        "of what the requirement says"])
    elif case["asked"].get("other") == "drop":
        debug._update(root, [case_id], **base)
        debug.finish(root, case_id, closed="the owner dropped the request")
    else:
        debug._update(root, [case_id], **base, parked=True)


def held_by(root: Path, row: dict[str, Any]) -> str:
    """What keeps a run from starting on this case, in words; empty when nothing does (what it
    waited on has ended meanwhile)."""
    from iaso import casestate as cs

    ended = {str(r["id"]) for r in debug.all_cases(root) if debug.state(r) in cs.DONE}
    on = row.get("on") or {}
    if row.get("duplicate_of"):
        return "" if row["duplicate_of"] in ended else cs.waits_on(row)
    if on.get("kind") == "case" and on["what"] in ended:
        return ""
    if on.get("kind") == "branch" and debug.in_main(root, str(on["what"])):
        return ""
    if row.get("asked"):
        return "the owner's answer to its question"
    if row.get("offered"):
        return "the owner's yes: it comes from an issue on GitHub"
    return cs.waits_on(row) if on or row.get("parked") else ""


def landed_since(root: Path) -> list[str]:
    """The cases whose cause was in a branch that is in main now, taken up again."""
    out = []
    for row in debug.open_cases(root):
        on = row.get("on") or {}
        if on.get("kind") == "branch" and debug.in_main(root, str(on["what"])):
            debug.release(root, str(row["id"]))
            out.append(str(row["id"]))
    return out


# --- the landing and after it (SR-657) ---------------------------------------------------


def _patch_ids(root: Path, text: str) -> dict[str, str]:
    """``{patch id: commit}`` of the diffs in ``text`` (a ``git log -p`` or one diff)."""
    done = subprocess.run(["git", "patch-id", "--stable"], cwd=root, input=text, text=True,
                          capture_output=True, encoding="utf-8", errors="replace")
    return {line.split()[0]: line.split()[1] for line in done.stdout.splitlines()}


def _blocks(diff: str) -> dict[str, tuple[list[str], list[str]]]:
    """``{file: (the blocks of lines added, the blocks taken out)}`` of a diff without context."""
    out: dict[str, tuple[list[str], list[str]]] = {}
    name, last = "", ""
    for line in diff.splitlines():
        if line.startswith("diff --git "):
            name, last = line.rpartition(" b/")[2], ""
            out[name] = ([], [])
        elif line.startswith("@@"):
            last = ""
        elif line[:1] in "+-" and line[:1] and not line.startswith(("+++ ", "--- ")):
            side = out[name][0 if line[0] == "+" else 1]
            if line[0] == last:
                side[-1] += "\n" + line[1:]
            else:
                side.append(line[1:])
            last = line[0]
    return out


def landed_as(root: Path, branch: str, head: str) -> str:
    """SR-657, DEC-1063: the commit of main that holds the branch's fix, or ``""``. Read from
    the change alone, never from a message: the branch itself is in main; or a commit of main
    makes the same change to the same files; or main holds the test the fix added together with
    everything the fix added to and took out of the source."""
    tip = _git(root, "rev-parse", "-q", "--verify", f"{branch}^{{commit}}", check=False)
    main = _git(root, "rev-parse", head)
    base = _git(root, "merge-base", tip, main, check=False) if tip else ""
    if not base:
        return ""
    if base == tip:
        return main
    records = f":(exclude){state_dir(root).name}"
    files = _git(root, "diff", "--name-only", base, tip, "--", ".", records).splitlines()
    if not files:
        return ""
    from iaso.selfdebug import _git as raw  # a diff keeps its last line's end

    fix = raw(root, "diff", base, tip, "--", *files)
    since = raw(root, "log", "-p", "--no-merges", "--format=commit %H", f"{base}..{main}", "--",
                *files)
    mine = next(iter(_patch_ids(root, fix)), "")
    if same := _patch_ids(root, since).get(mine):
        return same
    blocks = _blocks(_git(root, "diff", "-U0", base, tip, "--", *files))
    tests = [m for f, (added, _) in blocks.items() if f.startswith("tests/")
             for text in added for m in re.findall(r"^\s*(?:async )?def (test_\w+)", text, re.M)]
    if not tests or not any(f.startswith("src/") for f in files):
        return ""
    for name, (added, gone) in blocks.items():
        now = _git(root, "show", f"{main}:{name}", check=False)
        then = _git(root, "show", f"{tip}:{name}", check=False)
        if any(t.strip() not in now for t in added) or any(
                t.strip() and now.count(t.strip()) > then.count(t.strip()) for t in gone):
            return ""
    return _git(root, "log", "--reverse", "--format=%H", f"-S{tests[0]}", f"{base}..{main}",
                "--", "tests").partition("\n")[0] or main


def change_of(root: Path, main: str, branch: str) -> str:
    """One id for what the branch changes outside the records: the one its review read stays
    the same when main is merged into the branch or a link is repinned there."""
    from iaso.selfdebug import _git as raw

    base = _git(root, "merge-base", main, branch)
    return next(iter(_patch_ids(root, raw(root, "diff", base, branch, "--", ".",
                                          f":(exclude){state_dir(root).name}"))), "")


def land(root: Path | str, case_id: str, session: str) -> tuple[bool, str]:
    """SR-662: put the reviewed fix of a case into main with no question to the owner, or say
    why it does not land. The merge check runs here whatever hooks are installed; what holds
    the landing is kept on the case until the next try."""
    from iaso import casestate, coordinator, selfdebug, workcopy
    from iaso.api import open_core
    from iaso.boundary import premerge
    from iaso.present import owner_text

    root = workcopy.main_root(Path(root))
    row = next((r for r in debug.all_cases(root) if r["id"] == case_id), {})
    branch = str(row.get("branch") or "")
    if debug.state(row) != casestate.READY or not branch.startswith("debug/") or not _git(
            root, "rev-parse", "-q", "--verify", f"refs/heads/{branch}", check=False):
        return False, (f"{case_id} is no fix ready to land; only the fix of a debug case lands "
                       "without asking the owner")
    if not session or coordinator.named(root) != session:
        return False, ("only the session the owner named coordinator lands a fix (they type "
                       "/iaso coordinator there)")
    if _git(root, "branch", "--show-current") != premerge.default_branch_of(root) \
            or _git(root, "rev-parse", "-q", "--verify", "MERGE_HEAD", check=False) \
            or _git(root, "diff", "--cached", "--name-only"):
        return False, "the main checkout is busy with another merge or change: try again later"

    def held(why: str) -> tuple[bool, str]:
        debug._update(root, [case_id], held=why)
        return False, f"{branch} did not land: {why}"

    base = _git(root, "merge-base", "HEAD", branch)
    if reworded := selfdebug._rewritten(root, base, branch):
        why = selfdebug._ask_rewording(open_core(root), session, row, reworded)
        debug._update(root, [case_id], state="open", stage="owner")
        return False, f"{branch} did not land: {why}"
    if dropped := selfdebug._unlinked(root, base, branch):      # SR-501 EX-4
        return held("; ".join(dropped.values()))
    if row.get("reviewed") != change_of(root, "HEAD", branch):
        return held("its code is not what the independent review read")
    srs = sorted({s.strip() for line in _git(root, "log", "--format=%B",
                                             f"HEAD..{branch}").splitlines()
                  if line.startswith("SR:") for s in line[3:].split(",") if s.strip()})
    if subprocess.run(["git", "merge", "-q", "--no-ff", "--no-commit", branch], cwd=root,
                      capture_output=True).returncode:
        files = _git(root, "diff", "--name-only", "--diff-filter=U").splitlines()
        _git(root, "merge", "--abort", check=False)
        return held(f"it conflicts with main in {', '.join(files)}" if files
                    else "git could not merge it")
    try:
        report = premerge.check(open_core(root))
        if report.exit or report.skipped:
            tests = set(report.verify_lines)        # those offer the owner a waiver: not here
            lines = ["the full test run of its last commit is missing or failed: run iaso tests "
                     "run --full in its work copy, and never ask for a waiver"] if tests else []
            lines += [ln.strip() for ln in premerge.render(report)[0 if report.skipped else 1:]
                      if ln.strip() and ln not in tests and ln != owner_text.MERGE_HELD]
            return held("; ".join(lines[:3])[:400])
        premerge._note_passed(root)
        done = subprocess.run(
            ["git", "commit", "-q", "-m", f"Merge {branch}: the reviewed fix of {case_id}"
             + (f"\n\nSR: {', '.join(srs)}" if srs else "")],
            cwd=root, capture_output=True, text=True, encoding="utf-8", errors="replace")
        if done.returncode:
            return held((done.stderr or done.stdout).strip()[-300:])
    finally:
        if _git(root, "rev-parse", "-q", "--verify", "MERGE_HEAD", check=False):
            _git(root, "merge", "--abort")
    debug.landed(root, "HEAD")
    beyond = "; ".join(row.get("beyond") or ())
    return True, (f"{branch} is in main; what first failed is tried again there"
                  + (f". Its requirement does not mention all of it: {beyond}" if beyond else ""))


def added_test(root: Path, branch: str, head: str) -> dict[str, str] | None:
    """The test a fix's branch added, as main holds it: what shows the defect of an older case
    that kept no step of its own."""
    base = _git(root, "rev-list", "-1", "--invert-grep", "--grep=^iaso fixer: round",
                f"{branch}^", check=False)
    if not base:
        return None
    for name, (added, _) in _blocks(_git(root, "diff", "-U0", base, branch, "--", "tests",
                                         check=False)).items():
        found = re.search(r"^def (test_\w+)", "\n".join(added), re.M)
        text = _git(root, "show", f"{head}:{name}", check=False)
        if found and f"def {found[1]}" in text:
            return {"test": f"{name}::{found[1]}", "text": text + "\n"}
    return None


ALL_WORK, SOME_FAIL = "They all work now", "At least one still fails"
WORKS, FAILS, NOT_YET = "It works now", "It still fails", "I have not looked yet"


def ask_screen(root: Path, session: str, answered: Callable[[dict[str, Any]], bool],
               every: list[dict[str, Any]] | None = None) -> dict[str, Any] | None:
    """SR-657 EX-6: one question about every landed fix that shows only on the owner's screen,
    saying where to look. After "at least one still fails" they are asked one by one. Not
    looked yet: never asked again."""
    every = debug.all_cases(root) if every is None else every
    rows = [r for r in every if debug.state(r) == debug.LANDED
            and r.get("screen") and not r.get("not_looked")
            and not (r.get("question") and answered(r))]
    asked, free = _asker(root, rows, session)
    if asked or not free or not rows:
        return asked
    if any(r.get("alone") for r in rows):
        rows = [next(r for r in rows if r.get("alone"))]
    shown = "; ".join(f"{n}. {_first_line(r)}: look at {r.get('where') or 'your screen'}"
                      for n, r in enumerate(rows, 1))
    one = len(rows) == 1
    return _claim(root, rows, session, {
        "question": f"{'One fix' if one else f'{len(rows)} fixes'} of IASO's own defects "
                    f"{'is' if one else 'are'} in main and can only be seen on your screen: "
                    f"{shown}. {'Does it' if one else 'Do they all'} work now?",
        "options": [{"label": WORKS if one else ALL_WORK,
                     "description": "Closed as confirmed."},
                    {"label": FAILS if one else SOME_FAIL,
                     "description": "Opened again with its history." if one else
                                    "They are then asked about one by one."},
                    {"label": NOT_YET, "description": "Stays landed and not confirmed. It is not "
                                                      "asked about again."}]})


def seen(root: Path, case: dict[str, Any], label: str, digest: str) -> None:
    """The owner's answer about a landed fix they looked at."""
    case_id = str(case["id"])
    debug._update(root, [case_id], question=None, alone=label == SOME_FAIL,
                  not_looked=label == NOT_YET, consumed=[*(case.get("consumed") or ()), digest])
    if label in (WORKS, ALL_WORK):
        debug.finish(root, case_id, proven=datetime.date.today().isoformat())
    elif label == FAILS:
        debug.reopen(root, case_id, "the owner still sees it fail on the landed build")


# --- the issues opened on GitHub (SR-661) --------------------------------------------------


FIX_THEM, FIX_IT = "Yes, fix them all (Recommended)", "Yes, fix it (Recommended)"
SOME, LEAVE = "Only some of them", "No, leave it"


def ask_issues(root: Path, session: str, answered: Callable[[dict[str, Any]], bool],
               every: list[dict[str, Any]] | None = None) -> dict[str, Any] | None:
    """One question about every issue found to be a real defect. After "only some of them" they
    are asked one by one."""
    every = debug.all_cases(root) if every is None else every
    rows = [r for r in every if r.get("state") == "open" and r.get("offered")
            and not (r.get("question") and answered(r))]
    # the session that had them checked asks about them
    asked, free = _asker(root, rows, session, str(rows[-1].get("session") or "") if rows else "")
    if asked or not free or not rows:
        return asked
    if any(r.get("alone") for r in rows):
        rows = [next(r for r in rows if r.get("alone"))]
    one = len(rows) == 1
    shown = "; ".join(f"{r['target']}: {_first_line(r).rstrip('.')}" for r in rows)
    why = "Recommended: an agent that only reads found the cause in IASO's own code. "
    return _claim(root, rows, session, {
        "question": f"{'An issue' if one else f'{len(rows)} issues'} opened on IASO's GitHub page "
                    f"{'is a real defect' if one else 'are real defects'}: {shown}. Should IASO "
                    f"fix {'it' if one else 'them'}?",
        "options": [{"label": FIX_IT if one else FIX_THEM,
                     "description": f"{why}Nothing is written on GitHub."},
                    *([] if one else [{"label": SOME,
                                       "description": "They are then asked about one by one."}]),
                    {"label": LEAVE if one else "No, leave them",
                     "description": "Closed here as left by you; the issue stays on GitHub."}]})


def accepted(root: Path, case: dict[str, Any], label: str, digest: str) -> None:
    """The owner's answer about an issue: only a yes lets a run start on it."""
    case_id = str(case["id"])
    base = {"question": None, "alone": label == SOME,
            "consumed": [*(case.get("consumed") or ()), digest]}
    if label in (FIX_IT, FIX_THEM):
        debug._update(root, [case_id], **base, offered=False)
        debug.release(root, case_id)
    else:
        debug._update(root, [case_id], **base)
        if label != SOME:
            debug.finish(root, case_id, closed="the owner left it")


# --- a failed round (SR-655) ------------------------------------------------------------


def _clean(text: str) -> str:
    """``text`` without what changes from run to run: folders, times and numbers. The name of a
    test keeps its own number."""
    text = re.sub(r"^round \d+: ", "", text).lower()
    text = re.sub(r"[^\s'\"(\[=]*/", "", text)
    return " ".join(re.sub(r"\b(?:0x[0-9a-f]+|\d+(?:[.:]\d+)*(?:ms|s)?)\b", " ", text).split())


def same_failure(one: str, other: str) -> bool:
    return _clean(one) == _clean(other)


# --- the one question about the cases iaso stopped on (SR-656) ---------------------------


def _asker(root: Path, rows: list[dict[str, Any]], session: str,
           first: str = "") -> tuple[dict[str, Any] | None, bool]:
    """``(the question this session already asks about these cases, whether it may ask one)``:
    one session asks (``first``, else the coordinator the owner named, while it is open), the
    others wait until it has ended."""
    from iaso import coordinator

    for row in rows:
        ask = row.get("question") or row.get("asked") or {}
        if ask.get("session") == session:
            return ask, True
        if ask.get("session") and not coordinator.ended(
                root, str(ask["session"])):
            return None, False
    lead = "" if not rows else first if first and not coordinator.ended(root, first) \
        else coordinator.open_now(root)
    return None, not lead or lead == session


def ask_behaviour(root: Path, session: str, answered: Callable[[dict[str, Any]], bool],
                  every: list[dict[str, Any]] | None = None) -> dict[str, Any] | None:
    """The question a case asked about a behaviour or a requirement, one case at a time: no
    record of the owner's waits on it, so nothing else would bring it to them."""
    every = debug.all_cases(root) if every is None else every
    rows = casestate.order(r for r in every if r.get("state") == "open" and r.get("asked")
                           and not answered(r))
    asked, free = _asker(root, rows, session)
    if asked or not free or not rows:
        return asked
    ask = {**rows[0]["asked"], "session": session}
    debug._update(root, [str(rows[0]["id"])], asked=ask)
    return ask


def _claim(root: Path, rows: list[dict[str, Any]], session: str,
           ask: dict[str, Any]) -> dict[str, Any]:
    ask["session"] = session
    debug._update(root, [str(r["id"]) for r in rows], question=ask, waiting="")
    return ask


def _first_line(row: dict[str, Any]) -> str:
    return (str(row.get("detail") or row["id"]).splitlines() or [""])[0][:110]


def _account(row: dict[str, Any]) -> str:
    """A case in one line for the owner: what fails, and why the last round did not hold."""
    what = _first_line(row)
    tried = [str(t) for t in row.get("tried") or ()]
    why = re.sub(r"^round \d+: ", "", tried[-1])[:140] if tried else "no round could run"
    again = "it happened again; " if row.get("again") else ""
    return f"{what} ({again}{len(tried)} tried; last: {why})"


def question(rows: list[dict[str, Any]], bench: dict[str, Any] | None = None
             ) -> dict[str, Any] | None:
    """The question for ``rows``, or None when no larger model is reachable here."""
    from iaso.config import LEVELS
    from iaso.selfdebug import _larger

    top = max(rows, key=lambda r: LEVELS.index(r["level"]) if r.get("level") in LEVELS else 1)
    larger = _larger(str(top.get("level") or "sonnet"), str(top.get("model") or ""),
                     bench)[:OPTIONS_MAX]
    if not larger:
        return None
    shown = "; ".join(f"{n}. {_account(r)}" for n, r in enumerate(rows[:SHOWN_MAX], 1))
    more = f"; and {len(rows) - SHOWN_MAX} more" if len(rows) > SHOWN_MAX else ""
    one = len(rows) == 1
    return {"question": f"IASO could not fix {'one' if one else len(rows)} of its own "
                        f"defect{'' if one else 's'} on the usual model: {shown}{more}. Try "
                        f"{'it' if one else 'them'} once on a larger model, or leave "
                        f"{'it' if one else 'them'} parked?",
            "options": [*({"label": f"{o['provider']}:{o['model']}",
                           "description": o.get("reason") or f"a {o['size']} model"}
                          for o in larger),
                        {"label": PARK, "description": "Nothing more runs. They stay listed, and "
                                                       "come back only if the failure is seen "
                                                       "again."}]}


def listed(root: Path, session: str, every: list[dict[str, Any]] | None = None
           ) -> list[tuple[str, str]]:
    """``(key, line)`` of each kind of question that only warns here: what would have been asked,
    in one line and with no question, for the session that keeps the defects (any session while
    none is open). Nothing is marked as asked."""
    from iaso import coordinator, levels
    from iaso.understand import issues

    if coordinator.open_now(root) not in ("", None, session):
        return []
    every = debug.all_cases(root) if every is None else every
    still = [r for r in every if r.get("state") == "open"]
    kinds = (
        ("ask.model", "model-pick", "defect(s) iaso's fixer stopped on, for the session that "
         "fixes faults", [r for r in still if r.get("stopped") and not r.get("parked")
                          and not r.get("resume_pick")]),
        ("ask.defects", "seen", "fix(es) in main, not confirmed: they show only on the owner's "
         "screen", [r for r in every if debug.state(r) == debug.LANDED and r.get("screen")
                    and not r.get("not_looked")]),
        ("ask.defects", "behaviour", "defect(s) that only a changed behaviour or requirement "
         "fixes", [r for r in still if r.get("asked")]),
        ("ask.defects", "issues", "real defect(s) reported on GitHub, not started",
         [r for r in still if r.get("offered")]))
    out = []
    for check, kind, words, rows in kinds:
        if rows and levels.level(check, root) == levels.WARN:
            ids = [str(r["id"]) for r in casestate.order(rows)]
            more = f" and {len(ids) - SHOWN_MAX} more" if len(ids) > SHOWN_MAX else ""
            out.append((f"{kind}-list:{','.join(sorted(ids))}",
                        f"iaso: {len(ids)} {words}: {', '.join(ids[:SHOWN_MAX])}{more}"))
    if levels.level("ask.defects", root) == levels.WARN \
            and (left := issues.unseen(root, session, every)):
        out.append((f"look-list:{left}", f"iaso: {left} open issue(s) on iaso's GitHub page that "
                                         "nobody looked at"))
    return out


def ask_stopped(root: Path, session: str, answered: Callable[[dict[str, Any]], bool],
                every: list[dict[str, Any]] | None = None) -> dict[str, Any] | None:
    """The question ``session`` asks at this turn: every case stopped so far in one (DEC-1065),
    asked by one session only and kept word for word until it is answered."""
    every = debug.all_cases(root) if every is None else every
    rows = [r for r in every if r.get("state") == "open" and r.get("stopped")
            and not r.get("parked")
            and not r.get("resume_pick")
            and not (r.get("question") and answered(r))]
    asked, free = _asker(root, rows, session)
    if asked or not free:
        return asked
    rows = casestate.order(rows)
    # an unattended run limits its own models: its cases are asked about apart
    rows = [r for r in rows if r.get("benchmark") == rows[0].get("benchmark")]
    ask = question(rows, rows[0].get("benchmark")) if rows else None
    if ask is None:
        debug._update(root, [str(r["id"]) for r in rows], question=None, waiting=NO_LARGER)
        return None
    return _claim(root, rows, session, ask)
