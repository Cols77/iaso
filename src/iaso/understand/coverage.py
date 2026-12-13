"""SR-568: the clarify gate's coverage-and-scope judge. One model run reads the owner's words
and answers and the drafted records; its findings reach the owner as questions, all at once.
A judge that cannot run is said and holds nothing (INT-029: nothing stands in for it)."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from iaso.contracts import Job

KIND = "coverage"


def _inputs(core: Any, session: str, intent: str, requirements: list[str], since: str) -> dict:
    from iaso.approvals import is_owner_entry

    words = []
    for line in core.paths.prompt_lines():
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if isinstance(entry, dict) and entry.get("session") == session and is_owner_entry(entry) \
                and str(entry.get("at") or "") >= since:
            words.append(str(entry.get("text") or ""))
    index = core.index()

    def show(rid: str) -> dict[str, Any]:
        rec = index[rid]
        return {"id": rid, "title": rec.title, "statement": rec.fields.get("statement"),
                "body": rec.body, "examples": [
                    {"id": e.id, "given": e.given, "when": e.when, "then": e.then}
                    for e in rec.examples]}

    return {"owner_words": words, "intent": show(intent),
            "requirements": [show(r) for r in requirements]}


def judge(core: Any, session: str, intent: str, requirements: list[str],
          since: str = "", kind: str = KIND,
          extra: dict | None = None) -> list[dict[str, Any]] | None:
    """The findings of the judge, or None when it could not run. SR-571 runs the same judge
    as ``planscope`` with the plan in ``extra``."""
    from iaso.understand import agents, dispatch
    from iaso.understand import schema as schema_check

    try:
        inputs = {**_inputs(core, session, intent, requirements, since), **(extra or {})}
        digest = hashlib.sha256(json.dumps(inputs, sort_keys=True).encode("utf-8")).hexdigest()
        schema = json.loads((Path(__file__).resolve().parent / "schemas" / f"{kind}.json")
                            .read_text(encoding="utf-8"))
        dispatcher = dispatch.configured(core)
        if dispatcher.available() is not None:
            return None
        job = Job(id=f"{kind}-{digest[:16]}", kind=kind, schema=schema["id"], inputs=inputs)
        answer = dict(dispatcher.run(job, system=agents.load(kind),
                                     user=json.dumps(inputs, ensure_ascii=False, indent=1),
                                     schema=schema, on_step=lambda step: None))
    except Exception:  # noqa: BLE001 - no judge, no hold
        return None
    if schema_check.problems(answer, schema):
        return None
    return [f for f in answer["findings"] if isinstance(f, dict)]
