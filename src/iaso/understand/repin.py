"""The repin meaning check (SR-111 EX-4, INT-029): a model reads one stale link's change next to
the requirement it serves and says whether what the requirement relies on changed.

The question is about the requirement, not the file: most edits to a shared file change some
behaviour, which says nothing about this record. The model is ``understand.repin_model``
(Sonnet by default) through the one configured dispatcher. No rule-based answer: a model that
cannot be reached, or an answer that fails the schema, is no verdict, so nothing is repinned.

SR-114 makes it a cascade: judge first, repinning alone above a calibrated threshold; then Sonnet;
and when Sonnet says the change matters, Opus (``understand.diagnose_model``) diagnoses which
way it goes (SR-113): reword the record, send the change back to development, or ask the
owner."""

from __future__ import annotations

import contextlib
import difflib
import hashlib
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from iaso.contracts import DispatchError, Job, NoModel

kind = "repin"
SCHEMA_ID = "repin.v1"
HERE = Path(__file__).resolve().parent
CONTEXT_LINES = 12
# numer-s1, 2027-01-01: read with the question made for code, an intent "did not do" each detail its
# requirement added, and finished work went back to planning. Measured on 40 cases, in 80 readings
# by Haiku: none wrong; with the code's question 7 of 26 good links refused
BETWEEN_RECORDS = frozenset({"derives_from", "decides", "supersedes"})
DIFF_MAX = 160_000   # Sonnet reads this much; the study room folds long diffs (SR-267 EX-6)


