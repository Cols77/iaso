"""INT-182: the ledger of draft ideas, one file for every session and work copy of this machine.

``<git common dir>/iaso-ideas.json`` is a list of ideas, beside the landing queue: git never
sees it. An idea is the owner's only when the message hook saved it from their typed
``/iaso idea <words>`` (``typed``); no command marks one as theirs. A file that cannot be read
is named and never written over."""

from __future__ import annotations

import argparse
import contextlib
import json
import re
import sys
from collections.abc import Iterator, Mapping, Sequence
from datetime import UTC, datetime, timedelta
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any

from iaso.heavy import common_dir

FILE = "iaso-ideas.json"
VERDICTS = ("worth building", "not worth building", "unclear")
PRIORITIES = ("now", "next", "later", "none")   # the order the list shows them in
# shortcut: first guesses, to be tuned on the ideas gathered after the landing
NEAR = 0.6
KEPT_DAYS = 60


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


def _same(a: str, b: str) -> bool:
    """The same words, but for case, punctuation and articles. One other word may be another
    idea ("for Claude", "for Codex"), so it is never taken for the same one."""
    first, second = ([w for w in re.findall(r"\w+", t.lower()) if w not in ("a", "an", "the")]
                     for t in (a, b))
    return first == second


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
        reason: str = "", near: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Add one idea to ``rows`` and return it; ``near``: the one its words are close to."""
    number = max((int(str(r["id"]).removeprefix("I-")) for r in rows), default=0) + 1
    at = _now()
    row = {"id": f"I-{number}", "text": text, "by": by, "why": why, "loop": loop, "at": at,
           "touched": at, "priority": priority, "reason": reason,
           "rated_by": by if priority != "none" else "", "links": [], "research": None,
           "state": "open", **({"said": dict(said)} if said else {}),
           **({"near": near["id"]} if near else {})}
    rows.append(row)
    return row


def _touch(row: dict[str, Any], **fields: Any) -> None:
    """Change an idea's own words, rating, research, links or state: its 60 days start again."""
    if any(row.get(k) != v for k, v in fields.items()):
        if "text" in fields and row["text"] != fields["text"]:
            row.pop("asked", None)   # a question about the old words decides nothing now
        row.get("asked", {}).pop("start", None)   # a yes is to the idea as it was shown
        row.update(fields, touched=_now())


def find(rows: list[dict[str, Any]], idea: str) -> dict[str, Any]:
    row = next((r for r in rows if r["id"] == idea), None)
    if row is None:
        raise ValueError(f"no idea {idea} in the ledger")
    return row


# ------------------------------------------------------------------- the owner's own decisions


def ask(row: dict[str, Any], kind: str, question: str, options: list[tuple[str, str]],
        **keep: Any) -> dict[str, Any]:
    """Put one question to the owner: exactly this text and these options are stored, and only
    an answer to it decides (``picked``). Returns it in the question tool's form."""
    row.setdefault("asked", {})[kind] = {
        "question": question, "options": [label for label, _ in options], "at": _now(), **keep}
    return {"question": question, "header": row["id"], "multiSelect": False,
            "options": [{"label": label, "description": text} for label, text in options]}


def _bare(label: Any) -> str:
    """An option's words without the mark put after them ("(Recommended)")."""
    return re.sub(r"\s*\([^()]*\)\s*$", "", " ".join(str(label or "").split()))


def picked(root: Path | str, row: dict[str, Any], kind: str) -> tuple[str, dict[str, Any], Any]:
    """The owner's latest answer to the question ``ask`` put for ``kind``: the option's words,
    the stored question and the logged answer. The question is used up. ``ValueError`` when
    nothing they picked answers it."""
    from iaso.api import open_core
    from iaso.understand.cmd_intent import _checkouts
    from iaso.words import events_of

    asked = (row.get("asked") or {}).get(kind)
    if asked is None:
        raise ValueError(f"nothing was asked of the owner about {row['id']}: put the question "
                         "first (--ask)")
    wanted = " ".join(asked["question"].split())
    said = [e for w in _checkouts(Path(root)) for e in events_of(open_core(w), ("question-answer",))
            if e.payload.get("via") == "question-tool" and not e.payload.get("non_answer")
            and str(e.at) >= asked["at"]
            and " ".join(str(e.payload.get("question") or "").split()) == wanted
            and _bare(e.payload.get("answer")) in map(_bare, asked["options"])]
    if not said:
        raise ValueError(f"the owner has not answered iaso's question about {row['id']}: only "
                         "their pick of one of its options decides")
    last = sorted(said, key=lambda e: str(e.at))[-1]   # stable: in one second, the later one
    del row["asked"][kind]
    return _bare(last.payload["answer"]), asked, last


def rank(row: dict[str, Any], priority: str, reason: str, by: str = "agent") -> None:
    """Rate an idea. The owner's rating stays until the owner changes it (SR-648)."""
    if by != "owner" and row["rated_by"] == "owner":
        raise ValueError(f"{row['id']} stays at {row['priority']}: the owner set it, and only "
                         "they change it (--ask puts the question)")
    _rated(priority, reason)
    _touch(row, priority=priority, reason=reason,
           rated_by=by if by == "owner" or priority != "none" else "")


