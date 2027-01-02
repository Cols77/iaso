"""Append-only links from owner replies to versions of particular records."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from pathlib import Path
from textwrap import shorten
from types import SimpleNamespace
from typing import Any

from iaso.capture.records import CaptureError


def _in_loop_of(core: Any, request: str) -> Callable[[Any], bool]:
    """Whether an answer was given in the intent loop ``request`` opened, whichever of the
    owner's messages in that loop it followed: in the loop's own session, while it was open and
    the newest one. Without it a typed "go on" cut the later answers off from the loop."""
    from iaso.understand import cmd_intent

    held = [(path.parent.parent.name, data) for root in cmd_intent._checkouts(Path(core.root))
            for path, data in cmd_intent.loops(root)]

    def inside(entry: Any) -> bool:
        session = entry.payload.get("session")
        open_then = [data for name, data in held if name == session
                     and str(data.get("opened_at") or "~") <= entry.at
                     and not (cmd_intent._passed(data, "build")
                              and str(data["stages"]["build"].get("at") or "") < entry.at)]
        newest = max(open_then, key=lambda d: str(d["opened_at"]), default=None)
        return newest is not None and newest.get("digest") == request

    return inside


def checked_links(core: Any, raw: Any, plan: Any, request: str | None) -> list[tuple]:
    if raw is None:
        return []
    if not isinstance(raw, list) or not request:
        raise CaptureError("answer_links requires a list and the original request")
    from iaso.approvals import find_prompt
    from iaso.understand import premise
    from iaso.understand.premise import answer_source, reply_text

    session = find_prompt(core, request).get("session")
    in_loop = _in_loop_of(core, request)
    replies = {
        entry.digest: entry
        for entry in core.events()
        if answer_source(entry.kind, entry.payload)
    }
    positions = {digest: i for i, digest in enumerate(replies)}
    existing = {rid for rid, _ in plan.updates}
    targets = (existing | {"intent"} | {f"#{n + 1}" for n in range(len(plan.requirements))}
               | {f"decision:{n + 1}" for n in range(len(plan.decisions))})
    out = []
    for n, item in enumerate(raw, 1):
        if not isinstance(item, Mapping):
            raise CaptureError("each answer link must be a mapping")
        entry = replies.get(str(item.get("source")))
        target = str(item.get("target"))
        if (
            entry is None
            or target not in targets
            or target == "intent"
            and not (plan.intent or plan.intent_ref)
        ):
            wrong = (f"no reply has the source {item.get('source')}" if entry is None else
                     f"this capture neither adds nor updates the target {target}")
            raise CaptureError(
                "answer link must name an existing reply and a record in this capture; "
                f"link {n}: {wrong}"
            )
        payload = entry.payload
        known_request = payload.get("request")
        if (known_request and known_request != request and not in_loop(entry)
                or not known_request and payload.get("session") != session):
            raise CaptureError("answer link must belong to this request")
        if (
            payload.get("non_answer") and not premise.unclear(entry)
            or payload.get("proof")
            or payload.get("study")
            or payload.get("purpose") == "workflow"
        ):
            raise CaptureError("this reply cannot support a record")
        answer = reply_text(core, payload)
        passage = item.get("passage")
        if passage is not None and (
            not isinstance(passage, list)
            or len(passage) != 2
            or any(type(n) is not int for n in passage)
            or not 0 <= passage[0] < passage[1] <= len(answer)
        ):
            raise CaptureError("passage must name a nonempty range in the original reply")
        prior = item.get("supersedes")
        if prior is not None and positions.get(str(prior), len(replies)) >= positions[entry.digest]:
            raise CaptureError("supersedes must name an earlier reply")
        if not str(item.get("point") or "").strip():
            raise CaptureError("answer link must name the clarification point")
        out.append((entry, target, passage, prior, str(item["point"]), request))
    return out


def of_decision(core: Any, sources: list[str], question: str) -> list[tuple]:
    """The checked links of one new decision to the owner's answers it rests on, each held to the
    request that answer was given to."""
    asked = {e.digest: e.payload.get("request") for e in core.events() if e.digest in sources}
    plan = SimpleNamespace(updates=[], requirements=[], decisions=[None], intent=None,
                           intent_ref=None)
    out = []
    for source in sources:
        if source not in asked:
            raise CaptureError(f"no reply of the owner's has the source {source}")
        if not asked[source]:
            raise CaptureError(f"{source} does not say which request it answered: write the "
                               "decision with a capture that names the request and `answer_links`")
        out += checked_links(core, [{"source": source, "target": "decision:1",
                                     "point": question or "the decision"}], plan,
                             str(asked[source]))
    return out


def decided(core: Any, record: str, links: list[tuple]) -> None:
    """Tie the new decision ``record`` to its answers and have the judge read it with them. One that
    rests on no answer is an assumption: no reading approves it, so none is asked for."""
    if not links:
        return
    from iaso.contracts import CaptureResult
    from iaso.understand import judge

    bind_links(core, links, None, [], [record])
    judge.queue_for_capture(core, CaptureResult(written=(record,)), prompt_digest=links[0][-1])


def bind_links(core: Any, links: list[tuple], intent: str | None, requirements: list[str],
               decisions: list[str]) -> list[str]:
    """Tie earlier answers of the owner to the records they inform; the ids of those records."""
    if not links:
        return []
    from iaso.understand import premise
    from iaso.understand.judge import _branch_of

    index = core.index()
    branch = _branch_of(core.root)
    entries = []
    context: dict[str, list[dict[str, str]]] = {}   # an unclear reply's digest -> records
    for entry, target, passage, prior, point, request in links:
        if target == "intent":
            rid = intent
        elif target.startswith("#"):
            rid = requirements[int(target[1:]) - 1]
        elif target.startswith("decision:"):
            rid = decisions[int(target.split(":", 1)[1]) - 1]
        else:
            rid = target
        if premise.unclear(entry):
            # the intent says what its requirements say: judged without the reply it would be
            # found against the owner's first words, as they were before the reply
            held = context.setdefault(entry.digest, [])
            held += [pin for i in (rid, intent) if i
                     and (pin := {"id": i, "hash": index[i].hash}) not in held]
            continue
        pin = {
            "id": rid,
            "hash": index[rid].hash,
            "passage": passage,
            "supersedes": prior,
            "point": point,
            "request": request,
            "branch": branch,
        }
        entries.append(
            (
                "answer-bound",
                {
                    "answer": entry.digest,
                    "session": entry.payload.get("session"),
                    "asked": {"records": [pin]},
                },
            )
        )
    bound = [str(payload["asked"]["records"][0]["id"]) for _, payload in entries]
    core.log_append_many("events", entries + [
        (premise.CONTEXT, {"reply": digest, "records": held}) for digest, held in context.items()])
    return [*bound, *(pin["id"] for held in context.values() for pin in held)]


def evidence_for(core: Any, record: Any) -> list[dict[str, Any]]:
    from iaso.understand.judge import _branch_of
    from iaso.understand.premise import _answer_data, answer_entries, merge_asked, reply_text
    from iaso.understand.short import is_short

    approved, bound, answers, history = _answer_data(core.events())
    applicable = {entry.digest for entry in answer_entries(core, record, verified_only=True)}
    confirmed = approved.get(record.id, set())
    branch = _branch_of(core.root) if applicable else ""
    evidence = []
    for entry in answers:
        payload = entry.payload
        asked = merge_asked(payload.get("asked"), bound.get(entry.digest) or {})
        for target in asked["records"]:
            version = target.get("hash")
            renamed = history.aliases.get((record.id, record.hash)) == (target.get("id"), version)
            if target.get("id") != record.id and not renamed:
                continue
            used = entry.digest in applicable and history.applies(
                entry.digest, target, record.id, record.hash, confirmed, branch=branch
            )
            status = "applicable" if used else "excluded"
            if used:
                if renamed:
                    reason = "same record before renumbering"
                else:
                    reason = "same version" if version == record.hash else "draft carried forward"
            elif is_short(asked):
                status, reason = "excluded", "a short version of the owner's words, no yes to it"
            elif (entry.digest, record.id) in history.inactive:
                status = (
                    "superseded"
                    if any(
                        r.get("supersedes") == entry.digest and r.get("id") == record.id
                        for item in bound.values()
                        for r in item["records"]
                    )
                    else "withdrawn"
                )
                reason = (
                    "corrected by a later reply" if status == "superseded" else "link withdrawn"
                )
            elif cutoff := history.cutoffs.get((entry.digest, record.id)):
                reason = f"the reply was used to confirm {cutoff}, an earlier version"
            else:
                reason = "the reply does not apply to this version"
            evidence.append(
                {
                    "source": entry.digest,
                    "question_id": payload.get("question_id"),
                    "question": payload.get("question"),
                    "answer": reply_text(core, payload),
                    "request": target.get("request") or payload.get("request"),
                    "point": target.get("point") or asked.get("principle"),
                    "purpose": payload.get("purpose", "intent"),
                    "target": {"id": record.id, "hash": record.hash},
                    "version": version,
                    "passage": target.get("passage"),
                    "supersedes": target.get("supersedes"),
                    "status": status,
                    "reason": reason,
                }
            )
    return evidence


def request_evidence(core: Any, request: str) -> list[dict[str, Any]]:
    """Unlinked replies for a request, including scope that still needs verification."""
    from iaso.understand.premise import _answer_index, merge_asked

    _, bound, answers = _answer_index(core.events())
    rows = []
    in_loop = _in_loop_of(core, request)
    for entry in answers:
        payload = entry.payload
        if payload.get("request") != request and not in_loop(entry):
            continue
        asked = merge_asked(payload.get("asked"), bound.get(entry.digest) or {})
        if asked["records"]:
            continue
        purpose = (
            "workflow"
            if payload.get("proof") or payload.get("study")
            else payload.get("purpose", "unclassified")
        )
        excluded = purpose == "workflow" or payload.get("non_answer")
        rows.append(
            {
                "source": entry.digest,
                "question_id": payload.get("question_id"),
                "request": request,
                "point": payload.get("point"),
                "purpose": purpose,
                "target": None,
                "version": None,
                "passage": None,
                "supersedes": None,
                "status": "excluded" if excluded else "unresolved",
                "reason": "reply supplies no intent evidence" if excluded else "no verified target",
            }
        )
    return rows


def unlinked_lines(core: Any, request: str | None) -> list[str]:
    """The owner's answers of ``request`` that no record names: the judge sees none of them
    (SR-613 EX-1), so the capture says which and how to link one. Never linked by guess."""
    from iaso.understand.premise import reply_text

    if not request:
        return []
    said = {e.digest: e.payload for e in core.events_of(("question-answer",))}
    rows = [(row["source"], said[row["source"]]) for row in request_evidence(core, request)
            if row["status"] == "unresolved" and row["source"] in said]
    if not rows:
        return []
    return ["iaso: the judge does not see these answers of the owner's, as no record names them. "
            "Where a record rests on one, capture that record again with `answer_links`; leave "
            "the others:",
            *(f'  {source}: "{shorten(str(p.get("question")), 100, placeholder="...")}" -> '
              f'"{shorten(reply_text(core, p), 100, placeholder="...")}"' for source, p in rows)]


def unlinked_in_loop(core: Any) -> list[str]:
    """The same for a decision written in this session's loop; a list already given is not given
    again with each decision."""
    from iaso.judgment import notice_once
    from iaso.stale import current_session
    from iaso.understand import cmd_intent

    held = [d for _, d in cmd_intent.loops(core.root, current_session(core.root))
            if not cmd_intent._passed(d, "build")]
    lines = unlinked_lines(core, str(held[-1]["digest"]) if held else None)
    said = "\n".join(lines)
    return lines if said and notice_once(core.root, f"unlinked:{said}", said) else []


def evidence_lines(core: Any, record: Any) -> list[str]:
    lines = []
    for item in evidence_for(core, record):
        if not item["question"] or not item["answer"]:
            continue
        reply = item["answer"]
        if passage := item["passage"]:
            reply = reply[passage[0] : passage[1]]
        lines.append(
            f'  Owner reply to "{item["question"]}" — "{reply}" '
            f"({item['reason']}, source {item['source']})"
        )
    return lines
