"""SR-743: where no judge is set up, the owner reads the texts that hold a landing and approves them
with one click. The question is iaso's own and shows each text in full. It is kept apart from the
landing's other question (``one_question``), which never approves a text no judge has read: a
mistake in a shared path could turn that click into an approval of unread texts."""

from __future__ import annotations

import re
import textwrap
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any

import yaml

from iaso import levels
from iaso.boundary import one_question
from iaso.present.owner_text import ASKABLE

HEAD = ("No judge is set up on this machine, so nobody checks these requirements against your "
        "words: you are the only one who reads them. They hold the landing. Approve each one "
        "exactly as it is written here?")
TAIL = "You can take a yes back later: type /iaso undo and the name in round brackets."
OPTIONS = [
    {"label": "Yes, approve what is written here", "description":
     "Each text shown counts as approved by you and stops holding the landing. A later rewording "
     "needs your yes again."},
    {"label": "No, keep the landing held", "description": "Nothing is approved. Each one waits."},
    {"label": "Change it first", "description": "Nothing is approved. Say what should be "
     "different; the agent rewrites it and asks you again."}]
YES = OPTIONS[0]["label"]
CALL_MAX = 4        # the question tool takes so many questions at once


def applies(core: Any) -> bool:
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


def asked(logged: Mapping[str, Any]) -> bool:
    return str(logged.get("question") or "").startswith(HEAD)


def _field(name: str, value: Any) -> list[str]:
    """A field of a record, in words when it has the usual form and as the file says it when not:
    an empty value or an odd key says something too, to an agent that reads the file."""
    if name == "examples" and isinstance(value, list) and all(
            isinstance(e, Mapping) and set(e) == {"id", "given", "when", "then"}
            and all(isinstance(v, str) for v in e.values()) for e in value):
        return ["{id}: given {given}, when {when}, then {then}".format(**e) for e in value]
    if isinstance(value, str) and value.strip():
        return [f"{name}: {value}"]
    return yaml.safe_dump({name: value}, allow_unicode=True, sort_keys=False,
                          width=float("inf")).splitlines()


def _in_full(core: Any, record_id: str) -> str:
    """All the yes approves: every field the record's hash covers and the text under them, so
    nothing can be approved without being shown. "" when it holds what cannot be seen."""
    from iaso.model import UNHASHED

    index = core.index()
    record = index[record_id]
    lines = [line for key, value in record.fields.items() if key not in {*UNHASHED, "id", "title"}
             for line in _field(str(key), value)]
    lines += record.body.splitlines()
    later = [f"replaces {index[i].title if i in index else i}" for link in record.links
             if link.kind == "supersedes" and (i := link.target.record)]
    if record.kind == "requirement":
        later.append("checked by: " + str((record.fields.get("proof") or {}).get("plan")
                                          or "no proof is named"))
    # not in the hash, so the yes does not hold them
    lines += [f"{line} (this line may change later without your yes)" for line in later]
    if _unseen(" ".join([record.title, *lines, *map(str, _texts(record.fields))])):
        return ""
    return "\n".join([f"- {' '.join(record.title.split())} ({record_id}) "
                      f"[{one_question._code(record_id, record.hash)}]",
                      *(f"  {' '.join(line.split())}" for line in lines if line.strip())])


# blank or unseen although Python calls them printable
_BLANK = re.compile("[\u034f\u115f\u1160\u17b4\u17b5\u180b-\u180f\u2800\u3164\ufe00-\ufe0e"
                    "\uffa0\ufffc\U00013440\U00016fe4\U0001bc9d\U0001d159\U000e0100-\U000e01ef]")
# what some scripts and emoji need: one joiner, never beside a plain letter
_JOINER = re.compile("(?<=[^\\x00-\\x7f\u200c\u200d])[\u200c\u200d](?=[^\\x00-\\x7f\u200c\u200d])")


def _texts(value: Any) -> Iterable[Any]:
    """Every key and value in ``value``, as it is."""
    if isinstance(value, Mapping):
        for key, part in value.items():
            yield key
            yield from _texts(part)
    elif isinstance(value, list):
        for part in value:
            yield from _texts(part)
    else:
        yield value


def _unseen(text: str) -> bool:
    """Whether ``text`` holds a character the owner would not see."""
    return bool(_BLANK.search(text)) or not _JOINER.sub("", " ".join(text.split())).isprintable()


def _question(rows: Iterable[str]) -> str:
    return "\n".join([HEAD, *rows, TAIL])


_PART = re.compile(r"^- .* \[([0-9a-f]{12})\]: part (\d+) of (\d+)$", re.M)


def _part(question: str) -> tuple[str, int, int]:
    """The code, the number and the count of the part ``question`` shows; a whole one is 1 of 1."""
    found = _PART.search(question)
    return (found[1], int(found[2]), int(found[3])) if found else ("", 1, 1)


def _in_parts(row: str) -> list[str]:
    """A text too long for one question, over the questions of one call; [] when it is too long
    for that too. A line cut in two says so at both ends."""
    title, *lines = row.split("\n")
    room = ASKABLE - len(_question([f"{title}: part 1 of {CALL_MAX}", ""]))
    if room < ASKABLE // 4:     # nearly all of it title
        return []
    parts: list[list[str]] = [[]]
    for line in lines:
        cut = textwrap.wrap(line.strip(), room - 6, break_on_hyphens=False)
        for n, piece in enumerate(cut):
            piece = f"  {'… ' if n else ''}{piece}{' …' if n < len(cut) - 1 else ''}"
            if parts[-1] and len("\n".join([*parts[-1], piece])) > room:
                parts.append([])
            parts[-1].append(piece)
    return [_question([f"{title}: part {n} of {len(parts)}", *part])
            for n, part in enumerate(parts, 1)] if len(parts) <= CALL_MAX else []


