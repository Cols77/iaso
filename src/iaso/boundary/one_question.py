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


def _waiting(core: Any, base: str | None) -> list[str]:
    """What holds the landing of this branch in ``base`` for want of an approval."""
    from iaso.boundary.premerge import default_branch_of
    from iaso.boundary.report import _unapproved_sets
    from iaso.merge import _git

    fork = _git(core, "merge-base", base or default_branch_of(Path(core.root)), "HEAD").strip()
    paths = _git(core, "diff", "--name-only", "-z", fork).split("\0")
    sets = _unapproved_sets(core, fork, paths)
    return list(dict.fromkeys(i for s in sets for i in s["waiting"]))


def _left_out(out: Iterable[tuple[str, str]]) -> list[str]:
    return [f'iaso: not in the question, still holds the landing: "{t}": {why}' for t, why in out]


def ask(core: Any, base: str | None, session: str) -> tuple[dict[str, Any] | None, list[str]]:
    """The question for the question tool, or None, and what the agent is told with it.
    ``base``: what the landing goes into (default: the default branch)."""
    from iaso.boundary import no_judge
    from iaso.understand import files

    if no_judge.applies(core):      # SR-743: a question of its own
        return no_judge.ask(core, base, session)
    if levels.level("ask.judge", core.root) == levels.BLOCK:
        return None, ["iaso: here the judge asks the owner about each requirement: none is "
                      "approved with one question"]
    rows, unread, out = _sort(core, _waiting(core, base))
    said = _left_out(out)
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
    """The codes of what ``payload``, an answered question, listed; None when it is not iaso's
    own question answered yes."""
    from iaso.boundary import no_judge

    text = str(payload.get("question") or "")
    form = no_judge if no_judge.asked(payload) else None
    head, tail, options = (form.HEAD, form.TAIL, form.OPTIONS) if form else (HEAD, TAIL, OPTIONS)
    codes = _ROW.findall(text)
    texts = [line for line in text.splitlines() if line.startswith("  ")]
    ours = (text.startswith(head + "\n- ") and text.endswith("\n" + tail)
            and len(text.splitlines()) == len(codes) + len(texts) + 2)
    return codes if ours and payload.get("answer") == options[0]["label"] \
        and payload.get("options") == options else None


NOTHING = ("iaso: that yes approved nothing: a requirement changed since, the question was not "
           "the one iaso made, or the judge can read them here. Tell the owner, then run iaso "
           "spec ask again and put its question to them unchanged")


def approve(core: Any, made_in: Sequence[tuple[Path, Path]],
            entries: Sequence[Mapping[str, Any]], digests: Sequence[str],
            lines: list[str]) -> list[Any]:
    """The answer hook's: a yes approves what its question listed, in the checkout that made it
    (``made_in``: its root and ``ASKED_FILE``), when that checkout's records still make the same
    question, word for word. The approval cites the logged answer. The checkouts written to."""
    from iaso.api import open_core
    from iaso.approvals import approval_items
    from iaso.boundary import no_judge

    written = []
    for entry, digest in zip(entries, digests, strict=True):
        alone = no_judge.asked(entry)
        if not asked(entry) or entry.get("answer") != (no_judge.YES if alone else YES):
            continue    # another question, or a no: the landing stays held
        counts = no_judge.applies(core) if alone else levels.level(
            "ask.judge", core.root) != levels.BLOCK
        codes = _codes(entry) if digest and counts else None
        for root, path in made_in if codes else ():
            where = core if root == Path(core.root) else open_core(root)
            by_code = {_code(i, r.hash): i for i, r in where.index().items()}
            ids = [by_code[c] for c in codes if c in by_code]
            if entry["question"] not in (no_judge.texts(where, ids)[0] if alone
                                         else [_text(_sort(where, ids)[0])]):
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
    from iaso.boundary import no_judge

    return str(logged.get("question") or "").startswith(HEAD) or no_judge.asked(logged)
