"""Narrow auto-approval, opt-in and off by default (R8 B, R12.1, R13 Q3; sp2 8.2, SR-041).

On while the latest ``config`` event says on, written by the owner: with no session marker through
``approvals.require_owner`` (``iaso config auto-approve on``), or from their typed
``/iaso auto-approve on`` the prompt hook saw (``ownerconfig``, SR-115). ``config.yaml``'s
``auto_approve`` is a mirror: on without that event is off, and ``iaso validate`` warns.

The judge model alone reads every record (owner, 2027-01-01); ``fast_track`` says whether one is
approved without a question (SR-248): a proposed INT or requirement whose every quote is verbatim
in a prompt the prompt hook logged, when that model answers two short questions
(``understand.repeats``) with a plain "no": nothing against the owner's words, nothing new. No
confidence is asked, so the owner's minimum applies to the older approvals only. Never: a record
that ever had an approval, an edit of a confirmed record, a member of an escalated set or a prompt
the prompt hook did not log (a message the agent recorded itself, R13 Q4). Such an approval is
``by: auto-model``, written by the worker only, hash-pinned like any approval, and re-checked
against the logged verdict (``understand.recheck_model.from_words``).

``recheck`` reads the ``by: auto-judge`` approvals the decision model gave until 2027-01-01: they
stand as they were given, and no new one is written.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Mapping, Sequence
from typing import TYPE_CHECKING, Any

from iaso.contracts import AutoApproveState, LogEntry
from iaso.judgment.tiers import same_version

# R14/R18: owner-visible judge and auto-approval text names the /iaso command or plain words,
# never a CLI command (judge status, config show, the refusals of config auto-approve on).
CALIBRATE_HINT = "say /iaso judge calibrate to measure it"
SETUP_HINT = "say /iaso judge setup"

if TYPE_CHECKING:
    from iaso.api import Core

CONFIDENCE_RANK = {"low": 0, "medium": 1, "high": 2}
CLAIM_KIND = {"intent": "intent-readback", "requirement": "example-restatement"}


def owner_config(entries: Sequence[LogEntry], root: Any = None) -> Mapping[str, Any] | None:
    """The ``auto_approve`` settings of the latest owner ``config`` event (from the owner's
    terminal, or their typed ``/iaso auto-approve``: ``ownerconfig``), or None."""
    from iaso.capture.ownerconfig import latest

    entry = latest(entries, root)
    return entry.payload["auto_approve"] if entry is not None else None


def _last_model_version(core: Core) -> str | None:
    """The model of the latest judge judgment, read from the newest back (judgments are many)."""
    from iaso import log

    def decider(entry: LogEntry) -> bool:
        return str(entry.payload.get("backend") or "").startswith("judge:")

    last = log.last_of(core.paths, "events", ("judgment",), decider)
    return (str(last.payload["backend"]).split(":", 1)[1] or None) if last else None


def auto_approve_state(core: Core, *, with_model: bool = False) -> AutoApproveState:
    """``with_model``: also find the last judge model seen, a walk back through the judgments
    that only ``config show`` prints (the status line never pays it, report-30e224a3)."""
    from iaso import words
    from iaso.capture.calibrate import calibrations_by_model
    from iaso.capture.ownerconfig import latest, source_of

    switch = latest(words.events_of(core, ("prompt", "owner-words", "config")), core.root)
    settings = switch.payload["auto_approve"] if switch is not None else None
    configured = bool(settings and settings.get("enabled"))
    mirror = bool(core.config.auto_approve.enabled)
    calibrations = calibrations_by_model(core) if configured or with_model else {}
    calibration = next(reversed(calibrations.values()), None)
    calibrated = str(calibration.payload.get("model_version")) if calibration else None
    seen = _last_model_version(core) if with_model else None
    reason = "on" if configured else "off"
    settings = settings or {}
    return AutoApproveState(
        configured=configured, effective=reason == "on", reason=reason,
        backend=str(settings.get("backend") or "judge") if configured else None,
        min_probability=float(settings.get("min_probability", 0.9)),
        min_confidence=str(settings.get("min_confidence", "high")),
        calibrated_version=calibrated, model_version=seen,
        mirror_mismatch=mirror and not configured, source=source_of(switch))


def state_line(state: AutoApproveState) -> str:
    """``auto-approve: ...`` with where the current setting comes from (SR-115), for
    ``iaso status`` and ``iaso brief``."""
    if state.effective:
        now = "on"
    elif state.configured:
        now = f"switched on, not in effect: {state.reason}"
    else:
        now = "off"
    if state.source:
        return f"auto-approve: {now} (set by {state.source})"
    if state.mirror_mismatch:
        return (f"auto-approve: {now} (config.yaml says on, but you never switched it on; "
                "type /iaso auto-approve on)")
    return f"auto-approve: {now} (never switched on)"


NEVER_ON = ("iaso: only a hint: the owner never switched on approval without a question, so the "
            "judge approves no intent or requirement here, also where it only repeats their words. "
            "Say so to them once: they switch it on by typing /iaso auto-approve on")


def never_on_line(core: Core) -> list[str]:
    """Once a session, for records just written. numer-u, 2027-01-02: 27 of 29 rules were read as
    plain repeats of the owner, none was approved, and nothing said why. An owner who switched it
    off knows."""
    from iaso.capture.ownerconfig import latest
    from iaso.judgment import notice_once
    from iaso.stale import current_session

    if latest(core.events(), core.root) is not None:
        return []
    line = notice_once(core.root, f"auto-approve-never-on:{current_session(core.root)}", NEVER_ON)
    return [line] if line else []


def _kind_threshold(calibration: LogEntry, kind: str) -> float | None:
    per_kind = calibration.payload.get("per_kind") or {}
    result = per_kind.get(kind) if isinstance(per_kind, Mapping) else None
    if not isinstance(result, Mapping) or not result.get("passing"):
        return None
    threshold = result.get("threshold")
    return float(threshold) if threshold is not None else None


DECIDER_FLOOR = 0.9   # the old decision-model approvals' floor; nothing lowers it


def may_fast_track(core: Core) -> Callable[[Any], bool]:
    """Whether a record may be approved without a question (SR-248, SR-250): the owner's switch
    on, and a proposed intent or requirement never approved before and in no escalated set."""
    from iaso.capture.spec import escalated_ids
    from iaso.understand.claim import approved_before

    if not auto_approve_state(core).effective:
        return lambda record: False
    barred = {*escalated_ids(core), *approved_before(core)}
    return lambda record: (record.kind in CLAIM_KIND and record.id not in barred and
                           core.status([record.id])[record.id].confirmation == "proposed")


def fast_track(core: Core, record: Any, verdict: Mapping[str, Any]) -> bool:
    """Whether the judge model's logged ``verdict`` (its payload) approves ``record`` without a
    question: it found that the record only repeats the owner's verified words (``repeats``)."""
    from iaso.understand.recheck_model import repeats

    return repeats(verdict) and may_fast_track(core)(record)


