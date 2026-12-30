"""SR-631: the design sketch the owner reacts to before the clarify gate.

The sketch is the first stage of the loop's one design page (SR-632). The owner is asked through
the question tool; their answer is read back from the log by the question's own words, which name
the sketch's number, so an answer to an earlier drawing never counts for a later one. An answer
they type in a message instead counts too, once the reader finds it plain (SR-335)."""

from __future__ import annotations

import argparse
import json
import os
from collections.abc import Mapping
from pathlib import Path
from typing import Any

MATCHES = "It matches"
REJECTED = "This is the wrong design"
SKIP_YES, SKIP_NO = "Yes, skip the sketch", "No, draw it"
ENOUGH = 3      # requirements from which a loop is drawn


def off(core: Any) -> bool:
    """SR-607: a run nobody watches draws nothing."""
    return os.environ.get("IASO_EVAL_SANDBOX") == "1" or not core.config.present.design


def question(title: str, number: int) -> str:
    return f'Does design sketch {number} of "{title}" match what you mean?'


def due(core: Any, data: Mapping[str, Any], intent: str) -> str:
    """Why the records alone call for a sketch, or "". A screen or another host is the agent's
    to say: the records do not hold it."""
    from iaso.study import preview
    from iaso.understand.cmd_intent import requirements_of

    index, own = core.index(), requirements_of(core, intent)
    if len(own) >= ENOUGH:
        return f"it has {len(own)} requirements"
    root, baseline = Path(core.root), str(data.get("baseline") or "")
    for rid in own:
        feature = index.get(str(index[rid].fields.get("feature") or ""))
        if feature is not None and baseline and not preview.blob(root, baseline, feature.path):
            return f"it adds the feature {feature.title}"
    return ""


def open_item(core: Any, session: str) -> list[dict[str, Any]]:
    """The drawn sketch the owner has not agreed to, as a question for the reader of a typed
    message (``read``); none where the owner is not asked."""
    from iaso import levels
    from iaso.contracts import Choice
    from iaso.understand import cmd_intent as loop
    from iaso.understand import files

    root = Path(core.root)
    if off(core) or levels.level("gate.sketch", root) != levels.BLOCK:
        return []
    asked = [d["sketch"]["question"] for _, d in loop.loops(root, session)
             if d.get("sketch") and d["sketch"].get("answer") != "matches"
             and not d.get("handed_to") and not loop._passed(d, "clarify")]
    return [{"id": f"design-sketch:{n}", "question": q, "kind": "sketch", "text": q,
             "resolutions": [MATCHES, REJECTED], "record": "", "hash": "",
             "choices": [files.choice_to_json(Choice(o, "change", o))
                         for o in (MATCHES, REJECTED)]} for n, q in enumerate(asked, 1)]


def _typed(core: Any, held: Mapping[str, Any]) -> tuple[str, str] | None:
    """When and what the owner last typed about the sketch ``held``, as the reader found it."""
    from iaso.words import events_of

    found = [(str(e.payload.get("said_at")), str(e.payload.get("option") or e.payload["text"]))
             for e in events_of(core, ("pre-intent",)) if e.payload.get("via") == "read"
             and (e.payload.get("asked") or {}).get("sketch") == held["question"]
             and str(e.payload.get("said_at")) >= held["at"]]
    return max(found, default=None)


def take_answer(core: Any, data: dict[str, Any]) -> None:
    """Keep the owner's latest answer to the current sketch, in the loop and on its design page
    (EX-8). Anything but the two fixed options is a correction."""
    from iaso.study import living
    from iaso.understand import verification

    held = data.get("sketch")
    if not held:
        return
    picked = verification.answered(core, held["question"], since=held["at"])
    latest = max(filter(None, (picked, _typed(core, held))), key=lambda a: a[0], default=None)
    if latest is None:
        return
    said = latest[1]
    answer = {MATCHES: "matches", REJECTED: "rejected"}.get(said.strip(), "corrected")
    held.update(answer=answer, said=said)
    living.keep_answer(Path(core.root), data["preview_loop"],
                       {"sketch": held["number"], "answer": answer, "said": said})


def _ask(held: Mapping[str, Any]) -> str:
    return (f"ask the owner through the question tool, in these words: {held['question']} "
            f"options: {MATCHES} | the parts most likely to be wrong, one option each | "
            f"{REJECTED}")


