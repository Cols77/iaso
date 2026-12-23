"""INT-182: the ledger of draft ideas, one file for every session and work copy of this machine.

``<git common dir>/iaso-ideas.json`` is a list of ideas, beside the landing queue: git never
sees it. An idea is the owner's only when the message hook saved it from their typed
``/iaso idea <words>`` (``typed``); no command marks one as theirs. A file that cannot be read
is named and never written over."""

from __future__ import annotations

import argparse
import contextlib
import json
import sys
from collections.abc import Iterator, Mapping
from datetime import UTC, datetime
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any

from iaso.heavy import common_dir

FILE = "iaso-ideas.json"
PRIORITIES = ("now", "next", "later", "none")   # the order the list shows them in
# shortcut: first guesses, to be tuned on the ideas gathered after the landing
NEAR = 0.6


class Unreadable(ValueError):
    """The ledger file exists and holds no list of ideas."""


def path(root: Path | str) -> Path:
    return common_dir(Path(root)) / FILE


def _now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _read(file: Path) -> list[dict[str, Any]]:
    try:
        rows = json.loads(file.read_text("utf-8"))
    except FileNotFoundError:
        return []
    except (OSError, ValueError) as exc:
        raise Unreadable(f"the ledger {file} cannot be read ({exc}); it is left as it is") from exc
    if not isinstance(rows, list) or not all(isinstance(r, dict) and r.get("id") for r in rows):
        raise Unreadable(f"the ledger {file} holds no list of ideas; it is left as it is")
    return rows


def load(root: Path | str) -> list[dict[str, Any]]:
    """Every idea, open or not, oldest first. ``Unreadable`` when the file is damaged."""
    return _read(path(root))


@contextlib.contextmanager
def change(root: Path | str) -> Iterator[list[dict[str, Any]]]:
    """The ideas, to change in place by one writer at a time; saved whole, and only when the
    block ends without an error."""
    from iaso.debug import _locked, _save

    file = path(root)
    with _locked(file):
        rows = _read(file)
        yield rows
        _save(file, rows)   # type: ignore[arg-type]


def _flat(text: str) -> str:
    return " ".join(text.lower().split())


def likeness(a: str, b: str) -> float:
    """From 0 to 1, how close two ideas' words are; the same whichever comes first."""
    first, second = sorted((_flat(a), _flat(b)))
    match = SequenceMatcher(None, first, second, autojunk=False)
    return match.ratio() if match.quick_ratio() >= NEAR else 0.0


def nearest(rows: list[dict[str, Any]], text: str) -> dict[str, Any] | None:
    """The idea whose words are the closest to ``text``, when they are close."""
    scored = [(likeness(str(r["text"]), text), n) for n, r in enumerate(rows)]
    best = max(scored, default=(0.0, 0))
    return rows[best[1]] if best[0] >= NEAR else None


def new(rows: list[dict[str, Any]], text: str, *, by: str = "agent", why: str = "",
        loop: str = "", said: Mapping[str, Any] | None = None, priority: str = "none",
        reason: str = "") -> dict[str, Any]:
    """Add one idea to ``rows`` and return it."""
    number = max((int(str(r["id"]).removeprefix("I-")) for r in rows), default=0) + 1
    at = _now()
    row = {"id": f"I-{number}", "text": text, "by": by, "why": why, "loop": loop, "at": at,
           "touched": at, "priority": priority, "reason": reason,
           "rated_by": by if priority != "none" else "", "links": [], "research": None,
           "state": "open", **({"said": dict(said)} if said else {})}
    rows.append(row)
    return row


def add(root: Path | str, text: str, *, by: str = "agent", why: str = "", loop: str = "",
        said: Mapping[str, Any] | None = None, priority: str = "none",
        reason: str = "") -> dict[str, Any]:
    """Save one idea. The same owner message seen twice (a hook run again) stays one idea."""
    with change(root) as rows:
        if said:
            key = [said.get(k) for k in ("digest", "session", "at")]
            for row in rows:
                if [(row.get("said") or {}).get(k) for k in ("digest", "session", "at")] == key:
                    return row
        return new(rows, text, by=by, why=why, loop=loop, said=said, priority=priority,
                   reason=reason)


def near_line(row: Mapping[str, Any] | None) -> str:
    """Which idea a new one is close to, with the reason that one was closed; "" for none."""
    if row is None:
        return ""
    closed = row.get("closed") or {}
    state = f"closed: {closed.get('reason')}" if row["state"] == "closed" else str(row["state"])
    return f"iaso: close to {row['id']} ({state}): {row['text']}"


# --------------------------------------------------------------------- the owner's typed words


def words_of(text: Any) -> str | None:
    """The idea a message typed as ``/iaso idea <words>`` holds, else None."""
    from iaso.understand import typed

    parsed = typed.parse(text)
    return parsed.words if parsed is not None and parsed.command == "idea" else None


def in_passing(entry: Mapping[str, Any]) -> bool:
    """Whether a logged message only saved an idea: no request, so no loop reads it. The words
    a session was started on (``said_at``) are its loop's opening words."""
    return "said_at" not in entry and words_of(entry.get("text")) is not None


def typed(root: Path | str, entry: Mapping[str, Any]) -> list[str]:
    """The message hook, on a logged ``/iaso idea <words>``: save the words as the owner's.
    Never raises: a ledger that cannot be written is said."""
    words = words_of(entry.get("text"))
    if words is None:
        return []
    if entry.get("via") != "hook":
        return ["iaso: idea not saved: this message was recorded by the agent, not by the tool's "
                "own hook, so iaso cannot tell the owner typed it"]
    try:
        near = nearest(load(root), words)
        _keep_in_main(root, entry)
        row = add(root, words, by="owner", said=entry)
    except (OSError, ValueError) as exc:
        return [f"iaso: idea not saved: {exc}"]
    said = f"iaso: saved as the owner's idea {row['id']}; it starts nothing: say so and go on"
    return [said, *filter(None, [near_line(near if near != row else None)])]


