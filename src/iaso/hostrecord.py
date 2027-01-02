"""SR-745: the coding agent's own record of the conversation, asked whether the owner said it.

The hooks write a receipt for what they saw the owner answer or type (``ownerstore``), but an
agent's program can start a hook itself with an answer it made up. Claude Code and Codex keep their
own record of each conversation. Each receipt names the event the hook was given (its session, the
call, a digest of the words; never the words); a minute later the session's worker looks for that
event in the host's record and keeps ``found`` or ``not found`` beside the receipts, so a yes does
not die with the host's record. The merge and push checks go by that, and look themselves only
where nothing was kept.

shortcut: a program running as the owner can write the host's record as well; upgrade with a yes
given outside its reach."""

from __future__ import annotations

import contextlib
import glob
import json
import os
import re
import time
from collections.abc import Iterator, Mapping, Sequence
from datetime import datetime
from pathlib import Path
from typing import Any

from iaso.paths import IasoPaths

FOUND, MISSING, NO_RECORD = "found", "not found", "no record"
# the host's record holds these words too (so no line an agent only added), but says a program sent
# them (``claude -p``, a prompt an agent scheduled), or has no mark iaso knows of who sent them
PROGRAM, UNMARKED = "sent by a program", "found, sender not marked"
# no host has a record of the conversation at all, though each that ran here keeps them
UNKNOWN = "no such conversation"
# the host may still be writing what it would be held for: the worker and the merge look again
PENDING = "not there yet"
STAND_IN = "stand-in"       # in the owner's store of a scratch repository: a scripted owner speaks
CLAUDE, CODEX = "Claude Code", "Codex"
HOLDS = (CLAUDE,)           # a host's real click was seen to be in its record; Codex only hints
FOLDER = "events"
SETTLES_S = 60.0            # the host writes the answer some seconds after the hook ran
NEAR_S = 900.0              # a message is in the record this close to when the hook saw it
FORGET_S = 86400.0          # the worker looks at one this long; the merge check always does

EVENT: dict[str, Any] | None = None     # what the running owner hook was given


def _digest(value: Any) -> str:
    from iaso.understand import files

    return files.digest_of(value)


def _click(questions: Any, answers: Any) -> str:
    """What was shown and picked, by the words of each answered question."""
    rows = []
    for q in questions if isinstance(questions, list) else []:
        if isinstance(q, Mapping) and isinstance(answers, Mapping) \
                and isinstance(q.get("question"), str):
            said = answers.get(q.get("question"), answers.get(str(q.get("id"))))
            if isinstance(said, str) and said:
                rows.append([q.get("question"), said, [
                    [o.get("label"), o.get("description") or "", o.get("preview") or ""]
                    for o in q.get("options") or [] if isinstance(o, Mapping)]])
    return _digest(rows) if rows else ""


def _words(text: str) -> str:
    return _digest(" ".join(text.split()))


def event_of(data: Mapping[str, Any]) -> dict[str, Any]:
    """What a hook was given, as it can be looked for. In a form iaso does not know it says
    nothing, which no record holds: an entry that rests on it never passes unlooked for."""
    from iaso.hosts.claude_code.ask_gate import STAND_IN_TOOL

    session, asked = str(data.get("session_id") or ""), data.get("tool_input")
    if Path(session).name != session:
        session = ""        # no session at all
    # v: an event from before a conversation nobody recorded was held has none, and is as it was
    event = {"session": session, "at": time.time(), "v": 2}
    if data.get("tool_name") == STAND_IN_TOOL:      # a headless run's scripted owner
        event["by"] = PROGRAM
    if isinstance(data.get("prompt"), str):
        return {**event, "said": _words(data["prompt"])}
    if isinstance(asked, Mapping) and isinstance(asked.get("questions"), list):
        from iaso.hosts.claude_code.question_answer import _answered

        response = _answered(data.get("tool_response")) or {}
        said = _click(asked["questions"],
                      response.get("answers_by_id") or response.get("answers"))
        call = data.get("tool_use_id") or data.get("tool_call_id") or ""
        return {**event, "call": str(call), "said": said}
    return {**event, "said": ""}


@contextlib.contextmanager
def heard(event: dict[str, Any] | None) -> Iterator[None]:
    """What is logged inside rests on ``event``."""
    global EVENT
    before, EVENT = EVENT, event
    try:
        yield
    finally:
        EVENT = before


