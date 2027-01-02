"""SR-703 (EX-19 to EX-26, DEC-1235): one question to the owner approves the
requirements of large requests that hold a landing (SR-516). The judge reads each one first, and
the question lists those it found to match the owner's words, with any gap it noted and, for up to
``SHOWN`` of them, the text itself. The answer
hook makes the question again from the records, so only iaso's own words, about the texts as they
are, approve anything.

SR-743: on a machine with no judge at all (``no_judge``) the same question stands in for it: it says that
nobody compared the texts with the owner's words, and shows each one in full."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any

from iaso import levels

HEAD = ("These requirements hold the landing. The judge read each one and found that it matches "
        "your words, but could not approve it by itself; any gap it noted is beside it. Approve "
        "them all, exactly as they are written now?")
TAIL = "To read one first, type /iaso explain and its title."
YES = "Yes, approve them all"
SHOWN = 3      # up to so many, each requirement's text stands in the question itself
ASKED_FILE = "one_question.json"   # per session: the question was made in this checkout
OPTIONS = [
    {"label": YES, "description": "Each one listed is approved as it is written now and stops "
                                  "holding the landing. A later rewording needs approval again."},
    {"label": "No, keep the landing held", "description": "Nothing is approved. Each one waits "
                                                          "until it is reworded or approved."}]
# the same question where no judge is set up: a yes there is the only reading the texts get
ALONE_HEAD = ("No judge is set up on this machine, so nobody has compared these requirements with "
              "your words: you are the only one who reads them. They hold the landing. Approve "
              "each one exactly as it is written here?")
ALONE_TAIL = ("You can take a yes back later: type /iaso undo and the name in round brackets.")
ALONE_OPTIONS = [
    {"label": "Yes, approve what is written here", "description":
     "Each text shown counts as approved by you and stops holding the landing. A later rewording "
     "needs your yes again."},
    {"label": "No, keep the landing held", "description": "Nothing is approved. Each one waits."},
    {"label": "Change it first", "description": "Nothing is approved. Say what should be "
     "different; the agent rewrites it and asks you again."}]
FORMS = {HEAD: (TAIL, OPTIONS), ALONE_HEAD: (ALONE_TAIL, ALONE_OPTIONS)}
FULL_MAX = 4000     # shortcut: about one screen; raise it once a host scrolls a question
CALL_MAX = 4        # the question tool takes so many questions at once
_ROW = re.compile(r"^- .* \[([0-9a-f]{12})\](?:: .*)?$", re.M)
# the judge's guard findings (``judge._guard_findings``) that say a text is silent, not wrong
_GAPS = ((re.compile(r"a path outside a normal session leaves unsaid the guard: ([\w-]+)"),
          "does not mention"),
         (re.compile(r"the requirement (?:has no example of an attempt to get past|has an "
                     r"'attempt' example that only walks the normal path of) the guard: ([\w-]+)"),
          "no example of an attempt to get past"))


def _code(record_id: str, version: str) -> str:
    return hashlib.sha256(f"{record_id} {version}".encode()).hexdigest()[:12]


def _gap(verdict: Mapping[str, Any]) -> str | None:
    """The gaps to show beside a requirement the judge found to match the owner's words ("" for
    none), or None when it did not find that."""
    from iaso.guards import say

    if verdict.get("contradicts") or verdict.get("verdict") not in ("supported", "beyond"):
        return None
    found: dict[str, list[str]] = {}
    for line in verdict.get("beyond") or ():
        hit = next(((how, m[1]) for rx, how in _GAPS if (m := rx.fullmatch(line))), None)
        if hit is None:
            return None
        found.setdefault(hit[0], []).append(say(hit[1]))
    if verdict["verdict"] == "beyond" and not found:
        return None
    return "; ".join(f"{how}: {', '.join(guards)}" for how, guards in found.items())


def no_judge(core: Any) -> bool:
    """Whether this machine has no model that could judge a record: none installed and no key, or
    the one the owner's own settings name is missing. A project's settings alone never say so, or
    an agent could trade the judge for a tired click; nor does a judge that is only slow, out of
    credit or unreachable. The answer hook asks this again, in the host's own environment."""
    from iaso.contracts import NoModel
    from iaso.understand.dispatch import configured

    def missing(settings_of: Any) -> bool:
        try:
            return configured(settings_of, role="verdict").available() is not None
        except NoModel:
            return True

    return missing(None) and missing(core)


