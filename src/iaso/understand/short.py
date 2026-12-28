"""The owner's words too long for the judge (SR-614 EX-2): one question gives a shorter version
of them and asks the owner to confirm or correct it.

Only the judge's input is shortened: the record keeps citing the whole messages and answers, and
approvals rest on those. A short version counts once the owner answered it, never before, and its
answer is no assent to the record (``premise.answer_entries`` leaves it out). The question's
``job`` (``short:<digests>``) names the words it stands for, and the logged answer keeps it."""

from __future__ import annotations

import dataclasses
import json
from collections.abc import Callable, Collection, Iterable, Mapping
from typing import Any

from iaso.contracts import Job
from iaso.present import owner_text
from iaso.understand import agents

JOB = "short:"
REFUSED_MAX = 2           # refused versions before the owner is asked for their own words
NOT_READ = (owner_text.SHORT_NO, owner_text.SHORT_TYPE, owner_text.SHORT_LEAVE)
SHORT_MAX = 1_700         # characters of a short version: with its question under the 2,000 shown
PART_MAX = 200_000        # characters given to the model at once: read whole, seams lose sense
schema: Mapping[str, Any] = {
    "id": "short.v1", "type": "object", "required": ["short"],
    "properties": {"short": {"type": "string"}}}


def is_short(asked: Any) -> bool:
    """Whether an answer's ``asked`` is about a short version of the owner's words."""
    return isinstance(asked, Mapping) and str(asked.get("job") or "").startswith(JOB)


def _name(digest: Any) -> str:
    return str(digest).removeprefix("sha256:")[:12]


def _words(given: Mapping[str, Any]) -> dict[str, Mapping[str, Any]]:
    """The whole messages and answers of a premise, by the start of their digest."""
    return {_name(s["digest"]): s for k in ("messages", "answers") for s in given.get(k) or ()
            if s.get("digest") and not s.get("partial")}


def _without(entry: Mapping[str, Any], names: Collection[str], *more: Mapping[str, Any]
             ) -> dict[str, Any]:
    given = dict(entry.get("premise") or {})
    for k in ("messages", "answers"):
        if k in given:
            given[k] = [s for s in given[k] if _name(s.get("digest")) not in names]
    given["messages"] = [*more, *(given.get("messages") or ())]
    return {**entry, "premise": given}


def _replies(core: Any) -> Iterable[tuple[list[str], Any, bool]]:
    """``(the words it stands for, the owner's answer, refused)``, the latest answer first."""
    from iaso.understand import premise

    _, bound, answers, history = premise._answer_data(core.events())
    withdrawn = {source for source, _ in history.inactive}
    for e in reversed(answers):
        p = e.payload
        asked = premise.merge_asked(p.get("asked"), bound.get(e.digest) or {})
        if is_short(asked) and e.digest not in withdrawn \
                and not p.get("non_answer") and not p.get("study"):
            said = " ".join(str(p.get("option") or p.get("answer") or "").split())
            yield str(asked["job"])[len(JOB):].split(","), e, said in NOT_READ


def fold(core: Any, entry: Mapping[str, Any]) -> dict[str, Any]:
    """``entry`` with the long words the owner answered a short version of read through it."""
    from iaso.understand import premise

    out = dict(entry)
    for names, reply, refused in _replies(core):
        words = _words(out.get("premise") or {})
        if refused or not words.keys() >= set(names):
            continue
        # dated as the words it stands for: it is no newer than what the owner said after them
        date = max(str(words[n].get("date") or "") for n in names)
        said = premise.said_on(core, reply).get("date", "")
        out = _without(out, names, {
            "short": True, **({"date": date} if date else {}),
            "text": f"{reply.payload.get('question')}\n\nThe owner's answer"
                    f"{f' on {said}' if said else ''}: {premise.reply_text(core, reply.payload)}"})
    return out


def _longest(entry: Mapping[str, Any], size: Callable[[Mapping[str, Any]], int], limit: int
             ) -> list[str]:
    """The owner's longest words to shorten, until the rest takes half the limit (so the next
    answer does not ask again); none when shortening them all would not make the record fit."""
    words = _words(entry.get("premise") or {})
    out: list[str] = []
    for name in sorted(words, key=lambda n: len(str(words[n])), reverse=True):
        if size(_without(entry, out)) <= limit // 2:
            break
        out.append(name)
    # the question's own frame and the owner's correction need room too
    return sorted(out) if out and size(_without(entry, out)) + 2 * SHORT_MAX <= limit else []