def rank_question(row: dict[str, Any], priority: str, reason: str) -> dict[str, Any]:
    """The one question that lets the owner rate an idea; ``priority`` is suggested first."""
    _rated(priority, reason)
    what = {"now": "It is proposed before the others.", "next": "It comes after those at now.",
            "later": "It waits behind now and next.", "none": "It stays on the list, unrated."}
    order = sorted(PRIORITIES, key=lambda p: p != priority)
    options = [(p.capitalize() + (" (Recommended)" if p == priority else ""), what[p])
               for p in order]
    because = f"\n\nSuggested: {priority}, because {reason}" if reason.strip() else ""
    return ask(row, "rank", f"How soon should this idea be done? {row['id']}: "
                            f"\"{row['text']}\"{because}", options, reason=reason)


def _again(row: dict[str, Any]) -> None:
    """The owner keeps the idea: its 60 days start again."""
    row["touched"] = _now()


def close(row: dict[str, Any], reason: str) -> None:
    if not reason.strip():
        raise ValueError(f"{row['id']} is closed with a reason only (--reason or --repeats)")
    if row["state"] == "started":
        raise ValueError(f"{row['id']} is started: its loop is given up first, by the owner")
    row.pop("asked", None)
    _touch(row, state="closed", closed={"reason": " ".join(reason.split()), "at": _now()})


def restore(row: dict[str, Any]) -> None:
    """Bring a closed or stuck idea back whole."""
    if row["state"] == "open":
        raise ValueError(f"{row['id']} is open already")
    for key in ("closed", "started", "asked"):
        row.pop(key, None)
    _touch(row, state="open")


