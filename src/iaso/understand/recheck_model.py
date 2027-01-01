"""Re-check of the judge's approvals (SR-248, SR-251, DEC-141).

``by: auto-model``: the judge model said the intent is clear (``clear: true``), after the
owner answered its questions (its confidence is then logged and never compared to a bar), from
the text of a large request (``from_request``) or because the record only repeats the owner's
words (``from_words``). Written by the worker only. ``cited_answers_problem`` is the answer check
both
``auto-model`` and an answer-cited ``auto-judge`` pass, in log order (``confirm.checked_entries``):
each cited answer is a question-tool answer logged before the approval, naming each record
it approves at that version."""

from __future__ import annotations

from collections.abc import Callable, Collection, Mapping
from typing import Any

from iaso.contracts import LogEntry


def problem(entry: LogEntry, core: Any) -> str | None:
    """Why an auto-model entry fails its re-check on its own payload, or None."""
    payload: Mapping[str, Any] = entry.payload
    if entry.kind != "approval":
        return f"auto-model {entry.kind}: only the owner revokes"
    records, auto = payload.get("records"), payload.get("auto")
    if not isinstance(records, list) or not records or not all(
            isinstance(r, Mapping) and isinstance(r.get("id"), str) and r.get("hash")
            for r in records):
        return "auto-model approval names no record at a version"
    confidence = auto.get("confidence") if isinstance(auto, Mapping) else None
    if isinstance(auto, Mapping) and auto.get("repeats") is True:
        confidence = 1      # a plain yes or no: it gives none
    if not isinstance(auto, Mapping) or not auto.get("model") or isinstance(
            confidence, bool) or not isinstance(confidence, (int, float)) \
            or not 0 <= confidence <= 1:
        return "auto-model approval carries no model or confidence"
    if auto.get("clear") is not True:
        return "auto-model approval without the judge model saying the intent is clear"
    if not payload.get("answers") and not from_request(entry, core) \
            and not from_words(entry, core):
        return "auto-model approval without a question round (it cites no answer)"
    return None


def accept_bar(core: Any) -> float:
    """The configured accept bar (``Thresholds.accept``, 0.90 by default)."""
    from iaso.judgment.tiers import Thresholds

    return Thresholds.from_config(core.config.judgment.judge).accept


def request_clear(verdict: Mapping[str, Any], bar: float) -> bool:
    """Owner, 2026-12-12: a logged judge verdict that approves its record from the request
    text alone: supported, clear, nothing beyond or contradicting, no answer cited, scored at
    or above the accept ``bar``."""
    score = verdict.get("score")
    return verdict.get("verdict") == "supported" and verdict.get("clear") is True \
        and not verdict.get("beyond") and not verdict.get("contradicts") \
        and not verdict.get("answers") and isinstance(score, (int, float)) \
        and not isinstance(score, bool) and score >= bar


def repeats(verdict: Mapping[str, Any]) -> bool:
    """A logged verdict that the record only repeats the owner's verified words (SR-248)."""
    return verdict.get("repeats") is True and verdict.get("verdict") == "supported" \
        and verdict.get("premise") != "quote-only" and not verdict.get("answers") \
        and not verdict.get("beyond") and not verdict.get("contradicts")


def from_request(entry: LogEntry, core: Any) -> bool:
    """Owner, 2026-12-12 ("Request at 0.90, else ask"): an auto-model approval that cites no
    answer rests on the request text alone only when it names records of a real escalated set and,
    for each record at the hash it names, the latest verdict logged before it (a worker-only
    kind) was given in that set and is ``request_clear``, no owner answer about the record is
    logged between that verdict and the approval, and no rejection or revocation of it at
    that version before the approval. The approval's own confidence is never
    trusted. A new owner message changes the record through capture: a new hash."""
    payload = entry.payload
    named_set = payload.get("set")
    if core is None or payload.get("answers") or not isinstance(named_set, Mapping) \
            or not named_set.get("anchor"):
        return False
    from iaso.capture.spec import SpecError, escalated_sets, set_ids

    anchor = str(named_set["anchor"])
    if anchor not in escalated_sets(core)[0]:
        return False
    try:
        whole = set_ids(core, anchor)
    except SpecError:
        return False
    return {str(r.get("id")) for r in payload.get("records") or () if isinstance(r, Mapping)} \
        <= set(whole) and _verdicts_clear(entry, core, anchor)