def cmd_sketch(core: Any, args: argparse.Namespace) -> int:
    from iaso import levels, study
    from iaso.study import brief_check, living, preview
    from iaso.understand import cmd_intent as loop

    root = Path(core.root)
    loop._intent(core, args.intent)
    path, data = loop._find(root, loop._session(args, root), args.intent)
    if off(core):
        print("iaso: this run draws no sketch; the clarify gate does not wait for one")
        return 0
    if loop._passed(data, "clarify"):
        raise ValueError("the clarify gate has passed: the plan's design carries the page on")
    body = preview.text(args.file)
    brief_check.check(root, body, "sketch")
    take_answer(core, data)     # before the page changes: the answer belongs to what they saw
    title, ident = core.index()[args.intent].title, preview.identity(root, path, data)
    slug = living.publish(root, loop=ident, stage="sketch", title=title, body=body,
                          records=preview.records(core, args.intent),
                          session=path.parent.parent.name, worktree=root.resolve().as_posix())
    version, held = study.get(root, slug)["version"], data.get("sketch") or {}
    if held.get("version") != version:
        number = int(held.get("number") or 0) + 1
        data["sketch"] = {"slug": slug, "version": version, "number": number, "at": loop._now(),
                          "reason": args.reason, "question": question(title, number)}
        data.pop("sketch_held", None)       # a go given on the last drawing is spent
    data["preview_loop"] = ident
    loop.save(path, data)
    loop._open_preview(root, slug)
    print(f"iaso: design sketch {data['sketch']['number']} is on the loop's design page ({slug})")
    if levels.level("gate.sketch", root) == levels.BLOCK:
        print(f"iaso: next, {_ask(data['sketch'])}")
    else:
        print("iaso: the owner is not asked here: hold the sketch against their words yourself, "
              "draw it again if it is wrong, and note in one line what you decided")
    loop._say_hints(core)
    return 0


def _skipped(core: Any, args: argparse.Namespace, data: dict[str, Any], why: str) -> bool:
    """Whether the loop goes without a sketch: none is due and the agent said why in one line,
    or the owner answered yes to skipping it."""
    from iaso.understand import verification
    from iaso.understand.cmd_intent import _now

    if args.no_sketch:
        asked = (f'Skip the design sketch of "{core.index()[args.intent].title}"? '
                 f"Why: {args.no_sketch}.") if why or data.get("sketch") else ""
        if not data.get("no_sketch") or data["no_sketch"]["question"] != asked:
            data["no_sketch"] = {"reason": args.no_sketch, "question": asked, "at": _now()}
    held = data.get("no_sketch")
    if not held:
        return False
    if not held["question"]:
        return not why and not data.get("sketch")
    held["said"] = verification.answer(core, held["question"], since=held["at"])
    return held["said"] == SKIP_YES


def holds(core: Any, args: argparse.Namespace, path: Path, data: dict[str, Any]) -> bool:
    """SR-631: whether the clarify gate waits for a sketch or for the owner's answer to it."""
    from iaso import levels
    from iaso.understand import cmd_intent as loop
    from iaso.understand import verification

    if off(core) or levels.off("gate.sketch", core.root):
        return False
    take_answer(core, data)
    if data.get("sketch") and data["sketch"].get("answer") != "matches" \
            and loop._read_first(core, path.parent.parent.name):
        from iaso.api import open_core

        core = open_core(core.root)
        take_answer(core, data)
    held, why = data.get("sketch") or {}, due(core, data, args.intent)
    if held.get("answer") == "matches":
        return False
    if _skipped(core, args, data, why):
        print(f"iaso: no design sketch: {data['no_sketch']['reason']}")
        return False
    waited = data.get("sketch_held")    # a go counts once the owner could know what waits
    if waited and args.go:
        return False
    if not held:
        what = "no design sketch"
        way = (f"this loop needs one: {why}. Draw it with iaso intent sketch" if why else
               "draw one with iaso intent sketch when the loop adds a feature, or touches a "
               "screen or another host; else say in one line why there is none, with "
               "--no-sketch")
    elif not held.get("answer"):
        what, way = f"sketch {held['number']} is not answered", _ask(held)
    elif held["answer"] == "rejected":
        what = f"sketch {held['number']} was rejected"
        way = "ask the owner why through the question tool, then draw a new one from the reasons"
    else:
        what = f"sketch {held['number']} was corrected"
        way = f"draw it again with the owner's correction: {held['said']}"
    skip = data.get("no_sketch") or {}
    if skip.get("question") and skip["said"] is None:
        way += ("; only when the owner asked for none, put this to them in the question tool, word "
                "for word: " + json.dumps(verification.skip_question(
                    skip["question"], "Sketch skip", (SKIP_YES, "the loop goes on without one"),
                    (SKIP_NO, "see it first"))))
    data.setdefault("sketch_held", loop._now())
    hint = f"{what}. " + (
        f"This loop is worth drawing first: {why}." if why and not held else
        "Hold the design against the owner's words yourself and note what you decided in one line.")
    return loop._holds(core, path, data, "gate.sketch", f"the clarify gate: {what}",
                       [f"iaso: the clarify gate does not pass: {what}; {way}"], hint)
