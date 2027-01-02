"""Derived confirmation states (spec 5.6). Nothing here is stored: every state is computed
from the records' current hashes and the ``approval`` and ``revocation`` events.

- proposed: no (unrevoked, valid) approval of the record exists;
- confirmed: the latest such approval pins the record's current hash;
- unconfirmed-edit: an approval exists but pins an older hash, or (requirements) an approval
  pinned the content of a ``verified_by`` end that has changed since (``changed_tests``): an
  owner-confirmed example's acceptance test cannot change meaning, or be rewritten to pass,
  without the owner seeing it;
- covered (requirements): confirmed, and every example has a verified_by link to an
  existing test.

An approval that fails its re-check (an owner approval written under the agent session marker,
an agent-relayed approval without its cited prompt, affirming quote or quote digest, or a
``by: import`` approval that the import event it carries, written outside the agent session,
did not approve: ``importer/recheck.py``) never confirms anything; ``iaso validate`` reports
it as an error. So does an owner approval carrying a quote, which only a hand-written entry
does, and an entry saying the owner answered in the study room (SR-210 EX-3): the judge
worker's entries and iaso's reading of the owner's own answers approve. An owner approval
with no quote stays valid: ``approvals.approve`` writes it for history and fixtures.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Iterable, Mapping, Sequence
from typing import TYPE_CHECKING, Any

from iaso.contracts import LogEntry, Record, RecordStatus
from iaso.log import entry_digest
from iaso.normalize import sha256_text
from iaso.trace import record_links

if TYPE_CHECKING:
    from iaso.api import Core


def affirmation_in(quote: str, affirmations: Sequence[str]) -> str | None:
    """The first configured affirmation term found in ``quote`` as a whole word or phrase."""
    lowered = quote.lower()
    for term in affirmations:
        words = [re.escape(w) for w in term.lower().split()]
        if not words:
            continue
        pattern = r"(?<![\w])" + r"\s+".join(words) + r"(?![\w])"
        if re.search(pattern, lowered):
            return term
    return None


NOT_IN_STORE = "the owner store lacks: no hook of theirs wrote it"


def entry_problem(entry: LogEntry, prompt_digests: set[str],
                  affirmations: Sequence[str], core: Any = None) -> str | None:
    """Why an approval or revocation entry fails its re-check, or None (spec 5.6)."""
    payload: Mapping[str, Any] = entry.payload
    stored = entry.stored_payload if entry.stored_payload is not None else payload
    if entry.stored_payload is not None:
        from iaso.legacy_settings import read_old_payload

        if payload != read_old_payload(stored):
            return f"{entry.kind} entry does not match its stored payload (modified)"
    if entry.digest != entry_digest({"v": 1, "kind": entry.kind, "at": entry.at,
                                     "marker": entry.marker, "payload": dict(stored),
                                     "prev": entry.prev}):
        return f"{entry.kind} entry does not match its digest (modified)"
    by = payload.get("by")
    if by in ("owner-words", "agent-relayed") and entry.kind == "approval" and core is not None:
        from iaso import ownerstore

        if not ownerstore.holds(core.root, entry):   # SR-537: a script can log the words too
            return f"{by} {entry.kind} {NOT_IN_STORE}"
    if by in ("owner-words", "undone", "agent-relayed"):
        # DEC-116: the owner's text is local; a machine without it takes the outcome as it
        # stands (the entry was validated once, where the words were) and re-checks nothing
        from dataclasses import replace

        from iaso import words

        if words.unavailable(core, entry):
            records = payload.get("records")
            if not isinstance(records, list) or not all(
                    isinstance(r, Mapping) and isinstance(r.get("id"), str) and r.get("hash")
                    for r in records) or not isinstance(payload.get("prompt_digest"), str):
                return f"{by} {entry.kind} names no record at a version or no prompt"
            return None
        if core is not None:
            entry = replace(entry, payload=words.joined(core, entry))
            payload = entry.payload
    if by in ("owner-words", "undone"):  # SP8: re-checked by the understand layer
        from iaso.understand.recheck import problem

        # an undone entry is checked against the log it is in; an owner-words one
        # keeps to its own payload (the session's prompt log is not part of the committed history)
        reason = problem(entry, core if by == "undone" else None)
        if (reason is None and (by == "owner-words" or entry.marker != "none")
                and payload.get("prompt_digest") not in prompt_digests):
            return f"{by} {entry.kind} cites no earlier prompt event"
        return reason
    if by == "auto-model":   # SR-191: the judge model's verdict on the owner's verified words
        from iaso.understand.recheck import problem

        return problem(entry, core)
    if by == "import":  # upstream human consent pinning the imported content (next-plan 9.3)
        return "import approvals no longer exist: the importer is removed; it confirms nothing"
    if by == "study-room" or payload.get("via") == "study-room":
        # no study room puts questions in this version (plan section 3), so no such entry
        # names a question at that version (SR-210 EX-3)
        return (f"study-room {entry.kind} with no question put at that version: only the "
                "judge worker's entries and iaso's reading of the owner's own answers approve")
    if by == "owner":
        if entry.marker != "none":
            return (f"owner {entry.kind} written under the agent session marker "
                    f"({entry.marker})")
        if core is not None:
            from iaso import ownerstore

            if not ownerstore.holds(core.root, entry):   # SR-537
                return f"owner {entry.kind} {NOT_IN_STORE}"
        if entry.kind == "approval" and payload.get("via") == "button":
            return "button approvals no longer exist (SR-380): the card-press surface is removed"
        if entry.kind == "approval" and (payload.get("quote") or payload.get("quote_digest")):
            return ("owner approval quoting the owner's words, written by hand: only the judge "
                    "worker's entries and iaso's reading of the owner's own answers approve")
        return None
    if by == "agent-relayed":
        digest = payload.get("prompt_digest")
        if not digest or digest not in prompt_digests:
            return f"agent-relayed {entry.kind} cites no earlier prompt event"
        quote = payload.get("quote")
        if not isinstance(quote, str) or not quote.strip():
            return f"agent-relayed {entry.kind} carries no owner quote"
        if payload.get("quote_digest") != sha256_text(quote):
            return f"agent-relayed {entry.kind} quote does not match its quote_digest"
        if entry.kind == "approval" and payload.get("via") == "command":
            # SP8: a past typed /iaso approve|confirm (gone, SR-209) is checked by its parse
            from iaso.understand.typed import legacy_ids

            typed_ids = legacy_ids(quote)
            named = {str(r.get("id")) for r in payload.get("records") or []
                     if isinstance(r, Mapping)}
            if typed_ids is None or not named <= set(typed_ids):
                return "agent-relayed command approval: the quote is not the typed command"
            return None
        choice = payload.get("choice")
        if entry.kind == "approval" and isinstance(choice, Mapping):
            # the owner's pick between the options a conflict card showed ("keep feat-x's",
            # "keep this one", "both"): the quote names the chosen option (R17)
            from iaso.awareness.answer import choice_named

            if not choice_named(quote, choice):
                return "agent-relayed approval quote does not name the option chosen"
            return None
        if entry.kind == "approval" and affirmation_in(quote, affirmations) is None:
            return "agent-relayed approval quote contains no affirmation"
        return None
    if by == "owner-answer":   # SR-259: re-checked against the logged answer (checked_entries)
        answer = payload.get("answer")
        if entry.kind != "approval" or not isinstance(answer, Mapping) \
                or not answer.get("digest"):
            return f"owner-answer {entry.kind} cites no logged question-tool answer"
        if core is not None:
            from iaso import ownerstore

            if not ownerstore.holds(core.root, entry):   # SR-537: a script can log both
                return f"owner-answer {entry.kind} {NOT_IN_STORE}"
        return None
    if by == "auto-judge":
        if entry.kind != "approval":
            return f"auto-judge {entry.kind}: only the owner revokes"
        return None  # re-checked in log order by checked_entries (sp2 8.2)
    return f"{entry.kind} has an unknown source by={by!r}"


def owner_answer_problem(payload: Mapping[str, Any], answers: Mapping[str, Mapping[str, Any]],
                         used: dict[str, str], core: Any = None) -> str | None:
    """SR-259: an approval the question-answer hook wrote (under the agent session marker)
    counts only when the question-tool answer it cites was logged before it, is an answer,
    has confirmed no other decision (``used``: answer digest -> the decision it confirmed),
    and is the owner's pick to the question iaso filed for that decision
    (``answer.answer_problem``)."""
    from iaso.awareness.answer import answer_problem
    from iaso.boundary import no_judge, one_question

    digest = str((payload.get("answer") or {}).get("digest"))
    logged = answers.get(digest)
    if logged is None or logged.get("non_answer"):
        return "owner-answer approval cites no earlier question-tool answer"
    decision = ",".join(sorted(str(r.get("id")) for r in payload.get("records") or ()
                               if isinstance(r, Mapping)))
    if used.get(digest, decision) != decision:
        return f"owner-answer approval cites an answer that already confirmed {used[digest]}"
    asked = next((q for q in (one_question, no_judge) if q.asked(logged)), None)
    problem = asked.problem(payload, logged, answers) if asked \
        else answer_problem(core, payload, logged)
    if problem is None:
        used[digest] = decision
    return problem


def checked_entries(entries: Iterable[LogEntry], affirmations: Sequence[str],
                    escalated: Collection[str] = (), core: Any = None
                    ) -> list[tuple[LogEntry, str | None]]:
    """Approval and revocation entries in log order, each with its re-check problem.
    ``escalated``: the records of escalated spec sets (``escalated_of``: record id -> its
    set), which no fast-track auto-judge approval confirms; callers holding a Core use
    ``checked``/``remaining``."""
    from iaso.capture.autoapprove import recheck
    from iaso.understand.premise import ANSWER_VIA, EvidenceHistory, answer_source, merge_asked
    from iaso.understand.recheck_model import (
        cited_answers_problem,
        from_request,
        from_words,
        resolved_answers,
        words_problem,
    )

    entries = list(entries)
    answers: dict[str, Mapping[str, Any]] = {}   # the owner's question-tool answers so far
    used: dict[str, str] = {}   # SR-259: answer digest -> the decision its approval confirmed
    bound: dict[str, Mapping[str, Any]] = {}     # SR-362: answer digest -> its bound 'asked'
    history = EvidenceHistory()
    prompts: set[str] = set()
    said: dict[str, str] = {}   # DEC-116: the owner's text split out of shared entries
    calibrations: dict[str, LogEntry] = {}
    config: Mapping[str, Any] | None = None
    approved: set[str] = set()  # records with an owner, relayed or imported approval
    confirmed: set[tuple[str, str]] = set()   # (id, hash) of every approval accepted so far
    out: list[tuple[LogEntry, str | None]] = []
    from functools import cache, partial

    from iaso import ownerstore

    @cache
    def shared_tip() -> str:
        return ownerstore.remote_tip(core.root) if core is not None else ""

    def landed(entry: LogEntry) -> bool:
        """For a reader only. This picture of shared main can be moved, so a push takes nothing
        from here: ``premerge.owner_entries`` wants the receipt or the remote itself."""
        return bool(shared_tip()) and ownerstore.on_remote(core.root, entry.name, entry,
                                                           shared_tip())

    @cache
    def lookup():
        from iaso.approvals import prompt_lookup

        return prompt_lookup(core)

    @cache
    def message_sessions(record_id: str) -> set[str]:
        from iaso.understand.premise import _message_sessions

        return _message_sessions(core, core.index()[record_id], lookup())

    for entry in entries:
        history.observe(entry)
        if entry.kind == "prompt":
            digest = entry.payload.get("digest")
            if isinstance(digest, str):
                prompts.add(digest)
        elif entry.kind == "owner-words":
            if isinstance(entry.payload.get("text"), str):
                said[str(entry.payload.get("digest"))] = entry.payload["text"]
        elif entry.kind == "config":
            from iaso.capture.ownerconfig import is_owner_config

            if is_owner_config(entry, prompts, said,
                                root=core.root if core is not None else None):
                config = entry.payload["auto_approve"]
        elif entry.kind == "calibration":
            calibrations[entry.digest] = entry
        elif entry.kind in ANSWER_VIA:
            if answer_source(entry.kind, entry.payload):
                answers[entry.digest] = entry.payload   # a pre-intent: the worker's only
        elif entry.kind == "answer-bound":
            target, asked = str(entry.payload.get("answer")), entry.payload.get("asked")
            if isinstance(asked, Mapping) and target in answers:
                bound[target] = merge_asked(bound.get(target), asked)
        elif entry.kind in ("approval", "revocation"):
            # an owner's approval with no proof fails here, in ``entry_problem`` (SR-537), an old
            # one too; nothing in the log can set another aside
            problem = entry_problem(entry, prompts, affirmations, core)
            by = entry.payload.get("by")
            # an answer given in another checkout stays in its log: the proof that the owner's hook
            # wrote the approval (``entry_problem``) stands for it here
            if problem is None and by == "owner-answer" and (
                    core is None or entry.payload["answer"]["digest"] in answers):
                problem = owner_answer_problem(entry.payload, answers, used, core)
            cited: Mapping[str, Mapping[str, Any]] = answers
            if problem is None and by in ("auto-judge", "auto-model") \
                    and entry.kind == "approval":
                # an answer with no 'asked' of its own counts as the judge's premise counts it
                cited = resolved_answers(entry.payload, answers, bound, core,
                                         message_sessions=message_sessions)
            shared = partial(landed, entry)
            if problem is None and by == "auto-judge":
                problem = recheck(entry, config, calibrations, prompts, approved, escalated,
                                  cited, confirmed=confirmed, history=history, landed=shared)
            if problem is None and by == "auto-model" and entry.kind == "approval" \
                    and not from_request(entry, core):
                problem = (words_problem(entry.payload, config, prompts, approved, escalated)
                           if from_words(entry, core) else
                           cited_answers_problem(entry.payload, cited, "auto-model",
                                                 confirmed, history=history, landed=shared))
            if problem is None and entry.kind == "approval":
                history.confirm(entry.payload)
                confirmed.update((str(r.get("id")), str(r.get("hash")))
                                 for r in entry.payload.get("records") or []
                                 if isinstance(r, Mapping))
            if problem is None and entry.kind == "approval" and by != "auto-judge":
                approved.update(str(r.get("id")) for r in entry.payload.get("records") or []
                                if isinstance(r, Mapping))
            out.append((entry, problem))
    return out


# R13 Q4: the label of every confirmation resting on a prompt the agent recorded itself
SELF_RECORDED = "self-recorded message"


def is_self_recorded(payload: Mapping[str, Any]) -> bool:
    """Whether an approval rests on a message the agent recorded itself (R13 Q4): an
    agent-relayed approval whose cited prompt was not logged by the host's prompt hook
    (``iaso relay`` writes ``self_recorded``). The one test every surface (``iaso show``,
    ``iaso explain``, the merge glance, ``iaso hosts status``) labels by."""
    return payload.get("by") == "agent-relayed" and payload.get("self_recorded") is True


def remaining_entries(entries: Iterable[LogEntry], affirmations: Sequence[str],
                      escalated: Collection[str] = (), core: Any = None
                      ) -> dict[str, list[tuple[str, str, LogEntry]]]:
    """Per record, the valid approvals ``(hash, by, entry)`` left after revocations, in
    order (the entry carries the labels: ``self_recorded``, the auto-judge score, a set)."""
    return _standing(checked_entries(entries, affirmations, escalated, core))


def _standing(pairs: Iterable[tuple[LogEntry, str | None]]
              ) -> dict[str, list[tuple[str, str, LogEntry]]]:
    remaining: dict[str, list[tuple[str, str, LogEntry]]] = {}
    for entry, problem in pairs:
        if problem is not None:
            continue
        by = str(entry.payload.get("by"))
        for item in entry.payload.get("records") or []:
            if not isinstance(item, Mapping) or not isinstance(item.get("id"), str):
                continue
            record_id, record_hash = item["id"], str(item.get("hash"))
            approvals = remaining.setdefault(record_id, [])
            if entry.kind == "approval":
                approvals.append((record_hash, by, entry))
            elif approvals:
                kept = [a for a in approvals if a[0] != record_hash]
                # an archived undo went there with every approval it took back: no other is its
                archived = "/" in entry.name and ":" in entry.name
                remaining[record_id] = kept if len(kept) < len(approvals) or archived \
                    else approvals[:-1]
    return remaining


def escalated_of(core: Core) -> dict[str, frozenset[str]]:
    """Every record of an escalated spec set, anchor included (the ids of
    ``iaso.capture.spec.escalated_ids``), with the whole set it belongs to."""
    from iaso.capture.spec import escalated_sets

    out: dict[str, frozenset[str]] = {}
    for anchor, members in escalated_sets(core)[0].items():
        whole = frozenset([anchor, *members])
        out.update(dict.fromkeys(whole, whole))
    return out


# Every kind ``checked_entries`` reads (the re-check inputs, then approvals and revocations),
# and ``renumber`` for ``carry_renumbers``: a reader holding a Core loads these kinds only, so
# a long-lived worker stays small as the log grows (report-30e224a3).
CONFIRM_KINDS = ("prompt", "owner-words", "config", "calibration", "question-answer",
                 "answer-bound", "answer-unbound", "pre-intent", "approval",
                 "revocation", "renumber")


def confirm_events(core: Any) -> Sequence[LogEntry]:
    """``core``'s events of ``CONFIRM_KINDS``, in log order."""
    from iaso import words

    return words.events_of(core, CONFIRM_KINDS)


