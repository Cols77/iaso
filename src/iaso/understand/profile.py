"""The one question a loop opens with: how strictly iaso checks it. The owner's pick is a recipe
(``iaso.recipes``: a ready-made profile or one of their own) for that loop: the answer hook sets
it (``answered``), never the agent. Because the owner picked it, it also reaches the merge of the
loop's branch (``picks``): git keeps which loops a branch holds in the branch's own settings, and
each pick is read from the logged answer, not from a file the agent can write. Of several loops
the strictest counts."""

from __future__ import annotations

import os
import subprocess
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from iaso import levels, recipes
from iaso.understand import files

# SR-516: an unapproved record of a small request never holds a merge, so it is not said to
_MERGE = ("The merge still stops on failing tests or missing proof. Requirements iaso's judge has "
          "not approved stop it only in a large request.")
PROFILES = {
    "trial": ("Hints only", "Nothing stops and iaso asks you nothing, while the agent works and "
              "when this work merges: each check becomes a short hint and the agent decides. "
              "It works out the problem itself and does not ask you about it. Entries in your "
              "name stay protected."),
    "landing": ("Stop only at the merge", "The agent works on hints alone and iaso asks you "
                "nothing: the agent works out the problem itself. " + _MERGE),
    "clarify": ("Quick questions and stop at the merge", "The agent first asks you, once "
                "and together, what your request leaves open about the problem: who it is for, "
                "what hurts, what success looks like. After that it works on hints alone. "
                + _MERGE),
    "full": ("Every check stops", "Edits, each step and the merge stop until their checks pass, "
             "and iaso's judge asks you what it doubts. The agent first asks you about the "
             "problem: who it is for, what hurts, what success looks like. The strictest and the "
             "slowest."),
}
RECOMMENDED = " (Recommended)"
OFFERED = 4             # options the question tool takes
_KEY = "iasoloop"       # git config branch.<name>.iasoloop, one line a loop (``_id``)


def attended() -> bool:
    """Someone may be there to answer. Claude Code says so; Codex and Hermes don't, so there the
    question is printed and a run with nobody goes on without an answer."""
    from iaso.hosts.claude_code.ask_gate import STAND_IN_ENV
    from iaso.understand.cmd_intent import codex_thread

    return "1" in (os.environ.get("CLAUDE_CODE_SESSION_ATTENDED"), os.environ.get(STAND_IN_ENV)) \
        or bool(codex_thread() or os.environ.get("HERMES_SESSION_ID"))


def ask(path: Path, goal: str, recommend: str = "", why: str = "",
        again: bool = False) -> dict[str, Any] | None:
    """The question for the question tool about the loop kept in ``path``, or None when it was
    asked before, unless ``again``: until its answer, an earlier pick holds."""
    data = files.read_json(path)
    held = data.get("profile") or {}
    if held and not again:
        return None
    machine = levels.machine_preset()
    known = {r.name: r for r in (*recipes.owners()[0], *recipes.ready().values())}
    if recommend not in known:
        recommend, why = machine if machine in PROFILES else "full", ""
    why = why.strip() or ("this machine is set to it" if recommend == machine
                          else "nothing else is set on this machine")
    goal = " ".join(goal.split())
    goal = goal if len(goal) <= 90 else goal[:89] + "…"
    text = f'How strictly should iaso check this work: "{goal}"?'
    # the recommended one first, then this machine's, the owner's own and the ready-made ones
    names = sorted(known, key=lambda n: (n != recommend, n != machine))
    if left := names[OFFERED:]:
        text += f" Also there, type its name: {', '.join(known[n].label for n in left)}."
    options = []
    for name in names[:OFFERED]:
        label, does = known[name].label, known[name].does
        options.append({"label": label + RECOMMENDED, "description":
                        f"{does} Recommended: {why.rstrip('.')}."} if name == recommend
                       else {"label": label, "description": does})
    files.write_json_atomic(path, {**data, "profile": {
        **held, "asked": text, "recommended": recommend,
        "offered": {n: r.mark() for n, r in known.items()}}})
    return {"questions": [{"question": text, "header": "Checks", "multiSelect": False,
                           "options": options}]}


def _ours(entry: Mapping[str, Any]) -> bool:
    return str(entry.get("question") or "").startswith("How strictly should iaso check")


def names_one(entry: Mapping[str, Any]) -> bool:
    """The owner typed a recipe's name at this question, one iaso can use or not."""
    try:
        return _ours(entry) and recipes.find(str(entry.get("answer") or "")) is not None
    except recipes.Unreadable:
        return True


