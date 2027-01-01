"""The host-neutral turn API (sp4 3.1, sp5 9): one ``handle_event`` for every host.

Every adapter (Claude Code, Codex, Hermes, the CLI-only fallback) turns its host's event
into a ``TurnEvent``, calls ``handle_event`` and renders the ``TurnOutput`` the way its host
can show it. This module delegates to the Claude Code handlers (the phase-0 delegation), so
every host gets the same records, deltas, cards and questions; only the rendering differs.

Self-recorded messages (R13 Q4): a prompt reaching ``handle_event`` from the CLI-only
fallback (``host == "cli"``, ``iaso turn start``) was recorded by the agent itself, not by a
host's prompt hook. Its prompt-log entry says ``via: turn``, so a confirmation resting on it
is labelled "self-recorded message" wherever it is shown.

Standard library only at import time: hooks start with minimal imports.
"""

from __future__ import annotations

import io
import json
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from iaso.contracts import TurnEvent, TurnOutput
from iaso.hosts.claude_code.ask_gate import STAND_IN_TOOL as STAND_IN_TOOL  # for the adapters
from iaso.hosts.claude_code.hookio import (
    Deadline,
    HookContext,
    HookOutput,
    Kept,
    find_hook_root,
    read_json,
    safe_session_id,
)
from iaso.hosts.claude_code.providers import LAZY
from iaso.paths import state_dir

HOSTS = ("claude-code", "codex", "hermes", "cli")
SELF_RECORDING_HOSTS = ("cli",)  # the fallback: the agent records the owner's message itself
HOOK_NAMES = {"session-start": "session-start", "prompt": "prompt", "edit": "post-edit",
              "stop": "stop"}
DISPLAYS = ("owner", "unseen", "status")  # does the owner see the stop's owner_lines?
BUDGET_KEYS = {"session-start": "session_start", "prompt": "prompt", "edit": "post_edit",
               "stop": "stop"}


def via(event: TurnEvent) -> str:
    """How the prompt reached iaso: ``hook`` (the host's prompt hook) or ``turn`` (the
    agent ran ``iaso turn start``: a self-recorded message, R13 Q4)."""
    return "turn" if event.host in SELF_RECORDING_HOSTS else "hook"


def hook_data(event: TurnEvent) -> dict[str, Any]:
    """The Claude Code shaped input the delegated handlers read."""
    data: dict[str, Any] = {"session_id": event.session_id, "cwd": str(event.root),
                            "hook_event_name": event.kind}
    if event.kind == "prompt":
        data["prompt"] = event.text or ""
    elif event.kind == "edit" and event.path:
        data["tool_input"] = {"file_path": event.path}
    elif event.kind == "session-start" and event.source:
        data["source"] = event.source
    elif event.kind == "stop":
        data["stop_hook_active"] = bool(event.stop_active)
    return data


def cases_workflow(host: str) -> str:
    """SR-385: the shipped workflow for debug cases, named only where the host can run it
    (Claude Code with iaso as its plugin); elsewhere the case text stays as it was."""
    from iaso.launcher import plugin_root

    return "iaso:debug-cases" if host == "claude-code" and plugin_root() else ""


def event_from_data(kind: str, data: Mapping[str, Any], root: Path, host: str,
                    fmt: str = "claude") -> TurnEvent:
    """A ``TurnEvent`` from a host's stdin JSON: Claude Code's shape (``claude``, which
    Codex shares) or the ``TurnEvent`` fields directly (``json``)."""
    if kind not in HOOK_NAMES:
        raise ValueError(f"unknown event '{kind}'")

    def text(*keys: str) -> str | None:
        for key in keys:
            value = data.get(key)
            if isinstance(value, str):
                return value
        return None

    path = text("path")
    tool_input = data.get("tool_input")
    if path is None and isinstance(tool_input, Mapping):
        raw = tool_input.get("file_path") or tool_input.get("notebook_path") \
            or tool_input.get("path")
        path = raw if isinstance(raw, str) else None
    stop_active = data.get("stop_active") if fmt == "json" else data.get("stop_hook_active")
    return TurnEvent(kind=kind, root=root,  # type: ignore[arg-type]
                     session_id=safe_session_id(text("session_id", "thread-id", "thread_id")),
                     host=host, text=text("text", "prompt"), path=path, source=text("source"),
                     stop_active=bool(stop_active))


def _budget_ms(root: Path, kind: str) -> float:
    from iaso.config import DEFAULT_HOOK_BUDGET_MS as defaults

    key = BUDGET_KEYS[kind]
    try:
        from iaso.config import load_config

        return float(load_config(root).hooks.budget_ms.get(key, defaults.get(key, 800)))
    except Exception:  # noqa: BLE001 - a broken config must not break the hook
        return float(defaults.get(key, 800))


def status_line(root: Path) -> str:
    """The one-line status card from ``.iaso/session/status.json`` (recomputes nothing)."""
    from iaso.hosts.claude_code.statusline import render

    return render(read_json(state_dir(root) / "session" / "status.json"))


