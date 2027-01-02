"""SR-568: the clarify gate's coverage-and-scope judge. One model run reads the owner's words
and answers and the drafted records; its findings reach the owner as questions, all at once.
A judge that cannot run is said and holds nothing (INT-029: nothing stands in for it)."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from iaso.contracts import Job, NoModel

KIND = "coverage"


def _messages(core: Any, session: str, since: str) -> list[dict[str, Any]]:
    """The owner's messages of the loop; an idea typed in passing is no part of it (SR-646)."""
    from iaso import ideas
    from iaso.approvals import is_owner_entry

    found = []
    for line in core.paths.prompt_lines():
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if isinstance(entry, dict) and entry.get("session") == session and is_owner_entry(entry) \
                and str(entry.get("at") or "") >= since and not ideas.in_passing(entry):
            found.append(entry)
    return found


def owner_words(core: Any, session: str, since: str) -> list[str]:
    return [str(e.get("text") or "") for e in _messages(core, session, since)
            if not e.get("question")]


def _inputs(core: Any, session: str, intent: str, requirements: list[str], since: str) -> dict:
    words = owner_words(core, session, since)
    answers = _answers(core, session, since)
    index = core.index()

    def show(rid: str) -> dict[str, Any]:
        rec = index[rid]
        # SR-634: the intent's will, won't and assumptions hold the problem answers and scope
        lists = {k: rec.fields[k] for k in ("problem", "will", "wont", "assumptions")
                 if rec.fields.get(k)}
        return {"id": rid, "title": rec.title, "statement": rec.fields.get("statement"),
                "body": rec.body, **lists, "examples": [
                    {"id": e.id, "given": e.given, "when": e.when, "then": e.then}
                    for e in rec.examples]}

    # SR-634: the decisions that record the owner's choices on this intent and its requirements
    mine = {intent, *requirements}
    before = _before_the_loop(core, session, intent)
    decisions = [{"question": d.fields.get("question"), "chosen": d.fields.get("chosen"),
                  "why": d.fields.get("rationale")}
                 for d in index.values() if d.kind == "decision"
                 and (any(link.target.record in mine for link in d.links)
                      # written down in this loop and linked to nothing yet (numer-r, 2027-01-01)
                      or (not d.links and before is not None and d.path not in before))]
    return {"owner_words": words, "owner_answers": answers, "intent": show(intent),
            "requirements": [show(r) for r in requirements], "decisions": decisions,
            **_design(core, session, intent)}


def _before_the_loop(core: Any, session: str, intent: str) -> set[str] | None:
    """The files of the commit the loop opened on; None when that is not known."""
    import subprocess

    from iaso.understand.cmd_intent import loops

    # a loop names its intent only once its first gate is done
    start = next((d.get("baseline") for _, d in reversed(loops(Path(core.root), session))
                  if d.get("intent") in (intent, None)), None)
    if not start:
        return None
    listed = subprocess.run(["git", "ls-tree", "-r", "--name-only", "-z", str(start)],
                            cwd=core.root, capture_output=True, text=True, encoding="utf-8")
    return set(listed.stdout.split("\0")) if listed.returncode == 0 else None


def _design(core: Any, session: str, intent: str) -> dict[str, Any]:
    """SR-634: the loop's design page, the owner's answers to its sketches and comments on it,
    and the project's words (SR-637); only the words when the loop has none."""
    from iaso import concepts, study
    from iaso.study import comments, living
    from iaso.understand.cmd_intent import loops

    root = Path(core.root)
    page = next((d["preview_loop"] for _, d in reversed(loops(root, session))
                 if d.get("intent") == intent and d.get("preview_loop")), None)
    try:
        drawn = study.get(root, living.draft(page)) if page else None
    except LookupError:
        drawn = None
    notes = [concepts.read(root, s) for s in concepts.slugs(root)]
    words = {"vocabulary": [{"term": n["title"], "also": n["names"], "meaning": n["summary"]}
                            for n in notes]}
    if drawn is None:
        return words
    return {"design": drawn["body"], "design_answers": drawn.get("answers") or [],
            "design_comments": [{"part": c["part"], "comment": c["text"]}
                                for c in comments.of(root, page)], **words}