def _load_schema() -> Mapping[str, Any]:
    try:
        data = json.loads((HERE / "schemas" / "repin.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    return {"id": SCHEMA_ID, **data}


schema: Mapping[str, Any] = _load_schema()


@dataclass(frozen=True)
class Meaning:
    """``unchanged`` is True or False, or None when no model gave a usable answer."""

    unchanged: bool | None
    reason: str
    confidence: float = 0.0
    unreachable: bool = False   # SR-174: the model gave no answer at all (HTTP error, timeout)


def diff(before: str, after: str, path: str) -> str:
    return "".join(difflib.unified_diff(
        before.splitlines(keepends=True), after.splitlines(keepends=True),
        fromfile=f"{path} (pinned)", tofile=f"{path} (now)", n=CONTEXT_LINES))


class ModelMeaningJudge:
    """Asks one model per link. The verdict alone decides: the model's self-reported
    confidence is kept on the answer but gates nothing."""

    def __init__(self, dispatcher: Any) -> None:
        self.dispatcher = dispatcher
        self.name = f"{getattr(dispatcher, 'name', 'model')}:{getattr(dispatcher, 'model', '')}"

    def time_limit(self, seconds: float) -> None:
        """SR-310: the next call answers within ``seconds`` or not at all."""
        _cut_timeout(self.dispatcher, seconds)

    def same_meaning(self, *, requirement: str, link_id: str, link_kind: str, path: str,
                     before: str, after: str, requirement_before: str = "") -> Meaning:
        """``requirement_before``: the requirement's wording at the pin when it was reworded
        since; the end is then judged against the wording now, even with no code change."""
        change = diff(before, after, path)
        if not change and not requirement_before:
            return Meaning(True, "the linked text is identical", 1.0)
        if len(change) > DIFF_MAX:
            return Meaning(None, f"the change is too large to judge ({len(change)} characters "
                                 "of diff)")
        inputs = {"requirement": requirement, "link": link_id, "link_kind": link_kind,
                  "path": path, "diff": change}
        if requirement_before:
            inputs["requirement_before"] = requirement_before
            if not change:
                inputs["end"] = after[:DIFF_MAX]
        return self._ask("repin_record" if link_kind in BETWEEN_RECORDS else kind, inputs)

    def same_behaviour(self, *, record: str, decisions: list[str], path: str,
                       before: str, after: str) -> Meaning:
        """DEC-628: does the rewording of requirement ``record`` leave what it asks for as it
        is, apart from bringing it in line with ``decisions``? Its own question
        (``agents/reword.md``): the repin one counts added behaviour as unchanged."""
        change = diff(before, after, path)
        if not change or len(change) > DIFF_MAX:
            return Meaning(None, "the rewording shows no change or is too large to judge")
        return self._ask("reword", {"requirement": record, "decisions": decisions,
                                    "diff": change})

    def within_requirement(self, *, requirement: str, path: str, added: str,
                           fault: str = "") -> Meaning:
        """SR-499: is the code a self-fix added to ``path`` inside ``requirement``? Its own
        question (``agents/within.md``); ``unchanged`` True means it is. ``fault``: what the fix
        repairs, given for lines added inside old code, where the repair itself is fine."""
        return self._ask("within", {"requirement": requirement, "path": path, "diff": added,
                                    **({"fault": fault} if fault else {})})

    def _ask(self, prompt: str, inputs: Mapping[str, Any]) -> Meaning:
        from iaso.understand import agents
        from iaso.understand import schema as schema_check

        digest = hashlib.sha256(json.dumps(inputs, sort_keys=True).encode("utf-8")).hexdigest()
        job = Job(id=f"repin-{digest[:16]}", kind=kind, schema=SCHEMA_ID, inputs=inputs)
        try:
            answer = dict(self.dispatcher.run(
                job, system=agents.load(prompt),
                user=json.dumps(inputs, ensure_ascii=False, indent=1),
                schema=schema, on_step=lambda step: None))
        except DispatchError as exc:
            return Meaning(None, f"no answer from {self.name} ({exc.step}: {exc.message})",
                           unreachable=True)
        if schema_check.problems(answer, schema):
            return Meaning(None, f"{self.name} gave an answer outside the schema")
        reason = str(answer.get("reason") or "").strip()
        confidence = float(answer.get("confidence") or 0.0)
        return Meaning(answer.get("verdict") == "unchanged", reason, confidence)


def _cut_timeout(target: Any, seconds: float) -> None:
    """Lower ``target.timeout_s`` (a dispatcher's, each host's of a fallback, or the judge
    client's) to ``seconds``, never raise it; a stub without one is left alone. Floored at
    0.05 s: a zero timeout reads as "no timeout" to sockets and subprocesses alike."""
    while (inner := getattr(target, "__dict__", {}).get("inner")) is not None:
        target = inner      # ``Logged`` and ``Noticed`` only pass the run on: the host waits
    for host in getattr(target, "hosts", None) or [target]:
        current = getattr(host, "timeout_s", None)
        if isinstance(current, (int, float)):
            host.timeout_s = max(min(float(current), float(seconds)), 0.05)


def judge_gap(core: Any) -> str:
    """Why no meaning judge can be reached (SR-174), for the line that says the check waits."""
    from iaso.understand.dispatch import configured

    try:
        gap = configured(core, model=core.config.understand.repin_model, role="repin").available()
        return gap or "no model answered"
    except NoModel as exc:
        return str(exc)


def open_judge(core: Any) -> ModelMeaningJudge | None:
    """The configured meaning judge, or None when no model can be reached."""
    from iaso.understand.dispatch import configured

    settings = core.config.understand
    try:
        dispatcher = configured(core, model=settings.repin_model, role="repin")
    except NoModel:
        return None
    if dispatcher.available() is not None:
        return None
    return ModelMeaningJudge(dispatcher)


# --------------------------------------------------------------------------- the judge tier
# SR-114 EX-1, EX-6: before Sonnet, judge is asked the requirement-aware yes/no question the
# repin eval scores (``evalrepin.DeciderRepinJudge`` asks this same one). Only a probability at or
# above ``understand.repin_judge_threshold`` (set from the labelled set, where it repins nothing
# changed) repins on judge alone; below it, with judge unreachable or with no threshold set,
# Sonnet judges. A low answer is never a "changed" verdict: judge just does not clear the link.

DECIDER_QUESTION = ("Does the linked end, as it is now, still do everything the requirement and "
                "its examples say, with nothing they rely on removed, contradicted or broken?")


def decider_prompt(*, requirement: str, link_id: str, link_kind: str, path: str,
               change: str, requirement_before: str = "", end: str = "") -> str:
    text = f"Requirement:\n{requirement}\n\n"
    if requirement_before:
        text += f"The requirement as it was when the link was pinned:\n{requirement_before}\n\n"
    text += f"Link {link_id} ({link_kind}) to {path}\n\n"
    if change:
        text += f"The change to the linked end since it was pinned (unified diff):\n{change}\n"
    else:
        text += f"The linked end did not change; as it is:\n{end}\n"
    return text


SENTENCE_QUESTION = "Does the change make this sentence of the requirement untrue: \"{}\""
SENTENCES_MAX = 24      # questions in one request; the others follow in the next one
# a sentence may start with iaso, a code name or a quote; "e.g.", "i.e.", "etc." and "..." end none
_SENTENCE_END = re.compile(r"(?<=[.;])\s+(?=[A-Z])"
                           r"|(?<=\.)(?<!\be\.g\.)(?<!\bi\.e\.)(?<!\betc\.)(?<!\.\.)\s+")


def sentences(requirement: str) -> list[str]:
    """What ``links.judged_requirement`` says, a sentence or an example each, its title left out."""
    lines = [x for x in requirement.split("\n\nThis link is for example ")[0].split("\n")[1:]
             if x.strip()]
    examples = [x for x in lines if re.match(r"(EX|AC)-\d+:|guard ", x)]
    statement = " ".join(x for x in lines if x not in examples)
    return [s for s in _SENTENCE_END.split(statement) if s] + examples


def decider_probability(backend: Any, prompt: str, requirement: str = "") -> float:
    """The judge's probability that the link still holds; ``JudgmentUnavailable`` when it cannot
    answer. With the ``requirement`` a code change is read against, each of its sentences is asked
    about, and the worst one counts: at the owner's 0.9 that renewed 17 of 25 good links instead
    of 9, for the same 3 of 14 wrong ones (1 January 2027)."""
    from iaso.judgment import JudgmentUnavailable
    from iaso.judgment.model import JudgmentQuestion

    asked = [(f"s{n}", JudgmentQuestion.noul(
        SENTENCE_QUESTION.format(s), "yes, after the change it is no longer true",
        "no, it is still true or the change does not touch it"))
        for n, s in enumerate(sentences(requirement) if requirement else ())]
    whole = [("yes_no", JudgmentQuestion.noul(DECIDER_QUESTION, "unchanged", "changed"))]
    worst = 1.0
    for at in range(0, max(len(asked), 1), SENTENCES_MAX):
        record = backend._ask(asked[at:at + SENTENCES_MAX] or whole, prompt)
        if record is None:
            raise JudgmentUnavailable("decision", "no answer")
        values = [float(a.value) for a in record.answers.values()]
        worst = min(worst, *(1 - v for v in values) if asked else values)
    return worst


class DeciderTier:
    """``clears`` is the judge's probability when it is at or above the threshold, else None (go
    on to Sonnet). It never raises: an unreachable judge is skipped, nothing is guessed."""

    name = "judge"

    def __init__(self, backend: Any, threshold: float) -> None:
        self.backend, self.threshold = backend, float(threshold)

    def time_limit(self, seconds: float) -> None:
        """SR-310: the judge's HTTP call answers within ``seconds`` or the tier passes (to
        Sonnet)."""
        _cut_timeout(getattr(self.backend, "client", None), seconds)

    def clears(self, *, requirement: str, link_id: str, link_kind: str, path: str,
               before: str, after: str, requirement_before: str = "") -> float | None:
        change = diff(before, after, path)
        if (not change and not requirement_before) or len(change) > DIFF_MAX:
            return None
        try:
            p = decider_probability(self.backend, decider_prompt(
                requirement=requirement, link_id=link_id, link_kind=link_kind, path=path,
                change=change, requirement_before=requirement_before,
                end="" if change else after[:DIFF_MAX]),
                # a reworded requirement is read as a whole: its change is not the code's
                "" if requirement_before else requirement)
        except Exception:  # noqa: BLE001 - judge unreachable or failing: Sonnet judges
            return None
        with contextlib.suppress(Exception):    # below the bar too: what a wrong refusal scores
            self.backend.core.log_append("events", "judgment", {
                "action": "repin", "subject": link_id, "probability": round(p, 6),
                "verdict": "unchanged" if p >= self.threshold else "not-cleared",
                "threshold": self.threshold, "backend": f"judge:{self.backend.version}"})
        return p if p >= self.threshold else None


def open_decider_tier(core: Any) -> DeciderTier | None:
    """The judge tier, or None when no threshold is set (EX-6) or judge cannot be had."""
    threshold = core.config.understand.repin_judge_threshold
    if threshold is None:
        return None
    try:
        threshold = float(threshold)
    except (TypeError, ValueError):
        return None
    from iaso.judgment.decider import DeciderBackend, open_decider
    from iaso.judgment.tiers import Thresholds

    try:
        backend = open_decider(core, core.config, hook=False,
                           thresholds=Thresholds.from_config(core.config.judgment.judge))
    except Exception:  # noqa: BLE001 - no key, or judge not configured: the tier is off
        return None
    return DeciderTier(backend, threshold) if isinstance(backend, DeciderBackend) else None


# --------------------------------------------------------------------------- the Opus step
# SR-114 EX-3..EX-5, SR-113: when Sonnet says the change matters, Opus does not judge again;
# it checks the requirement against the intent it derives from and the change against the
# turn that made it, and says which way it goes: the record is reworded, the change goes back
# to development, or the owner gets a card. Unreachable, or an answer outside the schema or
# missing what its outcome needs: no diagnosis, nothing is guessed.

DIAGNOSE_KIND = "diagnose"
DIAGNOSE_SCHEMA_ID = "diagnose.v1"
OUTCOMES = ("reword", "back-to-development", "owner", "contradicts")
TURN_NOTE = ("best effort: the latest owner prompt logged before the file last changed; it "
             "is context, not proof that this turn made the change")
TURN_MAX = 4000


def _load_diagnose_schema() -> Mapping[str, Any]:
    try:
        data = json.loads((HERE / "schemas" / "diagnose.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    return {"id": DIAGNOSE_SCHEMA_ID, **data}


diagnose_schema: Mapping[str, Any] = _load_diagnose_schema()


@dataclass(frozen=True)
class Diagnosis:
    """What Opus found for one link whose change Sonnet says matters."""

    outcome: str                         # reword | back-to-development | owner | contradicts
    explanation: str
    topic: str
    proposed_wording: str = ""
    options: tuple[str, ...] = ()
    broken_example: str = ""
    consequences: tuple[str, ...] = ()   # SR-116: one per option, when the answer gives them
    why: str = ""                        # SR-116: why the first option is recommended
    other: str = ""                      # SR-175 EX-3: the record this one now contradicts


def _diagnosis(answer: Mapping[str, Any]) -> Diagnosis | None:
    outcome = answer.get("outcome")
    explanation = str(answer.get("explanation") or "").strip()
    wording = str(answer.get("proposed_wording") or "").strip()
    options = tuple(str(o).strip() for o in answer.get("options") or () if str(o).strip())
    if outcome not in OUTCOMES or not explanation:
        return None
    if outcome == "reword" and not wording:
        return None
    other = str(answer.get("other") or "").strip()
    asks = outcome in ("owner", "contradicts")
    if asks and not 2 <= len(options) <= 4 or outcome == "contradicts" and not other:
        return None
    raw = answer.get("consequences")
    consequences = tuple(str(c).strip() for c in raw) if isinstance(raw, (list, tuple)) else ()
    if len(consequences) != len(options) or not all(consequences):
        consequences = ()                # partial consequences are none: the card asks for them
    return Diagnosis(outcome=str(outcome), explanation=explanation,
                     topic=str(answer.get("topic") or "").strip(), proposed_wording=wording,
                     options=options if asks else (), other=other,
                     broken_example=str(answer.get("broken_example") or "").strip(),
                     consequences=consequences if asks else (),
                     why=str(answer.get("why") or "").strip() if asks else "")


class ModelDiagnoser:
    """Asks ``understand.diagnose_model`` (Opus by default) once per link. ``diagnose``
    returns ``(Diagnosis, "")`` or ``(None, why there is none)``."""

    def __init__(self, dispatcher: Any) -> None:
        self.dispatcher = dispatcher
        self.name = f"{getattr(dispatcher, 'name', 'model')}:{getattr(dispatcher, 'model', '')}"

    def time_limit(self, seconds: float) -> None:
        """SR-310: the next call answers within ``seconds`` or there is no diagnosis."""
        _cut_timeout(self.dispatcher, seconds)

    def diagnose(self, *, requirement: str, intents: list[dict[str, str]], link_id: str,
                 path: str, change: str, reason: str,
                 turn: Mapping[str, str] | None,
                 own_change: bool = False) -> tuple[Diagnosis | None, str]:
        from iaso.understand import agents
        from iaso.understand import schema as schema_check

        inputs = {"requirement": requirement, "intents": intents, "link": link_id,
                  "path": path, "diff": change[:DIFF_MAX], "sonnet_reason": reason,
                  "turn": dict(turn) if turn else None, "own_change": own_change}
        digest = hashlib.sha256(json.dumps(inputs, sort_keys=True).encode("utf-8")).hexdigest()
        job = Job(id=f"diagnose-{digest[:16]}", kind=DIAGNOSE_KIND, schema=DIAGNOSE_SCHEMA_ID,
                  inputs=inputs)
        try:
            answer = dict(self.dispatcher.run(
                job, system=agents.load(DIAGNOSE_KIND),
                user=json.dumps(inputs, ensure_ascii=False, indent=1),
                schema=diagnose_schema, on_step=lambda step: None))
        except DispatchError as exc:
            return None, f"no answer from {self.name} ({exc.step}: {exc.message})"
        if schema_check.problems(answer, diagnose_schema):
            return None, f"{self.name} gave an answer outside the schema"
        found = _diagnosis(answer)
        if found is None:
            return None, f"{self.name} gave an answer missing what its outcome needs"
        return found, ""


def open_diagnoser(core: Any) -> ModelDiagnoser | None:
    """The configured diagnoser, or None when no model can be reached."""
    from iaso.understand.dispatch import configured

    try:
        dispatcher = configured(core, model=core.config.understand.diagnose_model, role="diagnose")
    except NoModel:
        return None
    if dispatcher.available() is not None:
        return None
    return ModelDiagnoser(dispatcher)


def turn_before(core: Any, path: str) -> dict[str, str] | None:
    """The latest owner prompt logged before ``path`` last changed (best effort), or None."""
    import os
    from datetime import UTC, datetime

    try:
        changed = os.stat(Path(core.root) / path).st_mtime
        lines = core.paths.prompt_lines()
    except OSError:
        return None
    best: dict[str, Any] | None = None
    for line in lines:
        try:
            entry = json.loads(line)
            at = datetime.strptime(str(entry["at"]), "%Y-%m-%dT%H:%M:%SZ").replace(
                tzinfo=UTC).timestamp()
        except (ValueError, KeyError, TypeError):
            continue
        if at <= changed and (best is None or at >= best["_at"]):
            best = {**entry, "_at": at}
    if best is None:
        return None
    from iaso.hosts.claude_code.prompt import owner_text

    text = owner_text(str(best.get("text") or ""))
    if len(text) > TURN_MAX:
        text = text[:TURN_MAX - 3] + "..."
    return {"at": str(best["at"]), "text": text, "note": TURN_NOTE}
