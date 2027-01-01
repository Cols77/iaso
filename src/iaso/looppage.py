"""The loop's page (INT-192): its steps in order with the checks, questions and models of each,
set up from any recipe and saved under a name (SR-715), and what each did in a running loop, with
what is still to come open to change (SR-716). The browser room serves it; only a press on the page
reaches ``save`` and ``change``, since the room's key never reaches the agent."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from iaso import levels, recipes
from iaso.mod.session import refuse_under_marker

SHARED = ("gate.findings", "gate.questions", "gate.disagreement", "gate.critic", "ask.judge")
# (key, title, what happens, its key in a recipe's ``skip``, its checks, its parts that run a
# model); a check that happens at several steps is in each
STEPS: tuple[tuple[str, str, str, str, tuple[str, ...], tuple[str, ...]], ...] = (
    ("open", "Your request", "You type what you want; iaso reads it.", "",
     ("ask.request", "ask.change", "guard.request-check", "ask.problem", "ask.one-at-a-time",
      "guard.question-form"), ("reader",)),
    ("clarify", "Clarify", "The idea is written down as requirements with examples.", "",
     ("guard.records", "gate.form", "gate.sketch", *SHARED, "gate.contradiction", "gate.coverage",
      "ask.study"), ("judge", "verdict")),
    ("plan", "Plan review", "The plan is read against the requirements before anything is built.",
     "plan", ("gate.examples", "gate.scope", "gate.verification-plan", "gate.real-environment",
              "gate.probe", *SHARED, "gate.form"), ("judge", "verdict")),
    ("build", "Build", "Code and tests are written.", "",
     ("guard.main", "guard.stage", "guard.edit-conflict", "guard.trailer", "guard.timeout",
      "guard.message", "turn.tests", "turn.regression", "turn.links"), ("workflow", "repin")),
    ("proof", "Proof", "Each requirement is shown working.", "proof",
     ("gate.proof", "gate.live-proof", "gate.assumptions", "gate.untraced", "gate.questions"),
     ("evaluator",)),
    ("merge", "Merge", "The work joins the main branch.", "",
     ("merge.owner-words", "merge.tests", "merge.proof", "merge.questions", "merge.approval",
      "merge.contradiction", "merge.links", "merge.records", "merge.untraced", "merge.conflict",
      "ask.version", "merge.uncommitted", "merge.base"), ()),
    ("any", "At any time", "What can happen beside the steps.", "",
     ("guard.owner-words", "ask.defects", "ask.model", "gate.fix-scope"), ("diagnose", "fixer")),
)
PARTS = {
    "reader": "reads what you type", "judge": "judges the records",
    "verdict": "gives the second opinion on a record", "repin": "checks a moved link still fits",
    "workflow": "runs the build's agents", "evaluator": "tries each proof on its own",
    "diagnose": "finds the cause of a fault in iaso", "fixer": "fixes a fault in iaso"}
_AT = {"clarify": 1, "plan": 2, "build": 3, "proven": 5}     # a loop's step, as a place in STEPS
LATEST = 5      # what the page shows of one check


def _setup(held: Mapping[str, str], models: Mapping[str, str], skip: Any,
           at: Path | None = None) -> dict[str, Any]:
    from iaso.understand import modelmenu

    machines = {p: ":".join(m) if (m := modelmenu.pick(p)) else "" for p in PARTS}
    return {"levels": levels.under(held, at), "models": {**machines, **models}, "skip": list(skip)}


def _loops(root: Path) -> list[tuple[Path, Path, dict[str, Any]]]:
    """Every open loop of the project: (its checkout, its state file, its state), newest last."""
    from iaso.understand import cmd_intent, loops

    found = [(tree.path, path, data) for tree in loops.checkouts(root)
             for path, data in cmd_intent.loops(tree.path)
             if not data.get("handed_to") and not cmd_intent._passed(data, "build")]
    return sorted(found, key=lambda f: str(f[2].get("opened_at") or ""))


def _id(data: Mapping[str, Any]) -> str:
    return str(data["digest"]).removeprefix("sha256:")[:12]


def _find(root: Path, loop: str) -> tuple[Path, Path, dict[str, Any]]:
    for found in _loops(root):
        if _id(found[2]) == loop:
            return found
    raise LookupError("this loop is over, or was never open here")


def _title(root: Path, data: Mapping[str, Any]) -> str:
    from iaso.api import open_core

    intent = str(data.get("intent") or "")
    record = open_core(root).index().get(intent) if intent else None
    return record.title if record is not None else (
        str((data.get("profile") or {}).get("asked") or "").partition('"')[2].rpartition('"')[0]
        or f"a loop opened at {data.get('opened_at')}")


def read(root: Path) -> dict[str, Any]:
    """The map, the recipes to start from and the open loops."""
    from iaso.understand.dispatch import catalogue

    own, bad = recipes.owners()
    default = levels.machine_preset()
    ready = sorted(recipes.ready().values(), key=lambda r: r.name != default)
    return {
        "steps": [{"key": key, "title": title, "says": says, "skip": skip, "checks": list(checks),
                   "parts": list(parts)} for key, title, says, skip, checks, parts in STEPS],
        "checks": {n: {"says": says, "fixed": n in levels.FIXED}
                   for n, says in levels.CHECKS.items()},
        "parts": {p: {"says": says, "options": [
            {"value": f"{o['provider']}:{o['model']}", "recommended": o["recommended"]}
            for o in catalogue.eligible(p)["offered"]]} for p, says in PARTS.items()},
        "recipes": [{"name": "", "label": "This machine's default", "own": False,
                     "does": "What holds when nothing else is picked.", **_setup({}, {}, ())},
                    *({"name": r.name, "label": r.label, "own": r in own, "does": r.does,
                       **_setup(r.levels, r.models, r.skip)} for r in (*own, *ready))],
        "problems": bad,
        "loops": [{"id": _id(d), "title": _title(at, d), "step": str(d.get("step") or "")}
                  for at, _, d in reversed(_loops(root))]}


def loop(root: Path, which: str) -> dict[str, Any]:
    """A running loop: its setup now, where it is, and what each check did under which setting."""
    at, path, data = _find(root, which)
    recipe, step = data.get("recipe") or {}, str(data.get("step") or "clarify")
    did: dict[str, dict[str, Any]] = {}
    for row in levels.happened(at, path.parent.parent.name, str(data.get("opened_at") or "")):
        got = did.setdefault(str(row["check"]), {"times": 0, "latest": []})
        got["times"] += 1
        got["latest"] = [{"at": row["at"], "level": row["level"],
                          "why": levels._short(str(row.get("why") or ""))},
                         *got["latest"]][:LATEST]
    held = levels.trusted(data.get("levels") or {})
    stages = data["stages"]
    here, own = levels.under(held, at), levels.under(held)
    return {"id": which, "title": _title(at, data), "step": STEPS[_AT.get(step, 1)][0],
            "stopped": str(data.get("stopped") or ""),
            "over": [s for s, v in stages.items() if v.get("state") == "passed"],
            "skipped": [s for s, v in stages.items() if v.get("state") == "skipped"],
            "recipe": held.get("recipe") or held.get("preset") or "",
            "did": did, "changes": list(data.get("changes") or ()),
            # set softer than main's folder allows: what holds once the loop has its own copy
            "later": {n: own[n] for n in own if own[n] != here[n]},
            **_setup(held, recipe.get("models") or {}, recipe.get("skip") or (), at)}


def _changed(base: Mapping[str, str], models: Mapping[str, str], skip: Any,
             asked: Mapping[str, Any]) -> tuple[dict[str, str], dict[str, str], list[str]]:
    """The setup with the page's changes on top: only what they changed is written down, the rest
    goes on following the recipe and the machine."""
    def table(key: str) -> dict[str, str]:
        got = asked.get(key) or {}
        if not isinstance(got, dict) or not all(isinstance(v, str) for v in got.values()):
            raise ValueError(f"{key} is a table of names")
        return got

    held = {**base, **table("levels")}
    if wrong := [n for n in table("levels") if n not in levels.CHECKS or n in levels.FIXED]:
        raise ValueError(f"{wrong[0]} is not set here")
    chosen = {p: m for p, m in {**models, **table("models")}.items() if m}  # "": the machine's
    steps = asked.get("skip", list(skip))
    if not isinstance(steps, list):
        raise ValueError("skip is a list of steps")
    recipes.parse("on the page", recipes.text(
        {k: v for k, v in held.items() if k != "recipe"}, chosen, steps))
    return held, chosen, steps


def _base(name: str) -> tuple[Mapping[str, str], Mapping[str, str], tuple[str, ...], str]:
    if not name:
        return {}, {}, (), ""
    recipe = recipes.find(name)
    if recipe is None:
        raise LookupError(f"there is no recipe {name}")
    return recipe.levels, recipe.models, recipe.skip, recipe.agent


def save(root: Path, asked: Mapping[str, Any]) -> dict[str, Any]:
    """The owner's press on save: the recipe or loop they started from with their changes, under
    their name. The next loop's question offers it."""
    refuse_under_marker("recipe")
    if asked.get("loop"):
        _, _, data = _find(root, str(asked["loop"]))
        held, recipe = levels.trusted(data.get("levels") or {}), data.get("recipe") or {}
        base = ({k: v for k, v in held.items() if k not in ("models", "recipe")},
                recipe.get("models") or {}, recipe.get("skip") or (), "")
    else:
        base = _base(str(asked.get("from") or ""))
    agent, _, effort = base[3].partition(" ")
    saved = recipes.save(str(asked.get("name") or ""), recipes.text(
        *_changed(*base[:3], asked), agent, effort), replace=asked.get("replace") is True)
    return {"name": saved.name, "does": saved.does}