def texts(core: Any, ids: Iterable[str]) -> tuple[list[str], list[tuple[str, str]]]:
    """The questions, each of a few records in full or of one part of a long one, and the records
    no question can show, with why. Left out as in the other question: what was replaced, waits on
    a choice, or a judge once found wrong."""
    ids = list(ids)
    rows, unread, _ = one_question._sort(core, ids)
    read = "\n".join(rows)
    whole: list[list[str]] = []
    parts: list[str] = []
    unshown = []
    for i in ids:
        if i not in unread and one_question._code(i, core.index()[i].hash) not in read:
            continue
        row = _in_full(core, i)
        if not row:
            unshown.append((i, "its text holds characters that cannot be seen. Remove them"))
        elif len(_question([row])) > ASKABLE:
            cut = _in_parts(row)
            parts += cut
            if not cut:
                unshown.append((i, f"its text is too long to show even in {CALL_MAX} questions. "
                                   "Say it in less, or split it"))
        elif whole and len(whole[-1]) < one_question.SHOWN \
                and len(_question([*whole[-1], row])) <= ASKABLE:
            whole[-1].append(row)
        else:
            whole.append([row])
    return [*map(_question, whole), *parts], unshown


def ask(core: Any, base: str | None, session: str) -> tuple[dict[str, Any] | None, list[str]]:
    """``one_question.ask`` on such a machine."""
    from iaso.understand import files

    if levels.level("merge.approval", core.root) != levels.BLOCK:
        return None, ["iaso: no judge is set up here and the landing is not held for it: nothing "
                      "is asked, and the requirements wait"]
    waiting = one_question.waiting(core, base)
    found, unshown = texts(core, waiting)
    said = one_question.left_out(one_question._sort(core, waiting)[2] + [
        (core.index()[i].title, why) for i, why in unshown])
    if not found:
        return None, [*said, "iaso: no requirement to ask about"]
    fit = CALL_MAX
    while fit < len(found) and _part(found[fit])[1] > 1:     # a text's parts stay in one call
        fit -= 1
    if len(found) > fit:
        said.append(f"iaso: {len(found) - fit} more questions like these follow: once these "
                    "are answered, run iaso spec ask again")
    files.write_json_atomic(
        files.session_dir(Path(core.root), session) / one_question.ASKED_FILE, {})
    return {"questions": [
        {"question": text, "header": f"Approve {n}/{len(found)}", "multiSelect": False,
         "options": OPTIONS} for n, text in enumerate(found[:fit], 1)]}, said


def _codes(logged: Mapping[str, Any]) -> list[str] | None:
    """``one_question.codes_of``; a note the owner typed beside the yes may say it means less."""
    return None if logged.get("note") else one_question.codes_of(logged, HEAD, TAIL, OPTIONS)


NOTHING = ("iaso: that yes approved nothing: a text changed since, the question was not the one "
           "iaso made, a part of it got no yes, a note stands beside the yes, or a judge is set up "
           "here and reads the texts itself. Do what the note says, tell the owner, then run iaso "
           "spec ask again")


def approve(core: Any, made_in: Sequence[tuple[Path, Path]],
            entries: Sequence[Mapping[str, Any]], digests: Sequence[str],
            lines: list[str]) -> list[Any]:
    """``one_question.approve`` for a yes to this question: the hook makes it again from the
    records, on a machine that still has no judge. The checkouts written to."""
    from iaso.api import open_core

    written = []
    for group in _groups([(e, d) for e, d in zip(entries, digests, strict=True) if asked(e)]):
        if not any(entry.get("answer") == YES for entry, _ in group):
            continue    # a no or a change: the landing stays held
        codes = _codes(group[0][0])
        if not applies(core) or not all(d and _codes(e) == codes for e, d in group):
            codes = None
        for root, path in made_in if codes else ():
            where = core if root == Path(core.root) else open_core(root)
            by_code = {one_question._code(i, r.hash): i for i, r in where.index().items()}
            ids = [by_code[c] for c in codes or () if c in by_code]
            if texts(where, ids)[0] != [entry["question"] for entry, _ in group]:
                continue
            one_question.log_yes(where, ids, group[0][1], "the owner's yes to the texts "
                                 "themselves, where no judge is set up", lines,
                                 [d for _, d in group] if len(group) > 1 else ())
            path.unlink(missing_ok=True)
            written.append(where)
            break
        else:
            lines.append(NOTHING)
    return written


def _groups(asked_: Sequence[tuple[Mapping[str, Any], str]]
            ) -> Iterable[list[tuple[Mapping[str, Any], str]]]:
    """The answers of one call as they belong together: the parts of one text in the order they
    were shown, every other question alone."""
    group: list[tuple[Mapping[str, Any], str]] = []
    for row in asked_:
        code, n, _ = _part(str(row[0]["question"]))
        if group and not (code and n > 1 and _part(str(group[0][0]["question"]))[0] == code):
            yield group
            group = []
        group.append(row)
    if group:
        yield group


def problem(payload: Mapping[str, Any], logged: Mapping[str, Any],
            answers: Mapping[str, Mapping[str, Any]]) -> str | None:
    """``one_question.problem`` for a yes to this question: to every part, where it has some."""
    cited = [logged] if _part(str(logged["question"]))[2] == 1 else [
        answers.get(str(d)) or {} for d in payload.get("answers") or ()]
    parts = [_part(str(a.get("question") or "")) for a in cited]
    whole = parts and parts == [(parts[0][0], n, len(parts)) for n in range(1, len(parts) + 1)]
    codes = [_codes(a) for a in cited]
    return one_question.covers(
        payload, codes[0] if whole and all(c == codes[0] for c in codes) else None)