def _folder(root: Path | str) -> Path | None:
    store = IasoPaths(Path(root)).owner_store()
    return None if store is None else store / FOLDER


def keep(root: Path | str) -> str:
    """The name the receipts of the event under way carry, and the event on disk for the worker."""
    from iaso.understand.files import write_json_atomic

    folder = _folder(root)
    if EVENT is None or folder is None:
        return ""
    name = _digest([EVENT["session"], EVENT.get("call"), EVENT["said"], EVENT["at"]])
    path = folder / (name.replace(":", "-") + ".json")
    if not path.exists():
        write_json_atomic(path, dict(EVENT))
    return path.stem


# ---- the hosts' records ----------------------------------------------------------------------

def _lines(paths: Sequence[str], *parts: str) -> Iterator[dict[str, Any]]:
    """The entries of the files whose text holds one of ``parts``."""
    wanted = [p.encode() for p in parts]
    for path in paths:
        with contextlib.suppress(OSError), open(path, "rb") as lines:
            for line in lines:
                if any(w in line for w in wanted):
                    with contextlib.suppress(ValueError):
                        entry = json.loads(line)
                        if isinstance(entry, dict):
                            yield entry


def _claude_files(session: str) -> list[str]:
    """Claude Code's records of the conversations ``session`` matches. Its usual folder counts
    too where a variable names another: an agent can set one for the check alone."""
    homes = {os.environ.get("CLAUDE_CONFIG_DIR") or "", os.path.expanduser("~/.claude")} - {""}
    return [path for home in sorted(homes) for path in glob.glob(
        os.path.join(glob.escape(home), "projects", "*", session + ".jsonl"))]


def _codex_files(session: str) -> list[str]:
    homes = {os.environ.get("CODEX_HOME") or "", os.path.expanduser("~/.codex")} - {""}
    return [path for home in sorted(homes) for path in glob.glob(
        os.path.join(glob.escape(home), "sessions", "*", "*", "*", f"*-{session}.jsonl"))]


def _would_show(at: float) -> bool:
    """Whether a real conversation of that time would be in a host's record here. Not where no host
    keeps any, where one wrote none since (saving may be off), or where its clean-up may have
    passed ``at``: none is as old and it is over a day ago. Nor where Hermes runs iaso, whose
    record iaso cannot read; only Hermes's own settings say so, never the project or a variable."""
    from iaso.hosts.hermes.install import enabled_in_profile

    hosts = []
    for files in (_claude_files("*"), _codex_files("*")):
        times = []
        for path in files:
            with contextlib.suppress(OSError):
                times.append(os.path.getmtime(path))
        if times:
            hosts.append(max(times) >= at - NEAR_S
                         and (min(times) < at or time.time() - at < FORGET_S))
    return bool(hosts) and all(hosts) and not enabled_in_profile(Path.home() / ".hermes")