def change(root: Path, which: str, asked: Mapping[str, Any]) -> dict[str, Any]:
    """The owner's press on a running loop: it holds from the next time each is due. What already
    happened stays in the journal with the level it ran under.
    shortcut: the state file has no lock; ``cmd_intent.save`` keeps a change made while a gate
    ran, and two presses at once are one owner's."""
    from iaso.api import open_core
    from iaso.understand import cmd_intent, profile

    refuse_under_marker("loop change")
    at, path, data = _find(root, which)
    recipe = data.get("recipe") or {}
    before = (levels.trusted(data.get("levels") or {}), dict(recipe.get("models") or {}),
              list(recipe.get("skip") or ()))
    held, models, skip = _changed(*before, asked)
    if "plan" in set(skip) ^ set(before[2]) and cmd_intent._over(data, "plan"):
        raise ValueError("the plan review is already over: it can't be skipped or asked for now")
    now, new = levels.under(before[0]), levels.under(held)
    rows = [*({"what": n, "from": now[n], "to": new[n]} for n in new if now[n] != new[n]),
            *({"what": p, "from": before[1].get(p, ""), "to": models.get(p, "")}
              for p in PARTS if before[1].get(p, "") != models.get(p, "")),
            *({"what": s, "from": "skipped" if s in before[2] else "done",
               "to": "skipped" if s in skip else "done"}
              for s in recipes.SKIPS if (s in skip) != (s in before[2]))]
    if not rows:
        return loop(root, which)
    name = held.get("recipe") or held.get("preset") or "this machine's"
    held["recipe"] = name if name.endswith(", changed") else f"{name}, changed"
    when = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    changes = [*(data.get("changes") or ()),
               {"at": when, "step": data.get("step"), "changed": rows}]
    merge = {k: v for k, v in held.items() if k != "models"}
    open_core(at).log_append("events", "loop-setup", {
        "digest": data["digest"], "changed": rows,
        "profile": {"name": held["recipe"], "loop": profile._id(data), "levels": merge}})
    cmd_intent.save(path, {**data, "levels": held, "recipe": {"models": models, "skip": skip},
                           "changes": changes})
    levels.LOOP_SESSION = path.parent.parent.name
    try:
        levels.free_stage(at)
    finally:
        levels.LOOP_SESSION = ""
    return loop(root, which)
