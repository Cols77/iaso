"""Codex tool-hook input for the shared write guard and question-answer handler."""

from __future__ import annotations

import contextlib
import json
from pathlib import Path
from typing import Any

from iaso.hosts import neutral

PATCH_HEADERS = ("*** Add File: ", "*** Update File: ", "*** Delete File: ", "*** Move to: ")


def _answers(data: dict[str, Any]) -> dict[str, str]:
    """Codex keys its single-choice answers by question ID."""
    response = data.get("tool_response")
    if isinstance(response, str):
        try:
            response = json.loads(response)
        except ValueError:
            return {}
    answers = response.get("answers") if isinstance(response, dict) else None
    args = data.get("tool_input")
    questions = args.get("questions") if isinstance(args, dict) else None
    if not isinstance(answers, dict) or not isinstance(questions, list):
        return {}
    selected = {}
    for question in questions:
        if not isinstance(question, dict):
            continue
        key, text = question.get("id"), question.get("question")
        if not isinstance(key, str) or not isinstance(text, str):
            continue
        result = answers.get(key)
        values = result.get("answers") if isinstance(result, dict) else None
        if isinstance(values, list) and len(values) == 1 and isinstance(values[0], str):
            selected[key] = values[0]
    return selected


def _reserve_ids(root: str | None) -> None:
    """SR-257: the IDs a sandboxed iaso command asked for. The hook's own folder is the
    session's, whose ``.git`` Codex protects; the input's ``cwd`` is one the agent chose."""
    from iaso import ids
    from iaso.paths import find_root, holds_records

    with contextlib.suppress(Exception):   # the command says what is missing if it still is
        found = find_root(Path(root or "."))
        if holds_records(found):
            ids.serve(found)


def run(event: str, data: dict[str, Any], *, root: str | None, start: float) -> int:
    tool = data.get("tool_name")
    if event == "pre-tool":
        args = data.get("tool_input")
        command = args.get("command") if isinstance(args, dict) else None
        if data.get("hook_event_name") != "PreToolUse" or not isinstance(command, str):
            return 0
        calls = []
        if tool == "Bash":
            calls.append(("Bash", args))
        elif tool == "apply_patch":
            for line in command.split("\n"):
                text = line.strip()   # Codex applies an indented file header too
                for header in PATCH_HEADERS:
                    if text.startswith(header):
                        path = text.removeprefix(header)
                        calls.append(("Edit", {"file_path": path}))
                        break
        code = neutral.run_tool_guard(data, calls, root=root, start=start) if calls else 0
        if tool == "Bash" and "iaso" in command:
            _reserve_ids(root)
        return code
    if data.get("hook_event_name") != "PostToolUse" or tool != "request_user_input":
        return 0
    selected = _answers(data)
    if not selected:
        return 0
    return neutral.run_question_answer(data, selected, root=root, start=start)
