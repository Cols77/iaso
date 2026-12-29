"""The one question a loop opens with: how strictly iaso checks it. The owner's pick is a preset
of ``levels`` for that loop: the answer hook sets it (``answered``), never the agent. Because the
owner picked it, it also reaches the merge of the loop's branch (``confirmed``): git keeps which
loop a branch belongs to in the branch's own settings, and the pick is read from the logged
answer, not from a file the agent can write."""

from __future__ import annotations

import os
import subprocess
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from iaso import levels
from iaso.understand import files

PROFILES = {
    "trial": ("Hints only", "Nothing stops and iaso asks you nothing, while the agent works and "
              "when this work merges: each check becomes a short hint and the agent decides. "
              "Entries in your name stay protected."),
    "landing": ("Stop only at the merge", "The agent works on hints alone and iaso asks you "
                "nothing. The merge still stops on failing tests, missing proof or requirements "
                "nobody approved."),
    "full": ("Every check stops", "Edits, each step and the merge stop until their checks pass, "
             "and iaso's judge asks you what it doubts. The strictest and the slowest."),
}
RECOMMENDED = " (Recommended)"
_KEY = "iasoloop"       # git config branch.<name>.iasoloop: the loop's digest


def attended() -> bool:
    """Someone may be there to answer. Claude Code says so; Codex and Hermes don't, so there the
    question is printed and a run with nobody goes on without an answer."""
    from iaso.hosts.claude_code.ask_gate import STAND_IN_ENV
    from iaso.understand.cmd_intent import codex_thread

    return "1" in (os.environ.get("CLAUDE_CODE_SESSION_ATTENDED"), os.environ.get(STAND_IN_ENV)) \
        or bool(codex_thread() or os.environ.get("HERMES_SESSION_ID"))


def ask(path: Path, goal: str, recommend: str = "", why: str = "") -> dict[str, Any] | None:
    """The question for the question tool about the loop kept in ``path``, or None when it was
    asked before."""
    data = files.read_json(path)
    if data.get("profile"):
        return None
    machine = levels.machine_preset()
    if recommend not in PROFILES:
        recommend, why = machine if machine in PROFILES else "full", ""
    why = why.strip() or ("this machine is set to it" if recommend == machine
                          else "nothing else is set on this machine")
    goal = " ".join(goal.split())
    goal = goal if len(goal) <= 90 else goal[:89] + "…"
    text = f'How strictly should iaso check this work: "{goal}"?'
    options = []
    for name in sorted(PROFILES, key=lambda n: n != recommend):     # the recommended one first
        label, does = PROFILES[name]
        options.append({"label": label + RECOMMENDED, "description":
                        f"{does} Recommended: {why.rstrip('.')}."} if name == recommend
                       else {"label": label, "description": does})
    files.write_json_atomic(path, {**data, "profile": {"asked": text, "recommended": recommend}})
    return {"questions": [{"question": text, "header": "Checks", "multiSelect": False,
                           "options": options}]}


def answered(core: Any, session: str, entries: Sequence[dict[str, Any]],
             lines: list[str]) -> None:
    """The answer hook's: a pick gives the loop that asked its levels and marks the answer, so
    the log says which loop it is about."""
    from iaso import log
    from iaso.understand import cmd_intent

    roots = [Path(core.root), *log.sibling_roots(core.paths)]
    for entry in entries:
        if not str(entry.get("question") or "").startswith("How strictly should iaso check"):
            continue
        found = [(r, p, d) for r in roots for p, d in cmd_intent.loops(r, session)
                 if not d.get("handed_to")
                 and (d.get("profile") or {}).get("asked") == entry["question"]]
        if not found:
            continue
        root, path, data = found[-1]
        picked = str(entry.get("answer") or "").removesuffix(RECOMMENDED)
        name = next((n for n, (label, _) in PROFILES.items() if label == picked), "")
        if not name:
            lines.append("iaso: no level of checks was picked, so this machine's settings hold "
                         "for the loop. Tell the owner, and go on")
            continue
        entry["profile"] = {"name": name, "loop": data["digest"]}
        models = (data.get("levels") or {}).get("models")
        cmd_intent.save(path, {**data, "levels": {
            "preset": name, **({"models": models} if models else {})}})
        bind(root, data["digest"])
        levels.LOOP_SESSION = session
        levels.free_stage(root)
        lines.append(f"iaso: this loop runs with: {PROFILES[name][0]}. "
                     + (levels.notice(root).removeprefix("iaso: ") or "Checks stop as they say"))


def _git(root: Path | str, *args: str) -> str:
    try:
        return subprocess.run(["git", *args], cwd=root, capture_output=True, text=True,
                              encoding="utf-8", timeout=10).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def bind(root: Path | str, digest: str) -> None:
    """The branch of this work copy is the loop's: its merge follows the owner's pick. A loop
    still in main's checkout has no branch yet; the takeover into a work copy binds it."""
    branch = _git(root, "symbolic-ref", "--short", "-q", "HEAD")
    if branch and (Path(root) / ".git").is_file():
        _git(root, "config", f"branch.{branch}.{_KEY}", digest)


def confirmed(root: Path | str, branch: str = "") -> str:
    """The profile the owner picked for the loop of ``branch`` (default: the one checked out),
    "" without one: a batch of several loops, or a branch made by hand."""
    from iaso import log
    from iaso.api import open_core

    branch = (branch or _git(root, "symbolic-ref", "--short", "-q", "HEAD")).removeprefix(
        "refs/heads/")
    digest = _git(root, "config", "--get", f"branch.{branch}.{_KEY}") if branch else ""
    if not digest:
        return ""
    paths = open_core(Path(root)).paths
    picks: list[tuple[str, str]] = []
    for entry in [*log.read_kinds(paths, "events", ("question-answer",)),
                  *log.kinds_of_other_checkouts(paths, ("question-answer",))]:
        pick = entry.payload.get("profile")
        if isinstance(pick, Mapping) and pick.get("loop") == digest \
                and pick.get("name") in PROFILES and not entry.payload.get("non_answer"):
            picks.append((str(entry.at), str(pick["name"])))
    return max(picks)[1] if picks else ""