def _in_full(core: Any, record_id: str) -> str:
    """The record as the row of a question no judge's reading stands behind."""
    from iaso.readback import record_lines

    record = core.index()[record_id]
    lines = [line.removeprefix(record_id).lstrip(":/ ") for line in record_lines(record)]
    if record.kind == "decision":
        lines.insert(0, str(record.fields.get("question") or ""))
    lines.append("Checked by: " + str((record.fields.get("proof") or {}).get("plan") or "no proof"
                                      " is named") if record.kind == "requirement" else "")
    return "\n".join([f"- {' '.join(record.title.split())} ({record_id}) "
                      f"[{_code(record_id, record.hash)}]",
                      *(f"  {' '.join(line.split())}" for line in lines if line.strip())])


def _alone(core: Any, ids: Iterable[str]) -> tuple[list[str], list[str]]:
    """The questions, each of a few records in full, and the records too long for one."""
    parts: list[list[str]] = []
    long = []
    for i in ids:
        row = _in_full(core, i)
        if len(row) > FULL_MAX:
            long.append(i)
        elif parts and len(parts[-1]) < SHOWN and len("\n".join([*parts[-1], row])) <= FULL_MAX:
            parts[-1].append(row)
        else:
            parts.append([row])
    return ["\n".join([ALONE_HEAD, *rows, ALONE_TAIL]) for rows in parts], long


def _sort(core: Any, ids: Iterable[str]) -> tuple[list[str], list[str], list[tuple[str, str]]]:
    """``ids`` as the question's rows, those the judge has not read as they are now, and those
    left out, each with why."""
    from iaso.awareness.answer import early_decisions
    from iaso.query import superseded_ids

    index = core.index()
    gone = superseded_ids(index)
    ids = list(ids)
    early = [e for e in early_decisions(index)
             if e.dec not in gone and (e.dec in ids or e.record in ids)]
    settled = core.status([e.dec for e in early]) if early else {}
    clash = {i for e in early if settled[e.dec].confirmation != "confirmed"
             for i in (e.dec, e.record)}
    read = {(e.payload.get("id"), e.payload.get("hash")): e.payload
            for e in core.events() if e.kind == "verdict"}
    rows, unread, out = [], [], []
    for i in ids:
        record = index[i]
        title = " ".join(record.title.split())
        verdict = read.get((i, record.hash))
        if i in gone:
            out.append((title, "a newer one replaced it"))
        elif i in clash:
            out.append((title, "it waits on a choice between two versions"))
        elif verdict is None:
            unread.append(i)
        elif (gap := _gap(verdict)) is None:
            out.append((title, "the judge did not find that it matches the owner's words"))
        else:
            text = " ".join(str(record.fields.get("statement") or "").split())
            rows.append(f"- {title} [{_code(i, record.hash)}]" + (f": {gap}" if gap else "")
                        + (f"\n  {text}" if text else ""))
    return rows, unread, out


def _text(rows: Sequence[str]) -> str:
    if len(rows) > SHOWN:       # too long to read in one question: the titles alone
        rows = [row.partition("\n")[0] for row in rows]
    return "\n".join([HEAD, *rows, TAIL])


def ask(core: Any, base: str | None, session: str) -> tuple[dict[str, Any] | None, list[str]]:
    """The question for the question tool, or None, and what the agent is told with it.
    ``base``: what the landing goes into (default: the default branch)."""
    from iaso.boundary.premerge import default_branch_of
    from iaso.boundary.report import _unapproved_sets
    from iaso.merge import _git
    from iaso.understand import files

    alone = no_judge(core)
    if alone and levels.level("merge.approval", core.root) != levels.BLOCK:
        return None, ["iaso: no judge is set up here and the landing is not held for it: nothing "
                      "is asked, and the requirements wait"]
    if not alone and levels.level("ask.judge", core.root) == levels.BLOCK:
        return None, ["iaso: here the judge asks the owner about each requirement: none is "
                      "approved with one question"]
    fork = _git(core, "merge-base", base or default_branch_of(Path(core.root)), "HEAD").strip()
    paths = _git(core, "diff", "--name-only", "-z", fork).split("\0")
    sets = _unapproved_sets(core, fork, paths)
    waiting = list(dict.fromkeys(i for s in sets for i in s["waiting"]))
    rows, unread, out = _sort(core, waiting)
    said = [f'iaso: not in the question, still holds the landing: "{t}": {why}' for t, why in out]
    texts: list[str] = []
    if unread and alone:
        texts, long = _alone(core, unread)
        said += [f'iaso: not in the question, still holds the landing: "{core.index()[i].title}": '
                 f"its text is over {FULL_MAX} characters, too long to show in one question. Say "
                 "it in less, or split it" for i in long]
    elif unread:
        from iaso.understand import judge, queue

        job = judge.build(core, session, records=unread)
        if job is not None:
            queue.enqueue(core, job)
        return None, [*said, f"iaso: the judge reads {len(unread)} of them first "
                             f"({', '.join(unread)}); ask again once it has"]
    questions = [_question(_text(rows))] if rows else []
    questions += [_question(text, f"Approve {n}/{len(texts)}") for n, text in enumerate(texts, 1)]
    if not questions:
        return None, [*said, "iaso: no requirement to ask about"]
    if len(questions) > CALL_MAX:
        said.append(f"iaso: {len(questions) - CALL_MAX} more questions like these follow: once "
                    "these are answered, run iaso spec ask again")
    # says only in which checkout to look: the hook trusts nothing in it
    files.write_json_atomic(files.session_dir(Path(core.root), session) / ASKED_FILE, {})
    return {"questions": questions[:CALL_MAX]}, said


