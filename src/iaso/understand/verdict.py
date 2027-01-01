"""The verdict cascade (SR-182, SR-242, INT-065, SR-372): who answers "does this record
contradict the owner's words or add intent they did not give?" for the judge job, like
``links.repin_after_tests`` (SR-114).

judge is asked first for every record with a premise and a claim kind, calibrated or not, and its
score is logged with the verdict. It clears a record when every part is ``benign`` (a
restatement or a benign extension) strictly above the floor: 0.9, raised to the threshold of a
passing calibration of the same judge version and question form (DEC-143: no calibration is needed);
a cleared record that may take the fast track (``capture.autoapprove.fast_track``) is the judge's
verdict, marked ``by: decider``, and the judge job approves it ``by: auto-judge``. Every other
record goes to the judge model (``understand.judge_model``, haiku by default, sonnet allowed),
marked ``by: model``: a model verdict never takes the fast track
(``iaso.judgment.verdict.refusal``); it asks only about a record that contradicts the owner or adds
intent they did not give. With neither reachable the verdict waits and the step says so
once (SR-174); nothing is decided by rule (INT-029). Which judge answered is in the log."""

from __future__ import annotations

import dataclasses
import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from iaso.contracts import DispatchError, Job, NoModel
from iaso.judgment.verdict import DECIDER, MODEL
from iaso.understand import short

STEP = "the verdict"
CLAIM_KIND = {"intent": "intent-readback", "requirement": "example-restatement"}
INPUT_MAX = 60_000        # characters the judge model is given at most
_UNSET: Any = object()


class Waiting(Exception):
    """No judge can be reached: the job waits. ``line`` is the one line to say so, or ''
    when it was said already in this session window. ``asked`` is True when the judge model
    was asked and failed (the job's failure, SR-325 EX-5), False when nobody could be asked."""

    def __init__(self, cause: str, line: str = "", *, asked: bool = False) -> None:
        super().__init__(cause)
        self.cause, self.line, self.asked = cause, line, asked


@dataclass(frozen=True)
class Cascaded:
    answer: dict[str, Any]
    dispatcher: str          # who answered: "judge", "<dispatcher>", or both
    left: tuple[Mapping[str, Any], ...] = ()   # SR-185: the entries nobody could judge
    line: str = ""           # SR-185: the once-per-window line saying they wait


def open_decider(core: Any) -> Any:
    """The judge backend, or None when judge is not configured or has no key."""
    from iaso.judgment import JudgmentUnavailable, get_backend

    try:
        backend = get_backend(core, hook=False)
    except JudgmentUnavailable:
        return None
    return backend if getattr(backend, "name", "") == DECIDER else None


def model_gap(core: Any, model: str) -> str:
    """Why the judge model cannot be reached ('' when it can)."""
    from iaso.understand import dispatch

    try:
        return dispatch.configured(core, model=model, role="verdict").available() or ""
    except NoModel as exc:
        return str(exc)


def _premise_text(entry: Mapping[str, Any]) -> str:
    """The owner's whole messages, then each question-tool answer with its question and
    options (SR-212 EX-8); a premise with no answer is the messages unchanged (EX-10)."""
    premise = entry.get("premise") or {}
    messages = [m for m in premise.get("messages") or () if isinstance(m, Mapping)]
    if not messages or all(m.get("partial") for m in messages):
        return ""            # the owner's words are not on file: nothing to ask judge about
    parts = [str(m.get("text") or "") for m in messages]
    if premise.get("question"):
        parts.insert(0, f"Question: {premise['question']}")
    for answer in premise.get("answers") or ():
        options = "; ".join(_option_text(o) for o in answer.get("options") or ())
        parts.append(f"Question: {answer.get('question')}\nOptions: {options}\n"
                     f"Answer: {answer.get('answer')}" + "".join(
                         f"\n{name}: {answer[key]}" for name, key in (
                             ("Option they picked", "picked"), ("Written beside it", "note"),
                             ("Confirmed as meaning", "reading"))
                         if answer.get(key)))
    for reply in premise.get("unclear") or ():
        options = "; ".join(_option_text(o) for o in reply.get("options") or ())
        parts.append(f"Question: {reply.get('question')}\nOptions: {options}\n"
                     f"Typed in reply, picking no option (not clear): {reply.get('typed')}")
    return "\n\n".join(parts)