def checked(core: Core, escalated: Collection[str] | None = None
            ) -> list[tuple[LogEntry, str | None]]:
    """``checked_entries`` of ``core``'s event log with every re-check input (the one entry
    point for callers holding a Core), kept while the log and the records stay as they are.
    ``escalated``: ``escalated_of`` when not given."""
    escalated = (escalated_of(core) if escalated is None else escalated) or ()
    from iaso.capture.autoapprove import SET_ONLY

    if look := getattr(core, "_look", None):
        look()      # an approval another process wrote meanwhile counts too
    index, config = core.index(), core.config
    log = getattr(core, "_log_generation", None)       # moves when this core logs or forgets
    held = getattr(core, "_checked", None)
    if log is None or held is None or held[0] != log or held[1] is not index \
            or held[2] is not config:
        held = core._checked = (log, index, config, [])
    for given, out in held[3]:
        # sets that refused nothing changed nothing: the same check without them says the same
        if given == escalated or not escalated and not any(p and SET_ONLY in p for _, p in out):
            return out
    out = checked_entries(confirm_events(core), config.approve.affirmations, escalated, core)
    held[3].append((escalated, out))
    return out


def remaining(core: Core) -> dict[str, list[tuple[str, str, LogEntry]]]:
    return carry_renumbers(core, _standing(checked(core)))[0]