def _lines(text: str) -> tuple[str, ...]:
    return tuple(line for line in text.splitlines() if line.strip())


def to_turn_output(event: TurnEvent, out: HookOutput | None) -> TurnOutput:
    """Map a delegated handler's ``HookOutput`` to the host-neutral ``TurnOutput``."""
    out = out or HookOutput()
    agent: tuple[str, ...] = ()
    owner: tuple[str, ...] = ()
    block: str | None = None
    if event.kind in ("session-start", "prompt"):
        agent = _lines(out.text)
        owner = _lines(out.system_message)
    elif event.kind == "stop":
        owner = _lines(out.system_message or out.text)
        if out.block_reason and not event.stop_active:
            block = out.block_reason  # at most once per turn; never while continuing
    status = status_line(event.root) if event.kind in ("session-start", "stop") else ""
    return TurnOutput(agent_context=agent, owner_lines=owner, block=block, status_line=status)


def _handler(kind: str, verify: Any, backend: Any, unjudged: Any
             ) -> Callable[[HookContext], HookOutput | None]:
    if kind == "session-start":
        from iaso.hosts.claude_code import session_start

        return lambda ctx: session_start.handle(ctx, verify=verify)
    if kind == "prompt":
        from iaso.hosts.claude_code import prompt

        return lambda ctx: prompt.handle(ctx, verify=verify, backend=backend)
    if kind == "edit":
        from iaso.hosts.claude_code import post_edit

        return post_edit.handle
    from iaso.hosts.claude_code import stop

    return lambda ctx: stop.handle(ctx, verify=verify, unjudged=unjudged)


def handle_event(event: TurnEvent, *, deadline: Deadline | None = None,
                 kept: Kept | None = None, verify: Any = LAZY, backend: Any = LAZY,
                 unjudged: Any = LAZY, display: str = "owner") -> TurnOutput:
    """The one turn API. ``deadline`` and ``kept`` come from the hook runner when the event
    arrives through ``iaso hook``/``iaso turn`` (budget, watchdog, kept lines); tests pass
    fakes for ``verify``, ``backend`` and ``unjudged``.

    ``display`` says whether the owner sees this stop event's ``owner_lines`` (DISPLAYS):
    ``owner`` (the host shows them), ``unseen`` (it cannot: no record of the stated set is
    marked shown, so a bare "ok" relays none) or ``status`` (a status refresh that never
    rewrites the stated set). The stated set's one writer (``stop.write_stated``) applies it."""
    if event.kind not in HOOK_NAMES:
        raise ValueError(f"unknown event '{event.kind}'")
    if display not in DISPLAYS:
        raise ValueError(f"unknown display '{display}'")
    root = Path(event.root)
    ctx = HookContext(name=HOOK_NAMES[event.kind], data=hook_data(event), root=root,
                      session_id=safe_session_id(event.session_id),
                      deadline=deadline or Deadline(_budget_ms(root, event.kind)),
                      extra={"via": via(event), "host": event.host, "display": display})
    if kept is not None:
        ctx.kept = kept
    from iaso import levels
    from iaso import log as iaso_log

    levels.HOST, levels.SESSION = event.host, ctx.session_id
    was_owner = iaso_log.OWNER_HOOK
    iaso_log.OWNER_HOOK = event.kind == "prompt"   # SR-537: the prompt hook writes the owner's word
    try:
        out = _handler(event.kind, verify, backend, unjudged)(ctx)
    finally:
        iaso_log.OWNER_HOOK = was_owner
    output = to_turn_output(event, out)
    if event.kind == "prompt":  # SR-296, SR-300, DEC-194: every host shows the landing
        try:
            from iaso import debug
            from iaso.boundary.landing import lines
            from iaso.present.delta import Line, emit

            # DEC-317, DEC-318: a self-fix ready to land; the defect this session hit is fixed
            rows = debug.all_cases(root)        # one read for every line below
            shown = emit(ctx, [Line(t, subject=f"landing:{k}", must=True,
                                    per_turn=k == "coordinator") for k, t in [
                                        *lines(root, cases_workflow(event.host),
                                               ctx.session_id, rows),
                                        *debug.lines(root, ctx.session_id, rows)]], "prompt")
            output = replace(output, agent_context=(*output.agent_context, *shown))
        except Exception:  # noqa: BLE001 - advisory
            pass
    if event.kind == "stop" and event.host in SELF_RECORDING_HOSTS:
        # `iaso turn end` has no next prompt hook: it gives the agent what the stop queued
        try:
            from iaso.hosts.claude_code.prompt import queued_for_agent

            notes = tuple(queued_for_agent(ctx))
        except Exception:  # noqa: BLE001 - an advisory lane never fails the stop
            notes = ()
        output = replace(output, agent_context=(*output.agent_context, *notes))
    return output