def _text(words: Iterable[Mapping[str, Any]]) -> str:
    """The words in the order the owner gave them, each with its date and its question."""
    out = []
    for s in sorted(words, key=lambda s: str(s.get("date") or "")):
        asked = f"They were asked: {s['question']}\n" if s.get("question") else ""
        out.append(f"[{s.get('date') or 'date unknown'}] {asked}The owner said: "
                   f"{s.get('text') or s.get('answer') or ''}")
    return "\n\n".join(out)


def _parts(text: str) -> list[str]:
    out = []
    while len(text) > PART_MAX:
        cut = text.rfind("\n", 1, PART_MAX)
        cut = cut if cut > 0 else PART_MAX
        out.append(text[:cut])
        text = text[cut:]
    return [*out, text]


def _draft(dispatcher: Any, job: Job, words: Iterable[Mapping[str, Any]],
           refused: list[str]) -> str:
    """The model's short version of all of ``words``, read in parts when they are too long for
    one call; '' when it gave none short enough. Raises ``DispatchError``."""
    parts = _parts(_text(words))
    while True:
        said = []
        for part in parts:
            sub = dataclasses.replace(job, kind="short", inputs={"words": part,
                                                                 "refused": refused})
            answer = dispatcher.run(sub, system=agents.load("short"), schema=schema,
                                    user=json.dumps(sub.inputs, ensure_ascii=False),
                                    on_step=lambda step: None)
            text = str(answer.get("short") or "").strip()
            if not text or len(text) > SHORT_MAX:
                return ""       # never cut: the record stays held
            said.append(text)
        if len(said) == 1:
            return said[0]
        parts = _parts("\n\n".join(said))


def ask(core: Any, job: Job, entries: Iterable[Mapping[str, Any]], dispatcher: Any,
        size: Callable[[Mapping[str, Any]], int], limit: int) -> set[str]:
    """Raise one question for each group of ``entries`` resting on the same long words; the ids
    of the records that now wait for the owner's answer. Raises ``DispatchError``."""
    from iaso.understand import judge

    groups: dict[str, list[Mapping[str, Any]]] = {}
    entries = list(entries)
    states = core.status([str(e["id"]) for e in entries])
    for entry in entries:
        if states[str(entry["id"])].confirmation == "confirmed":
            continue                # nothing about it waits for the owner
        names = _longest(entry, size, limit)
        if names:
            groups.setdefault(JOB + ",".join(names), []).append(entry)
    waiting = judge.unanswered_anywhere(core) if groups else []
    done: set[str] = set()
    for name, group in groups.items():
        records = {str(e["id"]): {"id": e["id"], "hash": e["hash"]} for e in group}
        held = next((q for q in waiting if q.get("job") == name), None)
        if held is not None:        # asked already: it now covers these versions too
            question = {**held, "records": [
                *(r for r in held.get("records") or () if r.get("id") not in records),
                *records.values()]}
        else:
            names = name[len(JOB):].split(",")
            refused = [e.payload for n, e, no in _replies(core) if no and set(n) & set(names)]
            if len(refused) > REFUSED_MAX:
                continue            # they were asked for their own words: never again
            if len(refused) == REFUSED_MAX:
                _, _, shown = str(refused[0].get("question")).partition("\n\n")
                asked = owner_text.SHORT_OWN_QUESTION.format(short=shown.rpartition("\n\n")[0])
                choices = ((owner_text.SHORT_TYPE, owner_text.SHORT_TYPE_MEANS),
                           (owner_text.SHORT_LEAVE, owner_text.SHORT_LEAVE_MEANS))
            else:
                text = _draft(dispatcher, job, [_words(group[0]["premise"])[n] for n in names], [
                    f"{p.get('question')}\nThe owner's reply: {p.get('answer') or p.get('text')}"
                    for p in refused])
                if not text:
                    continue
                asked = owner_text.SHORT_QUESTION.format(size=size(group[0]), limit=limit,
                                                         short=text)
                choices = ((owner_text.SHORT_YES, owner_text.SHORT_YES_MEANS),
                           (owner_text.SHORT_NO, owner_text.SHORT_NO_MEANS))
            key = judge.question_key(asked)
            if key in judge._answered_keys(core):
                continue
            question = {"key": key, "job": name, "records": list(records.values()),
                        "scope": "targeted", "principle": "", "blocking": False,
                        "diagram": False, "reword": False, "question": asked,
                        "header": owner_text.SHORT_HEADER, "options": [
                            {"label": label, "description": means}
                            for label, means in choices]}
        judge.add_question(core, job.session, question)
        done |= records.keys()
    return done
