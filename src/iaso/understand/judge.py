"""The judge job kind (JUDGE, SR-102, spec 4.2).

A model independent of the coding agent is asked, for every record a capture wrote or changed
(one job per capture) or the backlog pass covers (one job per intent): *would the owner object
to this record, given their words?* The record's premise is the owner's whole logged message or
messages (``understand.premise``), the stored question for a short answer, and the parent
intent when the owner confirmed it, next to the owner's confirmed records it
relates to. Labelled assumptions are read against the owner's words (SR-497).

``apply`` logs one ``verdict`` per record (the score is the model's confidence for
``supported``, 0 otherwise), approves ``by: auto-model`` what the fast track takes, and writes
the judge model's questions about the owner's intent to ``judge_questions.json`` for the
question tool (SR-248, SR-267); a record no question covers waits with the waiting line
(SR-245). After a question round (the premise holds the owner's answers at the record's
version) a record is approved citing those answers, ``by: auto-model``, when the judge model says
the intent is clear (its confidence is logged, never compared, DEC-141); otherwise the next
questions follow. An escalated spec set
is one approval, written when every record of it is clear at its version (P6). No trial or
read-back card is raised (SR-252 EX-6). Each source of a judged premise (the owner's message,
a question-tool answer) is kept once as a ``pre-intent`` with its question, options and the
reply it answered, and every approval names those sources in its ``trail`` (SR-208, SR-209).
A record the owner's latest words contradict is sent back for the agent to reword (SR-209
EX-2). When the judge says an answer corrects its reading, one ``capture-error`` rejection
pins the record at the asked hash with the premise and the parts, a real 'no'
for calibration (SR-252 EX-4). It returns the log entries: the worker writes them.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
from collections.abc import Callable, Collection, Mapping, Sequence
from datetime import UTC, datetime
from functools import cache, cached_property, partial
from pathlib import Path
from typing import Any

from iaso import guards, levels
from iaso.approvals import approval_items
from iaso.confirm import added_links
from iaso.contracts import Applied, Job
from iaso.guards import NORMAL_GUARDS
from iaso.judgment.verdict import BY
from iaso.paths import state_dir
from iaso.present import owner_text
from iaso.trace import of_others, record_links
from iaso.understand import backlog, evidence, files, premise
from iaso.understand import verdict as verdict_cascade
from iaso.understand import words as wording

kind = "judge"
SCHEMA_ID = "judge.v1"
HERE = Path(__file__).resolve().parent
KINDS_JUDGED = ("intent", "requirement", "decision")
RELATED_MAX = 12
TEXT_WIDTH = 1200
VERDICTS = ("supported", "beyond", "contradicts", "waiting")
UNCLEAR = ("it agrees with what the owner typed, but iaso could not read that reply as a clear "
           "answer, so nothing is approved on it")
QUESTIONS_FILE = "judge_questions.json"
REWORDED_FILE = "reworded.json"     # SR-362: the agent's wording of the judge's questions
HEADER_MAX = 12          # the question tool's chip
_MARKER = re.compile(r"\s*\(recommended\)", re.IGNORECASE)
_IASO_WORDS = re.compile(r"\b(?:proposed|settled|trial|records?|judge[sd]?)\b",
                          re.IGNORECASE)
_LEFT_IN = re.compile(r"(?<![\w-])(?:INT|SR|DEC|FEAT|NC|IC)-\d+|sha256:"
                      r"|\b[0-9a-f]{12,}\b")      # a record id or a digest left in


def _load_schema() -> Mapping[str, Any]:
    try:
        data = json.loads((HERE / "schemas" / "judge.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    return {"id": SCHEMA_ID, **data}


# SR-299 EX-2, DEC-208: one lenient format, given to the model and checked by the worker: a
# question needs only its text. The judge's instructions ask for its records and 2-4 options;
# a question short of them never rejects the whole answer: ``apply`` fills the records, and the
# cascade retries the question once, then writes a debug case.
schema: Mapping[str, Any] = _load_schema()


# --------------------------------------------------------------------------- record texts


def _flat(value: Any) -> str:
    return " ".join(str(value or "").split())


def _items(raw: Any) -> list[str]:
    from iaso.understand.claim import _items

    return _items(raw)


def record_text(record: Any, *, examples: bool = True) -> str:
    """What a record asserts as the owner's (assumptions are not part of it)."""
    fields = record.fields
    if record.kind == "intent":
        lines = [_flat(fields.get("readback") or record.title)]
        lines += [f"{topic}: {said}" for topic, said in (fields.get("problem") or {}).items()]
        lines += [f"will: {w}" for w in _items(fields.get("will"))]
        lines += [f"won't: {w}" for w in _items(fields.get("wont"))]
        return "\n".join(lines)
    if record.kind == "requirement":
        lines = [_flat(fields.get("statement") or record.title)]
        lines += [f"{e.id}: given {e.given}, when {e.when}, then {e.then}"
                  for e in record.examples if examples]
        # SR-500: a path's guard table is part of what the requirement says
        lines += [f"guard {g}: {t}" for g, t in (fields.get("guards") or {}).items()
                  if isinstance(fields.get("guards"), Mapping)]
        return "\n".join(lines)
    if record.kind == "decision":
        return f"question: {_flat(fields.get('question'))}\nchosen: {_flat(fields.get('chosen'))}"
    return _flat(record.title)


def _clip(text: str, width: int = TEXT_WIDTH) -> str:
    return text if len(text) <= width else text[: width - 3].rstrip() + "..."


def _related(core: Any, record: Any, index: Mapping[str, Any],
             statuses: Mapping[str, Any]) -> list[dict[str, str]]:
    """The owner's confirmed records ``record`` relates to: those its text names (its claims
    rest on them, so they come before the limit), those it links to, those linking to it, and
    the requirements of its feature."""
    from iaso.capture.escalation import RECORD_IDS

    near: list[str] = []

    def add(record_id: str) -> None:
        if record_id != record.id and record_id in index and record_id not in near:
            near.append(record_id)

    for named in RECORD_IDS.findall(record_text(record)):
        add(named)
    for link in record.links:
        if link.target.record:
            add(link.target.record)
    for other in index.values():
        if any(link.target.record == record.id for link in other.links):
            add(other.id)
    feature = record.fields.get("feature")
    if feature:
        for other in index.values():
            if other.kind == record.kind and other.fields.get("feature") == feature:
                add(other.id)
    out: list[dict[str, str]] = []
    for record_id in near:
        state = statuses.get(record_id)
        if state is None or state.confirmation != "confirmed":
            continue
        out.append({"id": record_id, "status": "confirmed",
                    "text": _clip(record_text(index[record_id]), 600)})
        if len(out) >= RELATED_MAX:
            break
    return out


def entry_for(core: Any, record: Any, statuses: Mapping[str, Any],
              known: Mapping[str, Mapping[str, Any]] | None = None,
              sources: evidence.Sources | None = None) -> dict[str, Any]:
    """The judge input of one record."""
    index = core.index()
    text = record_text(record)
    given = premise.premise_of(core, record, statuses=statuses, known=known,
                               verified_only=True).as_input()
    if sources is not None:
        given.pop("answers", None)
        linked = sources.linked(record)
        if linked:
            given["answers"] = linked
    if unclear := premise.unclear_on(core, record, given.get("answers") or ()):
        given["unclear"] = unclear
    return {"id": record.id, "hash": record.hash, "kind": record.kind,
            "text": text + _said_of_others(record, index), "links": record_links(record),
            "assumptions": _items(record.fields.get("assumptions")),
            "guards": list(NORMAL_GUARDS),     # SR-496: the list a new path is read against
            "premise": given,
            "related": _related(core, record, index, statuses)}


def _said_of_others(record: Any, index: Mapping[str, Any]) -> str:
    """What the record says it replaces or settles, which its own text does not show."""
    said = {"supersedes": "It replaces", "decides": "It settles"}
    return "".join(
        f"\n{said[link.kind]} {link.target.record}: "
        f"{_clip(record_text(index[link.target.record]), 300)}" for link in record.links
        if link.kind in said and link.target.record in index)


def _with_others(question: dict[str, Any], index: Mapping[str, Any]) -> dict[str, Any]:
    """SR-747: ``question``, whose yes approves its records, says what they replace or settle."""
    said = [f"{i} also {said}." for i in question["records"] for said in of_others(index, index[i])]
    # in the principle too: an answer to the same question without them does not close this one
    return {**question, "approves": True, "question": " ".join([question["question"], *said]),
            "principle": "; ".join([question["principle"], *said])}


def _since(core: Any, record: Any, asked: Any) -> bool:
    """Whether ``record`` says it replaces or settles something since that question, whose yes
    would approve it, was made. One from before questions noted the links says nothing."""
    return any(link.startswith(("supersedes ", "decides "))
               for item in (asked or {}).get("records") or ()
               if isinstance(item, Mapping) and item.get("id") == record.id
               and item.get("hash") == record.hash
               for link in added_links(core, record, item))


def left_to_iaso(core: Any) -> list[Mapping[str, Any]]:
    """What the owner left to iaso ("your call") and has not taken back since: the entries."""
    from iaso.words import events_of

    left: dict[str, Mapping[str, Any]] = {}
    for e in events_of(core, ("question-withdrawn", "answer-unbound")):
        key = str(e.payload.get("key"))
        if e.kind == "answer-unbound":
            left.pop(key, None)
        elif e.payload.get("reason") == LEFT and isinstance(e.payload.get("kept"), Mapping):
            left[key] = e.payload
    return list(left.values())