def _question(text: str, header: str = "Approve all") -> dict[str, Any]:
    return {"question": text, "header": header, "multiSelect": False,
            "options": FORMS[text.partition("\n")[0]][1]}


def _codes(payload: Mapping[str, Any]) -> list[str] | None:
    """The codes of what ``payload``, an answered question, listed; None when it is not iaso's
    own question answered yes."""
    text = str(payload.get("question") or "")
    head = _head(payload)
    if head not in FORMS:
        return None
    tail, options = FORMS[head]
    codes = _ROW.findall(text)
    texts = [line for line in text.splitlines() if line.startswith("  ")]
    ours = (text.startswith(head + "\n- ") and text.endswith("\n" + tail)
            and len(text.splitlines()) == len(codes) + len(texts) + 2)
    return codes if ours and payload.get("answer") == options[0]["label"] \
        and payload.get("options") == options else None


NOTHING = ("iaso: that yes approved nothing: a requirement changed since, the question was not "
           "the one iaso made, or a judge is set up here and reads them itself. Tell the owner, "
           "then run iaso spec ask again and put its question to them unchanged")


def approve(core: Any, made_in: Sequence[tuple[Path, Path]],
            entries: Sequence[Mapping[str, Any]], digests: Sequence[str],
            lines: list[str]) -> list[Any]:
    """The answer hook's: a yes approves what its question listed, in the checkout that made it
    (``made_in``: its root and ``ASKED_FILE``), when that checkout's records still make the same
    question, word for word. The approval cites the logged answer. The checkouts written to."""
    from iaso.api import open_core
    from iaso.approvals import approval_items

    written = []
    for entry, digest in zip(entries, digests, strict=True):
        head = _head(entry)
        if head not in FORMS or entry.get("answer") != FORMS[head][1][0]["label"]:
            continue    # another question, or a no: the landing stays held
        alone = head == ALONE_HEAD
        counts = no_judge(core) if alone else levels.level(
            "ask.judge", core.root) != levels.BLOCK
        codes = _codes(entry) if digest and counts else None
        for root, path in made_in if codes else ():
            where = core if root == Path(core.root) else open_core(root)
            by_code = {_code(i, r.hash): i for i, r in where.index().items()}
            ids = [by_code[c] for c in codes if c in by_code]
            rows, unread, _ = _sort(where, ids)
            if entry["question"] not in (_alone(where, unread)[0] if alone and not rows
                                         else [_text(rows)]):
                continue
            where.log_append("events", "approval", {
                "records": approval_items(where, ids), "by": "owner-answer",
                "prompt_digest": None, "quote": None, "quote_digest": None, "affirmation": None,
                "stated_set": None, "note": "the owner's yes to the landing's one question",
                "answer": {"digest": digest}})
            path.unlink(missing_ok=True)
            written.append(where)
            lines.append(f"iaso: the owner approved {', '.join(ids)}, as they are written now")
            break
        else:
            lines.append(NOTHING)
    return written


def problem(payload: Mapping[str, Any], logged: Mapping[str, Any]) -> str | None:
    """Why the logged answer does not carry this approval, or None (``confirm``)."""
    codes = _codes(logged)
    pinned = [_code(str(r.get("id")), str(r.get("hash"))) for r in payload.get("records") or ()]
    if codes is None or sorted(codes) != sorted(pinned):
        return "owner-answer approval covers more or less than the owner said yes to"
    return None


def asked(logged: Mapping[str, Any]) -> bool:
    return _head(logged) in FORMS


def _head(logged: Mapping[str, Any]) -> str:
    return str(logged.get("question") or "").partition("\n")[0]