def carry_renumbers(core: Core, standing: dict[str, list[tuple[str, str, LogEntry]]]
                    ) -> tuple[dict[str, list[tuple[str, str, LogEntry]]], dict[str, str]]:
    """The approvals a ``renumber`` carries to the new ID while the words are unchanged
    (sp6 5.4, R17), and ``{new id: old id}`` for the records confirmed only that way. The
    one choke point every confirmation reader goes through (``statuses``, ``remaining``);
    nothing is imported when the log holds no ``renumber`` entry."""
    if not any(e.kind == "renumber" for e in confirm_events(core)):
        return standing, {}
    from iaso.ids.aliases import carry, revocations_of

    return carry(core, standing, revocations_of(checked(core)))


def pinned_through_renumbers(core: Core, pairs: Iterable[tuple[LogEntry, str | None]]
                             ) -> list[tuple[LogEntry, str | None, list[Mapping[str, Any]]]]:
    """``pairs`` (``checked_entries`` output), each entry with the records it pins read
    through every ``renumber`` (sp6 5.4, R17): an approval a renumber carries pins the new ID
    at its current hash too, the old item's other fields (``ends``, ``verified``) kept. The
    one choke point for the readers of what an approval pinned outside the confirmation
    states (``merge.approved_ends``, ``boundary.report._set_confirmed``); nothing is
    imported when the log holds no ``renumber`` entry."""
    carried: Mapping[tuple[str, str, str], tuple[str, str]] = {}
    if any(e.kind == "renumber" for e in confirm_events(core)):
        from iaso.ids.aliases import carried_items

        carried = carried_items(core)
    out: list[tuple[LogEntry, str | None, list[Mapping[str, Any]]]] = []
    for entry, problem in pairs:
        items = [r for r in entry.payload.get("records") or [] if isinstance(r, Mapping)]
        if carried and entry.kind == "approval":
            for item in list(items):
                hit = carried.get((entry.digest, str(item.get("id")), str(item.get("hash"))))
                if hit is not None:
                    items.append({**item, "id": hit[0], "hash": hit[1]})
        out.append((entry, problem, items))
    return out


