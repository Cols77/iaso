"""SR-659: one pass of the unfinished debug cases through the check on today's main.

``show`` looks at each case and writes no case file: what it found is kept in one file of the
cache folder, so a pass stopped halfway goes on with the rest. ``apply`` then ends the cases that
are over and has the others taken up, a few at a time (``understand.selfdebug.take_up``), those
that hold up other work first. No case and no branch is deleted, and age closes nothing."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from iaso import casestate, debug, selfdebug, workcopy
from iaso.paths import state_dir


def _file(root: Path | str) -> Path:
    return state_dir(workcopy.main_root(Path(root))) / "cache" / "backlog.json"


def _found(root: Path | str) -> dict[str, dict[str, Any]]:
    from iaso.understand.files import read_json

    data = read_json(_file(root))
    return data if isinstance(data, dict) else {}


def _save(root: Path | str, found: dict[str, dict[str, Any]]) -> None:
    from iaso.understand.files import write_json_atomic

    _file(root).parent.mkdir(parents=True, exist_ok=True)
    write_json_atomic(_file(root), found)


def _todo(root: Path, found: dict[str, Any]) -> list[dict[str, Any]]:
    """The unfinished cases the pass has not looked at. One the new flow already checked, or
    gave its next step, is no part of the backlog."""
    return [dict(r) for r in casestate.order(debug.all_cases(root))
            if r["id"] not in found and not r.get("check") and not r.get("on")
            and not (r.get("asked") or r.get("offered"))
            and not (r.get("parked") or r.get("duplicate_of"))
            and casestate.state(r) != casestate.FIXING]


def _look(core: Any, wt: Path, row: dict[str, Any], call: Any, runner: Any) -> dict[str, Any]:
    """``{old, new, why, got, landed}`` of one case."""
    from iaso import caseflow

    root, old, branch = Path(core.root), debug.state(row), str(row.get("branch") or "")
    at = str(row.get("landed") or "") or (
        caseflow.landed_as(root, branch, "HEAD") if branch else "")
    if at:
        got = selfdebug.look_landed(core, wt, row, lambda: call({}), runner)
        new = {"no": casestate.CONFIRMED, "yes": casestate.FOUND}.get(
            got["happens"], casestate.LANDED)
        return {"old": old, "new": new, "why": f"its fix is in main as {at[:9]}; {got['why']}",
                "got": got, "landed": at}
    got = selfdebug.look(core, wt, row, call, runner)
    if got.get("same_as"):
        new = casestate.WAITING
    elif got["happens"] == "no":
        new = casestate.CLOSED
    else:
        new = casestate.READY if old == casestate.READY else casestate.FOUND
    why = selfdebug.no_longer(got) if new == casestate.CLOSED else got["why"]
    return {"old": old, "new": new, "why": why, "got": got, "landed": ""}


def _checker(core: Any, wt: Path, row: dict[str, Any], agent: Any) -> Any:
    _, model = selfdebug._first_model(core.config, None, core.root)
    return lambda older: agent(round=0, case=row, worktree=wt, model=model, previous=[],
                               evidence=selfdebug._evidence(core, row), older_cases=older)


def show(core: Any, checker: Any = None, runner: Any = None) -> int:
    """Look at every case left and list them all. 1 when a limit stopped the pass: the same
    command goes on from there."""
    from iaso import stale
    from iaso.api import open_core

    root = workcopy.main_root(Path(core.root))
    core, found = open_core(root), _found(root)
    written, stopped = debug._written(root), ""
    if todo := _todo(root, found):
        wt, _ = selfdebug._worktree(root, "backlog")
        agent = checker or selfdebug.FixerDispatcher(
            agent="checker", schema=selfdebug.CHECK_SCHEMA, root=root,
            session=stale.current_session(root))
        run = runner or selfdebug._runner(open_core(wt))
        for row in todo:
            row["opened"] = debug.opened(row, written)
            try:
                with selfdebug._job_env():
                    found[str(row["id"])] = _look(
                        core, wt, row, _checker(core, wt, row, agent), run)
            except Exception as exc:  # noqa: BLE001 - one case that breaks stops no pass
                if selfdebug._limit(exc) == "machine":
                    stopped = str(exc)
                    break
                old = debug.state(row)
                keeps = old in (casestate.READY, casestate.LANDED)
                found[str(row["id"])] = {
                    "old": old, "new": old if keeps else casestate.FOUND, "landed": "",
                    "why": f"it could not be checked: {type(exc).__name__}: {exc}"[:300],
                    "got": {"happens": "cannot", "why": str(exc)[:300]}}
            _save(root, found)
    print(f"iaso: debug: {len(found)} cases of the backlog checked on today's main; "
          "no case is changed")
    for n, (case_id, f) in enumerate(found.items(), 1):
        print(f"  {n}. {case_id}: {f['old']} -> {f['new']}: {f['why']}")
    if stopped:
        print(f"iaso: debug: the pass stopped at a limit ({stopped[:200]}); run it again to go "
              "on with the rest")
    return 1 if stopped else 0


def apply(core: Any) -> int:
    """What ``show`` listed, done: each case once, and none that moved on meanwhile."""
    root = workcopy.main_root(Path(core.root))
    found = _found(root)
    if not found:
        print("iaso: debug: nothing was shown yet: iaso debug backlog looks at the cases first")
        return 1
    left = _todo(root, found)
    rows = {str(r["id"]): r for r in debug.all_cases(root)}
    done = moved = 0
    for case_id, f in found.items():
        if f.get("applied"):
            continue
        row = rows.get(case_id)
        if row is None or debug.state(row) != f["old"] or row.get("check"):
            moved += 1
        else:
            _apply(root, row, f)
            done += 1
        f["applied"] = True
        _save(root, found)
    print(f"iaso: debug: {done} cases of the backlog given their new state"
          + (f", {moved} had moved on by themselves" if moved else "")
          + (f"; {len(left)} were not looked at yet: iaso debug backlog" if left else ""))
    return 0


def _apply(root: Path, row: dict[str, Any], f: dict[str, Any]) -> None:
    case_id, got = str(row["id"]), f["got"]
    if f["landed"]:
        debug.resolve(root, [case_id])
        debug._update(root, [case_id], landed=f["landed"])
        selfdebug.settle_landed(root, row, got)
        return
    if selfdebug.settle(root, case_id, got) or f["new"] == casestate.READY:
        return
    # an earlier flow's report or question holds it no more; what it said is kept for the
    # diagnosis, and its rounds start again when it kept none of them
    log = "\n".join(t for t in (str(row.get("log") or ""), str(row.get("report") or "")) if t)
    debug._update(root, [case_id], log=log, report="", question=None, waiting="", stage="",
                  stopped=False)
    debug._queue_fix(root, case_id, again=True)
