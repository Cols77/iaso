"""SR-703 (EX-19 to EX-26, DEC-1235): one question to the owner approves the
requirements of large requests that hold a landing (SR-516). The judge reads each one first, and
the question lists those it found to match the owner's words, with any gap it noted and, for up to
``SHOWN`` of them, the text itself. The answer
hook makes the question again from the records, so only iaso's own words, about the texts as they
are, approve anything."""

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


def of_others(index: Mapping[str, Any], record: Any) -> list[str]:
    """What the record says it replaces or settles: the yes covers it too (SR-747)."""
    said = {"supersedes": "replaces", "decides": "settles"}
    return [f"{said[link.kind]} " + (" ".join(index[to].title.split()) if to in index else to)
            for link in record.links if link.kind in said and (to := link.target.record)]


def _sort(core: Any, ids: Iterable[str]) -> tuple[list[str], list[str], list[tuple[str, str]]]:
    """``ids`` as the question's rows, those the judge has not read as they are now, and those
    left out, each with why."""
    from iaso.awareness.answer import early_decisions
    from iaso.confirm import added_links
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
        elif verdict is None or added_links(core, record, verdict):
            unread.append(i)
        elif (gap := _gap(verdict)) is None:
            out.append((title, "the judge did not find that it matches the owner's words"))
        else:
            text = " ".join(str(record.fields.get("statement") or "").split())
            beside = "; ".join([*of_others(index, record), *([gap] if gap else [])])
            rows.append(f"- {title} [{_code(i, record.hash)}]" + (f": {beside}" if beside else "")
                        + (f"\n  {text}" if text else ""))
    return rows, unread, out


def _text(rows: Sequence[str]) -> str:
    if len(rows) > SHOWN:       # too long to read in one question: the titles alone
        rows = [row.partition("\n")[0] for row in rows]
    return "\n".join([HEAD, *rows, TAIL])


def waiting(core: Any, base: str | None) -> list[str]:
    """What holds the landing of this branch in ``base`` for want of an approval."""
    from iaso.boundary.premerge import default_branch_of
    from iaso.boundary.report import _unapproved_sets
    from iaso.merge import _git

    fork = _git(core, "merge-base", base or default_branch_of(Path(core.root)), "HEAD").strip()
    paths = _git(core, "diff", "--name-only", "-z", fork).split("\0")
    sets = _unapproved_sets(core, fork, paths)
    return list(dict.fromkeys(i for s in sets for i in s["waiting"]))


def left_out(out: Iterable[tuple[str, str]]) -> list[str]:
    return [f'iaso: not in the question, still holds the landing: "{t}": {why}' for t, why in out]


def ask(core: Any, base: str | None, session: str) -> tuple[dict[str, Any] | None, list[str]]:
    """The question for the question tool, or None, and what the agent is told with it.
    ``base``: what the landing goes into (default: the default branch)."""
    from iaso.understand import files

    if levels.level("ask.judge", core.root) == levels.BLOCK:
        return None, ["iaso: here the judge asks the owner about each requirement: none is "
                      "approved with one question"]
    rows, unread, out = _sort(core, waiting(core, base))
    said = left_out(out)
    if unread:
        from iaso.understand import judge, queue

        job = judge.build(core, session, records=unread)
        if job is not None:
            queue.enqueue(core, job)
        return None, [*said, f"iaso: the judge reads {len(unread)} of them first "
                             f"({', '.join(unread)}); ask again once it has"]
    if not rows:
        return None, [*said, "iaso: no requirement to ask about"]
    # says only in which checkout to look: the hook trusts nothing in it
    files.write_json_atomic(files.session_dir(Path(core.root), session) / ASKED_FILE, {})
    return {"questions": [{"question": _text(rows), "header": "Approve all",
                           "multiSelect": False, "options": OPTIONS}]}, said


def _codes(payload: Mapping[str, Any]) -> list[str] | None:
    """``codes_of`` this question."""
    return codes_of(payload, HEAD, TAIL, OPTIONS)


def codes_of(payload: Mapping[str, Any], head: str, tail: str,
             options: Sequence[Mapping[str, str]]) -> list[str] | None:
    """The codes of what ``payload``, an answered question, listed; None when it is not iaso's
    own question answered yes."""
    text = str(payload.get("question") or "")
    codes = _ROW.findall(text)
    texts = [line for line in text.splitlines() if line.startswith("  ")]
    # a preview the agent added could say beside the yes that it means something else
    ours = (not payload.get("preview")
            and text.startswith(head + "\n- ") and text.endswith("\n" + tail)
            and len(text.splitlines()) == len(codes) + len(texts) + 2)
    return codes if ours and payload.get("answer") == options[0]["label"] \
        and payload.get("options") == options else None


NOTHING = ("iaso: that yes approved nothing: a requirement changed since, or the question was not "
           "the one iaso made. Tell the owner, then run iaso spec ask again and put its question "
           "to them unchanged")


def approve(core: Any, made_in: Sequence[tuple[Path, Path]],
            entries: Sequence[Mapping[str, Any]], digests: Sequence[str],
            lines: list[str]) -> list[Any]:
    """The answer hook's: a yes approves what its question listed, in the checkout that made it
    (``made_in``: its root and ``ASKED_FILE``), when that checkout's records still make the same
    question, word for word. The approval cites the logged answer. The checkouts written to."""
    from iaso.api import open_core

    written = []
    for entry, digest in zip(entries, digests, strict=True):
        if not asked(entry) or entry.get("answer") != YES:
            continue    # another question, or a no: the landing stays held
        codes = _codes(entry) if digest and levels.level(
            "ask.judge", core.root) != levels.BLOCK else None
        for root, path in made_in if codes else ():
            where = core if root == Path(core.root) else open_core(root)
            by_code = {_code(i, r.hash): i for i, r in where.index().items()}
            ids = [by_code[c] for c in codes if c in by_code]
            if entry["question"] != _text(_sort(where, ids)[0]):
                continue
            log_yes(where, ids, digest, "the owner's yes to the landing's one question", lines)
            path.unlink(missing_ok=True)
            written.append(where)
            break
        else:
            lines.append(NOTHING)
    return written


def log_yes(where: Any, ids: Sequence[str], digest: str, note: str, lines: list[str],
            parts: Sequence[str] = ()) -> None:
    """``parts``: every answer the approval needs, where one question could not show it all."""
    from iaso.approvals import approval_items

    where.log_append("events", "approval", {
        "records": approval_items(where, ids), "by": "owner-answer", "prompt_digest": None,
        "quote": None, "quote_digest": None, "affirmation": None, "stated_set": None,
        "note": note, "answer": {"digest": digest}, **({"answers": [*parts]} if parts else {})})
    lines.append(f"iaso: the owner approved {', '.join(ids)}, as they are written now")


def problem(payload: Mapping[str, Any], logged: Mapping[str, Any],
            _answers: Mapping[str, Mapping[str, Any]]) -> str | None:
    """Why the logged answer does not carry this approval, or None (``confirm``)."""
    return covers(payload, _codes(logged))


def covers(payload: Mapping[str, Any], codes: Sequence[str] | None) -> str | None:
    pinned = [_code(str(r.get("id")), str(r.get("hash"))) for r in payload.get("records") or ()]
    if codes is None or sorted(codes) != sorted(pinned):
        return "owner-answer approval covers more or less than the owner said yes to"
    return None


def asked(logged: Mapping[str, Any]) -> bool:
    return str(logged.get("question") or "").startswith(HEAD)