def self_recorded_approvals(entries: Iterable[LogEntry], affirmations: Sequence[str],
                            escalated: Collection[str] = ()) -> int:
    """How many valid approvals rest on a self-recorded message (R13 Q4)."""
    return sum(1 for entry, problem in checked_entries(entries, affirmations, escalated)
               if problem is None and entry.kind == "approval"
               and is_self_recorded(entry.payload))


def verified_end(link: Any) -> str | None:
    """The key an approval pins a ``verified_by`` end under: its test node or path."""
    if link.kind != "verified_by":
        return None
    target = link.target
    return target.test or target.path


def approved_test_pins(entries: Iterable[LogEntry], affirmations: Sequence[str],
                       index: Mapping[str, Record], core: Any = None
                       ) -> dict[str, dict[str, set[str]]]:
    """``{SR: {verified_by end: content hashes}}``: what the owner's approvals of each
    requirement at its current hash pinned for its acceptance tests (approvals still standing
    after revocations). An approval written before ends were pinned pins nothing."""
    return _test_pins(checked_entries(entries, affirmations, core=core), index)


def _test_pins(pairs: Iterable[tuple[LogEntry, str | None]], index: Mapping[str, Record]
               ) -> dict[str, dict[str, set[str]]]:
    standing: dict[str, list[tuple[str, Mapping[str, Any]]]] = {}
    for entry, problem in pairs:
        if problem is not None:
            continue
        for item in entry.payload.get("records") or []:
            if not isinstance(item, Mapping) or not isinstance(item.get("id"), str):
                continue
            record_id, record_hash = item["id"], str(item.get("hash"))
            kept = standing.setdefault(record_id, [])
            if entry.kind == "approval":
                pins = item.get("verified")
                kept.append((record_hash, pins if isinstance(pins, Mapping) else {}))
            elif kept:
                rest = [k for k in kept if k[0] != record_hash]
                standing[record_id] = rest if len(rest) < len(kept) else kept[:-1]
    out: dict[str, dict[str, set[str]]] = {}
    for record_id, kept in standing.items():
        record = index.get(record_id)
        if record is None:
            continue
        for record_hash, pins in kept:
            if record_hash != record.hash:
                continue
            for end, digest in pins.items():
                out.setdefault(record_id, {}).setdefault(str(end), set()).add(str(digest))
    return out


