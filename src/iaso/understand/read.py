"""The read job kind (SR-101): one model reading per turn of the owner's free-prose message
against the records the previous reply showed and the open judge questions.

``build`` (queue side) assembles the job from the logs; ``recompute`` (worker side) rebuilds
the inputs from the logs alone, so a job file the agent wrote is never trusted; ``apply``
acts only after exact checks (task R2). A message answering what the last reply showed
confirms nothing here: it is kept as a ``pre-intent`` naming the records the reading covers,
and the judge reads it with them (SR-209 EX-2, SR-212)."""

from __future__ import annotations

import contextlib
import json
import re
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from iaso.contracts import Applied, Choice, Job
from iaso.present import owner_text
from iaso.understand import conflict_items, files

kind = "read"
SCHEMA_ID = "read.v1"
NOTES_S = 30 * 86400.0      # how long the hook's note of a job is kept (``_noted``)
HERE = Path(__file__).resolve().parent


def _load_schema() -> Mapping[str, Any]:
    try:
        data = json.loads((HERE / "schemas" / "read.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    return {**data, "id": SCHEMA_ID}


schema: Mapping[str, Any] = _load_schema()


def system_prompt() -> str:
    try:
        return (HERE / "agents" / "read.md").read_text(encoding="utf-8")
    except OSError:
        return ""


def _utc_now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


# --------------------------------------------------------------------------- the logs


def _prompt_entries(core: Any) -> list[Mapping[str, Any]]:
    """The owner's own entries of the prompt log (SR-168: a peer's message is not one)."""
    from iaso.approvals import is_owner_entry, prompt_entries

    return [item for item in prompt_entries(core.paths) if is_owner_entry(item)]


def logged_prompt(core: Any, digest: str) -> Mapping[str, Any] | None:
    """The latest prompt-log entry with ``digest`` whose text hashes to it, else None: the
    owner's words as the hook logged them, the only message a confirmation may rest on."""
    from iaso.approvals import prompt_digest
    from iaso.normalize import sha256_text

    found = None
    for item in _prompt_entries(core):
        if item.get("digest") != digest:
            continue
        text = item.get("text")
        if isinstance(text, str) and digest in (prompt_digest(text), sha256_text(text)):
            found = item
    return found


def _stated_file(core: Any, prompt_at: str = "") -> Mapping[str, Any]:
    """``stated.json`` of the reply before the prompt; empty when there is none."""
    try:
        data = json.loads(core.paths.stated.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, Mapping):
        return {}
    stated_at = str(data.get("at") or "")
    return {} if stated_at and prompt_at and stated_at > prompt_at else data


def stated_records(core: Any, prompt_at: str = "") -> dict[str, tuple[str, bool]]:
    """``{id: (hash, shown)}`` of the reply before the prompt (``stated.json``); empty when
    that file was written after the prompt (then it is not the reply the owner answered)."""
    out: dict[str, tuple[str, bool]] = {}
    for item in _stated_file(core, prompt_at).get("records") or []:
        if isinstance(item, Mapping) and isinstance(item.get("id"), str):
            out[item["id"]] = (str(item.get("hash") or ""), item.get("shown") is not False)
    return out


def record_text(record: Any) -> str:
    """The text of a record as the owner is shown it: title, statement and examples."""
    parts = [str(record.title)]
    statement = record.fields.get("statement") if hasattr(record, "fields") else None
    if statement:
        parts.append(str(statement))
    for example in getattr(record, "examples", ()) or ():
        if example.given or example.when or example.then:
            parts.append(f"given {example.given}, when {example.when}, then {example.then}")
    return " | ".join(" ".join(p.split()) for p in parts if p)


JUDGE_ITEM = "judge-question:"


def judge_items(core: Any, session: str) -> list[dict[str, Any]]:
    """SR-214: the judge's open questions as read inputs, for an owner who answers one in a
    typed message (a session with no question tool). An item names no ``record``: a typed
    answer answers the question only, never a record the last reply did not show (EX-7)."""
    from iaso.normalize import sha256_text
    from iaso.understand import judge

    return [{"id": JUDGE_ITEM + sha256_text(str(q.get("key")))[-12:],
             "question": str(q.get("key")), "kind": "judge",
             "text": str(q.get("question") or ""),
             "resolutions": [_label(o) for o in q.get("options") or () if isinstance(o, Mapping)],
             **({"recommended": best} if (best := _recommended(q)) else {}),
             "choices": [files.choice_to_json(Choice(_label(o), "change", _label(o)))
                         for o in q.get("options") or () if isinstance(o, Mapping)],
             "record": "", "hash": ""}
            for q in judge.open_questions(core, session)]


def _open_items(core: Any, session: str) -> list[dict[str, Any]]:
    """What the owner may answer in a typed message: the judge's questions and the sketch."""
    from iaso.understand import sketch

    return [*judge_items(core, session), *sketch.open_item(core, session)]


def _label(option: Mapping[str, Any]) -> str:
    return str(option.get("label") or "").replace("(Recommended)", "").strip()


def _recommended(question: Mapping[str, Any]) -> str:
    return next((_label(o) for o in question.get("options") or () if isinstance(o, Mapping)
                 and "(recommended)" in str(o.get("label") or "").lower()), "")


def _reply_to(core: Any, digest: str, questions: list[dict[str, Any]]) -> dict[str, str]:
    """The agent's message the owner answered, when a question is open: it may have put the
    questions in its own words, and recommended something else than iaso does."""
    from iaso.understand import judge

    reply = judge.context_of(core, digest) if questions else ""
    return {"reply": reply} if reply else {}


def shown_items(core: Any, prompt_at: str = "") -> list[dict[str, Any]]:
    index = core.index()
    stated = stated_records(core, prompt_at)
    return [{"id": rid, "hash": index[rid].hash, "text": record_text(index[rid])}
            for rid, (stated_hash, shown) in stated.items()
            if shown and rid in index and index[rid].hash == stated_hash]


def keep_reply(core: Any, transcript: Any, message: str) -> None:
    """SR-214: keep the agent's last message with the stated set of that reply, when the owner
    saw it. The prompt hook does this, as the host has written the reply to its transcript by
    then. Once per stated set: each stop writes a new one, for the reply it ended."""
    from iaso.understand import clarify

    stated = _stated_file(core)
    if not stated.get("reply_seen") or stated.get("reply") or not stated.get("records"):
        return
    talk = clarify.conversation(transcript, message)
    if talk and talk.get("last_reply"):
        files.write_json_atomic(core.paths.stated, {**stated, "reply": talk["last_reply"]})


def reply_part(core: Any, prompt_at: str = "") -> dict[str, Any]:
    """SR-214: the inputs for reading the agent's last message: ``reply``, and as ``stated``
    the records of that reply still at their version, no panel having shown them. They count
    as shown only when the reader says the reply talked about them (``_with_talked_about``).
    Empty when the reply was not seen or is not kept: those records get no reading."""
    data = _stated_file(core, prompt_at)
    reply = str(data.get("reply") or "") if data.get("reply_seen") else ""
    if not reply:
        return {}
    index = core.index()
    stated = [{"id": i["id"], "hash": index[i["id"]].hash, "text": record_text(index[i["id"]])}
              for i in data.get("records") or ()
              if isinstance(i, Mapping) and i.get("shown") is False and i.get("id") in index
              and index[i["id"]].hash == i.get("hash")]
    return {"reply": reply, "stated": stated} if stated else {}


def _with_talked_about(inputs: Mapping[str, Any], answer: Any, index: Mapping[str, Any]
                       ) -> Mapping[str, Any]:
    """``inputs`` with the stated records the reader says the last reply talked about moved to
    ``shown``, so the exact checks of ``apply`` hold for them as for any shown record (EX-7)."""
    talked = answer.get("talked_about") if isinstance(answer, Mapping) else None
    names = {normalize_id(n, index) for n in talked or () if isinstance(n, str)}
    moved = [i for i in inputs.get("stated") or ()
             if isinstance(i, Mapping) and str(i.get("id")) in names]
    return {**inputs, "shown": [*(inputs.get("shown") or ()), *moved]} if moved else inputs


# --------------------------------------------------------------------------- the kind


def build(core: Any, session: str, **context: Any) -> Job | None:
    """The one read job of this turn, or None when the previous reply stated nothing and no
    question is open (``message``: ``{"digest", "text"}``, else the session's latest prompt)."""
    if core is None:
        return None
    message = context.get("message")
    if not isinstance(message, Mapping):
        mine = [p for p in _prompt_entries(core) if p.get("session") == session]
        message = mine[-1] if mine else None
    if not isinstance(message, Mapping):
        return None
    logged = logged_prompt(core, str(message.get("digest") or ""))
    if logged is None or not str(logged.get("text") or "").strip():
        return None
    shown = shown_items(core, str(logged.get("at") or ""))
    questions = [*conflict_items.items(core, str(logged.get("at") or "")),
                 *_open_items(core, session)]
    from_reply = reply_part(core, str(logged.get("at") or ""))
    if not shown and not questions and not from_reply:
        return None
    inputs = {"message": {"digest": logged["digest"], "text": logged["text"]},
              "shown": shown, "questions": questions,
              **_reply_to(core, str(logged["digest"]), questions), **from_reply}
    return _noted(core, files.make_job("read", session, SCHEMA_ID, inputs, created=_utc_now()))


def recompute(core: Any, job: Job) -> Mapping[str, Any] | None:
    """The inputs rebuilt from the logs and the hook's own note of the job (``_noted``), never
    from the job file: the message text from the prompt log, the open judge questions, the shown
    records from the stated set of the reply before the message. A stated set written after the
    message is no longer that reply: the records the hook noted as shown stand, kept only where
    the record still has that hash."""
    if core is None:
        return None
    note = _note(core, job)
    store = core.paths.owner_store()
    if store is None or not (store / "reads").is_dir():     # none was ever kept: outside git
        mine = job.inputs
    else:       # no note: no hook of iaso's made the job
        mine = files.read_json(note) if note is not None else None
    mine = mine if isinstance(mine, Mapping) else {}
    claimed = mine.get("message")
    digest = str(claimed.get("digest") or "") if isinstance(claimed, Mapping) else ""
    logged = logged_prompt(core, digest)
    if logged is None:
        return {"message": {"digest": digest, "text": ""}, "shown": [], "questions": []}
    if mine.get("elsewhere"):     # no reply of that checkout is the one answered
        open_ = _open_items(core, job.session)
        return {"message": {"digest": logged["digest"], "text": logged["text"]}, "shown": [],
                "questions": open_, **_reply_to(core, str(logged["digest"]), open_)} \
            if open_ else None
    shown = shown_items(core, str(logged.get("at") or ""))
    if not shown:
        index = core.index()
        shown = [{"id": str(i.get("id")), "hash": str(i.get("hash")),
                  "text": record_text(index[str(i.get("id"))])}
                 for i in mine.get("shown") or ()
                 if isinstance(i, Mapping) and str(i.get("id")) in index
                 and index[str(i.get("id"))].hash == i.get("hash")]
    from_reply = reply_part(core, str(logged.get("at") or ""))
    if not from_reply and mine.get("reply"):
        index = core.index()
        stated = [{"id": str(i.get("id")), "hash": str(i.get("hash")),
                   "text": record_text(index[str(i.get("id"))])}
                  for i in mine.get("stated") or ()
                  if isinstance(i, Mapping) and str(i.get("id")) in index
                  and index[str(i.get("id"))].hash == i.get("hash")]
        from_reply = {"reply": str(mine["reply"]), "stated": stated} if stated else {}
    questions = [*conflict_items.items(core, str(logged.get("at") or "")),
                 *_open_items(core, job.session)]
    return {"message": {"digest": logged["digest"], "text": logged["text"]},
            "shown": shown, "questions": questions,
            **_reply_to(core, str(logged["digest"]), questions), **from_reply}


def describe(job: Job) -> str:
    return owner_text.STEP_READING


def _went_on(core: Any, session: str) -> list[tuple[Any, str]]:
    """The other checkouts whose questions a message of ``session`` may answer, each with the
    session there: where its open loops went on, and where it has questions waiting. A session
    works in a work copy from main's folder, and one opened again starts there."""
    from iaso.api import open_core
    from iaso.awareness import gitfiles
    from iaso.understand import cmd_intent, judge

    out: list[tuple[Any, str]] = []
    seen, look = {Path(core.root).resolve()}, [(Path(core.root), session)]
    while look:
        for _path, data in cmd_intent.loops(*look.pop()):
            to = data.get("handed_to")
            if not isinstance(to, Mapping) or cmd_intent._passed(data, "build"):
                continue
            root, who = Path(str(to.get("root") or "")), str(to.get("session") or "")
            if who and root.is_dir() and root.resolve() not in seen:
                seen.add(root.resolve())
                out.append((open_core(root), who))
                look.append((root, who))
    for tree in gitfiles.worktrees(Path(core.root)):
        if tree.path.resolve() not in seen and judge.waiting_in(tree.path, session):
            out.append((open_core(tree.path), session))
    return out


def on_prompt(ctx: Any, core: Any, entry: Any) -> str | None:
    """Queue the read job of this message, here and in each work copy this session's loop went
    on in; the id of the job queued here, or None."""
    if core is None or not isinstance(entry, Mapping):
        return None
    session = str(getattr(ctx, "session_id", "") or "")
    from iaso.understand import typed

    parsed = typed.parse(entry.get("text"))
    if parsed is not None:                # a typed "approve" is prose, read by meaning (SR-209)
        if parsed.command in ("auto-approve", "evaluator"):
            typed.switch_now(core, parsed, str(entry.get("digest") or ""), session)
        if parsed.command == "coordinator":
            from iaso import coordinator

            coordinator.set_typed(core, str(entry.get("digest") or ""), session)
        return None                       # auto-approve, undo, go, settle: no reading
    data = getattr(ctx, "data", None)
    transcript = data.get("transcript_path") if isinstance(data, Mapping) else None
    text = str(entry.get("text") or "")
    keep_reply(core, transcript, text)
    from iaso.understand import clarify, queue, worker

    for where, who in [(core, session), *_went_on(core, session)]:
        clarify.frozen_context(Path(where.root), session, str(entry.get("digest") or ""),
                               transcript, text)
        if where is not core:   # the worker finds the questions: seconds per checkout, not here
            queue.enqueue(where, _noted(where, files.make_job("read", who, SCHEMA_ID, {
                "message": {"digest": str(entry.get("digest") or ""), "text": text,
                            "at": _utc_now()},
                "shown": [], "questions": [], "elsewhere": True}, created=_utc_now())))
    job = build(core, session, message=entry)
    if job is None:
        return None
    queue.enqueue(core, job)
    worker.start_detached(core.root, session)
    return job.id


def _note(core: Any, job: Job) -> Path | None:
    store = core.paths.owner_store()
    if store is None or Path(job.id).name != job.id:
        return None
    return store / "reads" / f"{job.id}.json"


def _noted(core: Any, job: Job) -> Job:
    """SR-746: what the message hook found, kept with the owner's receipts: the job file lies in
    the project, where a program can write one that names an old yes and a record of its choice."""
    note = _note(core, job)
    with contextlib.suppress(OSError):
        if note is not None:
            files.write_json_atomic(note, dict(job.inputs))
        for old in note.parent.glob("*.json") if note is not None else ():
            if time.time() - old.stat().st_mtime > NOTES_S:
                old.unlink()
    return job


def reading(root: Path, session: str, digest: str = "") -> bool:
    """Whether a message of the owner (``digest``, else any) still waits to be read here."""
    from iaso.understand import jobs

    return any(j.kind == kind
               and (not digest or (j.inputs.get("message") or {}).get("digest") == digest)
               for j in jobs.queued(root, session, unfinished=True))


# --------------------------------------------------------------------------- applying

ANSWERS = ("accepted", "rejected", "change", "open")
_LOOSE_ID = re.compile(r"^(INT|SR|DEC|FEAT)-0*(\d+)$")


def normalize_id(raw: str, index: Mapping[str, Any]) -> str:
    """The record id the reader meant: ``INT-24`` is ``INT-024``."""
    raw = raw.strip()
    if raw in index:
        return raw
    match = _LOOSE_ID.match(raw.upper())
    if not match:
        return raw
    from iaso.ids import format_id  # the one formatter of record numbers

    return format_id(match.group(1), int(match.group(2)))


def _collapse(text: str) -> str:
    return " ".join(text.split())


def evidence_in(evidence: str, message: str) -> bool:
    """The reader's evidence occurs in the owner's message (whitespace-collapsed)."""
    found = _collapse(evidence)
    return bool(found) and found in _collapse(message)


def _picked(item: Mapping[str, Any], raw: Mapping[str, Any]) -> Choice | None:
    """SR-187: the item's own choice the model named in ``option`` (a side picked in plain
    words); None when it named none, so the answer reads as it was said."""
    for c in item.get("choices") or ():
        if c.get("label") and c["label"] == raw.get("option"):
            return Choice(answer=str(c["answer"]), change=c.get("change") or c["label"])
    return None


def _confidence(raw: Any) -> float:
    try:
        return max(0.0, min(1.0, float(raw)))
    except (TypeError, ValueError):
        return 0.0


def apply(core: Any, job: Job, answer: Mapping[str, Any]) -> Applied:
    """Apply the reader's entries after exact checks only (nothing here reads the words):
    the message is in the prompt log; the record was shown at that version and is still that
    version; the evidence occurs in the message. An open judge question's answer goes to the judge;
    a shown
    record read as ``accepted`` or ``change`` is covered by the message's pre-intent and judged
    (``_to_judge``), ``rejected`` is logged as a rejection. Every entry is logged as a
    ``read-entry``."""
    if core is None:
        return Applied(job=job.id)
    from iaso.understand import answer as answer_mod
    from iaso.understand.threshold import reader_threshold

    inputs = job.inputs if isinstance(job.inputs, Mapping) else {}
    claimed = inputs.get("message") if isinstance(inputs.get("message"), Mapping) else {}
    digest = str(claimed.get("digest") or "")
    logged = logged_prompt(core, digest)
    if logged is None:
        return Applied(job=job.id, notes=("the message is not in the prompt log; "
                                          "nothing was confirmed",))
    work = answer_mod.Answering(core, job.session, job=job, digest=digest,
                                message=str(logged["text"]))
    inputs = _with_talked_about(inputs, answer, work.index)
    if digest not in {e.payload.get("digest") for e in core.events() if e.kind == "prompt"}:
        work.entries.append({"kind": "prompt", "payload": {
            "digest": digest, "session": logged.get("session"), "at": logged.get("at")}})
    threshold = reader_threshold(core)
    shown = {str(i["id"]): str(i.get("hash") or "") for i in inputs.get("shown") or ()
             if isinstance(i, Mapping)}
    items = [i for i in inputs.get("questions") or () if isinstance(i, Mapping)]
    by_id = {str(i["id"]): i for i in items}
    by_record = {str(i["record"]): i for i in items if i.get("record")}
    covered: dict[str, str] = {}            # record id -> the version the reading covers
    raw_entries = answer.get("entries") if isinstance(answer, Mapping) else None
    for raw in raw_entries or ():
        if not isinstance(raw, Mapping):
            continue
        raw_id = str(raw.get("id") or "")
        name = normalize_id(raw_id, work.index)
        said = str(raw.get("answer")) if raw.get("answer") in ANSWERS else "open"
        if raw.get("asks_back") and not raw.get("option"):
            said = "open"           # SR-468: a question back, or a change asked, answers nothing
        confidence = _confidence(raw.get("confidence"))
        evidence = str(raw.get("evidence") or "")
        claimed_hash = str(raw.get("hash") or "")
        work.entries.append({"kind": "read-entry", "payload": {
            "job": job.id, "id": name, "hash": claimed_hash, "answer": said,
            "confidence": confidence, "evidence": evidence, "message_digest": digest}})
        if said == "open":
            asked_item = by_id.get(raw_id) or by_id.get(name) or by_record.get(name)
            if asked_item is not None and raw.get("asks_back") \
                    and asked_item.get("kind") in ("judge", "conflict", "sketch"):
                work.notes.append(owner_text.NOT_AN_ANSWER.format(
                    question=asked_item.get("text") or asked_item.get("question"),
                    said=evidence or work.message))
            continue
        if not evidence_in(evidence, work.message):
            work.notes.append(f"the words quoted for {name} are not in the message; "
                              "nothing was changed")
            continue
        passes = confidence >= threshold
        item = by_id.get(raw_id) or by_id.get(name) or by_record.get(name)
        if item is not None and item.get("kind") == "conflict":
            if passes:      # SR-170: a clear pick keeps one version of the conflict
                conflict_items.apply_choice(
                    work.core, item, _picked(item, raw) or Choice(
                        answer=said, change=raw.get("change")), evidence, digest)
            continue
        if item is not None and item.get("kind") == "sketch":
            if passes and not raw.get("delegated"):     # no choice is recommended to them
                _answer_sketch(work, job, item, raw, said, str(logged.get("at") or ""))
            continue
        if item is not None:
            if passes and raw.get("delegated"):
                _left_to_iaso(work, job, item)
            elif passes:    # an answer to the judge's question, never to its records
                _answer_judge_question(work, job, item, raw)
            continue
        record = work.index.get(name)
        if record is None:
            continue
        if name in shown and claimed_hash and claimed_hash != shown[name]:
            work.notes.append(f"{name} was answered at a version that was not shown")
            continue
        if name not in shown or shown[name] != record.hash:
            work.notes.append(f"{name} was not shown to the owner at this version; "
                              "nothing was confirmed")
            continue
        if said == "rejected":
            work.reject(record, evidence, confidence, raw.get("rejection"))
        elif work.statuses[name].confirmation != "confirmed":
            covered[name] = record.hash     # accepted or a change: the judge reads the words
    if covered:
        _to_judge(work, job, inputs, covered)
    return work.applied()


def _to_judge(work: Any, job: Job, inputs: Mapping[str, Any], covered: Mapping[str, str]
              ) -> None:
    """The owner's message kept once as a ``pre-intent`` (``via: read``): verbatim, with the
    records it answered as shown (``question``) and the reply's excerpt (``context``); its
    ``asked`` names only the records the reading covers, at their version. One bare judge job
    after this one judges them with it; nothing is confirmed here (SR-209 EX-2)."""
    from iaso.understand import judge, queue

    texts = {str(i.get("id")): str(i.get("text") or "") for i in inputs.get("shown") or ()
             if isinstance(i, Mapping)}
    work.entries.append({"kind": "pre-intent", "payload": {
        "source": work.digest, "session": job.session, "text": work.message,
        "question": "\n\n".join(texts[i] for i in covered if texts.get(i)), "options": [],
        "context": judge.context_of(work.core, work.digest), "via": "read",
        "asked": {"job": job.id,
                  "records": [{"id": i, "hash": h} for i, h in covered.items()]}}})
    queue.enqueue(work.core, files.make_job(judge.kind, job.session, judge.SCHEMA_ID,
                                            {"records": list(covered)}, needs=job.id))


def _left_to_iaso(work: Any, job: Job, item: Mapping[str, Any]) -> None:
    """The owner left the choice to iaso ("your call"): the recommended option is taken and
    listed as iaso's choice, not theirs (the owner's answer, SR-468). So the question closes as
    withdrawn, which approves nothing: no judge reads the message as their pick."""
    from iaso.understand import judge

    asked = next((q for q in judge.open_questions(work.core, job.session)
                  if str(q.get("key")) == str(item.get("question"))), None)
    if asked is not None and item.get("recommended"):
        work.entries.append({"kind": "question-withdrawn", "payload": {
            "session": job.session, "key": asked.get("key"), "reason": judge.LEFT,
            "source": work.digest, "option": item["recommended"], "said": work.message,
            "kept": dict(asked)}})


def _answer_judge_question(work: Any, job: Job, item: Mapping[str, Any],
                           raw: Mapping[str, Any]) -> None:
    """SR-214: the owner answered an open judge question in a typed message. Their message is
    kept once as a ``pre-intent`` (``via: read``) naming that question (``asked.key``) and the
    records it asked about at the version asked, as a question-tool answer names them: the
    question is answered, so never asked again as it was, and one bare judge job reads the
    records with the owner's words, dropping the point or asking it anew from them. Nothing
    is approved or rejected here; no record is taken as answered (EX-7)."""
    from iaso.understand import judge, queue

    asked = next((q for q in judge.open_questions(work.core, job.session)
                  if str(q.get("key")) == str(item.get("question"))), None)
    if asked is None:
        return
    records = judge.question_targets(asked)
    work.entries.append({"kind": "pre-intent", "payload": {
        "source": work.digest, "session": job.session, "text": work.message,
        "question": str(asked.get("question") or ""),
        "question_id": asked.get("key"), "request": asked.get("request"),
        "point": asked.get("principle") or asked.get("question"), "purpose": "intent",
        "options": [dict(o) for o in asked.get("options") or () if isinstance(o, Mapping)],
        "option": raw.get("option") if raw.get("option") in item.get("resolutions", ()) else None,
        "context": judge.context_of(work.core, work.digest), "via": "read",
        "asked": {"job": asked.get("job"), "key": asked.get("key"),
                  "scope": asked.get("scope", "targeted"),
                  "principle": asked.get("principle") or "", "records": records}}})
    if records:
        queue.enqueue(work.core, files.make_job(
            judge.kind, job.session, judge.SCHEMA_ID,
            {"records": list(dict.fromkeys(r["id"] for r in records)),
             # the round reads this message's answer: it does not ask the point right back
             "answered": [work.digest]}, needs=job.id))


def _answer_sketch(work: Any, job: Job, item: Mapping[str, Any], raw: Mapping[str, Any],
                   said: str, at: str) -> None:
    """The owner answered the design sketch in a typed message: kept as their words, with the
    choice they made; without one it is a correction. ``said_at`` is when they typed it."""
    from iaso.understand import judge, sketch

    option = raw.get("option") if raw.get("option") in item["resolutions"] else {
        "accepted": sketch.MATCHES, "rejected": sketch.REJECTED}.get(said)
    work.entries.append({"kind": "pre-intent", "payload": {
        "source": work.digest, "session": job.session, "text": work.message, "said_at": at,
        "question": item["question"], "options": [], "option": option,
        "context": judge.context_of(work.core, work.digest), "via": "read",
        "asked": {"job": job.id, "sketch": item["question"], "records": []}}})


def _switch_lines(core: Any, payload: Mapping[str, Any]) -> list[str]:
    """What the owner is told of their typed ``/iaso auto-approve`` (SR-115): the switch, and
    why it is not in effect yet when it is not."""
    settings = payload.get("auto_approve")
    on = isinstance(settings, Mapping) and bool(settings.get("enabled"))
    lines = [owner_text.AUTO_APPROVE_SWITCHED.format(state="on" if on else "off")]
    if on:
        from iaso.capture.api import auto_approve_state

        state = auto_approve_state(core)
        if state.configured and not state.effective:
            lines = [owner_text.AUTO_APPROVE_NOT_YET.format(reason=state.reason)]
    return lines


def confirmation_lines(core: Any, turn: Any = None) -> list[str]:
    """``<title>: you said: <evidence>`` for each record the owner's words confirmed for a
    message (``turn``: its prompt digest, or a mapping holding ``prompt_digest``; default:
    the latest prompt)."""
    digest = turn.get("prompt_digest") if isinstance(turn, Mapping) else turn
    if not digest:
        logged = _prompt_entries(core)
        digest = logged[-1].get("digest") if logged else None
    index = core.index()
    lines: list[str] = []
    from iaso import words

    for entry in words.events_of(core, ("config", "approval")):
        payload = entry.payload
        if entry.kind == "config" and payload.get("via") == "typed" \
                and payload.get("prompt_digest") == digest:
            lines.extend(_switch_lines(core, payload))
            continue
        if entry.kind != "approval" or payload.get("prompt_digest") != digest:
            continue
        if payload.get("by") == "agent-relayed" and payload.get("via") == "command":
            titles = ", ".join(index[str(r.get("id"))].title for r in payload["records"]
                               if str(r.get("id")) in index)
            lines.append(owner_text.TYPED_CONFIRMED.format(titles=titles))
            continue
        if payload.get("by") != "owner-words":
            continue
        said = owner_text.CONFIRM_YOU_SAID.format(evidence=payload.get("evidence", ""))
        for record in payload.get("records") or ():
            item = index.get(str(record.get("id")))
            lines.append(f"{item.title}: {said}" if item is not None else said)
    return lines