def from_words(entry: LogEntry, core: Any) -> bool:
    """Owner, 2027-01-01 ("Haiku alone"): an auto-model approval that cites no answer and no set
    rests on the owner's own logged words when the latest verdict logged before it on each record,
    at the hash it names, says so (``_verdicts_clear``). ``words_problem`` checks the rest."""
    payload = entry.payload
    return core is not None and not payload.get("answers") and not payload.get("set") \
        and (payload.get("auto") or {}).get("repeats") is True \
        and _verdicts_clear(entry, core, None)


def words_problem(payload: Mapping[str, Any], config: Mapping[str, Any] | None,
                  prompts: Collection[str], approved: Collection[str],
                  escalated: Collection[str]) -> str | None:
    """Why a ``from_words`` approval may not stand, or None: the owner's switch on before it, a
    prompt the prompt hook logged before it, and INTs or requirements with no earlier approval and
    in no escalated set."""
    from iaso.capture.autoapprove import SET_ONLY

    if not config or not config.get("enabled"):
        return "auto-model approval without the owner's config auto-approve on before it"
    if payload.get("prompt_digest") not in prompts:
        return "auto-model approval cites no earlier prompt event"
    if (payload.get("auto") or {}).get("prompt_via") != "hook" or payload.get("self_recorded"):
        return "auto-model approval rests on a message the agent recorded itself"
    for item in payload.get("records") or ():
        rid = str(item.get("id"))
        if not rid.startswith(("INT-", "SR-")):
            return f"auto-model approval of {rid}, which is not an eligible record"
        if rid in approved:
            return f"auto-model approval of {rid}, which had an approval before"
        if rid in escalated:
            return f"auto-model approval of {rid}, which {SET_ONLY}"
    return None


def _verdicts_clear(entry: LogEntry, core: Any, anchor: str | None) -> bool:
    """Whether the latest verdict logged before ``entry`` on each record it names, at that hash,
    was given in the set ``anchor`` and is ``request_clear`` (None: in no set, and it
    ``repeats`` the owner), with no owner answer, rejection or take-back since."""
    named = {(str(r.get("id")), str(r.get("hash"))) for r in entry.payload.get("records") or ()
             if isinstance(r, Mapping)}
    ids = {i for i, _ in named}
    if not ids or len(named) != len(ids):
        return False
    latest: dict[str, Mapping[str, Any]] = {}
    answered: set[str] = set()   # the owner answered about it after its verdict
    undone: set[str] = set()     # the owner rejected it or took it back at that version
    for e in core.events():
        if e.digest == entry.digest:
            break
        p = e.payload
        if e.kind == "verdict" and (str(p.get("id")), str(p.get("hash"))) in named:
            latest[str(p["id"])] = p
            answered.discard(str(p["id"]))
        elif e.kind in ("question-answer", "answer-bound"):
            asked = p.get("asked") if isinstance(p.get("asked"), Mapping) else {}
            answered |= ids & {str(r.get("id")) for r in asked.get("records") or ()
                             if isinstance(r, Mapping)}
        elif e.kind in ("rejection", "revocation"):
            undone |= {str(r.get("id")) for r in p.get("records") or ()
                       if isinstance(r, Mapping)
                       and (str(r.get("id")), str(r.get("hash"))) in named}
    bar = accept_bar(core)
    return all(i in latest and i not in answered | undone and latest[i].get("set") == anchor
               and (repeats(latest[i]) if anchor is None else request_clear(latest[i], bar))
               for i in ids)