def changed_tests(states: Iterable[Any], pinned: Mapping[str, set[str]]) -> tuple[str, ...]:
    """The ``verified_by`` ends whose current content no approval pinned (a missing end
    counts: deleting a confirmed example's test is a change too)."""
    out: list[str] = []
    for state in states:
        end = verified_end(state.link)
        if state.state == "retired" or end is None or end not in pinned:
            continue
        now = state.current.target if state.current is not None else None
        if now is None or now not in pinned[end]:
            if end not in out:
                out.append(end)
    return tuple(out)


def added_links(core: Any, record: Record, item: Mapping[str, Any]) -> list[str]:
    """SR-747: the links to other records ``record`` got since ``item`` (an approval's or a
    verdict's, which notes them) was written. None for one from before they were noted: the merge
    check compares those with the base (``report._unapproved_sets``)."""
    noted = item.get("links")
    if not isinstance(noted, list):
        return []
    added = set(record_links(record)) - set(map(str, noted))
    if added and any(e.kind == "renumber" for e in confirm_events(core)):
        from iaso.ids.aliases import _mapping, entries

        for entry in entries(core):     # the same link, to a record that got another number
            new = _mapping(entry.payload)
            noted = [*noted, *(f"{kind} {new[to]}" for kind, _, to in (
                str(n).partition(" ") for n in noted) if to in new)]
        added -= set(map(str, noted))
    return sorted(added)


