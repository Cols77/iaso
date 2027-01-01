"""SR-248: does a new rule only repeat the owner? Two short questions to the judge model alone: does
a sentence go against their words (``agents/repeats.md``), and was something slipped in that they
never spoke of (``agents/added.md``). A plain "no" to both approves the rule without a question.

Measured on 2027-01-01 on 35 bad and 50 good rules no wording was tuned on, in two orders: they
stopped 29 and 27 of the bad ones, 3 and 5 of the good ones, and 18 of 24 with an unrelated wish
slipped in (the first question alone: 2 to 4 of those 24). One question for both stopped 11 to 13
good ones; the judge's long prompt 27, and 45 at a confidence of 0.9. Measure again before changing
a wording, the batch size or the model."""

from __future__ import annotations

import dataclasses
from collections.abc import Callable, Mapping, Sequence
from typing import Any

from iaso.contracts import DispatchError, Job
from iaso.understand import agents

AT_ONCE = 10
PART_MAX = 200_000        # characters in one request
schema: Mapping[str, Any] = {
    "id": "repeats.v1", "type": "object", "required": ["cases"],
    "properties": {"cases": {"type": "array", "items": {
        "type": "object", "required": ["case", "sentence", "label"], "properties": {
            "case": {"type": "integer"}, "sentence": {"type": "string"},
            "label": {"type": "string", "enum": ["no", "yes"]}}}}}}


def _candidates(core: Any, entries: Sequence[Mapping[str, Any]]) -> list[tuple[str, str]]:
    """``(id, words and rule)`` of the entries a plain "no" may approve: no answer given about
    them yet, and the owner's verified words behind them."""
    from iaso.capture.autoapprove import may_fast_track
    from iaso.understand.claim import _Prompts, premise_problem
    from iaso.understand.verdict import _premise_text

    may = may_fast_track(core)
    index, prompts = core.index(), _Prompts(core)
    out = []
    for entry in entries:
        given, record = entry.get("premise") or {}, index.get(str(entry.get("id")))
        if given.get("answers") or given.get("unclear") or record is None \
                or record.hash != entry.get("hash") or not may(record) \
                or premise_problem(prompts, index, record):
            continue
        if words := _premise_text(entry):
            out.append((record.id, "THE OWNER'S WORDS (messages first, then the questions they "
                        "answered; a later answer wins over an earlier one):\n"
                        f"{words}\n\nTHE WHOLE RULE WRITTEN FROM THEM:\n{entry.get('text')}"))
    return out


def ask(core: Any, job: Job, entries: Sequence[Mapping[str, Any]], dispatcher: Any,
        on_step: Callable[[str], None]) -> set[str]:
    """The ids of ``entries`` that only repeat the owner. A model that fails here clears nothing:
    the judge reads those records as any other."""
    clear: set[str] = set()
    parts: list[list[tuple[str, str]]] = [[]]
    for case in _candidates(core, entries):
        if parts[-1] and (len(parts[-1]) == AT_ONCE
                          or sum(len(t) for _, t in parts[-1]) + len(case[1]) > PART_MAX):
            parts.append([])
        parts[-1].append(case)
    for part in filter(None, parts):
        user = "\n\n".join(f"===== CASE {n} =====\n{text}" for n, (_, text) in enumerate(part, 1))
        fine = {rid for rid, _ in part}
        try:
            for kind in ("repeats", "added"):
                sub = dataclasses.replace(job, kind=kind, inputs={"records": [i for i, _ in part]})
                fine &= _plain_no(dispatcher.run(sub, system=agents.load(kind), schema=schema,
                                                 on_step=on_step, user=user), part)
                if not fine:
                    break
        except DispatchError:
            break
        clear |= fine
    return clear


def _plain_no(answer: Mapping[str, Any], part: Sequence[tuple[str, str]]) -> set[str]:
    """The ids whose case got "no" and nothing else."""
    said: dict[Any, set[Any]] = {}
    for case in answer.get("cases") or ():
        if isinstance(case, Mapping):
            said.setdefault(case.get("case"), set()).add(case.get("label"))
    return {rid for n, (rid, _) in enumerate(part, 1) if said.get(n) == {"no"}}