def _option_text(option: Any) -> str:
    if not isinstance(option, Mapping):
        return str(option)
    label, said = str(option.get("label") or ""), str(option.get("description") or "")
    return f"{label} ({said})" if said else label


def decider_verdict(core: Any, entry: Mapping[str, Any], backend: Any,
                    calibrations: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """the judge's scores of one entry, or None when it has no claim kind or no premise, or judge
    did not answer as judge: ``{score, verdict, clears, judge, model_version, confidence,
    confidence_label, fingerprints, parts, calibration, threshold, claim_kind}``. judge is asked
    the approval question (SR-372: contradicts, extends or benign, never entailment);
    ``verdict`` is the worst label over the parts and ``score`` the lowest probability of
    ``benign``. ``clears`` when every part is ``benign`` strictly above the floor, max(0.9, the
    threshold of a passing calibration of the same
    version and question form) (SR-242 EX-5, DEC-143); ``threshold`` is that floor. Raises
    ``JudgmentUnavailable`` when judge cannot answer."""
    from iaso.capture.autoapprove import DECIDER_FLOOR, _kind_threshold
    from iaso.capture.calibrate import _hypotheses, form_gap
    from iaso.judgment.tiers import normalize_version

    kind = CLAIM_KIND.get(str(entry.get("kind")))
    record = core.index().get(str(entry.get("id")))
    premise = _premise_text(entry)
    if kind is None or record is None or not premise:
        return None
    _, parts = _hypotheses(core.index(), record)
    judgments = [backend.approval(premise, part, subject=record.id, claim_kind=kind)
                 for part in parts]
    if not judgments or any(not j.backend.startswith("judge:") for j in judgments):
        return None
    weakest = min(judgments, key=lambda j: j.probability or 0.0)
    version = weakest.backend.split(":", 1)[1]
    # parts may come from several models: each counts its own model's calibration, and the
    # floor is the highest of them
    calibration, threshold = None, None
    for j in judgments:
        model = normalize_version(j.backend.split(":", 1)[1])
        found = (calibrations or {}).get(model) if model else None
        own = (_kind_threshold(found, kind)
               if found is not None and not form_gap(core, found) else None)
        if own is not None and (threshold is None or own > threshold):
            calibration, threshold = found, own
    floor = max(DECIDER_FLOOR, threshold or 0.0)   # DEC-143: the floor needs no calibration
    labels = {j.verdict for j in judgments}
    worst = next((v for v in ("contradicts", "extends") if v in labels), "benign")
    return {"score": round(weakest.probability or 0.0, 6), "verdict": worst,
            "clears": all(j.verdict == "benign" and (j.probability or 0.0) > floor
                          for j in judgments),
            "judge": weakest.backend, "model_version": version,
            "confidence": weakest.confidence, "confidence_label": weakest.confidence_label,
            "fingerprints": [j.fingerprint for j in judgments], "parts": len(judgments),
            "calibration": calibration.digest if threshold is not None else None,
            "threshold": floor, "claim_kind": kind}


def _ask_decider(core: Any, entries: list[Mapping[str, Any]],
                 backend: Any) -> tuple[dict[str, dict[str, Any]], str]:
    """``({id: the judge's scores}, why judge stopped)``: judge is asked whenever a backend exists;
    a missing or other-form calibration only means the 0.9 floor (DEC-143)."""
    from iaso.capture.calibrate import calibrations_by_model
    from iaso.judgment import JudgmentUnavailable, get_backend, judge_down, judge_up

    if backend is None:
        cause, code, detail = "The judge is not set up", "not-configured", ""
        try:            # SR-359: the exact cause, not only that judge is missing
            get_backend(core, hook=False)
        except JudgmentUnavailable as exc:
            cause, code, detail = str(exc), exc.code, exc.detail
        judge_down(core.root, "decision", cause, code=code, detail=detail)
        return {}, cause
    calibrations = calibrations_by_model(core)
    scored: dict[str, dict[str, Any]] = {}
    for entry in entries:
        try:
            found = decider_verdict(core, entry, backend, calibrations)
        except JudgmentUnavailable as exc:
            judge_down(core.root, "decision", str(exc), code=exc.code, detail=exc.detail)
            return scored, str(exc)
        if found is not None:
            scored[str(entry["id"])] = found
    if scored:          # SR-359 EX-3: only an answer from judge clears its red line
        judge_up(core.root, "decision")
    return scored, ""


def _fast(core: Any, entries: list[Mapping[str, Any]], scored: Mapping[str, Mapping[str, Any]]
          ) -> dict[str, Mapping[str, Any]]:
    """The entries judge clears that may take the fast track, or that judge clears after a question
    round outside an escalated set (SR-248): no model is asked."""
    from iaso.capture.autoapprove import after_round, fast_track
    from iaso.capture.spec import escalated_ids

    index = core.index()
    in_sets = escalated_ids(core)
    out: dict[str, Mapping[str, Any]] = {}
    for entry in entries:
        decider = scored.get(str(entry.get("id")))
        record = index.get(str(entry.get("id")))
        if not decider or not decider["clears"] or record is None:
            continue
        if (entry.get("premise") or {}).get("answers"):
            if record.id not in in_sets and after_round(core, record, decider):
                out[record.id] = decider
        elif fast_track(core, record, decider):
            out[record.id] = decider
    return out


def _held_line(core: Any, cause: str) -> str:
    """SR-245 EX-3: with the owner's switch on and judge unreachable, the fast track says once
    that the approval holds; nothing is approved by rule."""
    from iaso.capture.autoapprove import auto_approve_state, decider_ready

    if not auto_approve_state(core).configured:
        return ""
    from iaso.judgment import waiting_line

    ready, why = decider_ready(core)
    return waiting_line(core.root, "auto-approval", cause if ready else why) or ""


def _dump(inputs: Mapping[str, Any]) -> str:
    return json.dumps(inputs, ensure_ascii=False, sort_keys=True, indent=1)


def input_size(job: Job, entry: Mapping[str, Any]) -> int:
    """Size of the serialized user input if the record is sent alone."""
    return len(_dump({**job.inputs, "records": [entry]}))


def _split(job: Job, entries: list[Mapping[str, Any]]) -> list[list[Mapping[str, Any]]]:
    """The entries in consecutive parts each under ``INPUT_MAX`` as sent (SR-298 EX-2): a job
    is never failed for its size while its records can be sent apart."""
    parts: list[list[Mapping[str, Any]]] = [[]]
    for entry in entries:
        if parts[-1] and len(_dump({**job.inputs, "records": [*parts[-1], entry]})) > INPUT_MAX:
            parts.append([])
        parts[-1].append(entry)
    return parts


def _ask(core: Any, dispatcher: Any, sub: Job, part: list[Mapping[str, Any]], system: str,
         schema: Mapping[str, Any], on_step: Callable[[str], None], user: str) -> dict[str, Any]:
    """The judge model's answer; asked once more when a question of it cannot be shown
    (SR-299 EX-3). The retry replaces answers it gives, while unrelated verdicts omitted
    by the retry still apply. Unusable questions go to debugging as a case."""
    from iaso.understand import judge, summary

    def unusable(answer: Mapping[str, Any]) -> list[tuple[Any, str]]:
        return [(q, why) for q in answer.get("questions") or ()
                for made, why in [judge._shaped(core, q, sub, judged, index)] if made is None]

    answer = dict(dispatcher.run(sub, system=system, schema=schema, on_step=on_step, user=user))
    index = core.index()
    judged = {str(e["id"]): str(e.get("hash")) for e in part}
    bad = unusable(answer)
    if bad:
        affected = set()
        for question, _ in bad:
            names = question.get("records") if isinstance(question, Mapping) else None
            affected.update(({str(name) for name in names or ()} & judged.keys()) or judged)
        first = answer.get("verdicts") or ()
        answer = dict(dispatcher.run(sub, system=system, schema=schema, on_step=on_step, user=user))
        retried = answer.get("verdicts") or ()
        replaced = {str(v.get("id")) for v in retried if isinstance(v, Mapping)}
        replaced.update(affected)
        answer["verdicts"] = [v for v in first if isinstance(v, Mapping)
                              and str(v.get("id")) not in replaced] + list(retried)
        why = unusable(answer)
        if why:
            summary.write_cases(core, f"judge-{sub.id}-{part[0]['id']}", [{
                "id": f"judge-question:{sub.id}", "kind": "judge-question",
                "target": ", ".join(judged), "detail": f"asked twice: {why[0][1]}"}])
    return answer


def _ask_short(core: Any, job: Job, oversized: list[Mapping[str, Any]], dispatcher: Any,
               guard: Any) -> tuple[set[str], str]:
    """The records whose owner is now asked to confirm a short version of their words, and why
    the judge model could not write one ('' when it could be asked)."""
    from iaso.understand import dispatch

    try:
        dispatcher = dispatcher or dispatch.configured(
            core, model=str(core.config.understand.judge_model), role="verdict")
        if gap := dispatcher.available():
            return set(), gap
        if guard is not None:
            dispatcher = dispatch.Unlocked(dispatcher, guard)
        return short.ask(core, job, oversized, dispatcher,
                         lambda entry: input_size(job, entry), INPUT_MAX), ""
    except NoModel as exc:
        return set(), str(exc)
    except DispatchError as exc:
        return set(), exc.message


def cascade(core: Any, job: Job, *, system: str, schema: Mapping[str, Any],
            on_step: Callable[[str], None] = lambda text: None, decider: Any = _UNSET,
            dispatcher: Any = None, guard: Any = None) -> Cascaded:
    """The judge job's answer: the judge's verdicts where it clears and the fast track takes the
    record, the judge model's for the rest (with the judge's scores when judge gave some). Raises
    ``Waiting`` when no record has a verdict and the model cannot judge them; otherwise the
    records it could not judge are ``left`` and ``line`` says so once (SR-185)."""
    from iaso.understand import dispatch

    entries = [r for r in job.inputs.get("records") or () if isinstance(r, Mapping)]
    # SR-614: too long as the owner said it, a record is read through the short version they
    # confirmed; with none, they are asked for one and it is held
    entries = [short.fold(core, r) if input_size(job, r) > INPUT_MAX else r for r in entries]
    oversized = [r for r in entries if input_size(job, r) > INPUT_MAX]
    size_line = ""
    if oversized:
        from iaso.judgment import notice_once

        sizes = ", ".join(f"{r.get('id')} ({input_size(job, r):,} characters)" for r in oversized)
        limit = f"(limit {INPUT_MAX:,} characters)"
        asked, gap = _ask_short(core, job, oversized, dispatcher, guard)
        # a permanent failure (``queue.PERMANENT``) unless writing the short version can be retried
        cause = (f"the records are too large to judge: {sizes} {limit}; no short version could "
                 f"be written: {gap}" if gap else
                 f"the records are too large for the judge model: {sizes} {limit}")
        waits = ("until the owner answers whether a shorter version of their words is right"
                 if asked else "until the whole record fits")
        size_line = notice_once(core.root, "verdict-input-size",
                                f"iaso: judgment waits {waits}. {cause}") or ""
        if len(oversized) == len(entries):
            raise Waiting(cause, size_line)
        entries = [entry for entry in entries if entry not in oversized]

    backend = open_decider(core) if decider is _UNSET else decider
    if guard is not None and getattr(backend, "client", None) is not None:
        backend.client = dispatch.Unlocked(backend.client, guard, "judge")   # SR-387
    scored, decider_cause = _ask_decider(core, entries, backend)
    fast = _fast(core, entries, scored)
    rest = [e for e in entries if str(e.get("id")) not in fast]
    verdicts: list[dict[str, Any]] = [
        {"id": i, "verdict": "supported", "confidence": j["score"], "beyond": [],
         "contradicts": [], "by": DECIDER, "judge": j["judge"], "model": j["model_version"],
         "decider": dict(j)} for i, j in fast.items()]
    names = ["judge"] if fast else []
    extra: dict[str, Any] = {}
    left, why, asked = [], "", False
    if rest:
        model = str(core.config.understand.judge_model)
        try:
            dispatcher = dispatcher or dispatch.configured(core, model=model, role="verdict")
            gap = dispatcher.available() or ""
        except NoModel as exc:
            gap = str(exc)
        if guard is not None and dispatcher is not None:    # SR-387: parallel passes
            dispatcher = dispatch.Unlocked(dispatcher, guard)
        label = f"{getattr(dispatcher, 'name', 'model')}:{model}"
        questions: list[Any] = []
        unreachable = bool(gap)         # SR-359: a record too large is not the judge's fault
        parts = _split(job, rest)       # SR-298: split before sending
        for n, part in enumerate(parts):
            sub = dataclasses.replace(job, inputs={**job.inputs, "records": part})
            user = _dump(sub.inputs)
            try:
                if gap:
                    raise DispatchError(
                        "start", f"{decider_cause}; {gap}" if decider_cause else gap)
                answer = _ask(core, dispatcher, sub, part, system, schema, on_step, user)
            except DispatchError as exc:     # SR-185: these records wait; the others go on
                left, why = [e for p in parts[n:] for e in p], exc.message
                unreachable = unreachable or not gap
                asked = not gap         # the model was asked and failed: the job's failure
                break
            sent = {str(entry.get("id")) for entry in part}
            for raw in answer.get("verdicts") or ():
                if isinstance(raw, Mapping) and str(raw.get("id")) in sent:
                    got = scored.get(str(raw.get("id")))   # the judge's score is logged with it
                    verdicts.append({**raw, "by": MODEL, "judge": label, "model": model,
                                     **({"decider": dict(got)} if got else {})})
            questions += answer.get("questions") or ()
            extra = {k: v for k, v in answer.items() if k not in ("verdicts", "questions")}
        if questions:
            extra["questions"] = questions
        from iaso.judgment import judge_down, judge_up

        if len(left) < len(rest):
            names.append(str(getattr(dispatcher, "name", "model")))
            judge_up(core.root, "model")
        if unreachable:     # SR-359: the band's red line names this judge and the cause
            judge_down(core.root, label, why.removeprefix(f"{decider_cause}; "), slot="model",
                       code="not-configured" if gap else "")   # recheck_judges looks it up
    settled = {str(v.get("id")) for v in verdicts
               if v.get("by") == DECIDER or v.get("verdict") != "supported"}
    pending = any(str(entry.get("id")) not in settled for entry in entries)
    held = _held_line(core, decider_cause) if decider_cause and pending else ""
    line = "\n".join(t for t in (held, size_line) if t)
    if left:
        from iaso.judgment import waiting_line

        why = f"{', '.join(str(e.get('id')) for e in left)}: {why}"
        line = "\n".join(t for t in (line, waiting_line(core.root, STEP, why)) if t)
        if not verdicts:
            raise Waiting(why, line, asked=asked)
    return Cascaded({**extra, "verdicts": verdicts}, "+".join(names) or "none",
                    (*left, *oversized), line)