def cited_answers_problem(payload: Mapping[str, Any], logged: Mapping[str, Mapping[str, Any]],
                          by: str, confirmed: Collection[tuple[str, str]] = (), *,
                          history: Any = None,
                          landed: Callable[[], bool] = lambda: False) -> str | None:
    """Why the answers an approval cites do not carry it, or None. ``logged``: digest ->
    payload of the question-answer entries (and the read path's ``pre-intent`` entries,
    ``via: read``) logged before the approval; ``confirmed``: the ``(id, hash)`` pairs
    approved before it. An answer carries the record at the version asked about or at a
    later wording of a version never confirmed (SR-209 EX-4), never an edit of a confirmed
    one (SR-248 EX-9). An answer stays on the machine it was given on (DEC-116): where one is
    not on file, the approval stands once it is on the shared main branch (``landed``,
    SR-537 EX-8), and before that it carries nothing."""
    from iaso.understand.premise import ANSWER_VIA, carries

    cited = payload.get("answers")
    if not isinstance(cited, list) or not cited:
        return f"{by} approval cites no answer of the owner"
    asked: list[tuple[str, Mapping[str, Any]]] = []
    for digest in cited:
        answer = logged.get(str(digest))
        if answer is None and landed():
            return None
        if answer is None or answer.get("via") not in ANSWER_VIA.values() \
                or not isinstance(answer.get("asked"), Mapping) \
                or payload.get("answer_lineage") and (
                    answer.get("non_answer") or answer.get("study")
                    or answer.get("purpose") == "workflow"):
            return f"{by} approval cites an answer that is no earlier question-tool answer"
        asked.extend((str(digest), item) for item in answer["asked"].get("records") or ()
                     if isinstance(item, Mapping))
    for item in payload.get("records") or ():
        if not isinstance(item, Mapping):
            continue
        rid, current = str(item.get("id")), str(item.get("hash"))
        done = {h for i, h in confirmed if i == rid}
        if payload.get("answer_lineage") and history is not None:
            applicable = any(
                history.applies(digest, target, rid, current, done,
                                branch=str(payload.get("answer_branch") or ""))
                for digest, target in asked
            )
        else:
            applicable = any(target.get("id") == rid
                             and carries(str(target.get("hash")), current, done)
                             for _, target in asked)
        if not applicable:
            return (f"{by} approval of {rid}: no cited answer was asked about it at that "
                    "version or an unconfirmed earlier one")
    return None


def resolved_answers(payload: Mapping[str, Any], logged: Mapping[str, Mapping[str, Any]],
                     bound: Mapping[str, Mapping[str, Any]], core: Any = None, *,
                     message_sessions: Any = None
                     ) -> Mapping[str, Mapping[str, Any]]:
    """``logged`` with the ``asked`` of each answer ``payload`` cites that carries none of
    its own, resolved the way the judge's premise counts it (``premise.answer_entries``):
    from the ``answer-bound`` entry logged before the approval (``bound``: answer digest ->
    its ``asked``, SR-362 EX-6), else, with a ``core``, as the owner's answer to the agent's
    own question in a session the message of an approved record was spoken in. The logged
    payloads are never changed; with no such answer cited, ``logged`` itself is returned."""
    cited = payload.get("answers")
    out: dict[str, Mapping[str, Any]] | None = None
    for digest in cited if isinstance(cited, list) else ():
        answer = logged.get(str(digest))
        if answer is None or (
                answer.get("via") != "question-tool"
                and not (answer.get("via") == "read" and answer.get("message_digest"))
        ):
            continue
        asked: Any = bound.get(str(digest))
        if payload.get("answer_lineage"):
            from iaso.understand.premise import merge_asked

            if isinstance(asked, Mapping):
                asked = merge_asked(answer.get("asked"), asked)
            else:
                asked = answer.get("asked")
        elif answer.get("asked"):
            continue
        if not isinstance(asked, Mapping) and not payload.get("answer_lineage"):
            asked = _spoken_asked(payload, answer, core, message_sessions)
        if asked is None:
            continue
        out = dict(logged) if out is None else out
        out[str(digest)] = {**answer, "asked": asked}
    return logged if out is None else out


def _spoken_asked(payload: Mapping[str, Any], answer: Mapping[str, Any], core: Any,
                  message_sessions: Any = None
                  ) -> Mapping[str, Any] | None:
    """The approval's records whose message was spoken in the session of ``answer``, a plain
    question-tool answer to the agent's own question, as its ``asked``; None when there is
    none, or no ``core`` to read the records and the prompt log from."""
    session = answer.get("session")
    if core is None or not session or answer.get("study") or answer.get("free_text"):
        return None
    from iaso.understand.premise import _message_sessions

    index = core.index()
    records = []
    for item in payload.get("records") or ():
        record = index.get(str(item.get("id"))) if isinstance(item, Mapping) else None
        if record is None:
            continue
        sessions = (message_sessions(record.id) if message_sessions is not None
                    else _message_sessions(core, record))
        if session in sessions:
            records.append({"id": item.get("id"), "hash": item.get("hash")})
    return {"records": records} if records else None
