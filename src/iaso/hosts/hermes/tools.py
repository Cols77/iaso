"""Hermes tool-call input for the shared write guard (``iaso hook pre-tool --host hermes``)."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

from iaso.hosts import neutral

CUT = "guard.timeout"


def pre_tool(data: dict[str, Any], root: str | None = None) -> int:
    """The guard's answer on stdout. Always 0: a failing guard never blocks the agent."""
    try:
        args = data.get("tool_input")
        args = args if isinstance(args, dict) else {}
        patch = args.get("patch")
        calls = [(str(data.get("tool_name") or ""), args)]
        if isinstance(patch, str) and patch:    # its files are named in the patch alone
            calls = [*([] if args.get("file_path") is None else calls),
                     *neutral.patch_calls(patch)]
        found, session = neutral.hook_place(data, root)
        answer = neutral.guard_calls(found, session, calls, data, "hermes")
        if answer:
            sys.stdout.write(json.dumps(answer, ensure_ascii=False) + "\n")
    except Exception:  # noqa: BLE001 - the guard never blocks on its own failure
        pass
    return 0


def cut_level(root: Path, session: str, cut: Any) -> str:
    """How hard a check that ran out of time bites. The plugin acts on it alone, since iaso does
    not answer then: it learns the level with each prompt, and tells the ``cut`` checks since."""
    from iaso import levels

    levels.HOST, levels.SESSION = "hermes", session
    for line in cut if isinstance(cut, list) else []:
        levels.stop(CUT, str(line), root)
    levels.forget()     # the plugin said it at the step itself
    return levels.level(CUT, root)