def _with_left(entry: dict[str, Any], index: Mapping[str, Any],
               left: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """``entry`` with the points left to iaso on the record, on one it decides or on a decision
    about it."""
    own = entry["id"]
    about = {own, *(k.target.record for k in index[own].links if k.kind == "decides"),
             *(r.id for r in index.values() if left and any(
                 k.kind == "decides" and k.target.record == own for k in r.links))}
    points = [{"question": _flat(p["kept"].get("question")), "recommended": str(p.get("option")),
               "said": _flat(p.get("said"))}
              for p in left if about & _ids_of(p["kept"])]
    return {**entry, "left": points} if points else entry


def entries_for(core: Any, ids: Sequence[str]) -> list[dict[str, Any]]:
    index = core.index()
    wanted = [i for i in dict.fromkeys(ids) if i in index and index[i].kind in KINDS_JUDGED]
    if not wanted:
        return []
    statuses = core.status()
    known = premise.committed(core)
    sources = evidence.Sources(core)
    left = left_to_iaso(core)
    return [_with_left(entry_for(core, index[i], statuses, known, sources), index, left)
            for i in wanted]


# --------------------------------------------------------------------------- the kind


def build(core: Any, session: str, **context: Any) -> Job | None:
    """One judge job covering ``records`` (ids), or None when none can be judged. ``pass`` and
    ``total`` mark a backlog job (the pass covers ``total`` records)."""
    ids = [str(i) for i in context.get("records") or ()]
    if core is None or not ids:
        return None
    records = entries_for(core, ids)
    if not records:
        return None
    inputs: dict[str, Any] = {"records": records}
    if context.get("pass"):
        inputs["pass"] = str(context["pass"])
        inputs["total"] = int(context.get("total") or len(records))
    from iaso import questionedit  # SR-541: building waits while the judge reads these

    for record in records if core.paths.question_store() is not None else ():
        with contextlib.suppress(OSError):  # a sandbox keeps git's folder read-only: no mark
            questionedit.mark_judging(core.root, str(record["id"]))
    if recheck := _rechecked(core, ids):
        inputs["recheck"] = recheck
    return files.make_job(kind, session, SCHEMA_ID, inputs)


def _rechecked(core: Any, ids: Sequence[str]) -> list[str]:
    """SR-609: the stored open questions that ask about one of ``ids`` at an older version: the
    job checks each again (``_close_rechecked``), without waiting for the judge to raise it."""
    from iaso import questions

    if core.paths.question_store() is None:
        return []
    index = core.index()
    now = {i: index[i].hash for i in ids if i in index}
    return [questions.ident(q) for q in questions.open_(core.root)
            if any(isinstance(r, Mapping) and str(r.get("id")) in now
                   and r.get("hash") != now[str(r.get("id"))] for r in q.get("records") or ())]


def _close_rechecked(core: Any, job: Job) -> None:
    """SR-609: a question this job re-checked that the judge did not raise again (its record
    still at the older version) is closed; one raised again was replaced in the store."""
    from iaso import questions

    judged = {str(r.get("id")) for r in job.inputs.get("records") or ()
              if isinstance(r, Mapping)}
    stale = set(_rechecked(core, sorted(judged)))
    for ident in job.inputs.get("recheck") or ():
        q = questions.get(core.root, str(ident)) or {}
        # a loop's own question is not the judge's to close; a question is closed only when
        # the judge judged every record it asks about again
        if ident in stale and not str(q.get("job") or "").startswith(OWN_LIFE) \
                and questions.ids(q) <= judged:
            questions.close(core.root, str(ident),
                            "its record changed; the judge no longer asks it")


def _beside(core: Any, inputs: Mapping[str, Any]) -> dict[str, Any]:
    """What iaso itself writes in a job beside its records, and nothing else: the judge's model is
    shown all of it, and any program of the project can write a job file."""
    from iaso import questions
    from iaso.understand import backlog

    out: dict[str, Any] = {}
    if inputs.get("pass") == backlog.PASS:
        out = {"pass": backlog.PASS, "total": int(inputs.get("total") or 0)}
    if recheck := [i for i in inputs.get("recheck") or ()
                   if isinstance(i, str) and questions.get(core.root, i)]:
        out["recheck"] = recheck
    if answered := [a for a in inputs.get("answered") or ()
                    if isinstance(a, str) and re.fullmatch(r"sha256:[0-9a-f]{64}", a)]:
        out["answered"] = answered
    return out


def recompute(core: Any, job: Job) -> Mapping[str, Any] | None:
    """The inputs rebuilt from the logs, as they stand when the worker runs the job. A bare job
    (the question-answer hook's) names its records by id alone."""
    if core is None:
        return None
    ids = [str(r.get("id")) if isinstance(r, Mapping) else str(r)
           for r in job.inputs.get("records") or ()]
    if not job.inputs.get("pass") and _read_by_a_later_job(core, job):
        return None
    records = entries_for(core, ids)
    if not records:
        return None
    return {**_beside(core, job.inputs), "records": records}


def _read_by_a_later_job(core: Any, job: Job) -> bool:
    """Whether every record of ``job`` changed since and a waiting job reads it as it is now: a
    record written with its examples one command at a time is not read once for each."""
    from iaso.understand.backlog import queued_ids

    index = core.index()
    mine = {str(r["id"]): r.get("hash") for r in job.inputs.get("records") or ()
            if isinstance(r, Mapping)}
    return bool(mine) and len(mine) == len(job.inputs["records"]) \
        and all(i in index and index[i].hash != h for i, h in mine.items()) \
        and set(mine) <= queued_ids(core, job.session)


def describe(job: Job) -> str:
    records = job.inputs.get("records") or ()
    if not records:
        return owner_text.STEP_CHECKING
    if job.inputs.get("pass") == "backlog":
        return owner_text.STEP_JUDGING_BACKLOG
    return owner_text.STEP_JUDGING.format(n=len(records))


Waiting = verdict_cascade.Waiting


def cascade(core: Any, job: Job, **context: Any) -> Any:
    """Who answers this job: the judge model; ``Waiting`` when it cannot be reached."""
    return verdict_cascade.cascade(core, job, **context)


def _confidence(value: Any) -> float:
    try:
        return round(min(1.0, max(0.0, float(value))), 6)
    except (TypeError, ValueError):
        return 0.0


def _strings(value: Any) -> list[str]:
    if isinstance(value, str):
        value = [value]
    return [_flat(v) for v in value or () if _flat(v)]


def _approve(core: Any, job: Job, ids: Sequence[str], item: Mapping[str, Any], by: str,
             auto: Mapping[str, Any], known: set[Any], answers: Sequence[str] = (),
             **extra: Any) -> list[Mapping[str, Any]]:
    """The worker's ``by`` approval of ``ids`` (carrying the session, the ``trail`` of
    pre-intent sources and, after a question round, the owner's ``answers``: question-answer
    entry digests), after the prompt event of the owner's words it cites when none is logged
    yet."""
    messages = [m for m in (item.get("premise") or {}).get("messages") or ()
                if isinstance(m, Mapping) and m.get("digest") and not m.get("partial")]
    digest = str(messages[0]["digest"]) if messages else ""
    out: list[Mapping[str, Any]] = []
    if digest and digest not in known:
        from iaso.approvals import Refused, find_prompt

        try:
            found = find_prompt(core, digest)
        except Refused:
            found = {}
        out.append({"kind": "prompt", "payload": {"digest": digest,
                                                  "session": found.get("session"),
                                                  "at": found.get("at")}})
        known.add(digest)
    payload = {"records": approval_items(core, ids), "by": by,
               "prompt_digest": digest or (answers[0] if answers else ""), "quote": None,
               "quote_digest": None, "session": job.session, "job": job.id,
               "auto": dict(auto), "trail": _trail([item], _pre_intents(core)), **extra}
    if answers:
        payload["answers"] = list(answers)
        payload["answer_lineage"] = 1
        payload["answer_branch"] = _branch_of(core.root)
    out.append({"kind": "approval", "payload": payload})
    return out


def _pre_intents(core: Any) -> dict[str, Mapping[str, Any]]:
    """Entry digest -> payload of the logged ``pre-intent`` entries."""
    return {e.digest: e.payload for e in core.events() if e.kind == "pre-intent"}


def context_of(core: Any, digest: str) -> str:
    """The excerpt of the reply the owner's message ``digest`` answered: the conversation the
    prompt hook froze for it (``clarify.frozen_context``), read only; '' when none is on file."""
    from iaso.approvals import Refused, find_prompt
    from iaso.understand.clarify import context_path

    try:
        session = str(find_prompt(core, digest).get("session") or "")
    except Refused:
        return ""
    frozen = files.read_json(context_path(Path(core.root), session, digest))
    talk = frozen.get("context") if isinstance(frozen, Mapping) else None
    return str(talk.get("last_reply") or "") if isinstance(talk, Mapping) else ""


def _sources(item: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    """The owner's words a judged premise rests on: whole messages, then answers."""
    given = item.get("premise") or {}
    return [*(m for m in given.get("messages") or () if isinstance(m, Mapping)
              and m.get("digest") and not m.get("partial")),
            *(a for a in given.get("answers") or () if isinstance(a, Mapping)
              and a.get("digest"))]


def _trail(items: Sequence[Mapping[str, Any]], pre: Mapping[str, Mapping[str, Any]]
           ) -> list[str]:
    """The pre-intents an approval rests on, each named by its source (one pre-intent per
    source; a read pre-intent cited as an answer is named by the message it keeps)."""
    out = [str(pre[s["digest"]].get("source")) if s["digest"] in pre else str(s["digest"])
           for item in items for s in _sources(item)]
    return list(dict.fromkeys(out))


def _new_pre_intents(core: Any, session: str, items: Sequence[Mapping[str, Any]]
                     ) -> list[Mapping[str, Any]]:
    """One ``pre-intent`` per premise source of ``items`` not logged yet (SR-208 EX-4, SR-212):
    the owner's words verbatim with the question, the options and the reply they answered.
    A read pre-intent cited as an answer is one already."""
    pre = _pre_intents(core)
    known = {str(p.get("source")) for p in pre.values()}
    out: list[Mapping[str, Any]] = []
    for item in items:
        question = str((item.get("premise") or {}).get("question") or "")
        for source in _sources(item):
            digest = str(source["digest"])
            if digest in known or digest in pre:
                continue
            known.add(digest)
            answer = "answer" in source
            out.append({"kind": "pre-intent", "payload": {
                "source": digest, "session": session,
                "text": str(source.get("answer" if answer else "text") or ""),
                "question": str(source.get("question") or "") if answer else question,
                "options": list(source.get("options") or ()) if answer else [],
                "context": "" if answer else context_of(core, digest)}})
    return out


def _correction(job: Job, item: Mapping[str, Any], record: Any, index: Mapping[str, Any],
                cited: Sequence[str]) -> Mapping[str, Any]:
    """SR-252 EX-4: the owner's answer corrected the judge's reading of ``record``. One
    ``capture-error`` rejection pinned at the asked hash, with the premise and its parts, so
    calibration labels it 'no'."""
    from iaso.capture.calibrate import _hypotheses

    pinned: dict[str, Any] = {
        "id": record.id, "hash": item["hash"],
        "kind": verdict_cascade.CLAIM_KIND.get(record.kind),
        "premise": verdict_cascade._premise_text(item),
        "hypotheses": list(_hypotheses(index, record)[1])}
    return {"kind": "rejection", "payload": {
        "by": "owner-answer", "session": job.session, "job": job.id, "records": [pinned],
        "reason": "capture-error", "answers": list(cited)}}


def _below_before(core: Any, record: Any, anchor: str, bar: float) -> bool:
    """Whether an earlier version of ``record`` was already judged short of the accept ``bar``
    with no answer as a record of the same escalated set ``anchor`` (and so sent back to the
    agent once): a logged verdict on its id, of that set, at another hash."""
    from iaso.understand.recheck_model import request_clear

    return any(e.kind == "verdict" and e.payload.get("id") == record.id
               and e.payload.get("set") == anchor and e.payload.get("hash") != record.hash
               and not e.payload.get("answers") and e.payload.get("verdict") == "supported"
               and not request_clear(e.payload, bar)
               for e in core.events())


def _short_of(payload: Mapping[str, Any], bar: float) -> str:
    """Why a supported set record with no answer is not approved from the request text."""
    if payload.get("contradicts"):
        return "it contradicts the request"
    if payload.get("clear") is not True:
        return "the judge does not read it as clear"
    if payload.get("beyond"):
        return "it adds something beyond the request"
    return f"the judge's confidence {_confidence(payload.get('score')):.2f} is below {bar:.2f}"


def _low_back(core: Any, session: str, low: Mapping[str, str]) -> str:
    """Owner, 2026-12-12 ("Agent investigates first"): a set record the judge does not approve
    from the request text goes back to the agent once before the owner is asked."""
    from iaso.understand import worker

    line = "iaso: the judge cannot approve " + "; ".join(
        f"{i} ({why})" for i, why in low.items()) + " from the owner's request alone: reread " \
        "the owner's request and reword, narrow or split it; the edit goes back to the judge"
    worker.say(core.root, session, line)
    return line


def _sent_back(core: Any, session: str, sent: Mapping[str, str]) -> str:
    """SR-209 EX-2: the owner's latest words contradict these records; the agent rewords each
    and the edit goes back to the judge."""
    from iaso.understand import worker

    line = "iaso: the owner's words contradict " + "; ".join(
        f"{i} ({why})" for i, why in sent.items()) + ": reword it to agree with them; " \
        "the edit goes back to the judge"
    worker.say(core.root, session, line)
    return line


def _limits_back(core: Any, session: str, limits: Mapping[str, Sequence[str]]) -> str:
    """SR-703 EX-8: the owner's words are taken as they stand; the agent drops the limit."""
    from iaso.understand import worker

    line = "iaso: the owner's words cover more than " + "; ".join(
        f"{i} says ({', '.join(t)})" for i, t in limits.items()) + ": take their words as they " \
        "stand and drop that limit through iaso capture; do not ask the owner about it"
    worker.say(core.root, session, line)
    return line


def _clear(raw: Mapping[str, Any], payload: Mapping[str, Any], **extra: Any) -> dict[str, Any]:
    """The ``auto`` payload of an approval on the judge model's clear verdict."""
    how = {"repeats": True} if payload.get("repeats") else {"confidence": payload["score"]}
    return {"model": payload["model"], "model_version": str(raw.get("judge") or payload["model"]),
            **how, "clear": True, **extra}


def _after_round(raw: Mapping[str, Any], payload: Mapping[str, Any]
                 ) -> tuple[str, dict[str, Any]] | None:
    """``(by, auto)`` when the record the owner answered about is clear after the round: a
    ``supported`` verdict with nothing beyond or contradicting, the judge model saying the
    intent is clear (SR-248 EX-5). None: the next questions follow."""
    if payload["verdict"] != "supported" or payload["contradicts"] or payload["beyond"]:
        return None
    if payload.get("answer_corrects"):  # SR-252 EX-4: a corrected reading is never approved
        return None
    return ("auto-model", _clear(raw, payload)) if raw.get("clear") is True else None


def _set_approvals(core: Any, job: Job, rounds: Mapping[str, tuple[Any, ...]],
                   asked: Mapping[str, Mapping[str, Any]], known: set[Any]
                   ) -> tuple[list[Mapping[str, Any]], dict[str, str]]:
    """The approvals of the clear records of escalated sets, one per set: each record is
    approved once it is clear, while the others of its set wait (SR-248 EX-10). And the clear
    records of a set naming a missing member, which wait for it (id -> anchor)."""
    from iaso.capture.spec import SpecError, current_set_hash, escalated_sets

    owner = escalated_sets(core)[1]
    by_set: dict[str, list[str]] = {}
    for i in rounds:
        by_set.setdefault(owner.get(i, i), []).append(i)
    out: list[Mapping[str, Any]] = []
    held: dict[str, str] = {}
    for anchor, ids in by_set.items():
        try:
            set_hash = current_set_hash(core, anchor)
        except SpecError:
            held.update(dict.fromkeys(ids, anchor))
            continue
        answers = list(dict.fromkeys(d for i in ids for d in rounds[i][2]))
        auto = {**rounds[ids[0]][1], "confidence": min(rounds[i][1]["confidence"] for i in ids)}
        out += _approve(core, job, ids, asked[ids[0]], "auto-model", auto, known, answers,
                        set={"anchor": anchor, "hash": set_hash},
                        trail=_trail([asked[i] for i in ids], _pre_intents(core)))
    return out, held


def question_key(text: str) -> str:
    """The key a question is matched by: lowercase, whitespace collapsed, "(Recommended)" out."""
    return " ".join(str(text).lower().replace("(recommended)", "").split())


def questions_path(root: Any, session: str) -> Path:
    """The session's open judge questions; only the worker writes it."""
    return files.session_dir(Path(root), session) / QUESTIONS_FILE


def _resolved(root: Any, raw: Any) -> list[tuple[Mapping[str, Any], Mapping[str, Any]]]:
    """SR-609: ``(entry, question)`` for each entry of a session's file: a pointer (``{id}``)
    names the one question kept whole in the shared store; an older entry is the question."""
    from iaso import questions

    out: list[tuple[Mapping[str, Any], Mapping[str, Any]]] = []
    for q in raw if isinstance(raw, list) else ():
        if not isinstance(q, Mapping):
            continue
        whole = questions.get(root, str(q["id"])) if "id" in q and "question" not in q else q
        if whole is not None and "archived" not in whole:   # a closed question is asked no more
            out.append((q, whole))
    return out


def waiting_in(root: Path, session: str) -> bool:
    """Whether ``session`` has a question here that no answer has closed in the shared store,
    from the files alone: the prompt hook looks in every work copy."""
    from iaso.paths import IasoPaths

    raw = files.read_json(questions_path(root, session))
    store = IasoPaths(root).question_store()
    return isinstance(raw, list) and any(
        isinstance(q, Mapping) and ("question" in q or store is None
                                    or (store / f"{q.get('id')}.json").is_file()) for q in raw)


def _logged_questions(root: Any, session: str, *,
                      heads: Callable[[], set[str] | None] | None = None,
                      ) -> list[Mapping[str, Any]]:
    asked = list({id(w) if "id" not in w else w["id"]: w for _, w in _resolved(
        root, files.read_json(questions_path(root, session)))}.values())
    gone = _gone_branches({str(q["branch"]) for q in asked if q.get("branch")},
                          heads or (lambda: _heads(Path(root))))
    return [q for q in asked if str(q.get("branch")) not in gone]


def _git(root: Path, *args: str) -> str | None:
    from iaso.boundary.premerge import _git as run

    return run(root, *args)


def _heads(root: Path) -> set[str] | None:
    """The repository's local branches, the same from each of its checkouts; None when git
    cannot answer."""
    out = _git(root, "for-each-ref", "--format=%(refname:short)", "refs/heads")
    return set(out.split()) if out is not None else None


def _gone_branches(branches: set[str], heads: Callable[[], set[str] | None]) -> set[str]:
    """SR-216 EX-6: those of ``branches`` that no local ref names any more (merged and deleted,
    a squash merge included); ``heads`` is not asked when no question has a branch, and when
    git cannot answer nothing is gone."""
    known = heads() if branches else None
    return branches - known if known is not None else set()


def _stamp(question: dict[str, Any], branch: str, detached: str = "") -> dict[str, Any]:
    """A new question carries when and on which branch it was asked (SR-216: a newer request
    replaces it; its merged or deleted branch withdraws it). ``branch`` is read once per write;
    one raised in a ``detached`` checkout carries git's name for it instead."""
    from datetime import datetime

    question.setdefault("at", datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"))
    if branch:
        question.setdefault("branch", branch)
    elif detached:
        question.setdefault("detached", detached)
    return question


def question_targets(question: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Verified targets of a delivered question at the versions it actually asks about."""
    if question.get("scope") == "unresolved":
        return []
    records = [dict(item) for item in question.get("records") or ()
               if isinstance(item, Mapping)]
    if question.get("scope") == "targeted":
        for item in records:
            item["branch"] = question.get("branch")
            if question.get("detached"):
                item["detached"] = question["detached"]
            item["key"] = question.get("key")
    return records


def _branch_of(root: Any) -> str:
    return (_git(Path(root), "symbolic-ref", "--short", "-q", "HEAD") or "").strip()


# SR-216, SR-218: the reasons a ``question-withdrawn`` entry closes a question, which only
# ``iaso question reopen`` takes back; "link" and "branch" only log what removed it from its file.
# LEFT: the owner left the choice to iaso, which took what it recommends
LEFT = "left to iaso"
WITHDRAWN_CLOSES = ("replaced", "answered", "duplicate", "settled", LEFT)


# the jobs whose questions outlive a judge job on their records (they are not its verdicts)
OWN_LIFE = ("stale:", "loop:")

# built-in principles that name no point of their own: never a link between two versions
GENERIC = {"narrowing assumption", "unsure reading of a large request"}
# the judge agrees but is not sure: asked once about each version of each record, so its
# principle names the record and never links two versions
UNSURE = "still unsure after your answer"
UNSURE_YES = "Yes, keep it as worded now"


def _named_topic(q: Mapping[str, Any]) -> str:
    topic = " ".join(str(q.get("principle") or "").lower().split())
    return "" if topic.startswith((*GENERIC, UNSURE)) else topic


def withdraw(core: Any, session: str, key: str, reason: str, **detail: Any) -> None:
    """Log one withdrawal. It approves nothing and changes no record."""
    core.log_append_many("events", [("question-withdrawn", {
        "session": session, "key": key, "reason": reason, **detail})])


def _ids_of(question: Mapping[str, Any]) -> set[str]:
    return {str(r.get("id")) for r in question.get("records") or () if isinstance(r, Mapping)}


def unanswered(core: Any, session: str, *, closures: Any = None,
               heads: Any = None) -> list[Mapping[str, Any]]:
    """The session's judge questions no question-answer entry answers yet, by its question's
    key or the keys it was matched to (``asked.key``, ``asked.keys``: SR-362, the agent's
    wording covering several); 'Study it first' answers nothing (SR-336). Reads no record (the hook
    calls it)."""
    asked = _logged_questions(core.root, session, heads=heads)
    if not asked:
        return []
    keys, topics = closures() if closures is not None else _closures(core)
    return [q for q in asked if not _closed(q, keys, topics)]


def stored_open(core: Any) -> list[Mapping[str, Any]]:
    """The questions open in the shared store, whichever checkout raised them, but for those
    whose branch is gone (SR-216 EX-6)."""
    from iaso import questions

    if core.paths.question_store() is None:
        return []
    kept = [q for q in questions.open_(core.root) if q.get("question")]
    gone = _gone_branches({str(q["branch"]) for q in kept if q.get("branch")},
                          lambda: _heads(Path(core.root)))
    return [q for q in kept if str(q.get("branch")) not in gone]


def unanswered_anywhere(core: Any, *, read: QuestionRead | None = None,
                        heads: Any = None) -> list[Mapping[str, Any]]:
    """Every session folder's unanswered judge questions, once per key: an answer given in a
    live session settles a question an ended session or the CLI ("cli") filed."""
    read, out = QuestionRead(core) if read is None else read, {}
    for path in sorted((state_dir(Path(core.root)) / "session").glob(f"*/{QUESTIONS_FILE}")):
        for q in _logged_questions(core.root, path.parent.name,
                                   heads=heads or (lambda: read.heads)):
            if not _closed(q, *read.closures):
                out.setdefault(q.get("key"), q)
    return list(out.values())


def is_twin(key: str, ids: set[str], topic: str, q: Mapping[str, Any]) -> bool:
    """``q`` asks the same as a question with this key, record ids and topic key: its topic in
    other words, or its words held in the other's (a note added or dropped changes the key)."""
    other = str(q.get("key") or "")
    same_topic = bool(topic) and question_key(q.get("principle") or "") == topic
    return (same_topic or bool(other and (other in key or key in other))) \
        and bool(ids & _ids_of(q))


def unanswered_siblings(core: Any, session: str) -> list[tuple[Any, Mapping[str, Any], bool]]:
    """``(sibling core, question, its own session's)`` for the judge questions of the
    repository's other checkouts their log does not answer, and the session's wordings of
    them there (``reworded``, as ``{"reworded": wording}``): an owner's answer given where the
    hook root is one checkout (the main one) must reach a question a worktree's judge raised,
    asked in the agent's words (``iaso question reword`` run in the worktree)."""
    from iaso import log
    from iaso.api import open_core

    out: list[tuple[Any, Mapping[str, Any], bool]] = []
    heads = cache(lambda: _heads(Path(core.root)))     # the checkouts share their branches
    with log.still_reads():
        for root in log.sibling_roots(core.paths):
            if not list((Path(root) / ".iaso" / "session").glob(f"*/{QUESTIONS_FILE}")):
                continue
            try:
                other = open_core(root)
                read = QuestionRead(other)
                mine = {q.get("key") for q in unanswered(
                    other, session, closures=lambda read=read: read.closures, heads=heads)}
                out += [(other, q, q.get("key") in mine)
                        for q in unanswered_anywhere(other, read=read, heads=heads)]
                out += [(other, {"reworded": w}, True) for w in reworded(root, session)
                        if not w.get("unchecked")]
            except Exception:  # noqa: BLE001 - a broken checkout never loses the owner's answer
                continue
    return out


def open_anywhere(core: Any) -> list[Mapping[str, Any]]:
    """The open questions of every session folder, once per key: what awaits the owner."""
    out: dict[Any, Mapping[str, Any]] = {}
    read = QuestionRead(core)
    for path in sorted((state_dir(Path(core.root)) / "session").glob(f"*/{QUESTIONS_FILE}")):
        for q in open_questions(core, path.parent.name, read=read):
            out.setdefault(q.get("key"), q)
    return list(out.values())


def answers_by_key(core: Any) -> dict[str, str]:
    """The owner's latest answer by question key: the question's own key and the keys the
    answer was bound to (``asked.key``, ``asked.keys``); free text and "Study it first" are
    no answer, and a closure the owner took back (``answer-unbound``) is gone."""
    out: dict[str, str] = {}
    said: dict[str, str] = {}
    from iaso.words import events_of

    for e in events_of(core, ("question-answer", "answer-unbound", "answer-bound")):
        if e.kind == "answer-unbound":
            out.pop(str(e.payload.get("key")), None)
        elif e.kind == "answer-bound" and isinstance(e.payload.get("asked"), Mapping) \
                and str(e.payload.get("answer")) in said:
            # an answer given before its wording was registered (``_bind_earlier_answer``)
            for key in e.payload["asked"].get("keys") or ():
                out[str(key)] = said[str(e.payload.get("answer"))]
        elif e.kind == "question-answer" and not e.payload.get("free_text") \
                and not e.payload.get("study") and not e.payload.get("non_answer"):
            answer = str(e.payload.get("answer") or "")
            said[str(e.digest)] = answer
            if not e.payload.get("lineage"):
                out[question_key(str(e.payload.get("question") or ""))] = answer
            asked = e.payload.get("asked")
            if isinstance(asked, Mapping):
                for key in (asked.get("key"), *(asked.get("keys") or ())):
                    if key:
                        out[str(key)] = answer
    return out


Topic = tuple[str, str, str]     # (record id, principle, the record's hash when it was asked)


def _topics_of(asked: Mapping[str, Any]) -> set[Topic]:
    """What a question, or the ``asked`` of an answer to one, is about: each of its records at
    the version asked, on its principle. None for a question with no principle and for a
    stale link's question, which is its link's alone."""
    principle = _flat(asked.get("principle")).lower()
    if not principle or str(asked.get("job") or "").startswith("stale:"):
        return set()
    return {(str(r.get("id")), principle, str(r.get("hash")))
            for r in asked.get("records") or () if isinstance(r, Mapping)}


def _closures(core: Any) -> tuple[set[str], dict[Topic, list[set[str]]]]:
    """What the owner's answers closed (report-307d2564): the question keys, and the topics,
    each with the keys of the answers that closed it. Any answer closes the questions it
    answered, in every session of every checkout, its own words too (the record goes back
    to the judge with them, SR-212); one that picked an option, or that tidy found settles
    it, also closes every copy on its topic: reworded, filed by another session or after
    the answer. A question on another principle about the same record stays (SR-362 EX-4);
    an answer that picked nothing leaves a later round free to ask again (SR-362 EX-7)."""
    keys: set[str] = set()
    topics: dict[Topic, list[set[str]]] = {}

    def close(asked: Any, *more: str, topic: bool = True) -> None:
        named = set(more)
        if isinstance(asked, Mapping):
            named |= {str(asked.get("key")), *map(str, asked.get("keys") or ())}
            for t in _topics_of(asked) if topic else ():
                topics.setdefault(t, []).append(named)
        keys.update(named)

    from iaso.words import events_of

    for e in events_of(core, ("question-answer", "answer-bound", "question-withdrawn",
                              "answer-unbound", "pre-intent")):
        # whichever session asked or answered: the owner's answer closes the question
        if e.kind == "question-answer" and not e.payload.get("study") \
                and not e.payload.get("non_answer"):
            presentation = () if e.payload.get("lineage") else (
                question_key(str(e.payload.get("question") or "")),)
            close(e.payload.get("asked"), *presentation, topic=not e.payload.get("free_text"))
        elif e.kind == "answer-bound" and isinstance(e.payload.get("asked"), Mapping):
            close(e.payload["asked"])
        elif e.kind == "question-withdrawn" and e.payload.get("reason") in WITHDRAWN_CLOSES:
            keys.add(str(e.payload.get("key")))
            if e.payload["reason"] == LEFT:
                close(e.payload.get("kept"))
        elif e.kind == "answer-unbound":     # SR-218: the owner took a closure back
            key = str(e.payload.get("key"))
            keys.discard(key)
            for t in [t for t in topics if any(key in named for named in topics[t])]:
                topics[t] = [named for named in topics[t] if key not in named]
                if not topics[t]:
                    del topics[t]
        elif e.kind == "pre-intent" and isinstance(e.payload.get("asked"), Mapping) \
                and e.payload["asked"].get("key"):
            # SR-214: answered in a typed message; its topic only when it picked an option
            close(e.payload["asked"], topic=bool(e.payload.get("option")))
    return keys, topics


def _closed(question: Mapping[str, Any], keys: set[str],
            topics: Mapping[Topic, Any]) -> bool:
    """The owner's answer closed ``question``: by its key, or by an answer to the same
    principle about one of its records at the version this question asks about."""
    return any(k in keys for k in (question.get("key"), *(question.get("earlier") or ()))) \
        or any(t in topics for t in _topics_of(question))


def _answered_keys(core: Any) -> set[str]:
    return _closures(core)[0]


class QuestionRead:
    """Shared inputs for the sessions and questions one command reads."""

    def __init__(self, core: Any) -> None:
        self.core = core

    @cached_property
    def closures(self):
        return _closures(self.core)

    @cached_property
    def heads(self):
        return _heads(Path(self.core.root))

    @cached_property
    def statuses(self):
        return self.core.status()

    @cached_property
    def decisions(self):
        return _branch_decisions(self.core)

    @cached_property
    def words(self):
        return premise.owner_words(self.core)


def open_questions(core: Any, session: str, *, statuses: Mapping[str, Any] | None = None,
                   read: QuestionRead | None = None) -> list[Mapping[str, Any]]:
    """The judge questions still waiting for the owner: not answered yet (``unanswered``),
    asking about a record still unconfirmed and not superseded at the version asked, and not
    answered since by a decision recording the owner's choice (the owner answered in a typed
    message and the agent captured it): never ask what was said."""
    read = QuestionRead(core) if read is None else read
    asked = unanswered(core, session, closures=lambda: read.closures, heads=lambda: read.heads)
    if not asked:
        return []
    from iaso.capture.clarify import superseded_ids

    index = core.index()
    if statuses is None:
        statuses = read.statuses
    closed = superseded_ids(index)   # a superseded record's question is answered by its successor

    def settled(q: Mapping[str, Any]) -> bool:
        if q.get("scope") == "unresolved":
            return False
        # the owner answered it by capture after it was logged: a decision records the answer
        ids = [str(r.get("id")) for r in q.get("records") or () if isinstance(r, Mapping)]
        labels = [_MARKER.sub("", str(o.get("label") or "")) for o in q.get("options") or ()
                  if isinstance(o, Mapping)]
        key = str(q.get("point_key") or q.get("key") or "")
        return bool((labels or key) and (
            _answered_by(core, index, ids, labels, key, statuses=statuses, read=read)
            or _answered_elsewhere(core, ids, labels, key, read=read)))

    # a stale link's question (job ``stale:<link>``) lives as long as the link is stale
    # (``drop_settled_questions``), and a loop's own (``loop:``, a reopen or a model
    # disagreement) until it is answered, whether or not its record is confirmed
    return [q for q in asked if (
        str(q.get("job") or "").startswith(OWN_LIFE) or any(
            str(r.get("id")) in index and index[str(r.get("id"))].hash == r.get("hash")
            and str(r.get("id")) not in closed
            and str(r.get("id")) in statuses
            and statuses[str(r.get("id"))].confirmation != "confirmed"
            for r in q.get("records") or () if isinstance(r, Mapping)))
        and not settled(q)]     # last: it reads every decision


def to_ask(core: Any, session: str) -> list[Mapping[str, Any]]:
    """The open questions the agent is to ask now: those a study the owner reads first holds
    back wait (SR-336 EX-2), and only those on records this checkout's branch changes (SR-361:
    the rest wait in /iaso status). One list for clarify and the stop hook. The end-of-turn
    reminder brings up an unchanged set of open questions once (``stop._questions_line``); a
    dismissal is recorded nowhere. Where the owner is not asked (``levels``) the list is empty
    and the agent settles each itself; the question stays open and listed."""
    from iaso import questions, study

    if levels.off("ask.judge", core.root):
        return []
    later = study.first_keys(Path(core.root), session) | _typed_unread(core)
    ours = work_ids(core)
    read = QuestionRead(core)   # SR-592: every record's status and the log read once
    shared = core.paths.question_store() is not None
    mine = {q["key"] for q in questions.for_session(core.root, session, ours)} if shared else None
    owner = {q["key"]: q["session"] for q in questions.open_(core.root)} if shared else {}
    asked = [q for q in open_questions(core, session, read=read)
             if owner.get(q.get("key"), session) == session]
    # SR-540: what an ended session left on this branch's records, read from its own file
    left = sorted((mine or set()) - {q.get("key") for q in asked})
    if left:   # each session folder once, however many questions were left
        others = [q for s in (state_dir(Path(core.root)) / "session").glob("*")
                  if s.name != session for q in open_questions(core, s.name, read=read)]
        asked += [q for key in left for q in others if q.get("key") == key]
    if ours and session != files.CLI_SESSION:
        have = {q.get("key") for q in asked} | set(owner)   # owned ones are their session's
        asked += [q for q in _cli_questions(core, ours, read) if q.get("key") not in have]
    return put_to_owner("ask.judge", core.root, [
        q for q in asked if q.get("key") not in later and askable(q, ours)])


def put_to_owner(name: str, root: Any,
                 asked: Sequence[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    """Those of ``asked`` the owner gets; where the check ``name`` does not block, none, and the
    agent is told to settle each, with what iaso recommends."""
    out = []
    for q in asked:
        labels = [str(o.get("label") or "") for o in q.get("options") or ()
                  if isinstance(o, Mapping)]
        best = next((x for x in labels if "(recommended)" in x.lower()), "")
        text = " ".join(str(q.get("question") or "").split())
        hint = (f"iaso's judge is unsure: {text}" + (f" iaso suggests: {best}." if best else "")
                + " Settle it yourself from the owner's words, and note your choice in one line "
                  "of your reply")
        if levels.stop(name, text or "a question", root, about=str(q.get("key")), hint=hint):
            out.append(q)
    return out


def askable(q: Mapping[str, Any], ours: set[str]) -> bool:
    """Whether an open question (``open_questions``) is put to the owner in this checkout: it
    asks about a record this branch changes, or it is a loop's own. The gates hold on exactly
    these (``cmd_intent._questions_open``), so none holds on a question nobody asks."""
    return bool(_ids_of(q) & ours) or str(q.get("job") or "").startswith("loop:")


def _cli_questions(core: Any, ours: set[str],
                   read: QuestionRead) -> list[Mapping[str, Any]]:
    """The open questions of the ``cli`` session, here and in the repository's other checkouts:
    a landing's judge files them there, where no agent session asks them, yet they hold every
    merge on their records (``premerge.open_questions_on``). The session working on one of
    their records asks them; its answer closes them wherever they were filed (``_closures``).
    SR-592: a checkout is opened only when one of its questions is on ``ours`` and may still be
    open, and every checkout's questions are judged with this command's one read (``read``:
    statuses, log)."""
    from iaso import log
    from iaso.api import open_core

    def may_be_open(q: Mapping[str, Any]) -> bool:      # what ``open_questions`` asks at least
        return not _closed(q, *read.closures) and (
            str(q.get("job") or "").startswith(OWN_LIFE) or any(
                i in read.statuses and read.statuses[i].confirmation != "confirmed"
                for i in _ids_of(q)))

    out: list[Mapping[str, Any]] = []
    for root in (Path(core.root), *log.sibling_roots(core.paths)):
        if not any(_ids_of(q) & ours and may_be_open(q) for q in _logged_questions(
                root, files.CLI_SESSION, heads=lambda: read.heads)):
            continue
        try:
            out += open_questions(core if root == Path(core.root) else open_core(root),
                                  files.CLI_SESSION, read=read)
        except Exception:  # noqa: BLE001 - another checkout never fails this one's asking
            continue
    return out


def _typed_unread(core: Any) -> set[str]:
    """SR-212: the questions the owner replied to in their own words that the tidy job has not
    read yet. Such a reply closes the question it answers (``_closures``); this keeps a copy
    on its topic, which it does not close, from being put to them before the reading. A mark
    names the replies it read: one logged later at the earlier time it was given
    (``log.append_many``'s ``at``) sorts before the mark and was not read."""
    return {key for keys in _typed_replies(core).values() for key in keys}


def _typed_replies(core: Any) -> dict[str, set[str]]:
    """The digest of each own-words reply still to read, with the question keys it answers."""
    waiting: dict[str, set[str]] = {}
    for e in core.events():
        if e.kind == "question-answer" and e.payload.get("free_text") \
                and isinstance(e.payload.get("asked"), Mapping):
            waiting[e.digest] = {str(e.payload["asked"].get("key")),
                                 *map(str, e.payload["asked"].get("keys") or ())}
        elif e.kind == "answer-read" and "answers" in e.payload:
            for digest in e.payload["answers"]:
                waiting.pop(str(digest), None)
        elif e.kind == "answer-read":       # an older mark names the keys alone
            for keys in waiting.values():
                keys.difference_update(map(str, e.payload.get("keys") or ()))
    return waiting


def work_ids(core: Any) -> set[str]:
    """SR-361, INT-119: the records this checkout's branch changes compared with the default
    branch, as the merge check counts them (``merge.changed_paths``); none in the default
    branch's own checkout, where no work happens (DEC-421)."""
    from iaso import merge
    from iaso.boundary.cli import merge_settings

    base = str(merge_settings(core)["default_base"])
    # ``_git`` keeps to a hook's time limit (``timebox``); no answer from git: nothing is ours
    branch = (_git(Path(core.root), "rev-parse", "--abbrev-ref", "HEAD") or "").strip()
    if not branch or branch == base:
        return set()
    try:
        paths, messages = merge.changed_paths(core, base)
    except Exception:  # noqa: BLE001 - no base to compare with: nothing is this branch's
        return set()
    changed = set(paths)
    ids = {r.id for r in core.index().values() if r.path in changed}
    return ids | set(merge.touched_requirements(core, paths, messages))


def rejudge(core: Any, session: str, logged: Sequence[Any]) -> None:
    """SR-212: the records the logged answers were asked about go back to the judge, one bare
    job (the worker rebuilds their premise from the logs, ``recompute``)."""
    _queue_answered(core, session, [r for e in logged for r in (
        e.payload.get("asked") or {}).get("records", ()) if isinstance(r, Mapping)],
        [e.digest for e in logged])


def _queue_answered(core: Any, session: str, records: Sequence[Mapping[str, Any]],
                    answered: list[str]) -> None:
    """One bare judge job in each checkout that holds the versions the owner was asked about;
    a record whose version none holds is said, never judged at another one."""
    from iaso.understand import queue, worker

    index, raised_in = core.index(), cache(partial(_raised_in, core))
    jobs_in: dict[str, tuple[Any, list[str]]] = {}
    lost: dict[str, list[str]] = {}
    for r in records:
        rid, where = str(r.get("id")), core
        if rid not in index or index[rid].hash != r.get("hash"):
            where = raised_in(r.get("branch") or "", r.get("detached") or "")
        if where is None:
            lost.setdefault(str(r.get("branch") or "a detached checkout"), []).append(rid)
        else:
            jobs_in.setdefault(str(where.root), (where, []))[1].append(rid)
    for where, ids in jobs_in.values():
        try:
            queue.enqueue(where, files.make_job(kind, session, SCHEMA_ID, {
                "records": list(dict.fromkeys(ids)), "answered": answered}))
        except OSError as exc:      # the answer is logged; the other checkouts still judge
            worker.say(core.root, session, f"iaso: the owner's answer about {', '.join(ids)} "
                       f"is kept but not judged: {where.root} cannot be written ({exc})")
    for branch, ids in lost.items():
        worker.say(core.root, session, (
            f"iaso: the owner's answer about {', '.join(dict.fromkeys(ids))} is kept but not "
            f"judged: it is about the version on {branch}, which no work copy holds now; make "
            "one there and attach the answer to the record in it"))


def _raised_in(core: Any, branch: str, detached: str) -> Any | None:
    """The checkout a question was raised in: the one on ``branch``, or the one git names
    ``detached``; this one for a question that names neither. None when it is gone. The record
    may have been reworded there since: the answer still counts for it."""
    from iaso.api import open_core
    from iaso.awareness import gitfiles

    if not (branch or detached) or (branch and _branch_of(core.root) == branch):
        return core
    for tree in gitfiles.worktrees(Path(core.root)):
        if tree.branch == branch if branch else tree.gitdir.name == detached:
            try:       # its own checkout too: git may have had no time to name the branch
                return core if tree.path == Path(core.root) else open_core(tree.path)
            except Exception:  # noqa: BLE001 - a broken checkout never loses the owner's answer
                return None
    return None


def _whole_words(header: str) -> str:
    """SR-309 EX-1: the header's words that fit the chip, dropped from the end, never cut."""
    words = header.split()
    while len(words) > 1 and len(" ".join(words)) > HEADER_MAX:
        words.pop()
    return " ".join(words)[:HEADER_MAX].strip()   # shortcut: one word over the chip is cut


def _tokens(text: str) -> set[str]:
    return set(re.findall(r"[\w-]+", text.lower()))


_RECORD_ID = re.compile(r"(?<![\w-])(?:INT|SR|DEC|FEAT|NC|IC)-\d+")
_HEAD = re.compile(r"[:;,(—–]|\s-\s")   # where a chosen answer's opening word ends


def _about(rec: Any, ids: Sequence[str]) -> bool:
    """The decision is about one of ``ids``: it links it, or its question names it (a decision
    recorded without links, 'Does ... (SR-343)?')."""
    if any(ln.target.record in ids for ln in rec.links):
        return True
    return bool(set(_RECORD_ID.findall(_flat(rec.fields.get("question")))) & set(ids))


def _picks(rec: Any, labels: Sequence[str]) -> bool:
    """What the decision chose, or the owner's words it quotes, is one of the options: every
    word of a label of two words or more is in it, or its opening ('yes: ...', 'no; ...')
    is exactly a label's words ('Yes')."""
    quote = rec.fields.get("quote")
    quoted = " ; ".join(map(str, quote)) if isinstance(quote, list) else str(quote or "")
    texts = [t for t in (_flat(rec.fields.get("chosen")), _flat(_MARKER.sub("", quoted)))
             if t]
    words = set().union(*map(_tokens, texts)) if texts else set()
    heads = [_tokens(_HEAD.split(t, 1)[0]) for t in texts]
    for label in map(_tokens, labels):
        if label and ((len(label) > 1 and label <= words) or label in heads):
            return True
    return False


def _answered_by(core: Any, index: Mapping[str, Any], ids: Sequence[str],
                 labels: Sequence[str], key: str = "", *,
                 statuses: Mapping[str, Any] | None = None,
                 read: QuestionRead | None = None) -> str:
    """SR-309 EX-3: the decision that records the owner's answer to this question: it is about
    one of the question's records (``_about``), and asks the same question or picks one of its
    options (``_picks``). SR-335: it is confirmed, or quotes the owner's own logged words; one
    only the agent wrote and not yet approved settles nothing."""
    read = QuestionRead(core) if read is None else read
    for rec in index.values():
        if rec.kind != "decision" or not ids or not _about(rec, ids):
            continue
        same_question = bool(key) and question_key(_flat(rec.fields.get("question"))) == key
        if not same_question and not _picks(rec, labels):
            continue
        state = (statuses.get(rec.id) if statuses is not None else None)
        if state is None:
            state = core.status([rec.id])[rec.id]
        if state.superseded_by is None and (state.confirmation == "confirmed"
                                            or premise.owner_quoted(rec, read.words)):
            return rec.id
    return ""


_ELSEWHERE: dict[str, tuple[Any, list[Any]]] = {}   # per checkout root: (folders' times, found)


def _branch_decisions(core: Any) -> list[Any]:
    """The decisions the repository's other checkouts hold and this one does not (a new
    file, or one whose text differs): what the owner decided on a branch not landed here,
    read again when a decisions folder changed. None inside a hook (``log.LIVE_ONLY``),
    which reads no other checkout's records."""
    from iaso import log
    from iaso.model import RecordError, parse_record

    if log.LIVE_ONLY:
        return []
    own = state_dir(Path(core.root)) / "decisions"
    folders = [own, *(state_dir(Path(o)) / "decisions"
                      for o in log._worktree_roots(core.paths))]
    times = []
    for folder in folders:
        try:
            times.append(folder.stat().st_mtime_ns)
        except OSError:
            times.append(0)
    cached = _ELSEWHERE.get(str(core.root))
    if cached is not None and cached[0] == times:
        return cached[1]
    found: dict[str, Any] = {}
    for folder in folders[1:]:
        try:
            names = [n for n in os.listdir(folder) if n.endswith(".md")]
        except OSError:
            continue
        for name in names:
            try:
                # shortcut: a file of the same name and size here counts as the same decision;
                # compare texts if an edit that keeps the size must be seen
                if (own / name).is_file() and (own / name).stat().st_size == (
                        folder / name).stat().st_size:
                    continue
                text = (folder / name).read_text(encoding="utf-8")
                rec = parse_record(text, f".iaso/decisions/{name}")
            except (OSError, ValueError, RecordError):
                continue    # an unreadable decision settles nothing
            found.setdefault(rec.hash or text, rec)
    _ELSEWHERE[str(core.root)] = (times, list(found.values()))
    return _ELSEWHERE[str(core.root)][1]


def _answered_elsewhere(core: Any, ids: Sequence[str],
                        labels: Sequence[str], key: str = "", *,
                        read: QuestionRead | None = None) -> str:
    """report-307d2564: a decision on a branch not landed here that records the owner's answer
    to this question (as ``_answered_by``, quoting the owner's own logged words): what the
    owner decided once is not asked again in the default branch's checkout."""
    read = QuestionRead(core) if read is None else read
    for rec in read.decisions if ids else ():
        if not _about(rec, ids):
            continue
        if not (bool(key) and question_key(_flat(rec.fields.get("question"))) == key) \
                and not _picks(rec, labels):
            continue
        if premise.owner_quoted(rec, read.words):
            return f"{rec.id} on another branch"
    return ""


def _answered_before(core: Any, index: Mapping[str, Any], made: Mapping[str, Any],
                     job: Job) -> str:
    """SR-362 EX-2: the owner's answer to an earlier question on the same principle about one of
    these records, at a version that answer still counts for: the same point in new words is
    not asked again. An answer in their own words that picks no option ('I don't know') leaves
    it open (EX-7): only the round reading it does not ask it right back."""
    principle = made.get("principle")
    reading = set(map(str, job.inputs.get("answered") or ()))
    for r in made.get("records") or ():
        rec = index.get(r["id"]) if principle else None
        for e in (premise.answer_entries(core, rec, verified_only=True)
                  if rec is not None else ()):
            p = e.payload
            if (p.get("asked") or {}).get("principle") != principle:
                continue
            if principle.startswith(UNSURE):     # any reply about this very version is one
                if any(i.get("id") == rec.id and i.get("hash") == rec.hash
                       for i in p["asked"].get("records") or ()):
                    return f'"{_flat(p.get("answer") or p.get("text"))}"'
                continue
            labels = {_MARKER.sub("", str(o.get("label") or "")).strip()
                      for o in p.get("options") or () if isinstance(o, Mapping)}
            # a typed answer (``pre-intent``, SR-214): its words in ``text``, the option the
            # reader found in ``option``; the round reading it names its message (``source``)
            said = _flat(p.get("answer") or p.get("text"))
            picked = _MARKER.sub("", _flat(p.get("answer") or p.get("option"))).strip()
            if picked in labels or e.digest in reading or str(p.get("source")) in reading:
                return f'"{said}"'
    if principle:       # left to iaso once, at any version: never asked again
        for p in left_to_iaso(core):
            if p["kept"].get("principle") == principle and _ids_of(p["kept"]) & _ids_of(made):
                return f"left to iaso: {p.get('option')}"
    return ""


def _own_words(core: Any, ids: Sequence[str], index: Mapping[str, Any]) -> str:
    """SR-249 EX-1: with no quote from the judge, an older record's own quoted words, when a
    past session transcript holds them (its first part: ``exact_match`` holds every part)."""
    from iaso.understand import recover

    older = [index[i] for i in ids
             if i in index and not premise.premise_of(core, index[i]).messages]
    messages = recover.owner_messages(core.root) if older else []
    return next((recover.quote_parts(rec)[0] for rec in older
                 if recover.exact_match(rec, messages)), "")


def _said_in(core: Any, ids: Sequence[str], words: str, index: Mapping[str, Any]
             ) -> tuple[bool, str, bool]:
    """SR-309 EX-4, DEC-191: ``(said, date, older)``: ``words`` are in an owner message the
    records rest on (``date`` empty: the judge's own date stands), or, SR-335, in an answer or
    prompt of the owner's logged anywhere (``premise.owner_words``), or in a past session
    transcript the SR-249 search reads (``date`` is that message's day). ``older``: the
    records rest on no logged message at all, so a miss in the transcripts is worth saying."""
    from iaso.understand import recover

    want = _flat(words).lower().rstrip(".")
    logged = [m for i in ids if i in index
              for m in premise.premise_of(core, index[i]).messages]
    if want and any(want in _flat(m.get("text")).lower() for m in logged):
        return True, "", False
    if want:     # shortcut: transcripts are read per question, not cached
        said = [*premise.owner_words(core), *((m.text, m.at)
                                              for m in recover.owner_messages(core.root))]
        for text, at in said:
            if recover.holds(text, words.rstrip(". ")):
                day = datetime.fromisoformat(at.replace("Z", "+00:00")) if at else None
                return True, f"{day.day} {day:%b}" if day else "", False
    return False, "", not logged


def _shaped(core: Any, raw: Any, job: Job, judged: Mapping[str, str], index: Mapping[str, Any]
            ) -> tuple[dict[str, Any] | None, str]:
    """A judge question as the question tool shows it, or ``(None, why it waits)`` (SR-245
    EX-7, SR-267 EX-4): its request folded into the question, the reason into the recommended
    option; record numbers in the owner's terms; iaso's own words never shown."""
    if not isinstance(raw, Mapping):
        return None, "a question is out of schema"
    ids = [i for i in dict.fromkeys(str(r) for r in raw.get("records") or ()) if i in judged]
    unresolved = not ids
    ids = ids or list(judged)    # route the open question to the job without binding its answer
    options = [o for o in raw.get("options") or () if isinstance(o, Mapping)]
    request = raw.get("request") if isinstance(raw.get("request"), Mapping) else {}
    words, date = _flat(request.get("words")), _flat(request.get("date"))
    shown = [wording.plain(_flat(v), index) for v in (
        raw.get("question"), raw.get("header"), raw.get("recommended_reason"),
        *(o.get(k) for o in options for k in ("label", "consequence")))]
    if not ids or not 2 <= len(options) <= 4 or not all(shown):
        return None, ("a question lacks two to four options, their consequences or the "
                      "reason for the recommended one")
    # SR-362 EX-5: iaso's own words no longer set a question aside; the agent rewords it
    iasoish = any(_IASO_WORDS.search(t) or _LEFT_IN.search(t) for t in shown)
    text, header, reason, *rest = shown
    words = words or _own_words(core, ids, index)
    heard, found_on, older = _said_in(core, ids, words, index)
    date = found_on or date
    said = f'You said on {date}: "{words}"' if date else f'You said: "{words}"'
    # DEC-191/192: a quote is optional; an older record's missing words are said so
    question = (f"{text}\n\n{said}" if heard else
                f"{text}\n\nI found none of your words about this in your past sessions."
                if older else text)
    pairs = [(_MARKER.sub("", label).strip(), c)
             for label, c in zip(rest[::2], rest[1::2], strict=True)]
    premises = [job.inputs.get("premise") or {}]
    premises.extend(item.get("premise") or {} for item in job.inputs.get("records") or ()
                    if isinstance(item, Mapping) and item.get("id") in ids)
    requested = {str(item["digest"]) for given in premises
                 for item in given.get("messages") or ()
                 if isinstance(item, Mapping) and item.get("digest")}
    return {"key": question_key(question), "job": job.id,
            "request": next(iter(requested)) if len(requested) == 1 else None,
            "scope": "unresolved" if unresolved else "targeted",
            "records": [{"id": i, "hash": judged[i], **(
                {"links": record_links(index[i])} if raw.get("approves") is True else {})}
                        for i in ids],
            # SR-361 EX-3: one answer settles the questions sharing a principle
            "principle": _flat(raw.get("principle")).lower(),
            "blocking": raw.get("blocking") is True,
            "diagram": raw.get("diagram") is True,     # SR-333: it offers the room
            "reword": iasoish,
            "question": question, "header": _whole_words(header),
            # an agent that leaves the added line out still asks this question
            **({"bare": text} if question != text else {}),
            "options": [{"label": f"{label.replace('(Recommended)', '').strip()} (Recommended)"
                         if n == 0 else label,    # the model may have marked it itself
                         "description": f"{consequence} Recommended: {reason}" if n == 0
                         else consequence}
                        for n, (label, consequence) in enumerate(pairs)]}, ""


def _questions(core: Any, job: Job, answer: Mapping[str, Any], judged: Mapping[str, str],
               index: Mapping[str, Any]
               ) -> tuple[list[dict[str, Any]], list[tuple[str, str]]]:
    """The judge's questions shaped for the owner, and the others set aside: (the question,
    why) each (SR-359 EX-2)."""
    shaped: list[dict[str, Any]] = []
    why: list[tuple[str, str]] = []
    raw_questions = answer.get("questions") or ()
    made_all = [_shaped(core, raw, job, judged, index) for raw in raw_questions]
    # the same words about different records are different questions; about the same, one
    sets: dict[str, set[tuple[str, ...]]] = {}
    for m, _ in made_all:
        if m:
            sets.setdefault(question_key(m["question"]), set()).add(
                tuple(r["id"] for r in m["records"]))
    for slot, (raw, (made, reason)) in enumerate(zip(raw_questions, made_all, strict=True)):
        point_key = question_key(_flat(raw.get("question"))) if made else ""
        if made:
            made["point_key"] = point_key
            if len(sets[question_key(made["question"])]) > 1:
                made["key"] = files.digest_of([job.id, slot])
            if made["principle"].startswith(UNSURE):    # the same words about another version
                made["key"] = files.digest_of([UNSURE, [
                    {"id": r["id"], "hash": r["hash"]} for r in made["records"]], *(
                        x for r in made["records"] for x in of_others(index, index[r["id"]]))])
        ids = [r["id"] for r in made["records"]] if made else []
        labels = [_MARKER.sub("", o["label"]) for o in made["options"]] if made else []
        done = made and made.get("scope") != "unresolved" and (
            _answered_by(core, index, ids, labels, point_key)
            or _answered_before(core, index, made, job)
            or _answered_elsewhere(core, ids, labels, point_key))
        if made is None or done:   # shortcut: an answered question is dropped, its records wait
            asked = _flat(raw.get("question")) if isinstance(raw, Mapping) else ""
            why.append((asked, reason or f"the owner already answered it ({done})"))
        elif made["key"] not in {q["key"] for q in shaped}:
            shaped.append(made)
    return shaped, why


def _share(core: Any, session: str, asked: Sequence[Mapping[str, Any]],
           kept: Sequence[Mapping[str, Any]] = ()) -> list[Mapping[str, Any]]:
    """SR-540, SR-609: keep the new questions ``asked`` whole in the one store in git's shared
    folder, so a session that ended, or a command-line run, leaves them to the session that
    must ask them; what the session's file holds: a pointer to each, once (``kept``, already
    stored, stays as it is)."""
    from iaso import questions

    if core.paths.question_store() is None:     # no git checkout: nothing to share
        return [*kept, *asked]
    if session == files.CLI_SESSION:    # a command-line run belongs to the session that ran it
        from iaso.stale import current_session
        session = current_session(core.root)
    out = [{"id": q["id"]} if "id" in q else q for q in kept]
    for q in asked:
        out.append({"id": questions.raise_(core.root, session, str(q["key"]), sorted(_ids_of(q)),
                                           at=str(q.get("at") or "") or None, whole=dict(q))})
    return list({json.dumps(q, sort_keys=True): q for q in out}.values())


def _write_questions(core: Any, job: Job, judged: set[str], new: list[dict[str, Any]]) -> None:
    """The open questions file with this job's questions: the same question asked again
    gathers the records of both; a question whose every record this job judged again goes."""
    from iaso.awareness import gitfiles

    branch = _branch_of(core.root) if new else ""
    tree = gitfiles.current(Path(core.root)) if new else None
    detached = tree.gitdir.name if tree is not None and tree.branch is None else ""
    by_key = {q["key"]: _stamp(q, branch, detached) for q in new}
    old = _logged_questions(core.root, job.session)
    for q in old:
        same = by_key.get(str(q.get("key")))
        if same is not None:
            same["records"] += [r for r in q.get("records") or () if isinstance(r, Mapping)
                                and str(r.get("id")) not in judged | _ids_of(same)]
    def own_life(q: Mapping[str, Any]) -> bool:
        return str(q.get("job") or "").startswith(OWN_LIFE)

    kept = [q for q in old if q.get("key") not in by_key
            and (own_life(q) or not _ids_of(q) <= judged)]
    gone = [q for q in old if q.get("key") not in by_key and not own_life(q)
            and _ids_of(q) <= judged]
    # SR-362: a replaced question on the same principle about one of the same records is an
    # earlier version of the new one: an answer to it closes the new one too, until a newer
    # version of one of its records is confirmed (SR-612: that version needs fresh support)
    confirmed = _confirmed_since(core, gone) if gone and by_key else set()
    for q in by_key.values():
        topic = _named_topic(q)
        q["earlier"] = list(dict.fromkeys([*(q.get("earlier") or ()), *(
            k for o in gone if topic and _named_topic(o) == topic and _ids_of(o) & _ids_of(q)
            and o.get("key") not in confirmed
            for k in (*(o.get("earlier") or ()), o.get("key")) if k and k != q["key"])]))
        if not q["earlier"]:
            del q["earlier"]
    # SR-609: the judge judged these records again, so its earlier questions on them are
    # replaced by what it asks now (or settled): closed in the store too, never left open;
    # before the new ones are stored, so closing one never reaches the version linking it
    for q in gone:
        _close_stored(core, q)
        # not a closure of its words (``WITHDRAWN_CLOSES``): raised again later, they are
        # asked again
        withdraw(core, job.session, str(q.get("key")), "re-judged")
    if new or len(kept) != len(old):
        files.write_json_atomic(questions_path(core.root, job.session),
                                _share(core, job.session, new, kept))


def _confirmed_since(core: Any, asked: list[dict[str, Any]]) -> set[str]:
    """The keys of ``asked`` one of whose records has, since it was asked, a newer version that
    is confirmed (SR-612): no answer to them carries to a question asked now."""
    index = core.index()
    moved = {str(r.get("id")) for q in asked for r in q.get("records") or ()
             if isinstance(r, Mapping) and str(r.get("id")) in index
             and r.get("hash") and r.get("hash") != index[str(r.get("id"))].hash}
    status = core.status(sorted(moved)) if moved else {}
    newer = {i for i in moved if getattr(status.get(i), "confirmation", "") == "confirmed"}
    return {str(q.get("key")) for q in asked
            if any(isinstance(r, Mapping) and str(r.get("id")) in newer
                   and r.get("hash") != index[str(r.get("id"))].hash
                   for r in q.get("records") or ())}


def earlier_applied(core: Any, session: str) -> list[tuple[str, str]]:
    """SR-362: the session's questions an answer to an earlier version closed when they were
    filed, so they are never asked: (the question, the answer applied), for the owner to hear."""
    asked = [q for q in _logged_questions(core.root, session) if q.get("earlier")]
    if not asked:
        return []
    keys, _ = _closures(core)
    said: dict[str, str] = {}
    for e in core.log_read("events", ["question-answer"]):
        if e.payload.get("non_answer") or e.payload.get("study"):
            continue
        for k in (question_key(str(e.payload.get("question") or "")),
                  str((e.payload.get("asked") or {}).get("key") or "")):
            said[k] = str(e.payload.get("answer") or "")
    return [(str(q.get("question") or q["key"]), said[k]) for q in asked
            if q.get("key") not in keys
            for k in [next((k for k in q["earlier"] if k in keys and k in said), "")] if k]


def add_question(core: Any, session: str, question: Mapping[str, Any]) -> None:
    """One question for the question tool from outside a judge job (the debug workflow's,
    SR-300 EX-3), in the shape ``_shaped`` writes. Its ``job`` names the link: a rerun's
    question replaces the earlier one about the same link instead of piling up beside it."""
    kept = [q for q in _logged_questions(core.root, session)
            if q.get("job") != question.get("job")]
    files.write_json_atomic(questions_path(core.root, session), _share(
        core, session, [_stamp(dict(question), _branch_of(core.root))], kept))


def reworded(root: Any, session: str) -> list[Mapping[str, Any]]:
    """SR-362: the agent's wordings of the session's judge questions (``REWORDED_FILE``), each
    ``{key, question, header, options, covers}``: ``covers`` the judge question keys it asks."""
    checked, said = (files.read_json(p) for p in _wordings(root, session))
    checked = [w for w in checked if isinstance(w, Mapping)] if isinstance(checked, list) else []
    mine = {w.get("key") for w in checked}
    # SR-746: what lies in the project says what an agent wants to ask, never that it is checked
    return [*checked, *({**w, "unchecked": True} for w in (said if isinstance(said, list) else ())
                        if isinstance(w, Mapping) and w.get("key") not in mine)]


def _wordings(root: Any, session: str) -> tuple[Path, Path]:
    """Where the checked wordings are, and those a sandboxed agent could only leave in the
    project."""
    from iaso.paths import IasoPaths

    folder = files.session_dir(Path(root), session)
    return IasoPaths(Path(root)).own_session() / folder.name / REWORDED_FILE, folder / REWORDED_FILE


def _keep_wordings(root: Any, session: str, wordings: Sequence[Mapping[str, Any]]) -> None:
    """All the session's wordings, in the owner's store. In the project, all unchecked, where a
    sandbox keeps that one read-only."""
    own, there = _wordings(root, session)
    try:
        files.write_json_atomic(own, [*wordings])
    except OSError:
        files.write_json_atomic(there, [*wordings])
        return
    if there != own:
        with contextlib.suppress(OSError):
            there.unlink(missing_ok=True)


def reword(core: Any, session: str, covers: Sequence[str], question: str, header: str,
           options: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """SR-362 EX-1: record the agent's wording of the judge questions ``covers`` (merged when
    they hinge on one principle); the question-answer hook answers each of them with the
    owner's answer to it. The same wording registered again replaces the earlier one."""
    worded = {"key": question_key(question), "question": question, "header": header,
              "options": [dict(o) for o in options], "covers": list(covers)}
    from iaso.understand import queue, rewordcheck

    # SR-609 EX-2: the judge checks the meaning before the wording is registered (shown)
    job = rewordcheck.build(core, session, worded=worded)
    same = rewordcheck.check_now(core, job) if job is not None else True
    if same is False:
        withdraw(core, session, worded["key"], "reword-refused")
        return {**worded, "refused": True}
    if same is None and job is not None:   # unchecked: it answers none of what it covers yet
        worded["unchecked"] = True
    kept = [w for w in reworded(core.root, session) if w.get("key") != worded["key"]]
    _keep_wordings(core.root, session, [*kept, worded])
    held = next((w for w in reworded(core.root, session) if w.get("key") == worded["key"]), worded)
    if job is not None and held.get("unchecked"):   # the judge is down, or a sandbox: the queued
        queue.enqueue(core, job)     # job checks it, and binds an earlier answer only then
    else:
        _bind_earlier_answer(core, session, worded)
    return worded


def bind_checked(core: Any, session: str, key: str) -> None:
    """SR-609 EX-2: the queued check found the agent's wording ``key`` asks the same thing: an
    answer the owner already gave to it now binds."""
    held = reworded(core.root, session)
    worded = next((w for w in held if w.get("key") == key), None)
    if worded is not None:
        worded = {k: v for k, v in worded.items() if k != "unchecked"}
        _keep_wordings(core.root, session, [worded if w.get("key") == key else w for w in held])
        _bind_earlier_answer(core, session, worded)


def drop_reworded(root: Any, session: str, key: str) -> None:
    """SR-609 EX-2: the judge found the agent's wording asks something else: it goes, and the
    questions it covered are asked in the judge's own words."""
    _keep_wordings(root, session, [w for w in reworded(root, session) if w.get("key") != key])


def _bind_earlier_answer(core: Any, session: str, worded: Mapping[str, Any]) -> None:
    """The owner already answered this very wording, asked before it was registered: an
    ``answer-bound`` entry points that answer at the judge questions it covers (its ``asked``,
    the owner's words not copied), and their records go back to the judge."""
    left = [q for q in unanswered_anywhere(core) if q.get("key") in worded["covers"]] or [
        q for q in stored_open(core) if q.get("key") in worded["covers"]]   # its copy went
    said = next((e for e in reversed(core.events()) if e.kind == "question-answer"
                 and e.payload.get("session") == session and not e.payload.get("asked")
                 and not e.payload.get("non_answer") and not e.payload.get("proof")
                 and not e.payload.get("study") and e.payload.get("purpose") != "workflow"
                 and not e.payload.get("unassigned")
                 and question_key(str(e.payload.get("question") or "")) == worded["key"]), None)
    if said is None:
        return
    if not left:
        _bind_flags(core, session, worded, said.digest)
        return
    principles = {str(q.get("principle") or "") for q in left}
    picked = key_of_label(said.payload.get("answer")) in {
        key_of_label(o.get("label")) for o in worded.get("options") or () if isinstance(o, Mapping)}
    asked = {"job": left[0].get("job"), "key": left[0].get("key"),
             # every key it covers, whichever checkout's session filed it (report-307d2564)
             "keys": list(dict.fromkeys([*(q.get("key") for q in left),
                                         *map(str, worded["covers"])])),
             # one principle, and an option picked: the answer closes every copy on its topic
             "principle": principles.pop() if picked and len(principles) == 1 else "",
             "records": list({(r.get("id"), r.get("hash")): r for q in left
                              for r in question_targets(q)}.values())}
    core.log_append_many("events", [("answer-bound", {"session": session, "answer": said.digest,
                                                      "asked": asked})])
    _queue_answered(core, session, asked["records"], [said.digest])


def key_of_label(label: Any) -> str:
    return question_key(_MARKER.sub("", str(label or "")))


def _bind_flags(core: Any, session: str, worded: Mapping[str, Any], digest: str) -> None:
    """report-307d2564: the wording covers no question this checkout's sessions hold open:
    questions another checkout's sessions filed. The earlier answer is pointed at each key it
    covers, once; no record goes back to the judge here. (A hidden-regression flag is no
    longer a question: report-4901add3.)"""
    flags = [str(k) for k in worded["covers"]]
    if not flags or any(e.kind == "answer-bound" and e.payload.get("answer") == digest
                        for e in core.events()):
        return
    asked = {"job": None, "key": flags[0], "keys": flags, "records": []}
    core.log_append_many("events", [("answer-bound", {"session": session, "answer": digest,
                                                      "asked": asked})])


def drop_settled_questions(core: Any, still_stale: Collection[str]) -> None:
    """Withdraw, in every session folder, the questions about links (``job`` is
    ``debug:<link id>`` or ``stale:<link id>``) that are no longer stale: their link was repinned,
    relinked or removed, so the question no longer stands (INT-079). Each is logged (SR-216)."""
    for path in (state_dir(Path(core.root)) / "session").glob(f"*/{QUESTIONS_FILE}"):
        raw = files.read_json(path)
        gone = [(e, q) for e, q in _resolved(core.root, raw)
                if str(q.get("job") or "").startswith(("debug:", "stale:"))
                and str(q["job"])[6:] not in still_stale]
        if gone:
            files.write_json_atomic(path, [e for e in raw if all(e is not g for g, _ in gone)])
            for _, q in gone:
                _close_stored(core, q)
                withdraw(core, path.parent.name, str(q.get("key")), "link", link=str(q["job"])[6:])


def _close_stored(core: Any, q: Mapping[str, Any]) -> None:
    """SR-609: a withdrawn question is closed in the shared store too: none stays open there
    with no way to answer it."""
    from iaso import questions

    if core.paths.question_store() is not None:
        questions.answer(core.root, str(q.get("key")))


def drop_merged_branch_questions(core: Any, merged: Collection[str]) -> None:
    """SR-216 EX-10: the questions asked on a branch just merged into main, in every worktree's
    sessions, are withdrawn and logged."""
    out = _git(Path(core.root), "worktree", "list", "--porcelain") or ""
    for tree in (Path(x[9:]) for x in out.splitlines() if x.startswith("worktree ")):
        for path in (state_dir(tree) / "session").glob(f"*/{QUESTIONS_FILE}"):
            raw = files.read_json(path)
            gone = [(e, q) for e, q in _resolved(core.root, raw) if q.get("branch") in merged]
            if gone:
                files.write_json_atomic(path, [e for e in raw if all(e is not g for g, _ in gone)])
                for _, q in gone:
                    _close_stored(core, q)
                    withdraw(core, path.parent.name, str(q.get("key")), "branch",
                             branch=str(q["branch"]))


NO_QUESTION = "the judge asked no question about it"
ASK_YOURSELF = ("; ask the owner about its wording yourself, naming {id}, and run the command "
                "iaso then prints")


def _say_waiting(core: Any, session: str, waits: Mapping[str, str]) -> str:
    """SR-245: the records the judge answered but did not settle wait, and the once-per-window
    line says so; never "no judge can be reached": the judge answered (SR-359 EX-2)."""
    from iaso.judgment import notice_once

    why = "; ".join(f"{i}: {w}" for i, w in waits.items())
    line = notice_once(core.root, f"unsettled:{verdict_cascade.STEP}",
                       f"iaso: {verdict_cascade.STEP} is waiting: the judge answered without "
                       f"settling it ({why}); it runs again when the record or an answer "
                       "changes") or ""
    if line:
        from iaso.understand import worker

        worker.say(core.root, session, line)
    return f"waiting: {why}"


def _guard_findings(raw: Mapping[str, Any], beyond: list[str], verdict: str,
                    record: Any = None) -> tuple[list[str], str, list[str]]:
    """SR-496: a guard a new path leaves unsaid, replaces badly, says kept but gets past, or
    drops is a finding that holds the gate: never ``supported``. Returns the ``beyond`` lines,
    the verdict and the dropped guards (one owner question each, never accepted).

    The judge says whether there is such a path; which guards are unsaid is read from the
    record's own table, so every reading names the same ones and a full table settles it
    (report-34b64388)."""
    found = dict(raw["guards"]) if isinstance(raw.get("guards"), Mapping) else {}
    if _strings(found.get("unsaid")):
        found["unsaid"] = guards.missing(record)
    said = {"unsaid": "leaves unsaid", "weak": "replaces with something that does not do its job",
            "bypassed": "says kept, yet an example gets past it", "dropped": "drops"}
    lines = [f"a path outside a normal session {how} the guard: {g}"
             for key, how in said.items() for g in _strings(found.get(key))]
    # SR-498: a stated guard needs an example of an attempt to get past it, not the normal path
    text = f"{record.title}\n{record_text(record)}" if record is not None else ""
    for key, how in {"no_attempt": "has no example of an attempt to get past",
                     "fake_attempt": "has an 'attempt' example that only walks the normal path of"
                     }.items():
        lines += [f"the requirement {how} the guard: {g}"
                  for g in _strings(found.get(key)) if not text or guards.stated(g, text)]
    drops = _strings(found.get("dropped"))
    if lines and verdict == "supported":
        verdict = "beyond"
    return [*beyond, *lines], verdict, drops


def _guard_back(core: Any, session: str, held: Mapping[str, str]) -> str:
    """SR-496: no question covers these findings (a drop aside), so the agent is told which
    guards hold the record and how to state them."""
    from iaso.understand import worker

    line = ("iaso: the guard check holds " + "; ".join(f"{i} ({w})" for i, w in held.items())
            + ": state each guard as it really is in an iaso capture update of the record "
              "(\"guards\": {\"merge-hold\": \"kept\", ...}; kept, replaced by what, or dropped "
              "and why), or add the missing attempt example")
    worker.say(core.root, session, line)
    return line


def _narrowing(raw: Mapping[str, Any]) -> list[str]:
    """SR-497: the texts of the assumptions (or will/won't lines, decisions acting as one) the
    judge read as narrowing the owner's words."""
    return [_flat(a.get("text")) for a in raw.get("assumptions") or ()
            if isinstance(a, Mapping) and a.get("reading") == "narrows" and _flat(a.get("text"))]


def _narrowing_question(record_id: str, text: str) -> dict[str, Any]:
    return {"question": f"Your words cover more than this reading of them: \"{text}\". "
                        "Which do you mean?",
            "header": "Narrower reading", "records": [record_id],
            "principle": "narrowing assumption",
            "recommended_reason": "your words say it without that limit",
            "options": [{"label": "Everything my words say",
                         "consequence": "The limit is dropped; the work covers all of it."},
                        {"label": "Only that limit",
                         "consequence": "The limit stays, and the work covers only that."}]}


def _weak_set_question(ids: Sequence[str]) -> dict[str, Any]:
    """Owner, 2026-12-12: the records of a large request the judge reads below the accept bar
    with no answer on file, asked in one question instead of waiting silently."""
    names = ", ".join(ids)
    return {"question": f"Your request does not say clearly enough on its own that {names} "
                        "is what you want. Is it?",
            "header": "Unsure reading", "records": list(ids),
            "principle": "unsure reading of a large request",
            "recommended_reason": "the reading follows your request",
            "options": [{"label": "Yes, as written",
                         "consequence": "The request is approved with this reading."},
                        {"label": "No, I will say what I mean",
                         "consequence": "The reading is changed to your words first."}]}


def _clash_question(record_id: str, found: Sequence[str]) -> dict[str, Any]:
    """SR-372 EX-9: the judge found a contradiction and wrote no question about it: iaso asks
    with what it found, never silence."""
    clash = " ".join(_flat(f).rstrip(".") + "." for f in found) or (
        f"{record_id} goes against something you said or agreed to.")
    return {"question": f"What is being written down now does not fit with something you said "
                        f"or agreed to earlier. {clash} Which should hold?",
            "header": "Earlier rule", "records": [record_id],
            "principle": f"earlier rule: {record_id}",
            "recommended_reason": "nothing you agreed to is lost without your yes",
            "options": [{"label": "Keep what I agreed to",
                         "consequence": "The earlier rule and what it protects stay; the new "
                                        "work goes around it."},
                        {"label": "Change it",
                         "consequence": "The new work applies everywhere; what the earlier rule "
                                        "protected is lost."}]}


def _unsure_question(record_id: str, doubt: str, said: str) -> dict[str, Any]:
    """The judge agrees with a record but the owner's answer on file does not make it sure: that
    answer and the doubt, put to the owner once for this version."""
    doubt = f"One thing is still in doubt: {doubt}" if doubt \
        else "That does not say clearly enough that it is right as it is worded now."
    return {"question": f'You already answered "{said}" about {record_id}. {doubt} '
                        f"Is {record_id}, as it is worded now, what you want?",
            "header": "Still unsure", "records": [record_id],
            "principle": f"{UNSURE}: {record_id}",    # one yes is about one record
            "recommended_reason": "it follows the answer you gave",
            "options": [{"label": UNSURE_YES,
                         "consequence": "The wording stays and is checked again with your yes."},
                        {"label": "No, I will say what I mean",
                         "consequence": "The wording is changed to your words first."}]}


def _unsure_back(core: Any, session: str, unsure: Mapping[str, str]) -> None:
    """Nothing left to ask the owner about these: the agent is told, never silence."""
    from iaso.understand import worker

    worker.say(core.root, session, "iaso: the judge agrees with " + "; ".join(
        f"{i} ({why or 'it named no doubt'})" for i, why in unsure.items())
        + " but is not sure, even with the owner's answer about this very wording. Do not ask "
        "it again; change the wording only if that answer asks for it, else tell the owner it "
        "waits on iaso")


def _drop_question(record_id: str, dropped: Sequence[str]) -> dict[str, Any]:
    """SR-496 EX-3: the judge's own question about a dropped guard."""
    names = ", ".join(guards.say(g) for g in dropped)
    return {"question": f"A new way for code to change skips this safeguard of a normal "
                        f"session: {names}. Should it be skipped there?",
            "header": "Skip a guard",
            "options": [{"label": "Keep it", "consequence": "The new way is held to the same "
                                                             "check as a normal session."},
                        {"label": "Skip it", "consequence": "The new way runs without it; "
                                                            "you accept the risk."}],
            "recommended_reason": "a normal session never skips it without your yes",
            "records": [record_id], "blocking": True}


def apply(core: Any, job: Job, answer: Mapping[str, Any]) -> Applied:
    """Log the verdicts; approve ``by: auto-model`` the
    records the fast track takes; write the judge's questions about the others for the
    question tool (``judge_questions.json``), and say once that a record no question covers
    waits. No card is raised. Returns the log entries in memory; the worker writes them."""
    if core is None:
        return Applied(job=job.id)
    asked = {str(r.get("id")): r for r in job.inputs.get("records") or ()
             if isinstance(r, Mapping)}
    index = core.index()
    from iaso import questionedit

    for rid in asked if core.paths.question_store() is not None else ():
        questionedit.done_judging(core.root, rid)
    from iaso.config import model_of

    model = str(answer.get("model")
                or model_of(core.config, core.config.understand.judge_model))  # SR-389
    entries: list[Mapping[str, Any]] = []
    notes: list[str] = []
    confirmed: list[Mapping[str, Any]] = []
    corrections: list[Mapping[str, Any]] = []   # the owner's answers correcting a reading
    prompts_known = {e.payload.get("digest") for e in core.events() if e.kind == "prompt"}
    judged: dict[str, str] = {}             # the records judged at their current version
    waits: dict[str, str] = {}              # record id -> why it waits
    rounds: dict[str, tuple[Any, ...]] = {}  # clear set records: (by, auto, answers)
    sent: dict[str, str] = {}               # contradicted by the owner's answer: reworded
    quiet: set[str] = set()                 # nothing contradicted, nothing new: never asked
    from iaso.capture.autoapprove import fast_track
    from iaso.capture.spec import escalated_ids, escalated_sets
    from iaso.understand.recheck_model import accept_bar, request_clear

    set_of = escalated_sets(core)[1]
    in_sets = escalated_ids(core)
    bar = accept_bar(core) if in_sets else 1.0
    weak: list[str] = []                    # set records below the bar with no answer: asked
    low: dict[str, str] = {}                # ... the first time: back to the agent instead
    unsure: dict[str, str] = {}             # agrees, answers on file, not clear: the doubt
    named = {str(i) for q in answer.get("questions") or () if isinstance(q, Mapping)
             for i in q.get("records") or ()}     # the judge already asks about these
    asks: list[dict[str, Any]] = []         # SR-497: questions the judge's own reading adds
    dropped: dict[str, list[str]] = {}      # SR-496: record id -> guards a new path drops
    limits: dict[str, list[str]] = {}       # SR-703: record id -> limits the owner never said
    only_limits: set[str] = set()           # ... and nothing else found on them
    # nobody asks the owner about a limit they never said: the agent drops it
    as_they_stand = levels.level("ask.judge", core.root) != levels.BLOCK
    guarded: dict[str, str] = {}            # SR-496: record id -> the guard findings on it
    for raw in answer.get("verdicts") or ():
        if not isinstance(raw, Mapping) or str(raw.get("id")) not in asked:
            continue
        item = asked[str(raw["id"])]
        verdict = str(raw.get("verdict") or "").lower()
        if verdict not in VERDICTS:
            notes.append(f"no usable verdict for {raw['id']}")
            continue
        beyond, contradicts = _strings(raw.get("beyond")), _strings(raw.get("contradicts"))
        own = len(beyond)
        beyond, verdict, drops = _guard_findings(raw, beyond, verdict, index.get(item["id"]))
        gaps = beyond[own:]
        if drops:
            dropped.setdefault(str(raw["id"]), drops)
        narrowing = _narrowing(raw)
        if narrowing:       # SR-497: a narrowing assumption is the owner's question, never kept
            verdict = "beyond" if verdict == "supported" else verdict
            beyond = [*beyond, *(f"narrows your words: {t}" for t in narrowing)]
            if as_they_stand:       # SR-703: never asked; the agent drops the limit
                limits[item["id"]] = narrowing
                if len(beyond) == len(narrowing) and not contradicts:
                    only_limits.add(item["id"])
            else:
                asks += [_narrowing_question(item["id"], t) for t in narrowing]
        confidence = _confidence(raw.get("confidence"))
        digest = premise.input_digest(item.get("premise") or {})
        if verdict == "supported" and (item.get("premise") or {}).get("unclear"):
            verdict, raw = "waiting", {**raw, "reason": UNCLEAR}    # SR-468: approves nothing
        record = index.get(item["id"])
        payload = {"job": job.id, "id": item["id"], "hash": item["hash"], "verdict": verdict,
                   "beyond": beyond, "contradicts": contradicts,
                   **({"links": item["links"]} if "links" in item else {}),
                   "score": confidence if verdict == "supported" else 0,
                   "model": str(raw.get("model") or model), "premise_digest": digest}
        payload.update({k: bool(raw[k]) for k in ("clear", "answer_corrects") if k in raw})
        if raw.get("repeats") is True:      # a plain yes or no (``repeats``): no confidence
            payload.update(repeats=True)
            del payload["score"]
        if item["id"] in limits:    # what the landing lists (``let_through.other_lines``)
            payload["limits"] = narrowing
        if item["id"] in in_sets:   # the set it was judged in: a send-back counts in that set
            payload["set"] = set_of.get(item["id"], item["id"])
        if verdict == "waiting":
            payload["reason"] = _flat(raw.get("reason"))
        given = item.get("premise") or {}
        partial = bool(given.get("messages")) and all(
            m.get("partial") for m in given["messages"])
        if partial and record is not None:    # SR-190: judged on the quote alone
            from iaso.understand.claim import _Prompts, premise_problem

            payload.update(premise="quote-only", premise_reason=premise_problem(
                _Prompts(core), index, record) or "")
        elif record is not None and verdict == "supported" and not given.get("answers"):
            from iaso.understand.claim import _Prompts, premise_problem

            if reason := premise_problem(_Prompts(core), index, record):
                payload.update(premise="quote-only", premise_reason=reason)   # SR-248 EX-6
        if raw.get("by") in BY:  # SR-182: who answered; a verdict with none names nobody
            payload.update(by=raw["by"], judge=str(raw.get("judge") or ""))
        current = record is not None and record.hash == item["hash"] \
            and not added_links(core, record, item)
        cited = [str(a["digest"]) for a in given.get("answers") or ()
                 if isinstance(a, Mapping) and a.get("digest")]   # the answers it was shown
        if cited:                       # judged after a question round, on these answers
            payload["answers"] = cited
        entries.append({"kind": "verdict", "payload": payload})
        if not current:
            notes.append(f"{item['id']} changed while it was judged; it is judged again")
            continue
        if given.get("answers") and cited != [
            e.digest for e in premise.answer_entries(core, record, verified_only=True)
        ]:
            # an answer logged since the job was built queued its own judge job
            notes.append(f"{item['id']} has an answer the judge was not shown; it is judged "
                         "again")
            continue
        judged[record.id] = record.hash
        if gaps:
            guarded[record.id] = "; ".join(gaps)
        if not cited and verdict == "supported" and record.id in in_sets:
            # owner, 2026-12-12: no answer on file, the request text approves its set at the bar
            if request_clear(payload, bar):
                quiet.add(record.id)
                rounds[record.id] = ("auto-model", _clear(raw, payload), [])
            elif _below_before(core, record, payload["set"], bar):  # reworded, still short:
                weak.append(record.id)                                # the owner is asked
            else:                                   # first time: the agent investigates
                low[record.id] = _short_of(payload, bar)
        elif not cited and verdict == "supported":  # SR-372: only a contradiction or new
            quiet.add(record.id)                    # intent asks the owner
        if cited and payload.get("answer_corrects"):   # SR-252 EX-4: a real 'no' label
            corrections.append(_correction(job, item, record, index, cited))
        if verdict == "waiting":            # SR-267 EX-9: the agent's own doubt asks nothing
            waits[record.id] = payload["reason"] or "the judge could not settle it"
        elif cited and verdict == "contradicts":    # SR-209 EX-2: the agent rewords it
            sent[record.id] = "; ".join(contradicts) or "the owner's answer says otherwise"
        elif cited:                         # SR-248 EX-4, EX-5: approved after the round
            # the newest yes to such a question was to a text without a link the record has now
            late = [_since(core, record, e.payload["asked"]) for e in core.events()
                    if e.digest in cited and any(
                        "links" in r for r in (e.payload.get("asked") or {}).get("records") or ()
                        if isinstance(r, Mapping) and r.get("id") == record.id)][-1:]
            done = None if any(late) else _after_round(raw, payload)
            if done is not None and record.id in in_sets:
                rounds[record.id] = (*done, cited)  # approved with its set's clear ones
            elif done is not None:
                confirmed += _approve(core, job, [record.id], item, *done, prompts_known,
                                      cited)
            elif verdict == "supported" and not (beyond or contradicts) \
                    and not payload.get("answer_corrects") \
                    and core.status([record.id])[record.id].confirmation != "confirmed":
                unsure[record.id] = _flat(raw.get("reason"))
                if record.id not in named:
                    said = [_flat(_MARKER.sub("", str(a.get("answer") or "")))
                            for a in given["answers"]]
                    asks.append(_with_others(_unsure_question(record.id, unsure[record.id], next(
                        (s for s in reversed(said) if s != UNSURE_YES), said[-1])), index))
            elif verdict == "supported" and payload.get("answer_corrects") \
                    and record.id not in named:
                sent[record.id] = "the owner's answer shows it misread them"
        elif verdict == "contradicts" and record.id not in named:
            asks.append(_clash_question(record.id, contradicts))
        elif fast_track(core, record, payload):     # SR-248: it repeats the owner's words
            confirmed += _approve(core, job, [record.id], item, "auto-model",
                                  _clear(raw, payload, prompt_via="hook"), prompts_known)
    for item_id in asked:
        if not any(e["payload"]["id"] == item_id for e in entries):
            notes.append(f"the judge gave no verdict for {item_id}")
    held: dict[str, str] = {}
    if rounds:
        whole, held = _set_approvals(core, job, rounds, asked, prompts_known)
        confirmed += whole
        notes += [f"{i} is clear and waits for its set ({a})" for i, a in held.items()]
    approved = {str(i.get("id")) for e in confirmed if e["kind"] == "approval"
                for i in e["payload"]["records"]}
    askable = {i: h for i, h in judged.items()
               if i not in approved | quiet | set(waits) | set(held) | set(sent) | set(low)}
    def about(q: Mapping[str, Any]) -> set[str]:
        return {str(r.get("id") if isinstance(r, Mapping) else r) for r in q.get("records") or ()}

    # SR-703: the model's own "did you mean" about a record whose one finding is such a limit
    mine = [q for q in answer.get("questions") or () if not isinstance(q, Mapping)
            or not about(q) or about(q) - only_limits]
    answer = {**answer, "questions": [*mine,
                                      *(_drop_question(i, g) for i, g in dropped.items()
                                        # SR-496: one question per drop, the judge's own if any
                                        if not any(i in about(q) for q in mine)),
                                      *asks,
                                      *([_with_others(_weak_set_question(weak), index)]
                                        if weak else [])]}
    shaped, refused = _questions(core, job, answer, askable, index) if askable else ([], [])
    _write_questions(core, job, set(judged), shaped)
    _close_rechecked(core, job)
    from iaso.judgment import set_aside

    set_aside(core.root, refused)
    covered = {i for q in [*shaped, *open_questions(core, job.session)] for i in _ids_of(q)}
    limits = {i: t for i, t in limits.items() if i in judged}
    covered |= set(held) | set(sent) | set(limits)
    still = {i for q in open_questions(core, job.session) for i in _ids_of(q)} \
        if unsure else set()
    if back := {i: why for i, why in unsure.items() if i not in {*still, *held, *sent}}:
        _unsure_back(core, job.session, back)
        waits.update({i: "the judge agrees but is not sure; the agent is told" for i in back})
    waits.update({i: f"waits for the agent to reword it: {why}" for i, why in low.items()})
    waits.update({i: "it contradicts nothing the owner said; no question is asked"
                  for i in quiet if i not in approved | covered | set(waits)})
    guarded = {i: w for i, w in guarded.items() if i not in approved | covered | set(waits)}
    waits.update(guarded)
    why = "; ".join(w for _, w in refused)
    if not why:
        why = NO_QUESTION + ("" if as_they_stand else ASK_YOURSELF)
    waits.update({i: why.replace("{id}", i)
                  for i in judged if i not in approved | covered | set(waits)})
    if waits:
        notes.append(_say_waiting(core, job.session, waits))
    if guarded:
        notes.append(_guard_back(core, job.session, guarded))
    if sent:
        notes.append(_sent_back(core, job.session, sent))
    if low:
        notes.append(_low_back(core, job.session, low))
    if limits:
        notes.append(_limits_back(core, job.session, limits))
    if job.inputs.get("pass") == backlog.PASS:
        notes.extend(backlog.after_job(core, job, verdicts=[
            e["payload"] for e in entries if e["kind"] == "verdict"]).notes)
    kept = _new_pre_intents(core, job.session, [asked[i] for i in judged])
    return Applied(job=job.id, entries=(*entries, *corrections, *kept, *confirmed),
                   notes=tuple(notes))


# --------------------------------------------------------------------------- capture


def queue_for_capture(core: Any, result: Any, *, prompt_digest: str | None = None) -> None:
    """Queue the one judge job that covers every record a capture wrote, changed or attached an
    answer to (its text may be the same: the answer is new to the judge). The worker runs it;
    nothing here waits for it."""
    if core is None or result is None:
        return None
    ids = [str(i) for i in (*getattr(result, "written", ()), *getattr(result, "updated", ()),
                            *getattr(result, "answered", ()))]
    from iaso.stale import current_session

    # what the judge asks and says goes to the session that captured, named prompt or not
    session = current_session(core.root)
    if prompt_digest:
        from iaso.approvals import Refused, find_prompt

        try:
            session = str(find_prompt(core, prompt_digest).get("session") or session)
        except Refused:
            pass
    job = build(core, session, records=ids)
    if job is None:
        return None
    from iaso.understand import queue

    queue.enqueue(core, job)
    return None


# --------------------------------------------------------------------------- the evaluation set


def system_prompt() -> str:
    from iaso.understand import agents

    return agents.load("judge")   # the evaluation runs what the worker runs


def matches(answer: Mapping[str, Any], expect: Mapping[str, Any]) -> bool:
    """Whether a judge ``answer`` meets a frozen case's ``expect``: every expected record has
    the expected verdict and, for ``beyond``, names each of the expected mentions
    (``beyond_mentions``, matched as case-insensitive words in what it says goes beyond)."""
    got = {str(v.get("id")): v for v in answer.get("verdicts") or () if isinstance(v, Mapping)}
    for wanted in expect.get("verdicts") or ():
        found = got.get(str(wanted.get("id")))
        if found is None or str(found.get("verdict")) != str(wanted.get("verdict")):
            return False
        said = " ".join(_strings(found.get("beyond"))).lower()
        if any(str(m).lower() not in said for m in wanted.get("beyond_mentions") or ()):
            return False
    return True


def evaluate_case(dispatcher: Any, case: Mapping[str, Any]) -> tuple[bool, Mapping[str, Any]]:
    """Run one frozen case through ``dispatcher`` as the worker would (the agent prompt, the
    inputs as the user message) and compare the answer with the case's ``expect``."""
    inputs = dict(case.get("inputs") or {})
    job = Job(id=f"eval-judge-{case.get('name', '')}", kind=kind, schema=SCHEMA_ID,
              inputs=inputs)
    answer = dict(dispatcher.run(job, system=system_prompt(), user=json.dumps(inputs),
                                 schema=schema, on_step=lambda step: None))
    return matches(answer, case.get("expect") or {}), answer