def _keep_in_main(root: Path | str, entry: Mapping[str, Any]) -> None:
    """The message also goes to main's log: the idea outlives the work copy it was typed in."""
    from iaso.hosts.claude_code.prompt import _append_jsonl
    from iaso.paths import state_dir
    from iaso.workcopy import main_root

    main = main_root(Path(root))
    if main.resolve() != Path(root).resolve():
        _append_jsonl(state_dir(main) / "session" / "prompts.jsonl", entry)


# ------------------------------------------------------------------------------ the commands


def lines(rows: list[dict[str, Any]], closed: bool = False) -> list[str]:
    """The open ideas by priority, the oldest first within one, then the started ones; or the
    closed ones with their reason."""
    if closed:
        return [f"{r['id']}  {r['text']}\n      closed {r['closed']['at'][:10]}: "
                f"{r['closed']['reason']}" for r in rows if r["state"] == "closed"]
    out = []
    for r in ordered(rows):
        rated = f"{r['priority']} ({r['reason']}; {r['rated_by']})" if r["rated_by"] else "none yet"
        came = f", from {r['loop']}" if r["loop"] else ""
        why = f": {r['why']}" if r["why"] else ""
        out.append(f"{r['id']}  [{rated}] {r['text']}\n      by the {r['by']}{came}{why}")
    out += [f"{r['id']}  [started] {r['text']}" for r in rows if r["state"] == "started"]
    return out


def ordered(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The open ideas in the order they are proposed."""
    return sorted((r for r in rows if r["state"] == "open"),
                  key=lambda r: (PRIORITIES.index(r["priority"]), r["at"]))


def _rated(priority: str, reason: str) -> None:
    if priority not in PRIORITIES:
        raise ValueError(f"a priority is one of {', '.join(PRIORITIES)}")
    if priority != "none" and not reason.strip():
        raise ValueError("a priority needs its reason in one line (--reason)")


def _gathered(file: str) -> list[dict[str, Any]]:
    """The entries of an ``add --file`` list, all checked before any is added."""
    found = json.loads(Path(file).read_text("utf-8"))
    if not isinstance(found, list) or not all(isinstance(f, dict) for f in found):
        raise ValueError(f"{file}: a JSON list of {{idea, why, priority, reason}}")
    for n, item in enumerate(found, 1):
        if not str(item.get("idea") or "").strip() or not str(item.get("why") or "").strip():
            raise ValueError(f"{file}: entry {n} needs idea and why")
        if not item.get("built"):
            if item.get("priority") in (None, "", "none"):
                raise ValueError(f"{file}: entry {n} needs a priority with its reason, "
                                 "or built with the record that built it")
            _rated(str(item["priority"]), str(item.get("reason") or ""))
    return found


def _loop_here(root: Path) -> str:
    from iaso import stages

    got = stages.active(root)
    return got[0] if got else ""


def _add(root: Path, args: argparse.Namespace) -> list[str]:
    if args.owner:
        raise ValueError("an idea is the owner's only when they type /iaso idea and their words; "
                         "nothing was added")
    if args.file:
        items = _gathered(args.file)
    else:
        if not (args.text or "").strip() or not (args.why or "").strip():
            raise ValueError("an agent's idea needs its words and --why")
        _rated(args.priority, args.reason)
        items = [{"idea": args.text, "why": args.why, "priority": args.priority,
                  "reason": args.reason}]
    loop = args.loop if args.loop is not None else _loop_here(root)
    out = []
    with change(root) as rows:
        for item in items:
            if item.get("built"):
                out.append(f"not added, already built by {item['built']}: {item['idea']}")
                continue
            near = nearest(rows, str(item["idea"]))
            row = new(rows, str(item["idea"]).strip(), why=str(item["why"]).strip(),
                      loop=str(item.get("loop") or loop), priority=str(item["priority"]),
                      reason=str(item.get("reason") or "").strip())
            out += [f"{row['id']} added, marked as the agent's: {row['text']}",
                    *filter(None, [near_line(near)])]
    return out


def _parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--root", default=argparse.SUPPRESS)
    parser = argparse.ArgumentParser(prog="iaso ideas", parents=[common], description=(
        "The ledger of draft ideas on this machine. With no action: the open ideas by priority."))
    parser.add_argument("--closed", action="store_true", help="the closed ideas and why")
    sub = parser.add_subparsers(dest="action")
    one = sub.add_parser("add", parents=[common], help="add an idea as the agent's")
    one.add_argument("text", nargs="?")
    one.add_argument("--why", help="why it is worth keeping")
    one.add_argument("--loop", help="where it came from (default: this work copy's loop)")
    one.add_argument("--priority", default="none", choices=PRIORITIES)
    one.add_argument("--reason", default="", help="why that priority, in one line")
    one.add_argument("--file", help="a JSON list of {idea, why, priority, reason}, or built")
    one.add_argument("--owner", action="store_true", help=argparse.SUPPRESS)
    return parser


def run(command: str, argv: list[str]) -> int:
    args = _parser().parse_args(argv)
    root = Path(getattr(args, "root", None) or Path.cwd())
    try:
        if args.action == "add":
            out = _add(root, args)
        else:
            nothing = "no closed idea" if args.closed else "no open idea"
            out = lines(load(root), args.closed) or [nothing]
    except (OSError, ValueError) as exc:
        print(f"iaso: {exc}", file=sys.stderr)
        return 1
    print("\n".join(out))
    return 0
