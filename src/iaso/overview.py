"""SR-664: where the project stands, in one overview.

``read`` puts together the lists iaso already keeps (loops, landings, questions, faults, known
issues, ideas), each time it is asked, and stores nothing. A list that cannot be read is named
and the others are still shown. The conversation, the landing and the browser page show what it
returns. ``loops.intent_rows`` can take seconds on a busy machine: no hook calls ``read``."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import textwrap
from collections.abc import Callable, Iterable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

SHOWN = 10   # rows of one part; the rest is counted
WIDTH = 200  # of one line in the conversation; the page shows the whole


def _row(text: Any, note: Any = "", state: Any = "") -> dict[str, str]:
    return {"text": " ".join(str(text).split()), "note": " ".join(str(note).split()),
            "state": str(state)}


def _whole(files: Iterable[Path], what: str) -> str:
    """What to say of the files that cannot be read (their usual readers skip them silently)."""
    bad = 0
    for file in files:
        try:
            json.loads(file.read_text("utf-8"))
        except FileNotFoundError:
            continue
        except (OSError, ValueError):
            bad += 1
    return f"{bad} {what} could not be read" if bad else ""


def _intents(main: Path, _last: str) -> tuple[list[dict[str, str]], str]:
    from iaso.understand import loops

    now = datetime.now(UTC)
    rows = loops.intent_rows(main, loops.claude_sessions(), now, proofs=False)
    rows.sort(key=lambda r: (not r["live"], [-ord(c) for c in r["last"]]))
    bad = _whole((f for tree in loops.checkouts(main)
                  for f in (tree.path / ".iaso" / "session").glob("*/intent/*.json")), "loop files")
    return [_row(" ".join(filter(None, [r["intent"], r["goal_full"]])),
                 "waits for " + r["waits"] if r["waits"] else "",
                 r["progress"] + ("" if r["live"] else ", idle")) for r in rows], bad


def _landings(main: Path, last: str) -> tuple[list[dict[str, str]], str]:
    from iaso import landing
    from iaso.boundary.landing import marker

    bad = _whole([landing._file(main)], "landing queue")
    rows = [_row(q["branch"], q.get("waits") or "",
                 "waits for the owner" if q["state"] == "owner" else q["state"])
            for q in landing.load(main) if not landing._finished(main, q)]
    done = sorted(marker(main, "x").parent.glob("*.json"), key=lambda p: p.stat().st_mtime)
    head = last or (done[-1].stem if done else "")
    if head:
        said = subprocess.run(["git", "log", "-1", "--format=%s%x1f%cs", head], cwd=main,
                              capture_output=True, text=True, encoding="utf-8", check=True).stdout
        subject, _, day = said.strip().partition("\x1f")
        rows.append(_row(subject, day, "landed last"))
    return rows, bad


def _questions(main: Path, _last: str) -> tuple[list[dict[str, str]], str]:
    from iaso import questions, questiontriage
    from iaso.understand import loops

    # the store also keeps those answered, outdated or left by an ended session until a cleaning
    waiting = questions.open_(main)
    if not waiting:
        return [], ""
    live = {r.key for r in questiontriage.triage(main, stored=True)
            if r.verdict == questiontriage.LIVE}
    # shortcut: one on a record approved since is still listed, as reading every approval takes
    # over ten seconds; when a question keeps its own state (INT-188), read that
    running = loops.claude_sessions()

    def ended(q: dict[str, Any]) -> bool:
        return running is not None and q.get("session") not in running

    # those of a running session first: the owner's to answer now
    return [_row(q.get("question") or q["key"], f"since {str(q['at'])[:10]}"
                 + (", from a session not running in Claude Code now" if ended(q) else ""))
            for q in sorted(waiting, key=lambda q: (ended(q), str(q["at"])))
            if str(q["key"]) in live], ""


def _faults(main: Path, _last: str) -> tuple[list[dict[str, str]], str]:
    from iaso import casestate, debug

    # ``order`` leaves the finished ones out: only faults not at their true end are listed
    rows = [_row(c.get("detail") or c["id"], c["id"], casestate.state(c))
            for c in casestate.order(debug.all_cases(main))]
    files = (f for home in debug._homes(main) for f in debug._folder(home).glob("*.json"))
    return rows, _whole(files, "fault files")


def _known(main: Path, _last: str) -> tuple[list[dict[str, str]], str]:
    from iaso import debug

    rows = [_row(r["title"] or r["symptom"], r["id"], "open")
            for r in debug.known_pane(main)["issues"] if r["state"] == "open"]
    return rows, _whole([main.joinpath(".iaso", *debug.REGISTER)], "list of known issues")


def _idea(row: dict[str, Any]) -> dict[str, str]:
    rated = row["priority"] if row["rated_by"] else "no priority yet"
    return _row(f"{row['id']} {row['text']}", row["reason"] or row["why"],
                f"{rated}, by the {row['rated_by'] or row['by']}")


def _next(main: Path, _last: str) -> tuple[list[dict[str, str]], str]:
    from iaso import ideas

    return [_idea(r) for r in ideas.ordered(ideas.load(main))[:1]], ""


def _ideas(main: Path, _last: str) -> tuple[list[dict[str, str]], str]:
    from iaso import ideas

    return [_idea(r) for r in ideas.ordered(ideas.load(main))[1:]], ""


def _cleaning(main: Path, _last: str) -> tuple[list[dict[str, str]], str]:
    from iaso import ideas

    rows = ideas.load(main)
    marks = ideas.recheck(main, rows)
    return [_row(f"{r['id']} {r['text']}", why) for r, why in ideas.due(rows, main)] + [
        _row(f"{r['id']} {r['text']}", "recheck: " + "; ".join(marks[r["id"]]))
        for r in rows if r["id"] in marks], ""


PARTS: tuple[tuple[str, str, str], ...] = (
    ("intents", "Intents in progress", "_intents"),
    ("landings", "Landings", "_landings"),
    ("questions", "Questions waiting for the owner", "_questions"),
    ("faults", "Open faults", "_faults"),
    ("known", "Open known issues", "_known"),
    ("next", "Next idea to propose", "_next"),
    ("ideas", "Other ideas", "_ideas"),
    ("cleaning", "Ideas due for cleaning", "_cleaning"),
)


def read(root: Path | str, last: str = "") -> dict[str, Any]:
    """The overview now, of the whole project whichever checkout ``root`` is in. ``last``: the
    commit of the landing being done, not on file yet."""
    from iaso.workcopy import main_root

    main = main_root(Path(root))
    parts = []
    for key, title, name in PARTS:
        reader: Callable[[Path, str], tuple[list[dict[str, str]], str]] = globals()[name]
        try:
            rows, error = reader(main, last)
        except Exception as exc:  # noqa: BLE001 - one list never hides the others
            rows, error = [], f"could not be read ({type(exc).__name__}: {str(exc)[:200]})"
        parts.append({"key": key, "title": title, "rows": rows[:SHOWN],
                      "more": max(0, len(rows) - SHOWN), "error": error})
    return {"at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"), "project": main.name,
            "parts": parts}


def text(data: dict[str, Any]) -> str:
    """The overview to read in the conversation."""
    out = [f"where {data['project']} stands, read at {data['at']}:"]
    for part in data["parts"]:
        out.append(f"{part['title']}:" + ("" if part["rows"] or part["error"] else " nothing"))
        if part["error"]:
            out.append(f"  not read: {part['error']}")
        for row in part["rows"]:
            state = f"[{row['state']}] " if row["state"] else ""
            words = textwrap.shorten(row["text"], WIDTH, placeholder=" …")
            out.append(f"  {state}{words}" + (f" ({row['note']})" if row["note"] else ""))
        if part["more"]:
            out.append(f"  and {part['more']} more")
    return "\n".join(out)


def run(command: str, argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="iaso overview", description=(
        "Where the project stands: intents in progress, landings, questions waiting, faults, "
        "known issues and ideas. It only shows."))
    parser.add_argument("--root")
    args = parser.parse_args(argv)
    try:
        print(text(read(args.root or Path.cwd())))
    except (OSError, subprocess.SubprocessError) as exc:
        print(f"iaso: no project here: {exc}", file=sys.stderr)
        return 1
    return 0