def answered(core: Any, session: str, entries: Sequence[dict[str, Any]],
             lines: list[str]) -> None:
    """The answer hook's: a pick gives the loop that asked its levels and marks the answer, so
    the log says which loop it is about."""
    from iaso import log
    from iaso.understand import cmd_intent

    roots = [Path(core.root), *log.sibling_roots(core.paths)]
    for entry in entries:
        if not _ours(entry):
            continue
        found = [(r, p, d) for r in roots for p, d in cmd_intent.loops(r, session)
                 if not d.get("handed_to")
                 and (d.get("profile") or {}).get("asked") == entry["question"]]
        if not found:
            continue
        root, path, data = found[-1]
        picked = str(entry.get("answer") or "").removesuffix(RECOMMENDED)
        try:
            recipe, why = recipes.find(picked), "no level of checks was picked"
            if recipe and recipe.name not in PROFILES and recipe.mark() != (
                    data["profile"].get("offered") or {}).get(recipe.name):
                recipe, why = None, (f"the recipe {recipe.name} changed since the question showed "
                                     "it: ask the question again")
        except recipes.Unreadable as exc:
            recipe, why = None, str(exc)
        if recipe is None:
            lines.append(f"iaso: {why}, so this machine's settings hold "
                         "for the loop. Tell the owner, and go on")
            continue
        held = {k: v for k, v in recipe.levels.items() if k != "models"}
        if recipe.name not in PROFILES:
            held["recipe"] = recipe.name
        # the levels as picked, so a file changed later never changes what the owner said yes to
        own = {"models": dict(recipe.models), "skip": list(recipe.skip)}
        entry["profile"] = {"name": recipe.name, "loop": _id(data), "levels": held, **own}
        models = (data.get("levels") or {}).get("models")
        cmd_intent.save(path, {
            **data, "profile": {**data["profile"], "picked": recipe.name},
            "levels": {**held, **({"models": models} if models else {})},
            "recipe": own})
        levels.LOOP_SESSION = session
        levels.free_stage(root)
        lines.append(f"iaso: this loop runs with: {recipe.label}. "
                     + (recipe.does + " " if recipe.name not in PROFILES else "")
                     + (f"In this loop {cmd_intent.PROOF_SKIPPED}. "
                        if "proof" in recipe.skip else "")
                     + (levels.notice(root).removeprefix("iaso: ") or "Checks stop as they say"))


def _git(root: Path | str, *args: str) -> str:
    from iaso import gitrun

    try:
        return gitrun.run(["git", *args], cwd=root, capture_output=True, text=True,
                          encoding="utf-8", timeout=10).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def _branch(root: Path | str) -> str:
    return _git(root, "symbolic-ref", "--short", "-q", "HEAD")


def _id(data: Mapping[str, Any]) -> str:
    """The loop: its message, and when it opened, as the same words may open another."""
    return f"{data['digest']} {data.get('opened_at') or ''}".strip()


def bind(root: Path | str, data: Mapping[str, Any]) -> None:
    """The branch of this work copy holds the loop's work, beside that of any loop before it. A
    loop still in main's checkout has no branch yet: the takeover into a work copy binds it."""
    branch = _branch(root) if (Path(root) / ".git").is_file() else ""
    key = f"branch.{branch}.{_KEY}"
    if branch and _id(data) not in _git(root, "config", "--get-all", key).splitlines():
        _git(root, "config", "--add", key, _id(data))


def unbind(root: Path | str) -> None:
    if branch := _branch(root):
        _git(root, "config", "--unset-all", f"branch.{branch}.{_KEY}")


def picks(root: Path | str, branch: str = "") -> list[dict[str, str]]:
    """The levels the owner picked for each loop whose work ``branch`` holds (default: the one
    checked out), ``{}`` for a loop they picked nothing for. No loop is known of a branch
    made by hand or a batch."""
    from iaso import log
    from iaso.api import open_core

    branch = (branch or _branch(root)).removeprefix("refs/heads/")
    loops = _git(root, "config", "--get-all", f"branch.{branch}.{_KEY}").splitlines() \
        if branch else []
    if not loops:
        return []
    paths = open_core(Path(root)).paths
    found: dict[str, tuple[str, dict[str, str]]] = {}
    said = ("question-answer", "loop-setup")    # answered, or set on the loop's page (SR-716)
    for entry in [*log.read_kinds(paths, "events", said),
                  *log.kinds_of_other_checkouts(paths, said)]:
        pick = entry.payload.get("profile")
        if not isinstance(pick, Mapping) or entry.payload.get("non_answer"):
            continue
        held = pick.get("levels") or (      # an answer from before recipes names a profile alone
            {"preset": str(pick["name"])} if pick.get("name") in PROFILES else None)
        if isinstance(held, Mapping):
            loop = str(pick.get("loop"))
            found[loop] = max(found.get(loop, ("", {})), (str(entry.at), levels.trusted(held)),
                              key=lambda f: f[0])
    return [found.get(loop, ("", {}))[1] for loop in loops]
