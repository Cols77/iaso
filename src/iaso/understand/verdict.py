"""The verdicts of the judge job (INT-065, SR-242, SR-372): "does this record contradict the
owner's words or add intent they did not give?".

The judge model answers alone (``understand.judge_model``, haiku by default, sonnet allowed;
owner, 2027-01-01): the decision model gives no verdict and approves nothing. It asks only about
a record that contradicts the owner or adds intent they did not give. Which records its verdict
approves is ``judge.apply``'s. With the model out of reach the verdict waits and the step says so
once (SR-174); nothing is decided by rule (INT-029). Which model answered is in the log."""

from __future__ import annotations

import dataclasses
import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from iaso.contracts import DispatchError, Job, NoModel
from iaso.judgment.verdict import MODEL
from iaso.understand import short

STEP = "the verdict"
CLAIM_KIND = {"intent": "intent-readback", "requirement": "example-restatement"}
INPUT_MAX = 60_000        # characters the judge model is given at most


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
    dispatcher: str          # who answered
    left: tuple[Mapping[str, Any], ...] = ()   # SR-185: the entries nobody could judge
    line: str = ""           # SR-185: the once-per-window line saying they wait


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
            on_step: Callable[[str], None] = lambda text: None,
            dispatcher: Any = None, guard: Any = None) -> Cascaded:
    """The judge job's answer: the judge model's verdicts. Raises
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

    verdicts: list[dict[str, Any]] = []
    names: list[str] = []
    extra: dict[str, Any] = {}
    left, why, asked = [], "", False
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
    from iaso.understand import repeats

    plain = set() if gap else repeats.ask(core, job, entries, dispatcher, on_step)   # SR-248
    # the answer's schema wants a confidence; a plain "no" gives none and ``apply`` logs none
    verdicts += [{"id": i, "verdict": "supported", "confidence": 1, "clear": True,
                  "repeats": True, "by": MODEL, "judge": label, "model": model}
                 for i in sorted(plain)]
    rest = [e for e in entries if str(e.get("id")) not in plain]
    parts = _split(job, rest) if rest else []      # SR-298: split before sending
    for n, part in enumerate(parts):
        sub = dataclasses.replace(job, inputs={**job.inputs, "records": part})
        user = _dump(sub.inputs)
        try:
            if gap:
                raise DispatchError("start", gap)
            answer = _ask(core, dispatcher, sub, part, system, schema, on_step, user)
        except DispatchError as exc:     # SR-185: these records wait; the others go on
            left, why = [e for p in parts[n:] for e in p], exc.message
            unreachable = unreachable or not gap
            asked = not gap         # the model was asked and failed: the job's failure
            break
        sent = {str(entry.get("id")) for entry in part}
        for raw in answer.get("verdicts") or ():
            if isinstance(raw, Mapping) and str(raw.get("id")) in sent:
                verdicts.append({**raw, "by": MODEL, "judge": label, "model": model,
                                 "repeats": False})
        questions += answer.get("questions") or ()
        extra = {k: v for k, v in answer.items() if k not in ("verdicts", "questions")}
    if questions:
        extra["questions"] = questions
    from iaso.judgment import judge_down, judge_up

    if len(left) < len(entries):
        names.append(str(getattr(dispatcher, "name", "model")))
        judge_up(core.root, "model")
    if unreachable:     # SR-359: the band's red line names this judge and the cause
        index = core.index()
        judge_down(core.root, label, why, slot="model",
                   titles=[index[i].title if i in index else i
                           for i in (str(e.get("id")) for e in left)],
                   code="not-configured" if gap else "")   # recheck_judges looks it up
    line = size_line
    if left:
        from iaso.judgment import waiting_line

        why = f"{', '.join(str(e.get('id')) for e in left)}: {why}"
        line = "\n".join(t for t in (line, waiting_line(core.root, STEP, why)) if t)
        if not verdicts:
            raise Waiting(why, line, asked=asked)
    return Cascaded({**extra, "verdicts": verdicts}, "+".join(names) or "none",
                    (*left, *oversized), line)
