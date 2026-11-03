"""PostToolUse on AskUserQuestion (or the headless run's stand-in, ``ask_gate.STAND_IN_TOOL``,
DEC-407): the owner's answers to the agent's questions (SR-156).

Logs one ``question-answer`` entry per answered question (session, question, the options shown
with their descriptions, the answer, ``via: question-tool``) as the owner's words, read from the
host's record of the tool call (SR-208 EX-5). An answer to one of the judge's questions
(``judge_questions.json``, matched by its key, or the session's one open question when the
answer is one of its option labels) names the records asked about at their version (``asked``),
and one bare judge job is queued for them: the worker rebuilds the premise with the answer and
judges again (SR-212). An answer to the agent's own wording (``plumb question reword``,
``judge.reworded``) answers every judge question it covers, ``asked.keys`` naming each
(SR-362). An answer to a pending proof question (``proof_questions.json``, filed by ``plumb proof SR-### --ask``, matched by its key) carries ``proof: {record, hash,
evidence_at}`` and the pending question is removed: the owner's yes is the only confirmation
of a proof (DEC-257, ``proof.owner_confirmed``). The proof is tagged only when the question
shown is the one that record's current passing evidence asks, with YES among its options
(``proof.confirmation``): ``.plumb/session`` is not guarded, so the pending entry only points.
The hook approves nothing. During a merge, rebase, cherry-pick or revert the entries are staged
(``conflicts.stage_choice``) so the commit that finishes it carries them (SR-260 EX-28). A
dismissed or unanswered question logs nothing. The answer
"Study it first" judges nothing either: its entry carries ``study`` (the study serving the
question), the band's study line names that study and the question waits until it is read
(``study.study_first``, SR-336).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import TextIO

from plumb.hosts.claude_code.hookio import HookContext, HookOutput, hook_budget, run_hook


def _answered(response: object) -> dict | None:
    """The ``{questions, answers}`` result of a question tool call. AskUserQuestion's response
    is that object; the stand-in is an MCP tool, so the host hands over its result: the same
    object as ``structuredContent``, or as JSON in a text block of ``content`` (DEC-407)."""
    if isinstance(response, str):
        try:
            response = json.loads(response)
        except ValueError:
            return None
    if isinstance(response, list):
        response = {"content": response}
    if not isinstance(response, dict):
        return None
    if isinstance(response.get("answers"), dict):
        return response
    if isinstance(response.get("structuredContent"), dict):
        return _answered(response["structuredContent"])
    for block in response.get("content") or ():
        if isinstance(block, dict) and isinstance(block.get("text"), str):
            found = _answered(block["text"]) if block["text"].lstrip().startswith("{") else None
            if found is not None:
                return found
    return None


def handle(ctx: HookContext) -> HookOutput | None:
    asked = ctx.data.get("tool_input")
    response = _answered(ctx.data.get("tool_response"))
    if not isinstance(asked, dict) or response is None:
        return None
    answers = response.get("answers")
    questions = asked.get("questions")
    if not isinstance(answers, dict) or not isinstance(questions, list):
        return None
    _note_asked(ctx)
    entries = []
    for item in questions:
        if not isinstance(item, dict):
            continue
        answer = answers.get(item.get("question"))
        if not isinstance(answer, str) or not answer:
            continue
        shown = [{"label": o.get("label"), "description": o.get("description") or ""}
                 for o in item.get("options") or [] if isinstance(o, dict)]
        entries.append({"session": ctx.session_id, "question": item["question"],
                        "options": shown, "answer": answer, "via": "question-tool"})
    if not entries:
        return None
    from plumb.api import open_core
    from plumb.present import owner_text
    from plumb.understand import judge

    core = open_core(ctx.root)
    own = list(judge.unanswered(core, ctx.session_id))
    # then any other session's: the owner's answer here settles a question the CLI or an
    # ended session filed (a merge held on it otherwise never clears)
    left = own + [q for q in judge.unanswered_anywhere(core)
                  if q.get("key") not in {o.get("key") for o in own}]
    key_of = judge.question_key
    worded = {w.get("key"): w for w in judge.reworded(core.root, ctx.session_id)}
    for entry in entries:
        key = key_of(entry["question"])
        covers = (worded.get(key) or {}).get("covers") or ()
        found = next((q for q in left if q.get("key") == key), None) or next(
            (q for q in left if q.get("key") in covers), None)  # SR-362: the agent's wording
        mine = [q for q in left if q in own]
        if found is None:    # a reworded question: the one open question offering the option
            picked = key_of(entry["answer"])
            offering = [q for q in mine if picked in {
                key_of(o.get("label")) for o in q.get("options") or () if isinstance(o, dict)}]
            if len(offering) == 1:
                found = offering[0]
            elif offering or mine:
                # the agent's wording is close to one open question's and to no other's, or
                # several offer the option: the nearest in words is the one answered
                found = _nearest(entry["question"], offering or mine)
        if found is not None and entry["answer"] == owner_text.STUDY_FIRST:
            from plumb import study

            left.remove(found)       # SR-336 EX-2: no answer; the question waits for the study
            served = study.serving(ctx.root, str(found.get("key")))
            if served is not None:
                study.study_first(ctx.root, ctx.session_id, served["slug"])
                entry["study"] = served["slug"]
        elif found is not None:
            # SR-362 EX-1: an answer to the agent's wording answers every question it covers
            merged = [found, *(q for q in left if q is not found and q.get("key") in covers)]
            for q in merged:
                left.remove(q)
            # SR-361 EX-3: the answer to a principle reaches the records of all its questions
            group = [*merged, *(q for q in left if found.get("principle")
                                and q.get("principle") == found.get("principle"))]
            entry["asked"] = {"job": found.get("job"), "key": found.get("key"),
                              "principle": found.get("principle") or "",
                              "records": list({(r.get("id"), r.get("hash")): r for q in group
                                               for r in q.get("records") or ()
                                               if isinstance(r, dict)}.values())}
            if covers:
                entry["asked"]["keys"] = [q.get("key") for q in merged]
    _tag_proofs(core, ctx.session_id, entries, key_of)
    logged = core.log_append_many("events", [("question-answer", e) for e in entries])
    _share_proofs(core, entries)
    from plumb.mergedriver.conflicts import stage_choice

    stage_choice(core)
    from plumb.understand import gate

    held = gate.state(Path(ctx.root), ctx.session_id)
    if held.reason.startswith(gate.INTENT_CHANGE) and not any(e.get("asked") for e in entries):
        # SR-225 EX-5, SR-378 EX-3: the owner answered the change put to them (not a judge
        # question): the hold on the confirmed record opens, no check is rerun
        gate.open(core, ctx.session_id, held.message_digest, "answer",
                  "the owner answered the question it raised")
    judge.rejudge(core, ctx.session_id, logged)
    return None


def _nearest(asked: str, candidates: list[dict]) -> dict | None:
    """The one candidate whose question shares most words with ``asked`` (at least half of the
    smaller wording, and strictly more than any other); None when none stands out."""
    from plumb.understand import judge

    want = judge._tokens(judge.question_key(asked))
    scored = []
    for q in candidates:
        words = judge._tokens(judge.question_key(str(q.get("question") or "")))
        shared = len(want & words)
        if want and words and shared * 2 >= min(len(want), len(words)):
            scored.append((shared / len(want | words), q))
    scored.sort(key=lambda s: -s[0])
    if scored and (len(scored) == 1 or scored[0][0] > scored[1][0]):
        return scored[0][1]
    return None


def _note_asked(ctx: HookContext) -> None:
    """SR-361 EX-6: the question tool ran, so the ask gate opens even in a session whose
    pre-tool hook predates the question tool's matcher (hooks.json is read at session start)."""
    from plumb.understand import judge

    if not judge.questions_path(ctx.root, ctx.session_id).exists():
        return
    try:
        from plumb.api import open_core

        judge.note_asked(open_core(ctx.root), ctx.session_id)
    except Exception:  # noqa: BLE001 - logging the owner's answers comes first
        pass