def _answers(core: Any, session: str, since: str) -> list[dict[str, str]]:
    """SR-634 EX-1: the owner's question-tool answers of the loop, each with its question, read
    in this checkout and in main's (a loop taken over into a worktree keeps its earlier answers
    there). A reply flagged as no answer is still the owner's words."""
    from iaso.api import open_core
    from iaso.understand.cmd_intent import _checkouts
    from iaso.words import events_of

    seen: set[tuple[str, str, str]] = set()
    # SR-650: the yes that started the loop on an idea was given in another session
    out: list[dict[str, str]] = [
        {"question": str(e["question"]), "answer": str(e.get("text") or "")}
        for e in _messages(core, session, since) if e.get("question")]
    for checkout in _checkouts(Path(core.root)):
        source = core if checkout == Path(core.root) else open_core(checkout)
        for e in events_of(source, ("question-answer",)):
            p = e.payload
            key = (str(p.get("question") or ""), str(p.get("answer") or ""), str(e.at))
            if p.get("via") != "question-tool" or p.get("session") != session \
                    or str(e.at) < since or key in seen:
                continue
            seen.add(key)
            # the picked option's description says what the owner agreed to; the label alone
            # had the judge raise settled details again
            meant = [str(o.get("description")) for o in p.get("options") or ()
                     if isinstance(o, dict) and o.get("label") and o.get("description")
                     and str(o["label"]) in (key[1], *key[1].split(", "))]
            out.append({"question": key[0], "answer": key[1],
                        **({"meaning": " ".join(meant)} if meant else {})})
    return out


def judge(core: Any, session: str, intent: str, requirements: list[str],
          since: str = "", kind: str = KIND,
          extra: dict | None = None) -> list[dict[str, Any]]:
    """The findings of the judge; ``JudgmentUnavailable`` when it gave none (its ``code`` is
    ``absent`` when no model is set up, which waiting does not change). SR-571 runs the same judge
    as ``planscope`` with the plan in ``extra``."""
    from iaso.judgment import JudgmentUnavailable
    from iaso.understand import agents, dispatch
    from iaso.understand import schema as schema_check

    try:
        inputs = {**_inputs(core, session, intent, requirements, since), **(extra or {})}
        digest = hashlib.sha256(json.dumps(inputs, sort_keys=True).encode("utf-8")).hexdigest()
        schema = json.loads((Path(__file__).resolve().parent / "schemas" / f"{kind}.json")
                            .read_text(encoding="utf-8"))
        dispatcher = dispatch.configured(core)
        gap = dispatcher.available()
        if gap is not None:
            raise JudgmentUnavailable(f"{kind} judge", gap, code="absent")
        job = Job(id=f"{kind}-{digest[:16]}", kind=kind, schema=schema["id"], inputs=inputs)
        answer = dict(dispatcher.run(job, system=agents.load(kind),
                                     user=json.dumps(inputs, ensure_ascii=False, indent=1),
                                     schema=schema, on_step=lambda step: None))
    except JudgmentUnavailable:
        raise
    except NoModel as exc:
        raise JudgmentUnavailable(f"{kind} judge", str(exc), code="absent") from exc
    except Exception as exc:  # noqa: BLE001 - whatever failed, the judge did not answer
        raise JudgmentUnavailable(f"{kind} judge", " ".join(str(exc).split())[:300]
                                  or type(exc).__name__) from exc
    if schema_check.problems(answer, schema):
        raise JudgmentUnavailable(f"{kind} judge", "it gave an answer outside the schema")
    return [f for f in answer["findings"] if isinstance(f, dict)]