def as_json(output: TurnOutput, **extra: Any) -> str:
    """``TurnOutput`` as one JSON object (``--format json``), with what one host adds."""
    return json.dumps({"agent_context": list(output.agent_context),
                       "owner_lines": list(output.owner_lines), "block": output.block,
                       "status_line": output.status_line, **extra}, ensure_ascii=False)


@dataclass(frozen=True)
class _ToolDecision:
    output: dict[str, Any]

    def render(self) -> str:
        return json.dumps(self.output)


_PATCH_FILE = re.compile(r"\*\*\*\s*(?:(Add|Update|Delete|Move)\s+File|Move\s+to)\s*:\s*(.+)")


def patch_calls(text: str) -> list[tuple[str, dict[str, Any]]]:
    """Every file a multi-file patch (Codex ``apply_patch``, Hermes ``patch``) names, as the edit
    call the guard reads: an added file with its content, an updated one with its hunks."""
    calls: list[tuple[str, dict[str, Any]]] = []
    added: list[str] | None = None
    edit: dict[str, str] | None = None
    for line in text.split("\n"):
        found = _PATCH_FILE.match(line.strip())     # both hosts apply an indented header too
        if found:
            verb, names = found.group(1), found.group(2).strip()
            added = [] if verb == "Add" else None
            edit = None
            for name in re.split(r"\s*->\s*", names) if verb == "Move" else [names]:
                calls.append(("Edit", {"file_path": name}))
            if verb == "Add":
                calls[-1] = ("Write", {"file_path": names, "content": ""})
            elif verb == "Update":
                calls[-1] = ("MultiEdit", {"file_path": names, "edits": []})
        elif calls and added is not None and line.startswith("+"):
            added.append(line[1:] + "\n")
            calls[-1][1]["content"] = "".join(added)
        elif calls and "edits" in calls[-1][1]:
            if line.startswith("@@"):
                edit = None
            elif line[:1] in (" ", "-", "+"):
                if edit is None:
                    edit = {"old_string": "", "new_string": ""}
                    calls[-1][1]["edits"].append(edit)
                for key, sides in (("old_string", " -"), ("new_string", " +")):
                    if line[0] in sides:
                        edit[key] += line[1:] + "\n"
    return calls


def hook_place(data: dict[str, Any], root: str | None = None) -> tuple[Path, str]:
    """The adopted project a host's hook input is about, and its session."""
    return find_hook_root(data, root) or Path("."), safe_session_id(data.get("session_id"))


def guard_calls(root: Path, session: str, calls: Sequence[tuple[str, dict[str, Any]]],
                data: dict[str, Any], host: str) -> dict[str, Any]:
    """The guard's one answer to all the ``calls`` a host's tool call stands for: the first
    refusal, else the hints of every check that only warned (none skips a later call's check).
    Hints a refusal overtakes come with the next prompt: the session gets each only once."""
    from iaso import levels
    from iaso.hosts.claude_code import pretool

    levels.HOST = host
    said: list[str] = []
    for tool, args in calls:
        decision = pretool.decide(root, session, tool, args, data)
        shown = decision.get("hookSpecificOutput", {})
        if "permissionDecision" in shown:
            if said:
                from iaso.hosts.claude_code.stop import queue_notes

                queue_notes(HookContext(name="pre-tool", data=data, root=root,
                                        session_id=session, deadline=Deadline(0)), said)
            return decision
        if shown.get("additionalContext"):
            said.append(str(shown["additionalContext"]))
    return {"hookSpecificOutput": {"hookEventName": "PreToolUse",
                                   "additionalContext": "\n".join(said)}} if said else {}


def run_tool_guard(data: dict[str, Any], calls: Sequence[tuple[str, dict[str, Any]]], *,
                   root: str | None, start: float, host: str = "codex") -> int:
    from iaso.hosts.claude_code import hookio

    def guard(ctx: HookContext) -> _ToolDecision | None:
        answer = guard_calls(ctx.root, ctx.session_id, calls, ctx.data, host)
        return _ToolDecision(answer) if answer else None

    return hookio.run_hook("pre-tool", guard, stdin=io.StringIO(json.dumps(data)),
                           root=root, budget_ms=hookio.hook_budget("pre_tool"),
                           json_output=True, watchdog=True, start=start)


def run_stand_in_answer(data: dict[str, Any], *, root: str | None, start: float) -> int:
    """DEC-407: a headless run's scripted owner answered through ``STAND_IN_TOOL``;
    question_answer ignores it outside the stand-in session (SR-210)."""
    from iaso.hosts.claude_code import question_answer

    return question_answer.main(stdin=io.StringIO(json.dumps(data)), root=root,
                                watchdog=True, start=start)


def run_question_answer(data: dict[str, Any], selected: dict[str, str], *,
                        root: str | None, start: float) -> int:
    from iaso.hosts.claude_code import question_answer

    wire = {**data, "tool_name": "AskUserQuestion", "tool_response": {"answers_by_id": selected}}
    return question_answer.main(stdin=io.StringIO(json.dumps(wire)), root=root,
                                watchdog=True, start=start)