def _share_proofs(core, entries: list[dict]) -> None:
    """DEC-116, DEC-257: the owner's yes to a proof is an outcome, committed so it follows the
    record through a merge and a renumber; the answer entry itself (their words) stays local."""
    from plumb.capture import proof

    for entry in entries:
        tag = entry.get("proof")
        if isinstance(tag, dict) and entry.get("answer") == proof.YES:
            core.log_append("events", "proof-confirmed", {
                "record": tag.get("record"), "hash": tag.get("hash"),
                "evidence_at": tag.get("evidence_at"), "answer": proof.YES})


def _tag_proofs(core, session: str, entries: list[dict], key_of) -> None:
    """DEC-257: each entry answering a pending proof question gets ``proof`` (when
    ``proof.confirmation`` rebuilds that very question from the record) and that question
    leaves the session's ``proof_questions.json``."""
    from plumb.capture import proof
    from plumb.understand import files

    asked = proof.pending(core.root, session)
    if not asked:
        return
    for entry in entries:
        key = key_of(entry["question"])
        found = next((q for q in asked if q.get("key") == key), None)
        if found is not None:
            asked.remove(found)
            tag = proof.confirmation(core, found.get("record"), entry["question"],
                                     [o["label"] for o in entry["options"]])
            if tag is not None:
                entry["proof"] = tag
    files.write_json_atomic(proof.questions_path(core.root, session), asked)


def main(*, stdin: TextIO | None = None, stdout: TextIO | None = None,
         root: Path | str | None = None, watchdog: bool = False,
         start: float | None = None) -> int:
    return run_hook("question-answer", handle, stdin=stdin, stdout=stdout, root=root,
                    budget_ms=hook_budget("post_edit"), json_output=True, watchdog=watchdog,
                    start=start)