# the one refusal that rests on ``escalated`` (``confirm.checked`` looks for it)
SET_ONLY = "belongs to an escalated spec set (only the owner's set approval confirms it)"


def recheck(entry: LogEntry, config: Mapping[str, Any] | None,
            calibrations: Mapping[str, LogEntry], prompts: set[str],
            approved: set[str], escalated: Collection[str] = (),
            answers: Mapping[str, Mapping[str, Any]] | None = None, *,
            confirmed: Collection[tuple[str, str]] = (), history: Any = None,
            landed: Callable[[], bool] = lambda: False) -> str | None:
    """Why an ``auto-judge`` approval fails its re-check, or None (sp2 8.2): the calibration it
    cites, if any, passing for the same model version (DEC-143: none is needed), a score
    strictly above the recorded thresholds and 0.9, the owner's minimum confidence label and
    an eligible record kind. On the fast
    track, also an owner ``config`` on before it, a cited prompt event logged by the prompt
    hook (not self-recorded), no earlier owner, relayed or imported approval of the record and
    no record of an escalated spec set (``escalated``, ``spec.escalated_ids``). After a question
    round (it cites ``answers``), each cited answer is a question-tool answer logged before it
    (``answers``: digest -> payload) asked about each record at that version, in place of the
    switch and the prompt event (SR-248 EX-4)."""
    from iaso.understand.recheck_model import cited_answers_problem

    payload = entry.payload
    auto = payload.get("auto")
    if not isinstance(auto, Mapping):
        return "auto-judge approval carries no score"
    after_answers = bool(payload.get("answers"))
    if not after_answers and (not config or not config.get("enabled")):
        return "auto-judge approval without the owner's config auto-approve on before it"
    if auto.get("judge", "judge") != "judge":
        return "auto-judge approval rests on a judge model's verdict, which never approves"
    if auto.get("verdict", "benign") != "benign":   # SR-372: an older approval names none
        return f"auto-judge approval of a {auto.get('verdict')} verdict; only benign is approved"
    kind = str(auto.get("claim_kind"))
    threshold = DECIDER_FLOOR                  # DEC-143: no calibration cited, the floor alone
    if auto.get("calibration"):
        calibration = calibrations.get(str(auto.get("calibration")))
        if calibration is None:
            return "auto-judge approval cites no earlier calibration"
        if not same_version(calibration.payload.get("model_version"),
                            auto.get("model_version")):
            return "auto-judge approval by a model version its calibration did not measure"
        threshold = _kind_threshold(calibration, kind)
        if threshold is None:
            return f"auto-judge approval of claim kind {kind} without a passing calibration"
    if after_answers:
        versions = confirmed if payload.get("answer_lineage") else ()
        why = cited_answers_problem(payload, answers or {}, "auto-judge", versions,
                                    history=history, landed=landed)
        if why:
            return why
    elif payload.get("prompt_digest") not in prompts:
        return "auto-judge approval cites no earlier prompt event"
    elif auto.get("prompt_via") != "hook" or payload.get("self_recorded"):
        return ("auto-judge approval rests on a message the agent recorded itself (not logged "
                "by the prompt hook); only the owner or a relayed ok confirms it")
    try:
        score = float(auto.get("score"))
    except (TypeError, ValueError):
        return "auto-judge approval carries no score"
    settings = config or {}
    floor = max(DECIDER_FLOOR, float(settings.get("min_probability", DECIDER_FLOOR)), threshold)
    if score <= floor:     # SR-242 EX-5: only a score above the threshold stands on judge
        return f"auto-judge score {score:.3f} is not above the threshold {floor:.3f}"
    need = CONFIDENCE_RANK.get(str(settings.get("min_confidence", "high")), 2)
    if CONFIDENCE_RANK.get(str(auto.get("confidence_label")), -1) < need:
        return "auto-judge confidence is below the owner's minimum"
    for item in payload.get("records") or []:
        record_id = str(item.get("id")) if isinstance(item, Mapping) else ""
        prefix = record_id.split("-", 1)[0]
        if {"INT": "intent-readback", "SR": "example-restatement"}.get(prefix) != kind:
            return f"auto-judge approval of {record_id}, which is not an eligible record"
        if after_answers:
            continue      # an edit or a set member is approved after its round
        if record_id in approved:
            return f"auto-judge approval of {record_id}, which had an approval before"
        if record_id in escalated:
            return f"auto-judge approval of {record_id}, which {SET_ONLY}"
    return None
