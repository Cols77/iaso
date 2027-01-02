"""Codex tool-hook input for the shared write guard and question-answer handler."""

from __future__ import annotations

import contextlib
import json
from pathlib import Path
from typing import Any

from iaso.hosts import neutral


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


def _help(root: str | None, session: Any) -> None:
    """The session's worker makes the few writes in git's folder the coming iaso command asks
    for (``gitfolder``): Codex keeps that folder read-only for the command, not for a hook the
    owner trusted. The hook's own folder is the session's, whose ``.git`` Codex protects; the
    input's ``cwd`` is one the agent chose."""
    from iaso import background, gitfolder
    from iaso.hosts.claude_code.hookio import safe_session_id
    from iaso.paths import find_root, holds_records

    with contextlib.suppress(Exception):   # the command says what is missing if it still is
        found = find_root(Path(root or "."))
        if holds_records(found):
            gitfolder.turn_on(found)
            background.ensure_worker(found, safe_session_id(session))


def run(event: str, data: dict[str, Any], *, root: str | None, start: float) -> int:
    tool = data.get("tool_name")
    if event == "pre-tool":
        args = data.get("tool_input")
        command = args.get("command") if isinstance(args, dict) else None
        if data.get("hook_event_name") != "PreToolUse" or not isinstance(command, str):
            return 0
        calls: list[tuple[str, dict[str, Any]]] = []
        if tool == "Bash":
            calls.append(("Bash", args))
        elif tool == "apply_patch":
            calls = neutral.patch_calls(command)
        code = neutral.run_tool_guard(data, calls, root=root, start=start) if calls else 0
        if tool == "Bash" and "iaso" in command:
            _help(root, data.get("session_id"))
        return code
    if data.get("hook_event_name") != "PostToolUse":
        return 0
    if tool == neutral.STAND_IN_TOOL:
        return neutral.run_stand_in_answer(data, root=root, start=start)
    if tool != "request_user_input":
        return 0
    selected = _answers(data)
    if not selected:
        return 0
    return neutral.run_question_answer(data, selected, root=root, start=start)
