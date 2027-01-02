"""SubagentStop: a workflow agent does not finish with a stale link of its own work (SR-166).

``edit-check`` records, per agent and root, the stale links its notices named for that agent's
edits (``agent_roots.json``); links already stale before the turn are not recorded. Only those
links are re-checked here, so the hook fits the stop budget: the ones still stale and held by
no card block the stop once, named as the main session's hold names them (an agent that
edited nothing is never held); a second stop (``stop_hook_active``) lets it go with a stale
card per link. Never fails the stop.

It also notes which plan the agent read, for the plan gate (SR-725).
"""

from __future__ import annotations

import contextlib
from pathlib import Path
from typing import TextIO

from iaso.hosts.claude_code.hookio import HookContext, HookOutput, hook_budget, read_json, run_hook


def _recorded(ctx: HookContext) -> dict[Path, list[str]]:
    """The roots this agent edited in and the stale link ids edit-check named there."""
    recorded = read_json(ctx.session_dir / "agent_roots.json")
    recorded = recorded if isinstance(recorded, dict) else {}
    mine = recorded.get(str(ctx.data.get("agent_id") or "main"))
    if not isinstance(mine, dict):
        return {}    # it edited nothing
    return {Path(root): [str(i) for i in ids] for root, ids in mine.items()
            if isinstance(ids, list) and ids}


def _note_reader(ctx: HookContext) -> None:
    """A reviewer's transcript holds the path of the task iaso gave it: only then are the loops
    looked at, in every work copy, since a loop may stand in another one than the session."""
    transcript = Path(str(ctx.data.get("agent_transcript_path") or "-")).read_bytes()
    if b"plan-review" not in transcript:
        return
    from iaso.awareness.gitfiles import worktrees
    from iaso.study import plan_review
    from iaso.understand.cmd_intent import loops

    agent = str(ctx.data.get("agent_id") or "a subagent")
    for root in dict.fromkeys([ctx.root, *(tree.path for tree in worktrees(ctx.root))]):
        for path, _data in loops(root):
            plan_review.ended(path, agent, transcript)


def handle(ctx: HookContext) -> HookOutput | None:
    with contextlib.suppress(Exception):    # no transcript, or none that can be read
        _note_reader(ctx)
    try:
        recorded = _recorded(ctx)
        if not recorded:
            return None  # imports below cost the budget: an agent that edited nothing skips them
        from iaso import levels, stale

        levels.SESSION = ctx.session_id
        active = bool(ctx.data.get("stop_hook_active"))
        reasons: list[str] = []
        for root, ids in recorded.items():
            from iaso.api import open_core
            from iaso.hosts.claude_code.stop import question_released

            core = open_core(root)
            wanted = set(ids) - stale.asked_links(core, ctx.session_id)
            if not wanted:
                continue
            rows = stale.stale_rows(core, {i.split("#")[0] for i in wanted}, wanted)
            if not rows:
                continue
            lines = stale.hold_lines(rows, 1, 1)
            if active:
                question_released(core, ctx.session_id, rows, core.index(), 1)
            elif levels.stop("turn.links", "\n".join(lines), root, about="links"):
                reasons += lines
        if hints := levels.hints(ctx.root):     # for the main agent, with its next prompt
            from iaso.hosts.claude_code.stop import queue_notes

            queue_notes(ctx, hints)
        return HookOutput(block_reason="\n".join(reasons)) if reasons else None
    except Exception:  # noqa: BLE001 - an advisory lane never fails the stop
        return None


def main(*, stdin: TextIO | None = None, stdout: TextIO | None = None,
         root: Path | str | None = None, watchdog: bool = False,
         start: float | None = None) -> int:
    return run_hook("subagent-stop", handle, stdin=stdin, stdout=stdout, root=root,
                    budget_ms=hook_budget("stop"), json_output=True, watchdog=watchdog,
                    start=start)
