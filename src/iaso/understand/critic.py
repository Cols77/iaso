"""SR-570: the critic, a separate judge run at the clarify and plan gates. Its suggestions reach
the owner with a keep-my-choice option, the important ones as questions and the rest in a list;
it never holds a gate. A critic that cannot run says nothing."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from iaso.contracts import Job
from iaso.understand import coverage

KIND = "critic"
MOST = 3
KEEP = "Keep my choice"


def suggest(core: Any, session: str, intent: str, requirements: list[str], since: str,
            plan: str | None, raised: list[str]) -> list[dict[str, Any]]:
    """The new suggestions (at most MOST); empty when none or the critic could not run."""
    from iaso.understand import agents, dispatch
    from iaso.understand import schema as schema_check

    try:
        inputs = coverage._inputs(core, session, intent, requirements, since)
        index = core.index()
        mine = {intent, *requirements}
        inputs["live_records"] = [{"id": rid, "title": rec.title} for rid, rec in index.items()
                                  if rid[:3] in ("INT", "SR-") and rid not in mine][:200]
        inputs["already_raised"] = list(raised)
        if plan is not None:
            inputs["plan"] = plan
        digest = hashlib.sha256(json.dumps(inputs, sort_keys=True).encode("utf-8")).hexdigest()
        schema = json.loads((Path(__file__).resolve().parent / "schemas" / f"{KIND}.json")
                            .read_text(encoding="utf-8"))
        dispatcher = dispatch.configured(core)
        if dispatcher.available() is not None:
            return []
        job = Job(id=f"{KIND}-{digest[:16]}", kind=KIND, schema=schema["id"], inputs=inputs)
        answer = dict(dispatcher.run(job, system=agents.load(KIND),
                                     user=json.dumps(inputs, ensure_ascii=False, indent=1),
                                     schema=schema, on_step=lambda step: None))
    except Exception:  # noqa: BLE001 - a non-blocking critic that fails stays silent
        return []
    if schema_check.problems(answer, schema):
        return []
    fresh = [s for s in answer["suggestions"]
             if isinstance(s, dict) and s.get("point") not in raised]
    return sorted(fresh, key=lambda s: not s["important"])[:MOST]
