"""What the prompt hook asks of the understanding layer (plan 3.2 item 6)."""

from __future__ import annotations

import contextlib
from typing import Any


def on_prompt(ctx: Any, core: Any, entry: Any) -> list[str]:
    """After the prompt is logged: ``read.on_prompt`` (returns the id of the read job it
    queued, or None), then ``clarify.on_prompt(after=<that id>)`` (its job ``needs`` the read
    job), then ``queue.retry_failed``. Returns agent-facing lines. Never raises: a failing
    understand layer never blocks the prompt."""
    lines: list[str] = []
    with contextlib.suppress(Exception):
        from iaso import levels

        levels.new_turn(ctx.root, getattr(ctx, "session_id", ""))
    try:
        from iaso import study

        if core is not None:    # SR-360 EX-2: a study whose records changed is marked
            study.out_of_date(ctx.root, core.index())
    except Exception:  # noqa: BLE001 - the prompt is never blocked
        pass
    try:
        from iaso import study

        study.unpressed(ctx.root)    # a choice the owner never pressed is an idea again
        # SR-294 EX-8: the ideas the owner accepted in the band, to write at their depth
        lines.extend(study.accepted_lines(ctx.root))
    except Exception:  # noqa: BLE001 - the prompt is never blocked
        pass
    waiting = ""        # the owner's typed command, until it is carried out
    try:
        from iaso.understand import clarify, queue, read, typed

        parsed = typed.parse(entry.get("text")) if isinstance(entry, dict) else None
        if parsed is not None and parsed.command in ("undo", "auto-approve", "evaluator"):
            waiting = str(entry["text"]).strip()
        lines.extend(typed.on_prompt(core, entry, getattr(ctx, "session_id", "")))
        if isinstance(entry, dict) and typed.unknown_spelling(entry.get("text")):
            return lines    # SR-490: a spelling iaso does not know is warned about, not read
        read_job = read.on_prompt(ctx, core, entry)
        waiting = ""
        lines.extend(clarify.on_prompt(ctx, core, entry, after=read_job))
        queue.retry_failed(core, getattr(ctx, "session_id", ""))
        queue.retry_elsewhere(core, getattr(ctx, "session_id", ""))
    except Exception as exc:  # noqa: BLE001 - the prompt is never blocked
        import traceback

        from iaso.hosts.claude_code.hookio import log_error
        from iaso.present import owner_text

        log_error(getattr(ctx, "root", None), "prompt", traceback.format_exc())
        if waiting:
            lines.append(owner_text.TYPED_NOT_DONE.format(words=waiting, why=exc))
    return lines