def old_question(rows: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The one question about every idea of the owner untouched for 60 days, kept on the first;
    None when there is none."""
    old = _old(rows, "owner")
    if not old:
        return None
    said = "\n".join(f"{r['id']}: \"{r['text']}\"" for r in old)
    return ask(old[0], "old", f"These ideas of yours have not changed for {KEPT_DAYS} days. Do "
               f"you still want them?\n\n{said}", [
                   ("Keep them all", f"They stay on the list for another {KEPT_DAYS} days."),
                   ("Close them all", "They leave the list; a closed idea can come back."),
                   ("Choose one by one", "Each is asked about on its own.")],
               ideas=[r["id"] for r in old])


def _old(rows: list[dict[str, Any]], by: str) -> list[dict[str, Any]]:
    since = (datetime.now(UTC) - timedelta(days=KEPT_DAYS)).strftime("%Y-%m-%dT%H:%M:%SZ")
    return [r for r in rows if r["state"] == "open" and r["by"] == by and r["touched"] < since]


def due(rows: list[dict[str, Any]], root: Path | str) -> list[tuple[dict[str, Any], str]]:
    """The ideas the next landing closes or asks about, each with why."""
    from iaso.api import open_core
    from iaso.workcopy import main_root

    started = [r for r in rows if r["state"] == "started" and r["started"].get("intent")]
    held = open_core(main_root(Path(root))).index() if started else {}
    out = [(r, f"built by {r['started']['intent']}") for r in started
           if r["started"]["intent"] in held]
    out += [(r, f"nobody touched it for {KEPT_DAYS} days") for r in _old(rows, "agent")]
    return out + [(r, f"the owner is asked whether to keep it: untouched for {KEPT_DAYS} days")
                  for r in _old(rows, "owner")]


def clean(root: Path | str) -> list[str]:
    """SR-649: what a landing closes by itself: the ideas whose loop has landed and the agents'
    ideas nobody touched for 60 days. The owner's old ideas are only asked about."""
    out = []
    if not path(root).exists():
        return out
    with change(root) as rows:
        for row, why in due(rows, root):
            if row["by"] == "owner" and row["state"] == "open":
                continue
            row["state"] = "open"      # its loop is over: nothing left to give up
            close(row, why)
            out.append(f"{row['id']} ({why})")
    return out


def landing_note(root: Path | str, landed: list[str]) -> str:
    """What the session that landed is given: the open ideas with what landed, to close those
    that repeat another or no longer apply, and the question about the owner's old ones."""
    rows = load(root)
    listed = [f"  {r['id']} (the {r['by']}'s, {r['priority']}): {r['text']}"
              for r in ordered(rows)]
    if not listed:
        return ""
    out = ["iaso: this landing brought " + ("; ".join(landed) or "no new intent")
           + ". Close each open idea that repeats another (iaso ideas close <id> --repeats <id>) "
           "or that no longer applies (--reason <why>); leave the others:", *listed]
    if _old(rows, "owner"):
        out.append("iaso: ideas of the owner's are old: run iaso ideas old and ask what it "
                   "prints")
    out.append("iaso: once the list is clean, run iaso ideas next and ask what it prints")
    return "\n".join(out)


def dropped(root: Path | str, idea: str) -> list[str]:
    """SR-649: the owner gave up the loop started on ``idea``: it is open again, and they are
    asked at once whether it stays."""
    with change(root) as rows:
        row = find(rows, idea)
        if row["state"] != "started":
            return []
        restore(row)
        return _question(ask(row, "dropped", (
            f"You gave up the work on this idea. What should happen to it?\n\n{row['id']}: "
            f"\"{row['text']}\""), [
                ("Back on the list", "It stays open and can be started again."),
                ("Close it", "It leaves the list; a closed idea can come back.")]),
            f"iaso ideas answer {row['id']}")


def answer(root: Path | str, rows: list[dict[str, Any]], idea: str) -> list[str]:
    """Do what the owner picked in iaso's questions about ``idea`` (but the one that starts it)."""
    row = find(rows, idea)
    kinds = [k for k in row.get("asked") or {} if k != "start"]
    if not kinds:
        raise ValueError(f"nothing was asked of the owner about {idea}")
    out: list[str] = []
    problem = None
    for kind in kinds:
        try:
            said, asked, _ = picked(root, row, kind)
        except ValueError as exc:
            problem = exc
            continue
        if kind == "rank":
            rank(row, said.lower(), asked["reason"] or "the owner's pick", by="owner")
            out.append(f"{idea} is at {row['priority']}, set by the owner")
            continue
        many = [find(rows, i) for i in asked.get("ideas", [idea])]
        for one in (r for r in many if r["state"] == "open"):
            if said == "Choose one by one":
                out += _question(ask(one, "keep", (
                    f"Do you still want this idea of yours?\n\n{one['id']}: "
                    f"\"{one['text']}\""), [
                        ("Keep it", f"It stays on the list for another {KEPT_DAYS} days."),
                        ("Close it", "It leaves the list; a closed idea can come back.")]),
                    f"iaso ideas answer {one['id']}")
            elif said.startswith("Close"):
                close(one, "the owner gave up its loop" if kind == "dropped"
                      else "the owner no longer wants it")
                out.append(f"{one['id']} is closed")
            else:
                _again(one)
                out.append(f"{one['id']} stays on the list")
        if row["state"] == "closed":
            break
    if not out and problem:
        raise problem
    return out


# ---------------------------------------------------------------- starting an idea (SR-650)


def _touching(root: Path, row: Mapping[str, Any]) -> list[str]:
    """What is already under way on the records and faults ``row`` is about, one line each."""
    from iaso import casestate, debug, landing
    from iaso.api import open_core
    from iaso.awareness import inflight
    from iaso.awareness.publish import default_branch

    about = {x["to"]: x for x in row["links"]}
    core = open_core(root)
    default = default_branch(core)
    _oid, data = inflight.read(root, allow_git=True)
    waiting = {r["branch"] for r in landing.load(root) if not landing._finished(root, r)}
    out = []
    for claim in inflight.active(root, data, default=default, allow_git=True):
        shared = sorted(about.keys() & (claim.get("records") or {}).keys())
        if not shared or claim["branch"] == default:
            continue
        what = ", ".join(f"{i} ({claim['records'][i].get('title') or i})" for i in shared)
        intent = claim.get("intent")
        who = f"{intent}, {claim.get('summary')}" if intent else claim.get("summary") or "work"
        state = "a branch waiting to land" if claim["branch"] in waiting else "in progress"
        out.append(f"{who} ({state}, on {claim['branch']}) already changes {what}")
    open_faults = {c["id"] for c in debug.all_cases(root) if casestate.unfinished(c)}
    out += [f"the open fault {to} is about it" for to in sorted(about.keys() & open_faults)]
    return out


def start_question(root: Path, row: dict[str, Any]) -> dict[str, Any]:
    """The one question whose yes starts ``row``; the option names it, so a yes given to another
    idea is never a yes to this one."""
    touching = _touching(root, row)
    who = "you" if row["by"] == "owner" else "an agent"
    rated = f"priority {row['priority']}, because {row['reason']}" if row["rated_by"] \
        else "it has no priority yet"
    found = row["research"]
    said = [f"Should this idea be started next? {row['id']}, written by {who}: \"{row['text']}\"",
            f"Why this one: {rated}, and it is the first in order."]
    said += [f"Why it was written: {row['why']}"] if row["why"] else []
    said += [f"Research: {found['verdict']}; rough effort: {found['effort']}; rough risk: "
             f"{found['risk']}"] if found else []
    said += ["Already touching it:\n" + "\n".join(f"- {t}" for t in touching)] if touching else []
    yes = (f"Yes, start idea {row['id']}", "A new session opens in its own work copy and asks "
           "you its questions there" + ("." if touching else
                                        ", because nothing else is on the same thing."))
    no = ("Not now", "It stays on the list and nothing opens" + (
        ", because other work already touches the same thing." if touching else "."))
    first, second = (no, yes) if touching else (yes, no)
    return ask(row, "start", "\n\n".join(said),
               [(f"{first[0]} (Recommended)", first[1]), second])


def _opening(row: Mapping[str, Any], asked: Mapping[str, Any], yes: Any) -> dict[str, Any]:
    """The owner's words a loop on ``row`` opens on: their typed idea, else their yes with the
    question it answers. An agent's text is only ever inside ``question``."""
    if row["by"] == "owner" and row.get("said"):
        said = row["said"]
        return {"text": said["text"], "digest": said["digest"], "said_at": said["at"],
                "via": "hook", "from": said["session"]}
    from iaso.approvals import prompt_digest

    text = str(yes.payload["answer"])
    return {"text": text, "digest": prompt_digest(text), "said_at": str(yes.at),
            "via": "question-tool", "from": yes.digest, "question": asked["question"]}


def _brief(row: Mapping[str, Any], holder: str) -> str:
    """The first message of the new session, in iaso's own words: never the owner's."""
    who = "the owner" if row["by"] == "owner" else "an agent, not the owner"
    found = row["research"]
    return "\n".join([
        "<iaso-loop-brief>",
        "iaso opened this session to work on one idea of the ledger; the owner agreed to start it.",
        f"First take the loop over: iaso intent adopt --from-session {holder}",
        "Then run it from its first step, following the iaso-intent skill: the owner has "
        "answered nothing about this idea yet but that it may start.",
        f"Idea {row['id']}, written by {who}: {' '.join(row['text'].split())}",
        *([f"Why it was written: {' '.join(row['why'].split())}"] if row["why"] else []),
        *([f"Priority: {row['priority']}, because {row['reason']}"] if row["rated_by"] else []),
        *([f"Research: {json.dumps(found, ensure_ascii=False)}"] if found else [])])


def start(root: Path, idea: str, here: bool = False) -> list[str]:
    """Open a session on ``idea``, on the owner's yes to iaso's question about it: a new work
    copy, the loop open there on the owner's words, a window (or this terminal, ``here``). With
    no window nothing is made and the yes still stands for the command given. The idea is marked
    started first and the ledger let go: making a copy can outlast a lock others wait on."""
    import os
    import subprocess
    import uuid

    from iaso import workcopy
    from iaso.understand import cmd_intent, loops

    main = workcopy.main_root(root)
    made: list[tuple[Path, str]] = []

    def undo() -> None:
        while made:
            path_, branch_ = made.pop()
            subprocess.run(["git", "worktree", "remove", "--force", str(path_)], cwd=main,
                           capture_output=True)
            subprocess.run(["git", "branch", "-D", branch_], cwd=main, capture_output=True)

    def back() -> None:
        undo()
        with change(root) as rows:
            row = find(rows, idea)
            row.clear()
            row.update(before)

    def taken(slug: str) -> bool:
        return (main / ".iaso" / "wt" / f"intent-{slug}").exists() or subprocess.run(
            ["git", "rev-parse", "--verify", "-q", f"refs/heads/intent/{slug}"], cwd=main,
            capture_output=True).returncode == 0

    with change(root) as rows:
        row = find(rows, idea)
        if row["state"] == "started":
            raise ValueError(f"{idea} is started already, by session {row['started']['session']} "
                             f"on {row['started']['branch']}")
        if row["state"] != "open":
            raise ValueError(f"{idea} is closed: bring it back first")
        before = json.loads(json.dumps(row))
        said, asked, yes = picked(root, row, "start")
        if said != f"Yes, start idea {idea}":
            raise ValueError(f"the owner said not now to {idea}; nothing opened")
        opening, holder = _opening(row, asked, yes), f"idea-{idea}"
        base = f"idea-{idea.lower()}"
        slug = next(s for n in range(1, 1000)
                    if not taken(s := base if n == 1 else f"{base}-{n}"))
        branch, new_session = f"intent/{slug}", str(uuid.uuid4())
        copy = main / ".iaso" / "wt" / f"intent-{slug}"
        command = loops.agent_command(main, holder, new_session, f"iaso: {row['text'][:40]}",
                                      _brief(row, holder))
        _touch(row, state="started", started={"session": holder, "branch": branch,
                                              "root": str(copy)})

    def prepare() -> Any:
        made.append((copy, branch))
        try:
            loops._exclude_worktrees(main)
            workcopy.make(main, "intent", slug, {"loop": opening["digest"]}, branch=branch)
            loop = cmd_intent.open_loop(copy, holder, opening["digest"])
            cmd_intent.save(loop, {**cmd_intent.files.read_json(loop), "opening": opening,
                                   "idea": {"id": idea, "text": before["text"],
                                            "by": before["by"], "why": before["why"],
                                            "from": before["loop"]}})
        except BaseException:
            undo()
            raise
        return undo

    try:
        if here:
            prepare()
        elif not loops.launch(command, copy, prepare=prepare):   # call-time lookup
            raise ValueError(f"no window can be opened here, so nothing was started and {idea} "
                             "stays open. The owner starts it by hand, in a terminal of their "
                             f"own, with: cd {root} && iaso ideas start {idea} --here")
    except BaseException:
        back()
        raise
    if here:
        try:
            subprocess.run(command, cwd=copy, env=loops.own_env(os.environ))
        except OSError:
            back()
            raise
    return [f"{idea} is started in a new session, on {branch}"]


def taken_over(core: Any, session: str, data: Mapping[str, Any]) -> None:
    """The session ``session`` takes over a loop started on an idea: the owner's words it opened
    on are put in main's message log for it, once they are found again where they were first
    logged. ``ValueError`` when they are not: nobody's say-so stands in for them."""
    from iaso.approvals import is_owner_entry
    from iaso.hosts.claude_code.prompt import _append_jsonl
    from iaso.paths import state_dir
    from iaso.words import events_of
    from iaso.workcopy import main_root

    said = data["opening"]
    if said["via"] == "hook":
        entries = []
        for line in core.paths.prompt_lines():
            with contextlib.suppress(ValueError):
                entries.append(json.loads(line))
        found = any(e.get("digest") == said["digest"] and e.get("session") == said["from"]
                    and e.get("at") == said["said_at"] and e.get("text") == said["text"]
                    and e.get("via") == "hook" and is_owner_entry(e)
                    for e in entries if isinstance(e, dict))
    else:
        found = any(e.digest == said["from"] and e.payload.get("via") == "question-tool"
                    and e.payload.get("answer") == said["text"]
                    and e.payload.get("question") == said["question"]
                    for e in events_of(core, ("question-answer",)))
    if not found:
        raise ValueError("the owner's words this loop opened on are not in the log")
    main = main_root(Path(core.root))
    _append_jsonl(state_dir(main) / "session" / "prompts.jsonl",
                  {**said, "session": session, "at": _now(), "origin": "owner"})
    turn = state_dir(Path(core.root)) / "session" / session / "turn.json"
    if turn.exists():   # the answers of this turn are to the loop's request, not to the brief
        from iaso.understand import files

        files.write_json_atomic(turn, {**files.read_json(turn), "prompt_digest": said["digest"]})
    with change(main) as rows:
        row = find(rows, data["idea"]["id"])
        if row["state"] == "started":
            row["started"]["session"] = session


def checked_research(raw: Any) -> dict[str, Any]:
    """Research as it is kept: ``{findings: [{fact, source}], effort, risk, verdict}``, whole."""
    raw = raw if isinstance(raw, Mapping) else {}
    findings = raw.get("findings")
    if not isinstance(findings, list) or not findings:
        raise ValueError("the research needs findings: a list of {fact, source}")
    for n, item in enumerate(findings, 1):
        for key in ("fact", "source"):
            if not isinstance(item, Mapping) or not str(item.get(key) or "").strip():
                raise ValueError(f"finding {n} of the research has no {key}")
    for key in ("effort", "risk"):
        if not str(raw.get(key) or "").strip():
            raise ValueError(f"the research needs its rough {key}")
    if raw.get("verdict") not in VERDICTS:
        raise ValueError(f"the research needs a verdict: {', '.join(VERDICTS)}")
    return {"findings": [{"fact": str(f["fact"]), "source": str(f["source"])} for f in findings],
            "effort": str(raw["effort"]), "risk": str(raw["risk"]), "verdict": raw["verdict"],
            "at": _now()}


# ------------------------------------------------------------------------- what it is about


def _now_of(root: Path, core: Any, to: str) -> tuple[str, str] | None:
    """What ``to`` is in this checkout and its state now: a record or a file with its hash, a
    fault or a known issue open or fixed. None: nothing here has that name."""
    from iaso import casestate, debug
    from iaso.contracts import Target

    if to in core.index():
        return "record", str(core.hash_target(Target(record=to)))
    cases = {str(r["id"]): r for r in debug.all_cases(root)}
    for row in debug.known_issues(root):
        if row["id"] == to:
            return "known issue", "open" if debug._is_open(row, cases) else "fixed"
    if to in cases:
        return "fault", "open" if casestate.unfinished(cases[to]) else "fixed"
    held = core.hash_target(Target(path=to)) if (root / to).is_file() else None
    return ("file", str(held)) if held else None


def link(root: Path | str, row: dict[str, Any], to: str) -> str:
    """Link an idea to what it is about, as that is in main now (only on this branch: as it is
    here). Linking it again takes its present state. Returns what kind of thing it is."""
    from iaso.api import open_core
    from iaso.workcopy import main_root

    main = main_root(Path(root))
    found = _now_of(main, open_core(main), to)
    in_main = found is not None
    found = found or _now_of(Path(root), open_core(Path(root)), to)
    if found is None:
        raise ValueError(f"{to} is no record, file, fault or known issue here")
    made = {"to": to, "kind": found[0], "was": found[1], "main": in_main}
    _touch(row, links=[*(x for x in row["links"] if x["to"] != to), made])
    return found[0]


def recheck(root: Path | str, rows: list[dict[str, Any]]) -> dict[str, list[str]]:
    """The open ideas whose link's target was replaced, changed or fixed since, with what
    happened to it. Compared with main when read; nothing is stored, nothing is closed."""
    linked = [r for r in rows if r["state"] == "open" and r["links"]]
    if not linked:
        return {}
    from iaso.api import open_core
    from iaso.workcopy import main_root

    main = main_root(Path(root))
    core = open_core(main)
    by = {x.target.record: record.id for record in core.index().values() for x in record.links
          if x.kind == "supersedes" and x.target.record}
    out: dict[str, list[str]] = {}
    for row in linked:
        for x in row["links"]:
            now = _now_of(main, core, x["to"])
            what = ""
            if x["to"] in by:
                what = f"{x['to']} was replaced by {by[x['to']]}"
            elif now is None:
                what = f"{x['to']} is gone" if x["main"] else ""   # else: its branch has not landed
            elif now[1] != x["was"] and x["kind"] in ("record", "file"):
                what = f"{x['to']} changed"
            elif now[1] == "fixed" != x["was"]:
                what = f"{x['to']} is fixed"
            if what:
                out.setdefault(row["id"], []).append(what)
    return out


def trail(root: Path | str, digest: str | None) -> dict[str, str] | None:
    """The idea the loop of the message ``digest`` was started on, as its intent keeps it. An
    intent recorded from a later message (a reply to a question) comes from it too, while the
    idea of this work copy's loop has no intent yet."""
    from iaso.understand import cmd_intent

    held = [d for _, d in cmd_intent.loops(Path(root)) if d.get("idea")]
    found = next((d["idea"] for d in held if digest and d.get("digest") == digest), None)
    if found or not held:
        return found
    rows: list[dict[str, Any]] = []
    with contextlib.suppress(OSError, ValueError):   # its own readers say it cannot be read
        rows = load(root)
    waiting = {r["id"] for r in rows
               if r["state"] == "started" and not r["started"].get("intent")}
    return next((d["idea"] for d in reversed(held) if d["idea"]["id"] in waiting), None)


def recorded(root: Path | str, idea: str, intent: str) -> None:
    """The started idea ``idea`` became ``intent``."""
    with change(root) as rows:
        row = find(rows, idea)
        row["started"] = {**row.get("started", {}), "intent": intent}


def trail_line(fields: Mapping[str, Any]) -> str:
    """Which idea an intent comes from, in one line; "" for one that comes from none."""
    idea = fields.get("idea")
    if not isinstance(idea, Mapping):
        return ""
    who = "the owner" if idea.get("by") == "owner" else "an agent"
    return (f"from an idea {who} wrote: \"{idea.get('text')}\""
            + (f", because {idea['why']}" if idea.get("why") else "")
            + (f" (in {idea['from']})" if idea.get("from") else ""))


def later_items(raw: Any) -> list[dict[str, str]]:
    """The parts a capture document puts off, checked: ``[{idea, why, same_as?}]``."""
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise ValueError("later must be a list of {idea, why}")
    for n, item in enumerate(raw):
        if not isinstance(item, Mapping) or set(item) - {"idea", "why", "same_as"} \
                or not all(isinstance(item.get(k), str) and item[k].strip()
                           for k in ("idea", "why")):
            raise ValueError(f"later[{n}] needs idea (the part put off) and why, and may name "
                             "with same_as the idea it says again")
    return [{k: str(v).strip() for k, v in item.items()} for item in raw]


def check_same(root: Path | str, items: list[dict[str, str]],
               loops: Sequence[str | None]) -> None:
    """``same_as`` names an idea of this loop only (its intent, or one that intent replaces): no
    loop rewords another's."""
    wanted = {i["same_as"] for i in items if i.get("same_as")}
    if missing := wanted - {r["id"] for r in load(root) if r["loop"] and r["loop"] in loops}:
        raise ValueError(f"later: {', '.join(sorted(missing))} is no idea of this loop")


def put_off(root: Path | str, items: list[dict[str, str]], loop: str,
            replaces: Sequence[str] = ()) -> list[str]:
    """SR-647: each part the loop ``loop`` puts off is an idea. The same part again, from it or
    from an intent it ``replaces``, updates its idea; one only close to another is added and
    names it, for the clean-up to sort out."""
    from iaso import gitfolder

    if gitfolder.closed(root):
        # shortcut: a sandboxed command only adds; a part said again in other words keeps its
        # first ones. A write that rewords in ``gitfolder`` is the upgrade if that is missed
        have = [r["text"] for r in load(root) if r["loop"] in (loop, *replaces)]
        fresh = [{"text": i["idea"], "why": i["why"], "loop": loop, "priority": "none",
                  "reason": ""} for i in items
                 if not i.get("same_as") and not any(_same(t, i["idea"]) for t in have)]
        return gitfolder.ask(root, "ideas", ideas=fresh) if fresh else []
    out = []
    with change(root) as rows:
        for item in items:
            mine = [r for r in rows if r["loop"] in (loop, *replaces)]
            row = next((r for r in mine if r["id"] == item.get("same_as")), None) \
                or next((r for r in mine if _same(r["text"], item["idea"])), None)
            if row is None:
                near = nearest(mine, item["idea"]) or nearest(rows, item["idea"])
                row = new(rows, item["idea"], why=item["why"], loop=loop, near=near)
                out += [f"{row['id']} added to the ideas: {row['text']}",
                        *filter(None, [near_line(near)])]
            elif row["state"] == "open":
                if row["text"] != item["idea"]:
                    row["earlier"] = [*row.get("earlier", []), row["text"]]
                _touch(row, text=item["idea"], why=item["why"], loop=loop)
                out.append(f"{row['id']} is that idea already: kept once")
    return out


def add(root: Path | str, text: str, *, by: str = "agent", why: str = "", loop: str = "",
        said: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Save one idea. The same owner message seen twice (a hook run again) stays one idea."""
    with change(root) as rows:
        if said:
            key = [said.get(k) for k in ("digest", "session", "at")]
            for row in rows:
                if [(row.get("said") or {}).get(k) for k in ("digest", "session", "at")] == key:
                    return row
        return new(rows, text, by=by, why=why, loop=loop, said=said, near=nearest(rows, text))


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
        _keep_in_main(root, entry)
        row = add(root, words, by="owner", said=entry)
        near = next((r for r in load(root) if r["id"] == row.get("near")), None)
    except (OSError, ValueError) as exc:
        return [f"iaso: idea not saved: {exc}"]
    said = f"iaso: saved as the owner's idea {row['id']}; it starts nothing: say so and go on"
    return [said, *filter(None, [near_line(near)])]


def _keep_in_main(root: Path | str, entry: Mapping[str, Any]) -> None:
    """The message also goes to main's log: the idea outlives the work copy it was typed in."""
    from iaso.hosts.claude_code.prompt import _append_jsonl
    from iaso.paths import state_dir
    from iaso.workcopy import main_root

    main = main_root(Path(root))
    if main.resolve() != Path(root).resolve():
        _append_jsonl(state_dir(main) / "session" / "prompts.jsonl", entry)


# ------------------------------------------------------------------------------ the commands


def lines(rows: list[dict[str, Any]], closed: bool = False,
          marks: Mapping[str, list[str]] | None = None) -> list[str]:
    """The open ideas by priority, the oldest first within one, then the started ones; or the
    closed ones with their reason. ``marks``: what to recheck (``recheck``)."""
    if closed:
        return [f"{r['id']}  {r['text']}\n      closed {r['closed']['at'][:10]}: "
                f"{r['closed']['reason']}" for r in rows if r["state"] == "closed"]
    out = []
    for r in ordered(rows):
        rated = f"{r['priority']} ({r['reason']}; {r['rated_by']})" if r["rated_by"] else "none yet"
        came = f", from {r['loop']}" if r["loop"] else ""
        why = f": {r['why']}" if r["why"] else ""
        near = f" (close to {r['near']})" if r.get("near") else ""
        out.append(f"{r['id']}  [{rated}] {r['text']}\n      by the {r['by']}{came}{why}{near}")
        out += [f"      recheck: {what}" for what in (marks or {}).get(r["id"], [])]
    out += [f"{r['id']}  [started] {r['text']}" for r in rows if r["state"] == "started"]
    return out


def shown(row: Mapping[str, Any]) -> list[str]:
    """One idea in full."""
    rated = f"{row['priority']} ({row['reason']}; {row['rated_by']})" if row["rated_by"] \
        else "none yet"
    out = [f"{row['id']}  {row['text']}", f"written by: the {row['by']}, {row['at'][:10]}",
           f"state: {row['state']}", f"priority: {rated}"]
    out += [f"{name}: {row[key]}" for name, key in (("why", "why"), ("from", "loop"))
            if row[key]]
    if research := row["research"]:
        out += [f"research, {research['at'][:10]}: {research['verdict']}",
                f"  rough effort: {research['effort']}; rough risk: {research['risk']}"]
        out += [f"  - {f['fact']} (source: {f['source']})" for f in research["findings"]]
    out += [f"about: {x['to']} ({x['kind']})" for x in row["links"]]
    if closed := row.get("closed"):
        out.append(f"closed {closed['at'][:10]}: {closed['reason']}")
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
    if got is None:
        return ""
    return got[0] or "a loop with no intent yet"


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
    from iaso import gitfolder

    out = [f"not added, already built by {item['built']}: {item['idea']}"
           for item in items if item.get("built")]
    found = [{"text": str(item["idea"]).strip(), "why": str(item["why"]).strip(),
              "loop": str(item.get("loop") or loop), "priority": str(item["priority"]),
              "reason": str(item.get("reason") or "").strip()}
             for item in items if not item.get("built")]
    return out + (gitfolder.ask(root, "ideas", ideas=found) if gitfolder.closed(root)
                  else agents_ideas(root, found))


def agents_ideas(root: Path | str, found: list[dict[str, str]]) -> list[str]:
    """Save ideas of the agent's; a line for each."""
    out = []
    with change(root) as rows:
        for idea in found:
            near = nearest(rows, idea["text"])
            row = new(rows, near=near, **idea)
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
    one = sub.add_parser("show", parents=[common], help="one idea in full")
    one.add_argument("idea")
    one = sub.add_parser("rank", parents=[common], help=(
        "rate an idea as the agent; --ask: put it to the owner instead"))
    one.add_argument("idea")
    one.add_argument("priority", nargs="?", choices=PRIORITIES)
    one.add_argument("--reason", default="", help="why, in one line")
    one.add_argument("--ask", action="store_true")
    one = sub.add_parser("answer", parents=[common], help=(
        "do what the owner picked in iaso's question about an idea"))
    one.add_argument("idea")
    one = sub.add_parser("close", parents=[common], help="close an idea with its reason")
    one.add_argument("idea")
    one.add_argument("--reason", default="")
    one.add_argument("--repeats", help="the idea it repeats")
    one = sub.add_parser("restore", parents=[common], help=(
        "bring a closed idea back whole, when the owner asks for it"))
    one.add_argument("idea")
    sub.add_parser("next", parents=[common], help=(
        "the question that proposes the first idea in order"))
    one = sub.add_parser("start", parents=[common], help=(
        "open a session on the idea the owner said yes to"))
    one.add_argument("idea")
    one.add_argument("--here", action="store_true", help=(
        "in this terminal, where no window can be opened (for the owner)"))
    sub.add_parser("old", parents=[common], help=(
        "the one question about the owner's ideas untouched for 60 days"))
    one = sub.add_parser("research", parents=[common], help=(
        "save what was found: {findings: [{fact, source}], effort, risk, verdict}"))
    one.add_argument("idea")
    one.add_argument("--file", required=True)
    one = sub.add_parser("link", parents=[common], help=(
        "link an idea to the record, file, fault or known issue it is about"))
    one.add_argument("idea")
    one.add_argument("to")
    one.add_argument("--remove", action="store_true", help="take that link away")
    return parser


def _question(question: Mapping[str, Any], then: str) -> list[str]:
    return [f"iaso: ask the owner this with the question tool, exactly as given; then {then}",
            json.dumps(question, ensure_ascii=False, indent=1)]


def _rank(root: Path, args: argparse.Namespace) -> list[str]:
    with change(root) as rows:
        row = find(rows, args.idea)
        if args.priority is None:
            raise ValueError(f"name the priority: {', '.join(PRIORITIES)}")
        if args.ask:
            return _question(rank_question(row, args.priority, args.reason),
                             f"iaso ideas answer {row['id']}")
        rank(row, args.priority, args.reason)
        return [f"{row['id']} is at {row['priority']}"]


def _link(root: Path, args: argparse.Namespace) -> list[str]:
    with change(root) as rows:
        row = find(rows, args.idea)
        if args.remove:
            if all(x["to"] != args.to for x in row["links"]):
                raise ValueError(f"{row['id']} has no link to {args.to}")
            _touch(row, links=[x for x in row["links"] if x["to"] != args.to])
            return [f"{row['id']} is no longer linked to {args.to}"]
        return [f"{row['id']} is linked to the {link(root, row, args.to)} {args.to}"]


def _answer(root: Path, args: argparse.Namespace) -> list[str]:
    with change(root) as rows:
        return answer(root, rows, args.idea)


def _close(root: Path, args: argparse.Namespace) -> list[str]:
    with change(root) as rows:
        row = find(rows, args.idea)
        if args.repeats:
            find(rows, args.repeats)
            if args.repeats == row["id"]:
                raise ValueError("an idea does not repeat itself")
        close(row, ": ".join(filter(None, [args.repeats and f"repeats {args.repeats}",
                                           args.reason])))
    return [f"{row['id']} is closed: {row['closed']['reason']}"]


def _restore(root: Path, args: argparse.Namespace) -> list[str]:
    with change(root) as rows:
        restore(find(rows, args.idea))
    return [f"{args.idea} is open again"]


def _old_ones(root: Path, args: argparse.Namespace) -> list[str]:
    with change(root) as rows:
        question = old_question(rows)
        if question is None:
            return ["nothing of the owner's is old"]
        return _question(question, f"iaso ideas answer {question['header']}")


def _next(root: Path, args: argparse.Namespace) -> list[str]:
    with change(root) as rows:
        first = next(iter(ordered(rows)), None)
        if first is None:
            return ["no open idea to propose"]
        with contextlib.suppress(ValueError):   # answered and not acted on yet: not asked twice
            if picked(root, json.loads(json.dumps(first)), "start")[0].startswith("Yes"):
                return [f"the owner said yes to {first['id']} already: iaso ideas start "
                        f"{first['id']}"]
        from iaso.workcopy import main_root

        return _question(start_question(main_root(root), first),
                         f"on their yes only, iaso ideas start {first['id']}")


def _start(root: Path, args: argparse.Namespace) -> list[str]:
    return start(root, args.idea, args.here)


def _research(root: Path, args: argparse.Namespace) -> list[str]:
    found = checked_research(json.loads(Path(args.file).read_text("utf-8")))
    with change(root) as rows:
        row = find(rows, args.idea)
        _touch(row, research=found)
    return [f"{row['id']}: the research is saved ({found['verdict']})"]


def run(command: str, argv: list[str]) -> int:
    args = _parser().parse_args(argv)
    root = Path(getattr(args, "root", None) or Path.cwd())
    try:
        if args.action == "show":
            row = find(load(root), args.idea)
            out = shown(row) + [f"recheck: {what}" for what in
                                recheck(root, [row]).get(row["id"], [])]
        elif args.action:
            out = {"add": _add, "rank": _rank, "research": _research,
                   "link": _link, "answer": _answer, "close": _close, "restore": _restore,
                   "old": _old_ones, "next": _next, "start": _start}[args.action](root, args)
        else:
            nothing = "no closed idea" if args.closed else "no open idea"
            rows = load(root)
            out = lines(rows, args.closed, recheck(root, rows)) or [nothing]
    except (OSError, ValueError) as exc:
        print(f"iaso: {exc}", file=sys.stderr)
        return 1
    print("\n".join(out))
    return 0
