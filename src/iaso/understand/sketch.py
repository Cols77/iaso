"""SR-631: the design sketch the owner reacts to before the clarify gate.

The sketch is the first stage of the loop's one design page (SR-632). The owner answers it
through the question tool; their answer is read back from the log by the question's own words,
which name the sketch's number, so an answer to an earlier drawing never counts for a later one."""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any

MATCHES = "It matches"
REJECTED = "This is the wrong design"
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


def take_answer(core: Any, data: dict[str, Any]) -> None:
    """Keep the owner's latest answer to the current sketch, in the loop and on its design page
    (EX-8). Anything but the two fixed options is a correction."""
    from iaso.api import open_core
    from iaso.study import living
    from iaso.understand import judge
    from iaso.understand.cmd_intent import _checkouts
    from iaso.words import events_of

    held = data.get("sketch")
    if not held:
        return
    root, asked, said = Path(core.root), judge.question_key(held["question"]), None
    for checkout in _checkouts(root):
        source = core if checkout == root else open_core(checkout)
        for e in events_of(source, ("question-answer",)):
            p = e.payload
            if p.get("via") == "question-tool" and str(e.at) >= held["at"] \
                    and judge.question_key(str(p.get("question") or "")) == asked:
                said = max(said or ("", ""), (str(e.at), str(p.get("answer") or "")))
    if said is None:
        return
    answer = {MATCHES: "matches", REJECTED: "rejected"}.get(said[1].strip(), "corrected")
    held.update(answer=answer, said=said[1])
    living.keep_answer(root, data["preview_loop"],
                       {"sketch": held["number"], "answer": answer, "said": said[1]})


def _ask(held: Mapping[str, Any]) -> str:
    return (f"ask the owner through the question tool, in these words: {held['question']} "
            f"options: {MATCHES} | the parts most likely to be wrong, one option each | "
            f"{REJECTED}")


def cmd_sketch(core: Any, args: argparse.Namespace) -> int:
    from iaso import study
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
    if found := brief_check.problems(root, body):
        raise ValueError("the sketch is refused: " + "; ".join(found))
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
    print(f"iaso: next, {_ask(data['sketch'])}")
    return 0


def _skipped(core: Any, args: argparse.Namespace, path: Path, data: dict[str, Any],
             why: str) -> bool:
    """Whether the loop goes without a sketch: none is due and the agent said why in one line,
    or the owner asked to skip it (``--owner-said``, their words as they typed them)."""
    from iaso.understand import coverage
    from iaso.understand.cmd_intent import _since

    if args.no_sketch:
        said = " ".join((args.owner_said or "").split())
        if said:
            # shortcut: three words found in what they typed or answered, not read by meaning;
            # upgrade when an agent is seen quoting words that skip nothing
            told = coverage._inputs(core, path.parent.parent.name, args.intent, [],
                                    _since(core, data))
            words = [*told["owner_words"], *(a["answer"] for a in told["owner_answers"])]
            if len(said.split()) < 3 or not any(said in " ".join(w.split()) for w in words):
                raise ValueError("--owner-said: the owner did not say that in this loop; quote "
                                 "at least three of their words")
        data["no_sketch"] = {"reason": args.no_sketch, "owner_said": said}
    held = data.get("no_sketch") or {}
    return bool(held.get("owner_said") or (held and not why and not data.get("sketch")))


def holds(core: Any, args: argparse.Namespace, path: Path, data: dict[str, Any]) -> bool:
    """SR-631: whether the clarify gate waits for a sketch or for the owner's answer to it."""
    from iaso.understand import cmd_intent as loop

    if off(core):
        return False
    take_answer(core, data)
    held, why = data.get("sketch") or {}, due(core, data, args.intent)
    if held.get("answer") == "matches":
        return False
    if _skipped(core, args, path, data, why):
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
    data.setdefault("sketch_held", loop._now())
    loop._stop(path, data, f"the clarify gate: {what}")
    print(f"iaso: the clarify gate does not pass: {what}; {way}", file=sys.stderr)
    return True