def _item_of(payload: Mapping[str, Any], ids: Collection[str]) -> Mapping[str, Any]:
    return next((r for r in payload.get("records") or ()
                 if isinstance(r, Mapping) and r.get("id") in ids), {})


def confirmation_of(record: Record,
                    approvals: Sequence[tuple[str, str]]) -> tuple[str, str | None]:
    if not approvals:
        return "proposed", None
    latest_hash, by = approvals[-1]
    if latest_hash == record.hash:
        return "confirmed", by
    return "unconfirmed-edit", by


def judge_auto(payload: Mapping[str, Any]) -> Mapping[str, Any] | None:
    """The ``auto`` payload of a judge approval (SR-251), for its label (an older entry
    carries its score at the top); None for any other approval."""
    if payload.get("by") not in ("auto-judge", "auto-model"):
        return None
    auto = payload.get("auto")
    return auto if isinstance(auto, Mapping) else payload


def statuses(core: Core, ids: Iterable[str] | None = None) -> dict[str, RecordStatus]:
    index = core.index()
    selected = list(index) if ids is None else [i for i in ids if i in index]
    standing, carried = carry_renumbers(core, _standing(checked(core)))
    approvals = {r: [(h, by) for h, by, _ in items] for r, items in standing.items()}
    pins = _test_pins(checked(core, ()), index)
    from iaso.hashing import stat_cached

    with stat_cached(core.root):
        states = core.link_states(selected)
    by_record: dict[str, list] = {}
    for state in states:
        by_record.setdefault(state.link.source, []).append(state)
    superseded: dict[str, str] = {}
    for record in index.values():
        for link in record.links:
            if link.kind == "supersedes" and link.target.record in index:
                superseded[link.target.record] = record.id
    out: dict[str, RecordStatus] = {}
    for record_id in selected:
        record = index[record_id]
        confirmation, by = confirmation_of(record, approvals.get(record_id, []))
        latest = standing.get(record_id)
        if confirmation == "confirmed" and latest and added_links(core, record, _item_of(
                latest[-1][2].payload, (record_id, carried.get(record_id, record_id)))):
            confirmation = "unconfirmed-edit"
        self_recorded = bool(confirmation != "proposed" and latest
                             and is_self_recorded(latest[-1][2].payload))
        record_states = tuple(by_record.get(record_id, ()))
        uncovered: tuple[str, ...] = ()
        covered = False
        moved: tuple[str, ...] = ()
        if record.kind == "requirement" and confirmation == "confirmed" and record_id in pins:
            moved = changed_tests(record_states, pins[record_id])
            if moved:
                confirmation = "unconfirmed-edit"
        if record.kind == "requirement":
            verified = [s for s in record_states
                        if s.link.kind == "verified_by" and s.state != "dangling"]
            named = {s.link.example for s in verified if s.link.example}
            uncovered = tuple(e.id for e in record.examples if e.id not in named)
            has_cover = bool(verified) if not record.examples else not uncovered
            covered = confirmation == "confirmed" and has_cover
        out[record_id] = RecordStatus(
            id=record_id, confirmation=confirmation,  # type: ignore[arg-type]
            approved_by=by,  # type: ignore[arg-type]
            covered=covered, uncovered_examples=uncovered, links=record_states,
            superseded_by=superseded.get(record_id), changed_tests=moved,
            self_recorded=self_recorded,
            carried_from=carried.get(record_id) if confirmation == "confirmed" else None,
            auto=judge_auto(latest[-1][2].payload) if latest and confirmation == "confirmed"
            else None)
    return out