def _near(event: Mapping[str, Any], entry: Mapping[str, Any]) -> bool:
    try:
        at = datetime.fromisoformat(str(entry.get("timestamp")).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return False
    return abs(at - float(event["at"])) <= NEAR_S


def _texts(value: Any) -> Iterator[str]:
    """The texts of a message's content."""
    if isinstance(value, str):
        yield value
    for part in value if isinstance(value, list) else []:
        if isinstance(part, Mapping) and isinstance(part.get("text"), str):
            yield part["text"]


def _typed_in_claude(entry: Mapping[str, Any]) -> Iterator[str]:
    message, held = entry.get("message"), entry.get("attachment")
    said = [*_texts(message.get("content") if isinstance(message, Mapping)
                    and entry.get("type") == "user" else None),
            *_texts(held.get("prompt") if isinstance(held, Mapping) else None)]
    for text in said:
        yield text
        command = re.search(r"<command-name>(.*?)</command-name>.*?<command-args>(.*?)"
                            r"</command-args>", text, re.S)
        if command:
            yield f"{command[1]} {command[2]}"
            # a plugin's command is kept under its full name: /x typed, /plugin:x recorded
            yield f"/{command[1].rpartition(':')[2]} {command[2]}"


def _kind(entry: Mapping[str, Any]) -> Any:
    held = entry.get("attachment")
    origin = (held if isinstance(held, Mapping) else entry).get("origin")
    return origin.get("kind") if isinstance(origin, Mapping) else None


def _sender(entry: Mapping[str, Any]) -> str:
    """Who sent a message, by Claude Code's own marks. ``UNMARKED`` for a mark iaso doesn't know
    and for none, as an older or newer Claude Code may leave: that takes nothing from the owner."""
    kind, source = _kind(entry), entry.get("promptSource")
    if kind == "human":     # also in a session a program hosts: the owner's phone may be behind
        return UNMARKED if _headless(entry) else FOUND      # it, and a script can set the mark
    if source == "sdk" or entry.get("turnOrigin") == "sdk" or entry.get("entrypoint") == "sdk-cli":
        return PROGRAM      # as every ``claude -p`` in the owner's record, and no typed message
    if kind in ("peer", "task-notification", "auto-continuation", "coordinator") \
            or source == "system" and entry.get("turnOrigin") == "scheduled":
        return PROGRAM
    return UNMARKED


def _headless(entry: Mapping[str, Any]) -> bool:
    """A session a program hosts: ``claude -p``, or one that uses the SDK."""
    return str(entry.get("entrypoint") or "").startswith("sdk")


def _in_claude(event: Mapping[str, Any]) -> str | None:
    paths = _claude_files(glob.escape(event["session"]))
    if not paths:
        return None
    if "call" not in event:
        seen = {_sender(entry) for entry in _lines(paths, '"type":"user"', '"prompt"')
                if _near(event, entry)
                and any(_words(text) == event["said"] for text in _typed_in_claude(entry))}
        return next((s for s in (FOUND, PROGRAM, UNMARKED) if s in seen), MISSING)
    asked: Any = None
    for entry in _lines(paths, event["call"]) if event["call"] else ():
        message = entry.get("message")
        for part in message.get("content") or [] if isinstance(message, Mapping) else []:
            if not isinstance(part, Mapping):
                continue
            if part.get("type") == "tool_use" and part.get("id") == event["call"]:
                asked = (part.get("input") or {}).get("questions")
            elif part.get("type") == "tool_result" and part.get("tool_use_id") == event["call"]:
                result = entry.get("toolUseResult")
                if isinstance(result, Mapping) \
                        and _click(asked, result.get("answers")) == event["said"] != "":
                    if not _headless(entry):
                        return FOUND
                    # a click has no mark of its own: does a person type in this conversation?
                    return UNMARKED if any(_kind(e) == "human" for e in _lines(
                        paths, '"human"')) else PROGRAM
    return MISSING


def _in_codex(event: Mapping[str, Any]) -> str | None:
    paths = _codex_files(glob.escape(event["session"]))
    if not paths:
        return None
    found = PROGRAM if any((entry.get("payload") or {}).get("source") == "exec" for entry in _lines(
        paths, '"session_meta"') if entry.get("type") == "session_meta") else FOUND
    if "call" not in event:
        return found if any(_words(text) == event["said"]
                            for entry in _lines(paths, '"role":"user"') if _near(event, entry)
                            for text in _texts((entry.get("payload") or {}).get("content"))) \
            else MISSING
    asked: Any = None
    for entry in _lines(paths, event["call"]) if event["call"] else ():
        part = entry.get("payload") or {}
        if part.get("call_id") != event["call"]:
            continue
        with contextlib.suppress(ValueError, TypeError, AttributeError):
            if part.get("type") == "function_call" and part.get("name") == "request_user_input":
                asked = json.loads(part["arguments"]).get("questions")
            elif part.get("type") == "function_call_output":
                answers = json.loads(part["output"])["answers"]
                if _click(asked, {k: v["answers"][0] for k, v in answers.items()
                                  if v.get("answers")}) == event["said"] != "":
                    return found
    return MISSING


def _look(event: Mapping[str, Any], store: Path | None = None) -> tuple[str, str]:
    """(one of the states above, the host whose record was read, or the name of a conversation that
    is ``UNKNOWN``). ``store``: the owner's, whose
    repository may be a scratch one with a scripted owner (``stand_in``)."""
    state, host = (PROGRAM, CLAUDE) if event.get("by") == PROGRAM else (NO_RECORD, "")
    if event.get("session") and state != PROGRAM:
        for name, read in ((CLAUDE, _in_claude), (CODEX, _in_codex)):
            got = read(event)
            if got is not None:
                state, host = got, name
                break
    if state == NO_RECORD and event.get("v") and _would_show(float(event["at"])):
        # the name as the line at the merge can show it
        name = re.sub(r"[^\w.-]", "?", str(event.get("session") or ""))[:80]
        state, host = UNKNOWN, name or "none"
    if state in (PROGRAM, UNKNOWN) and store is not None and (store / STAND_IN).exists():
        return FOUND, host
    return state, host


def stand_in(root: Path | str) -> None:
    """Say that a scripted owner speaks in this repository: for the scratch ones iaso's evaluation
    and the benchmarks make. The mark lies in the owner's store: a variable, any agent can set."""
    store = IasoPaths(Path(root)).owner_store()
    if store is not None:
        store.mkdir(parents=True, exist_ok=True)
        (store / STAND_IN).touch()


def _settle(path: Path) -> tuple[str, str]:
    """What the host's record says of the event in ``path``: as kept, else as it is now. Only the
    outcome stays once it is found. While the host may still be writing it, ``PENDING`` where its
    record would be held for the lack of it, else ""."""
    from iaso.understand.files import read_json, write_json_atomic

    event = read_json(path)
    if not isinstance(event, dict):
        return "", ""
    if event.get("seen") in (FOUND, PROGRAM, UNMARKED):
        return str(event["seen"]), str(event.get("host") or "")
    state, host = _look(event, path.parent.parent)
    if state == FOUND:
        kept: dict[str, Any] = {"seen": FOUND}
    elif state in (PROGRAM, UNMARKED):
        kept = {"seen": state, "host": host}
    elif time.time() - float(event.get("at") or 0) < SETTLES_S:
        return (PENDING, host) if held(state, host) else ("", "")
    elif state == NO_RECORD and event.get("seen"):     # looked for while there was one
        return str(event["seen"]), str(event.get("host") or "")
    else:
        kept = {**event, **({"seen": state, "host": host} if state != NO_RECORD else {})}
    if kept != event:
        with contextlib.suppress(OSError):
            write_json_atomic(path, kept)
    return state, host


def look_all(root: Path | str) -> None:
    """The worker: each event old enough to be in the host's record and not found in it yet."""
    from iaso import messagelog

    folder = _folder(root)
    for path in sorted(folder.glob("*.json")) if folder is not None else ():
        with contextlib.suppress(OSError):
            if SETTLES_S <= time.time() - path.stat().st_mtime < FORGET_S \
                    and _settle(path)[0] == PROGRAM:
                messagelog.by_program(root, path.stem)


def _said(root: Path | str, name: str) -> tuple[str, str]:
    """The same as ``_settle`` for the event ``name``; ("", "") where none is kept."""
    folder = _folder(root)
    path = folder / f"{name}.json" if folder is not None and name else None
    return _settle(path) if path is not None and path.is_file() else ("", "")


def held(state: str, host: str) -> bool:
    """The merge waits: a host that is known to keep the owner's clicks has not this one, or not
    yet, one says itself that a program sent it, or none knows the conversation."""
    return state in (PROGRAM, UNKNOWN, PENDING) or state == MISSING and host in HOLDS


def doubt(root: Path | str, entry: Mapping[str, Any]) -> tuple[str, str]:
    """(any state but ``FOUND``, the host) for an entry of the owner's, or one of the judge's
    on their words, whose event or that of an answer or message it rests on this machine kept and
    the host's record does not hold; else ("", ""). One from before events were kept names none,
    and is as it was. A message logged more than once needs one of its events."""
    from iaso import messagelog, ownerstore

    payload = entry.get("payload")
    payload = payload if isinstance(payload, Mapping) else {}
    cited = payload.get("answer")
    rests = [payload.get("prompt_digest"), *(d for k in ("answers", "trail")
             if isinstance(payload.get(k), list) for d in payload[k])]
    digests = list(dict.fromkeys(d for d in rests if isinstance(d, str) and d))
    found = ("", "")
    for one in (entry, cited if isinstance(cited, Mapping) else {},
                *({"digest": d} for d in digests)):
        receipt = ownerstore._file(root, one) if one.get("digest") else None
        names = []
        with contextlib.suppress(OSError):
            names = [receipt.read_text("utf-8").strip()] if receipt and receipt.is_file() else \
                messagelog.events(root, str(one.get("digest") or ""))
        seen = [s for s in (_said(root, n) for n in names) if s[0]]
        if seen and all(s[0] != FOUND for s in seen):
            worst = next((s for state in (PROGRAM, UNKNOWN, MISSING, PENDING) for s in seen
                          if s[0] == state), None)
            if worst is not None and held(*worst):
                return worst
            if found[0] != MISSING:
                found = worst or seen[0]
    return found
