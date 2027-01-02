"""PostToolUse on AskUserQuestion (or the headless run's stand-in, ``ask_gate.STAND_IN_TOOL``,
DEC-407): the owner's answers to the agent's questions (SR-156).

Logs one ``question-answer`` entry per answered question (session, question, the options shown
with their descriptions, the answer, ``via: question-tool``) as the owner's words, read from the
host's record of the tool call (SR-208 EX-5). An answer to one of the judge's questions
(``judge_questions.json``, matched by its key, or the session's one open question when the
answer is one of its option labels) names the records asked about at their version (``asked``),
and one bare judge job is queued for them: the worker rebuilds the premise with the answer and
judges again (SR-212). An answer to the agent's own wording (``iaso question reword``,
``judge.reworded``) answers every judge question it covers, ``asked.keys`` naming each
(SR-362). An answer to a pending proof question (``proof_questions.json``, filed by ``iaso
proof SR-### --ask``
in any checkout of this machine, matched by its key) carries ``proof: {record, hash,
evidence_at}`` and the pending question is removed: the owner's yes is the only confirmation
of a proof (DEC-257, ``proof.owner_confirmed``). The proof is tagged only when the question
shown is the one that record's current passing evidence asks, with YES among its options
(``proof.confirmation``): ``.iaso/session`` is not guarded, so the pending entry only points.
A call of any other tool, the stand-in outside the evaluator's stand-in session
(``ask_gate.STAND_IN_ENV`` not ``1``) included, is ignored: an agent's own server under that name
must not speak for the owner (SR-210). The hook approves nothing. During a merge, rebase,
cherry-pick or revert the entries are staged (``conflicts.stage_choice``) so the commit that
finishes it carries them (SR-260 EX-28). The answers are kept on disk before anything slow and
until they are logged; the next owner hook finishes what a cut left (``finish_kept``).
A dismissed or unanswered question logs nothing. The answer
"Study it first" judges nothing either: its entry carries ``study`` (the study serving the
question), the band's study line names that study and the question waits until it is read
(``study.study_first``, SR-336).
"""

from __future__ import annotations

import json
import re
import subprocess
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any, TextIO

from iaso.hosts.claude_code.hookio import (
    HookContext,
    HookOutput,
    hard_limit_s,
    hook_budget,
    log_error,
    run_hook,
)
from iaso.paths import state_dir
from iaso.present import owner_text

SAID_GO = re.compile(r"\W*(?:/iaso(?::iaso)?\s+)?go(?:\s+ahead)?\W*", re.IGNORECASE)
GO_ON = ("iaso: the owner said go, which ends the exploring questions: ask no more of them, this "
         "one included. Write the intent and its requirements now from what they already said, "
         "leave out each problem topic they did not answer, and record every other unknown as a "
         "labelled assumption with your recommended answer (iaso decide --question Q --chosen "
         "<it> --alt B --recommend <it>). Tell the owner the assumptions in your reply. Only a "
         "clash or overlap with an earlier record and the judge's own questions are still asked.")


def _go_ends_exploring(ctx: HookContext, answers: Iterable[object]) -> bool:
    """SR-567 EX-5: a bare go given as the answer to an exploring question counts as go; an
    agent that was told nothing asked the same question again (vm-run.1WBm)."""
    from iaso.hosts.claude_code.pretool import _exploring

    return any(isinstance(a, str) and SAID_GO.fullmatch(a) for a in answers) \
        and _exploring(ctx.root, ctx.session_id)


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
    if isinstance(response.get("answers"), dict) or isinstance(response.get("answers_by_id"), dict):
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
    from iaso.hosts.claude_code import ask_gate

    # only a question tool speaks for the owner (SR-210): any other tool a hook matcher
    # points here, the stand-in outside the evaluator's session included, is one the agent
    # could have registered itself
    if ctx.data.get("tool_name") not in ask_gate.question_tools():
        return None
    asked = ctx.data.get("tool_input")
    response = _answered(ctx.data.get("tool_response"))
    if not isinstance(asked, dict) or response is None:
        return None
    answers = response.get("answers_by_id")
    by_id = isinstance(answers, dict)
    if not by_id:
        answers = response.get("answers")
    questions = asked.get("questions")
    if not isinstance(answers, dict) or not isinstance(questions, list):
        return None
    if not by_id and answers:
        ids = {q["id"] for q in questions
               if isinstance(q, dict) and isinstance(q.get("id"), str)}
        wording = {q["question"] for q in questions
                   if isinstance(q, dict) and isinstance(q.get("question"), str)}
        by_id = answers.keys() <= ids and not answers.keys() & wording

    from collections import Counter

    from iaso.understand import files

    turn = files.read_json(files.session_dir(ctx.root, ctx.session_id) / "turn.json") or {}
    key_field = "id" if by_id else "question"
    counts = Counter(item.get(key_field) for item in questions
                     if isinstance(item, dict) and isinstance(item.get(key_field), str))
    notes = response.get("annotations")     # never the call's own: the agent writes that one
    notes = {k: v for k, v in notes.items() if isinstance(v, dict)} \
        if isinstance(notes, dict) else {}
    entries = []
    used: set[str] = set()
    for position, item in enumerate(questions):
        if not isinstance(item, dict) or not isinstance(item.get("question"), str):
            continue
        key = item.get(key_field)
        if not isinstance(key, str) or key in used:
            continue
        used.add(key)
        answer = answers.get(key)
        if not isinstance(answer, str) or not answer:
            continue
        shown = [{"label": o.get("label"), "description": o.get("description") or ""}
                 for o in item.get("options") or [] if isinstance(o, dict)]
        note = (notes.get(item["question"]) or {}).get("notes")
        if note and _short_question(shown):     # SR-614: typed beside an option, it counts too
            answer, note = f"{answer}\n{note}", None
        unassigned = counts[key] > 1 or bool(item.get("unassigned"))
        possible = item.get("presentations", []) if unassigned else []
        if counts[key] > 1:
            possible = [{"id": q.get("id"), "question": q.get("question"),
                         "options": q.get("options", [])} for q in questions
                        if isinstance(q, dict) and q.get(key_field) == key]
            shown = []
        call = ctx.data.get("tool_use_id") or ctx.data.get("tool_call_id")
        slot = key if by_id or unassigned else position
        identity = [ctx.session_id, call or turn.get("turn_id"), slot]
        entries.append({"session": ctx.session_id, "question": item["question"],
                        "question_id": files.digest_of(identity),
                        "delivery": files.digest_of(identity) if call else None,
                        "host_question_id": item.get("id"),
                        "request": turn.get("prompt_digest"),
                        "purpose": "unclassified",
                        "point": item["question"],
                        "options": shown, "answer": answer, "via": "question-tool",
                        "lineage": 1, **({"note": note} if note else {}),
                        **({"preview": True} if any(isinstance(o, dict) and o.get("preview")
                                                    for o in item.get("options") or []) else {})})
        if unassigned:
            entries[-1].update(unassigned=True, presentations=possible, host_question_id=None)
        if item.get("response_question_id") is not None:
            entries[-1]["response_question_id"] = item["response_question_id"]
    go = _go_ends_exploring(ctx, answers.values())
    if entries:     # on disk before anything slow: a cut from here on loses no answer
        _keep(ctx, entries, questions)
    lines = finish_kept(ctx)    # an earlier answer first: the latest one stays the latest
    lines += _process(ctx, entries, time_left_s(ctx))
    if go:
        lines.append(GO_ON)
    return HookOutput(additional_context="\n".join(lines)) if lines else None


def _short_question(options: list[dict]) -> bool:
    """SR-614: the question shows a short version of the owner's words, or asks for theirs."""
    return bool({o.get("label") for o in options} & {owner_text.SHORT_NO, owner_text.SHORT_TYPE})


def _typed(entry: dict) -> tuple[str | None, str]:
    """The option picked, if any, and what the owner typed beside or instead of it."""
    said = str(entry["answer"])
    picked = next((o["label"] for o in entry["options"]
                   if o.get("label") and said.startswith(o["label"])), None)
    return picked, said.removeprefix(picked or "").strip()


def _read_short(entry: dict, found: dict | None) -> bool:
    """Whether the reply answers a short-version question: a typed version always does; else the
    option it means, or the one picked beside it. ``option`` is absent for a typed version."""
    labels = {o.get("label") for o in entry["options"]}
    means = {"accepted": owner_text.SHORT_YES, "rejected": owner_text.SHORT_NO}
    option = (found.get("option") or means.get(str(found.get("answer")), owner_text.SHORT_OWN)) \
        if found else _typed(entry)[0]
    if option in labels:
        entry["option"] = option
    return option in labels or option == owner_text.SHORT_OWN


def _keep(ctx: HookContext, entries: list[dict], questions: list) -> None:
    """Case hook-question-answer-e98405d1: the answers wait in the owner store until they are
    logged (``_settled``); a cut or an error says so, to the owner and the agent."""
    from iaso import hostrecord, ownerstore

    try:
        path = ownerstore.keep_answer(ctx.root, {
            "root": str(ctx.root), "session": ctx.session_id, "entries": entries,
            "questions": questions, "event": hostrecord.EVENT})
    except OSError as exc:
        log_error(ctx.root, ctx.name, f"the answer could not be kept before logging it: {exc}")
        return
    if path is not None:
        ctx.extra["kept_answer"] = path
        ctx.kept.agent = True
        ctx.keep([owner_text.ANSWER_KEPT])


def _settled(ctx: HookContext) -> None:
    """The answers are in the log: nothing is kept for them any more."""
    path = ctx.extra.pop("kept_answer", None)
    if path is not None:
        path.unlink(missing_ok=True)
        ctx.keep([])


KEPT_TRIES = 3      # then a kept answer is logged with no other step: it never waits for ever
KEPT_S = 30.0       # the hook that finishes kept answers has its own work to do after them


def finish_kept(ctx: HookContext) -> list[str]:
    """Finish the answers a cut question-answer hook left (``_keep``), in any session and work
    copy. Only the prompt and question-answer hooks call it: what is logged is the owner's
    word (SR-537). Returns the lines for this session's agent; another's wait for its next
    message (``agent_notes.json``). One that fails stays kept for the next hook."""
    from iaso import hostrecord, ownerstore
    from iaso.hosts.claude_code.stop import queue_notes
    from iaso.paths import holds_records

    said: list[str] = []
    before = list(ctx.kept.lines)
    for path in ownerstore.kept_answers(ctx.root):
        if not time_left_s(ctx):
            break
        try:
            given = ownerstore.given_at(path)
            taken = ownerstore.take_answer(path)
            if taken is None:
                continue
            path, tries = taken
            held = json.loads(path.read_text(encoding="utf-8"))
            root, entries = Path(held["root"]), held["entries"]
            # its own limit and lines: a cut here is told as this hook's, the answer kept again
            own = HookContext(ctx.name, {"tool_input": {"questions": held["questions"]}},
                              root if holds_records(root) else ctx.root, held["session"],
                              ctx.deadline, extra={"kept_answer": path})
            answers = "; ".join(f'"{e["answer"]}" to "{e["question"]}"' for e in entries)
        except OSError:
            continue        # gone or busy: the next hook looks again
        except (ValueError, KeyError, TypeError, AttributeError) as exc:
            log_error(ctx.root, ctx.name, f"a kept answer file cannot be read: {path.name}: "
                                          f"{exc!r}; it is set aside")
            ownerstore.set_aside(path)
            continue
        ctx.keep([*before, owner_text.ANSWER_KEPT])
        limit = min(KEPT_S, time_left_s(ctx)) if tries < KEPT_TRIES - 1 else 0.0
        try:
            with hostrecord.heard(held.get("event")):
                lines = _process(own, entries, limit, given)
        except Exception:  # noqa: BLE001 - it stays kept, and this hook's own work goes on
            import traceback

            log_error(ctx.root, ctx.name, "a kept answer could not be finished; it stays kept\n"
                      + traceback.format_exc())
            continue
        lines = [owner_text.KEPT_LOGGED.format(answers=answers), *lines]
        if own.session_id == ctx.session_id:
            said += lines
        else:
            queue_notes(own, lines)
    ctx.keep(before)
    ctx.mark("kept answers")
    return said


def finish_picks(ctx: HookContext, core: Any) -> list[str]:
    """SR-259: apply the version picks a cut hook logged and never applied. Only the prompt
    hook calls it (SR-537); without time left the next one does."""
    from iaso import timebox
    from iaso.awareness.answer import ASKED_FILE, apply_logged

    def finish() -> list[str]:
        return apply_logged(core, _pending_files(core, ctx.session_id, ASKED_FILE))

    try:
        with timebox.until(time_left_s(ctx)):
            return _step(ctx, [], "logged picks", finish, [])
    except Exception:  # noqa: BLE001 - the hook's own work goes on; the next one tries again
        import traceback

        log_error(ctx.root, ctx.name, "a logged version pick could not be applied\n"
                  + traceback.format_exc())
        return []


def _process(ctx: HookContext, entries: list[dict], limit_s: float,
             given: float | None = None) -> list[str]:
    """Log the answers not logged yet and do what they settle, in ``limit_s``. ``given``: when
    the owner gave a kept answer. It is logged at that time, so it never reads as newer than
    what they said after it; one the host gave no call id is known by its words since then.
    Returns the lines for the agent."""
    from iaso import timebox

    # one limit for the whole run: no step starts once it has passed, and no git call made
    # under it outlasts it (``timebox.cap``)
    with timebox.until(limit_s):
        skipped: list[str] = []
        lines: list[str] = []
        if entries:
            from iaso.api import open_core

            since = "" if given is None else time.strftime("%Y-%m-%dT%H:%M:%SZ",
                                                           time.gmtime(given))
            prior = open_core(ctx.root).events_of(("question-answer",)) \
                if since or any(entry["delivery"] for entry in entries) else ()

            def is_logged(entry: dict) -> bool:
                if entry["delivery"]:
                    return any(e.payload.get("delivery") == entry["delivery"] for e in prior)
                return bool(since) and any(e.at >= since and all(
                    e.payload.get(k) == entry[k] for k in ("session", "question", "answer"))
                    for e in prior)

            entries = [entry for entry in entries if not is_logged(entry)]
            ctx.mark("already logged")
        if not entries:
            _settled(ctx)
        matched = _log_answers(ctx, entries, skipped, lines, given) if entries else []
        _step(ctx, skipped, "close-shared", lambda: _close_shared(ctx, matched))
        if skipped:
            lines.append(owner_text.STEPS_SKIPPED.format(steps=", ".join(skipped)))
            log_error(ctx.root, ctx.name, "no time left under the hard limit; steps not "
                                          "started: " + ", ".join(skipped))
    return lines


def _close_shared(ctx: HookContext, keys: list[str]) -> None:
    """SR-540: an answer given here closes the question in the shared store, for every session."""
    from iaso import questions
    from iaso.paths import IasoPaths

    for key in keys if IasoPaths(Path(ctx.root)).question_store() else ():
        questions.answer(ctx.root, key)


HARD_RESERVE_S = 10.0  # kept under the watchdog's hard limit: the log write and the judge job


def time_left_s(ctx: HookContext) -> float:
    """What is left under the watchdog's hard limit, less ``HARD_RESERVE_S`` (a hard limit set
    under twice the reserve keeps half of itself). The soft budget does not count: an answer's
    matching is worth more than the budget of an edit hook."""
    hard = hard_limit_s(ctx.root)
    return max(hard - ctx.deadline.elapsed_s() - min(HARD_RESERVE_S, hard / 2), 0.0)


def _step(ctx: HookContext, skipped: list[str], name: str, run: Callable[[], Any],
          default: Any = None) -> Any:
    """Run one step that can wait, in this thread, when time is left under the limit; else
    name it in ``skipped`` and return ``default``. A step is never cut part-way: one that
    rewrites a pending question file either finishes or does not start. Its duration goes to
    the hook's timing profile."""
    from iaso import timebox

    if not timebox.left():
        skipped.append(name)
        return default
    try:
        return run()
    except subprocess.TimeoutExpired:
        skipped.append(name)
        return default
    finally:
        ctx.mark(name)


UNREAD_LIMIT = 2   # DEC-661: unread replies to one question before the agent says so plainly


def _unread(ctx: HookContext, entry: dict, lines: list[str], *, read: bool) -> None:
    """A reply the reader did not read: no answer, the question stays open. The count of such
    replies to one question is kept in the session folder (DEC-661); a read reply resets it."""
    import hashlib

    from iaso.understand import files

    path = files.session_dir(ctx.root, ctx.session_id) / "unread_replies.json"
    counts = files.read_json(path)
    counts = counts if isinstance(counts, dict) else {}
    key = hashlib.sha256(entry["question"].encode("utf-8")).hexdigest()[:16]
    n = 0 if read else int(counts.get(key) or 0) + 1
    if n:
        counts[key] = n
    else:
        counts.pop(key, None)
    try:
        files.write_json_atomic(path, counts)
    except OSError:
        pass
    if read:
        return
    if _short_question(entry["options"]) and (picked := _typed(entry)[0]):
        entry["option"] = picked    # SR-614: a pick stands without its note being read
        return
    entry["non_answer"] = True
    text = owner_text.REPLY_NOT_READ_AGAIN if n >= UNREAD_LIMIT else owner_text.REPLY_NOT_READ
    lines.append(text.format(question=entry["question"], said=entry["answer"]))


def _confirm_question(reply: Mapping[str, Any]) -> dict[str, Any]:
    """SR-468 EX-6: the one question that shows how the logged ``reply`` was read. Its wording
    comes from that entry alone, so the log says what a yes to it answers."""
    def flat(text: Any) -> str:
        return " ".join(str(text or "").split())

    reading = reply["reading"].get("option") or reply["reading"].get("text")
    return {"question": owner_text.CONFIRM_QUESTION.format(
                said=flat(reply["answer"]), reading=flat(reading),
                question=flat(str(reply["question"]).split("\n\n")[0])),
            "header": owner_text.CONFIRM_HEADER, "multiSelect": False, "options": [
                {"label": owner_text.CONFIRM_YES, "description": owner_text.CONFIRM_YES_MEANS},
                {"label": owner_text.CONFIRM_NO, "description": owner_text.CONFIRM_NO_MEANS}]}


# From here up a reply that decides its point counts, as the words the owner typed. The reader tells
# a decision from a question back or a doubt very well, and is never as sure as
# ``read.apply``'s threshold, which is for a message about many things: on 29 real decisions
# it said 0.5 to 0.85, and the threshold threw away 28 of them (2 January 2027).
DECIDED = 0.5


def _decides(e: Mapping[str, Any], reply: str) -> bool:
    """The reader found a decision in ``reply``: not open, not a question back with no pick, not
    left to the agent, and its evidence occurs there (as ``read.apply`` checks)."""
    from iaso.understand import read

    return (e.get("answer") not in (None, "open") and not e.get("delegated")
            and not (e.get("asks_back") and not e.get("option"))
            and read.evidence_in(str(e.get("evidence") or ""), reply))


def _unsure(entry: dict, mine: list[dict]) -> dict[str, str] | None:
    """The answer the reader found in a reply without being sure enough, or None."""
    labels = [o.get("label") for o in entry["options"]]
    for e in mine:
        if not _decides(e, entry["answer"]):
            continue
        if e.get("option") in labels:
            return {"option": e["option"]}
        if e.get("change"):
            return {"text": str(e["change"])}
    return None


def _as_meant(entry: dict, reply: Mapping[str, Any]) -> None:
    """The owner confirmed how ``reply`` was read: ``entry`` answers the question it replied to,
    the option read with their words as its note, or their words with the reading beside them."""
    reading, note = reply["reading"], entry.pop("note", None)
    option = reading.get("option")
    said = "\n".join(filter(None, (reply["answer"] if option else "", note)))
    entry.update(question=reply["question"], point=reply["question"], options=reply["options"],
                 host_question_id=reply.get("host_question_id"),
                 answer=option or reply["answer"], **({"note": said} if said else {}),
                 **({"reading": reading["text"]} if reading.get("text") else {}))


def _confirmed(core: Any, entries: list[dict], lines: list[str], done: set[int]
               ) -> dict[int, Mapping[str, Any]]:
    """Settle each entry that picked an option of ``_confirm_question``. Returns the reply each
    one is about, by the entry's ``id``: one answered in other words is read first."""
    from iaso.understand import judge

    question_key = judge.question_key
    given = [e for e in core.events_of(("question-answer",))
             if not e.payload.get("non_answer") or isinstance(e.payload.get("reading"), dict)]
    asked = {question_key(_confirm_question(e.payload)["question"]): e
             for e in given if e.payload.get("non_answer")}

    def settled(reply: Any) -> bool:
        """The owner answered the first question since, here or by another route: that stands."""
        first = question_key(reply.payload["question"])
        covers = next((w.get("covers") or () for w in judge.reworded(
            core.root, reply.payload["session"]) if w.get("key") == first), ())
        return any(question_key(e.payload["question"]) == first
                   for e in given[given.index(reply) + 1:]) \
            or not judge._closures(core)[0].isdisjoint({first, *covers})

    about: dict[int, Mapping[str, Any]] = {}
    for entry in entries:
        reply = asked.get(question_key(entry["question"]))
        if reply is None:
            continue
        about[id(entry)] = reply.payload
        entry["confirms"] = {"reply": reply.digest, "question": entry["question"],
                             "answer": entry["answer"]}
        if settled(reply):
            entry["non_answer"] = True
            lines.append(owner_text.CONFIRM_LATE.format(question=reply.payload["question"]))
            done.add(id(entry))
        elif entry["answer"] == owner_text.CONFIRM_YES:
            _as_meant(entry, reply.payload)
            done.add(id(entry))
        elif entry["answer"] == owner_text.CONFIRM_NO:
            _no_answer(entry, reply.payload, lines)
            done.add(id(entry))
    return about


def _ask_meant(core: Any, entry: dict, reply: str, lines: list[str]) -> None:
    """Have the owner confirm an unsure reading; where they are not asked, the agent decides from
    their words, and iaso still counts the reading as nobody's answer."""
    from iaso import levels

    at = levels.level("ask.judge", core.root)
    if at == levels.BLOCK:
        lines.append(owner_text.CONFIRM_ASK.format(
            question=entry["question"], said=reply,
            ask=json.dumps(_confirm_question(entry), ensure_ascii=False)))
        return
    levels.count_once("ask.judge", f"how a reply was meant: {entry['question']}", core.root,
                      f"reply {entry['question']}")
    if at == levels.WARN:
        reading = entry["reading"].get("option") or entry["reading"].get("text")
        lines.append(owner_text.CONFIRM_DECIDE.format(question=entry["question"], said=reply,
                                                      reading=reading))


def _no_answer(entry: dict, reply: Mapping[str, Any], lines: list[str]) -> None:
    """Nothing is taken from ``entry``: the question ``reply`` was given to is asked again."""
    entry["non_answer"] = True
    lines.append(owner_text.NOT_AN_ANSWER.format(question=reply["question"],
                                                 said=reply["answer"]))


def _read_replies(core: Any, ctx: HookContext, entries: list[dict], lines: list[str],
                  done: set[int], about: Mapping[int, Mapping[str, Any]]) -> None:
    """SR-468 (DEC-644): each reply in the owner's own words to a question that offered options
    is read by the independent reader, by meaning. One that asks back, asks for a change to the
    question, or picks nothing is no answer (``entry['non_answer']``); one the reader cannot
    be reached for stays open too, nothing taken by word rules (SR-214 EX-14). One that decides
    the point counts, as an offered option or not (``DECIDED``). It runs in the hook, the one
    model call a hook makes (DEC-660, an exception to SR-378). Appends the hook lines telling the
    agent to answer, then ask the same question again (DEC-645) to ``lines``; ``done`` holds the
    ``id`` of each entry handled, so the caller can flag the rest as unread when this is cut
    short. An answer found without being sure enough is shown to the owner to confirm, once
    (EX-6): ``about`` holds the reply each answer to such a question is about."""
    from iaso import timebox
    from iaso.contracts import Choice
    from iaso.understand import agents, dispatch, files, read
    from iaso.understand.threshold import reader_threshold

    for entry in entries:
        if not _free_text(entry) or id(entry) in done:
            continue
        if not timebox.left():      # no time for one more reader call: the rest are unread
            break
        labels = [str(o.get("label")) for o in entry["options"] if o.get("label")]
        best = next((label for label in labels if "(recommended)" in label.lower()), "")
        is_short, reply = _short_question(entry["options"]), entry["answer"]
        if is_short:
            labels, reply = [*labels, owner_text.SHORT_OWN], _typed(entry)[1]
        item = {"id": "reply", "question": entry["question"], "kind": "judge",
                "text": entry["question"], "resolutions": labels, "record": "", "hash": "",
                "choices": [files.choice_to_json(Choice(label, "change", label))
                            for label in labels],
                **({"recommended": best} if best and not is_short else {})}
        job = files.make_job("read", ctx.session_id, read.SCHEMA_ID, {
            "message": {"digest": "", "text": reply}, "shown": [],
            "questions": [item]}, created=read._utc_now())
        try:
            dispatcher = dispatch.configured(core)
            missing = dispatcher.available()   # None when the reader is ready, else why not
            if missing is not None:
                raise RuntimeError(missing)
            said = dispatcher.run(job, system=agents.load("read"), schema=read.schema,
                                  user=json.dumps(job.inputs, ensure_ascii=False, indent=1),
                                  on_step=lambda text: None)
            read_ok = True
        except Exception:  # noqa: BLE001 - a reader that cannot be reached leaves the question open
            said, read_ok = {}, False
        mine = [e for e in said.get("entries") or () if isinstance(e, dict)
                and e.get("id") == "reply"]
        threshold = bar = reader_threshold(core)
        # loose words are no yes to what iaso itself asks (a proof, a waiver, a version), nor to
        # "is that what you meant?"
        if is_short:    # SR-614: a typed version is used as it stands, however sure the reader is
            bar = 0.0
        elif id(entry) not in about and not _left_open(core, ctx.session_id, entry):
            bar = min(DECIDED, threshold)
        found = next((e for e in mine if _decides(e, reply)
                      and read._confidence(e.get("confidence")) >= bar), None)
        answered = read_ok and (_read_short(entry, found) if is_short else found is not None)
        if not read_ok:
            _unread(ctx, entry, lines, read=False)
        else:
            _unread(ctx, entry, lines, read=True)    # it was read: the count starts again
            first = about.get(id(entry))
            option = found.get("option") if answered and found else None
            if first is not None and answered and option != owner_text.CONFIRM_NO:
                if option != owner_text.CONFIRM_YES:    # what they meant, in new words
                    first = {**first, "answer": reply, "reading": {}}
                else:
                    entry["note"] = "\n".join(filter(None, (reply, entry.get("note"))))
                _as_meant(entry, first)
            elif first is None and not is_short and any(
                    e.get("delegated") and (e.get("option") or "") == best
                    and read._confidence(e.get("confidence")) >= threshold
                    and read.evidence_in(str(e.get("evidence") or ""), reply) for e in mine):
                entry.update(non_answer=True, left=best)    # "your call": no pick of the owner's
            elif first is not None or not answered:
                unsure = None if first is not None else _unsure(entry, mine)
                if unsure is None:
                    _no_answer(entry, first or entry, lines)
                else:
                    entry.update(non_answer=True, reading=unsure)
                    _ask_meant(core, entry, reply, lines)
        done.add(id(entry))


def _left_to_iaso(core: Any, ctx: HookContext, entries: list[dict]) -> list[str]:
    """The owner left the judge's question to iaso ("your call"): it closes as withdrawn with
    the recommended option as iaso's choice, as for a typed message (``read._left_to_iaso``).
    With nothing recommended it stays open. Returns the keys closed."""
    from iaso.understand import judge

    closed: list[str] = []
    waiting = judge.unanswered_siblings(core, ctx.session_id)
    for entry in entries:
        found = dict(entry)
        if not _match(core, ctx, [found]):
            continue
        entry["taken"] = bool(entry["left"])
        if not entry["left"]:
            continue
        keys = found["asked"].get("keys") or [found["asked"]["key"]]
        # a withdrawal is read in its own checkout alone: also where the question was raised
        there = {str(o.root): o for o, q, _ in waiting if q.get("key") in keys}
        for where in [core, *there.values()]:
            where.log_append_many("events", [("question-withdrawn", {
                "session": ctx.session_id, "key": key, "reason": judge.LEFT,
                "source": entry["delivery"], "option": judge._MARKER.sub("", entry["left"]).strip(),
                "said": entry["answer"],
                "kept": {**found["asked"], "question": entry["question"]}}) for key in keys])
        closed += keys
    return closed


def _left_open(core: Any, session: str, entry: dict) -> str:
    """Why "your call" cannot settle a question iaso filed that is not the judge's (a proof, two
    versions, a waiver, a larger model); "" for a question of the agent's own."""
    from iaso import debug
    from iaso.awareness import edit_conflict
    from iaso.awareness.answer import ASKED_FILE
    from iaso.boundary import no_judge, one_question
    from iaso.capture import proof
    from iaso.mergedriver import conflicts
    from iaso.understand import files, judge
    from iaso.verify.policy import WAIVE, WAIVER_QUESTIONS_FILE

    key, labels = judge.question_key(entry["question"]), [o.get("label") for o in entry["options"]]

    def filed(*names: str) -> bool:
        return any(isinstance(q, dict) and key in (q.get("key"), q.get("words"))
                   for name in names for _, path in _pending_files(core, session, name)
                   for q in (files.read_json(path) or ()))

    if proof.YES in labels or filed(proof.QUESTIONS_FILE):
        return owner_text.SEEN_WORKING
    if WAIVE in labels or one_question.asked(entry) or no_judge.asked(entry) \
            or filed(WAIVER_QUESTIONS_FILE):
        return owner_text.LET_THROUGH
    if filed(conflicts.QUESTIONS_FILE, ASKED_FILE) or any(
            row.get("question") == entry["question"]
            for row in edit_conflict.questions(Path(core.root), session)):
        return owner_text.WHICH_HOLDS
    if any(key == judge.question_key(str((case.get("question") or {}).get("question") or ""))
           for case in debug.open_cases(core.root)):
        return owner_text.LARGER_MODEL
    return ""


def _log_answers(ctx: HookContext, entries: list[dict], skipped: list[str],
                 lines: list[str], given: float | None = None) -> list[str]:
    """Case hook-question-answer-e98405d1: the owner's answers are logged whatever time is
    left. Before the log write, the matching and the three steps that rewrite pending question
    files each start only with time left (an answer logged unmatched leaves its question open,
    to be asked again). After it, the proof outcomes and the judge job are written at once
    (two small writes, what the reserve is for); the gate and the staging in each checkout
    each start only with time left. Returns the keys of the judge questions the answers were
    matched to."""
    from iaso.api import open_core
    from iaso.boundary import no_judge, one_question
    from iaso.mergedriver.conflicts import stage_choice
    from iaso.understand import files, judge, profile

    core = open_core(ctx.root)
    key_of = judge.question_key
    ctx.mark("open")
    done: set[int] = set()
    assigned = [entry for entry in entries if not entry.get("unassigned")]
    about = _confirmed(core, assigned, lines, done)
    done |= {id(e) for e in assigned if profile.names_one(e)}     # an exact name needs no reader
    _step(ctx, skipped, "read", lambda: _read_replies(core, ctx, assigned, lines, done, about))
    for entry in assigned:       # the read was skipped or cut short: unread is no answer
        if _free_text(entry) and id(entry) not in done:
            _unread(ctx, entry, lines, read=False)
    # a reply that is no answer is logged as the owner's words, flagged ``non_answer``, and
    # closes nothing: every reader of question-answer entries skips the flag (SR-468)
    live = [e for e in assigned if not e.get("non_answer")]
    lines += [owner_text.NOTE_ADDED.format(**{k: e[k] for k in ("answer", "question", "note")})
              for e in live if e.get("note")]
    left = [e for e in assigned if "left" in e]
    closed = _step(ctx, skipped, "left to iaso", lambda: _left_to_iaso(core, ctx, left), []) \
        if left else []
    judges = [e for e in left if "taken" in e]
    taken = [e for e in left if e.pop("taken", False)]
    if taken:
        from iaso.understand.cmd_clarify import left_lines

        lines += left_lines([(e["question"], judge._MARKER.sub("", e["left"]).strip())
                             for e in taken])
    for entry in left:
        if any(entry is e for e in taken):
            continue
        said = {"question": entry["question"], "said": entry["answer"]}
        if any(entry is e for e in judges):
            _no_answer(entry, entry, lines)
        elif why := _left_open(core, ctx.session_id, entry):
            lines.append(owner_text.LEFT_NEEDS_THEM.format(why=why, **said))
        else:
            best = judge._MARKER.sub("", entry["left"]).strip()
            lines.append(owner_text.LEFT_TO_AGENT.format(
                best=owner_text.LEFT_BEST.format(option=best) if best else "", **said))
    matched = _step(ctx, skipped, "match", lambda: _match(core, ctx, live, lines), [])
    _step(ctx, skipped, "conflicts",
          lambda: _apply_conflicts(core, ctx.session_id, live, key_of, lines,
                                   (ctx.data.get("tool_input") or {}).get("questions") or []))
    closing: list[tuple[Path, list]] = []   # what the proof answers close, once logged
    explained: list[dict] = []    # proof answers _tag_proofs already said were not counted
    elsewhere = _step(ctx, skipped, "proofs",
                      lambda: _tag_proofs(core, ctx.session_id, live, key_of, closing,
                                          lines, explained), [])
    _step(ctx, skipped, "profile", lambda: profile.answered(core, ctx.session_id, live, lines))
    _step(ctx, skipped, "waivers", lambda: _tag_waivers(core, ctx.session_id, live, key_of))
    _say_uncounted([e for e in live if not any(e is x for x in explained)], lines)
    _step(ctx, skipped, "picked", lambda: _note_picks(core, ctx.session_id, live))
    logged = core.log_append_many("events", [("question-answer", e) for e in entries],
                                  at=given)
    for path, still_asked in closing:
        files.write_json_atomic(path, still_asked)
    _settled(ctx)
    # SR-259: after the log write, so the decision's approval cites the logged answer
    digest_of = {id(e): x.digest for x, e in zip(logged, entries, strict=True)}
    _step(ctx, skipped, "early", lambda: lines.extend(_early_answers(
        core, ctx.session_id, live, [digest_of.get(id(e), "") for e in live])))
    approved = _step(ctx, skipped, "approve-all", lambda: one_question.approve(
        core, _pending_files(core, ctx.session_id, one_question.ASKED_FILE), live,
        [digest_of.get(id(e), "") for e in live], lines), []) \
        if any(map(one_question.asked, live)) else []
    approved += _step(ctx, skipped, "approve-texts", lambda: no_judge.approve(     # SR-743
        core, _pending_files(core, ctx.session_id, one_question.ASKED_FILE), live,
        [digest_of.get(id(e), "") for e in live], lines), []) \
        if any(map(no_judge.asked, live)) else []
    # after the answers are logged: a store it cannot read never costs an answer its entry
    _step(ctx, skipped, "replaced",
          lambda: _say_replaced(core, live, set(matched or ()), key_of, lines))
    _step(ctx, skipped, "unmatched",
          lambda: _say_unmatched(core, live, ctx.extra.get("waiting") or (), lines))
    _step(ctx, skipped, "untied", lambda: _say_untied(
        core, ctx.session_id, live, [digest_of.get(id(e), "") for e in live], lines))
    from iaso.awareness import edit_conflict

    edit_conflict.apply_answers(core, ctx.session_id, live)
    others = [*_share_proofs(core, live, elsewhere, lines), *approved]
    judge.rejudge(core, ctx.session_id, [
        entry for entry, e in zip(logged, entries, strict=False) if any(e is x for x in live)])
    try:    # SR-514: an answered model chooser queues its case to run again on the pick
        from iaso.understand import selfdebug

        selfdebug.resume_picked(core, ctx.session_id)
    except Exception:  # noqa: BLE001 - the answer is logged; the next prompt tries again
        pass
    ctx.mark("log")

    def stage_in(where: Any) -> None:
        try:
            stage_choice(where)
        except Exception:  # noqa: BLE001 - the answer is logged; another checkout never fails it
            pass

    for where in others:
        _step(ctx, skipped, "stage-elsewhere", lambda where=where: stage_in(where))
    _step(ctx, skipped, "stage", lambda: stage_choice(core))
    return [*matched, *closed]


EARLIER_APPLIED = ("iaso: the owner's answer \"{answer}\" to an earlier version was applied to "
                   "the question asked now: \"{new}\". Tell the owner, so they can object if "
                   "it does not fit.")


def _match(core: Any, ctx: HookContext, entries: list[dict],
           lines: list[str] | None = None) -> list[str]:
    """Tag each entry that answers a judge question (``asked``) or asks for its study first.
    Returns the keys of the questions matched."""
    from iaso.present import owner_text
    from iaso.understand import judge

    matched: list[str] = []
    own = list(judge.unanswered(core, ctx.session_id))
    # then any other session's: the owner's answer here settles a question the CLI or an
    # ended session filed (a merge held on it otherwise never clears)
    left = own + [q for q in judge.unanswered_anywhere(core)
                  if q.get("key") not in {o.get("key") for o in own}]
    key_of = judge.question_key
    # SR-609 EX-2: a wording the judge has not found to ask the same thing answers nothing it
    # covers; the owner's answer to it binds once the check passes (``judge.bind_checked``)
    worded = {w.get("key"): w for w in judge.reworded(core.root, ctx.session_id)
              if not w.get("unchecked")}
    # a question a worktree's judge raised (and the agent's wording of it, made there) is
    # answered by the owner's answer given where the hook root is another checkout
    here = {q.get("key") for q in left}
    for _, q, ours in judge.unanswered_siblings(core, ctx.session_id):
        if "reworded" in q:
            worded.setdefault(q["reworded"].get("key"), q["reworded"])
        elif q.get("key") not in here:
            here.add(q.get("key"))
            left.append(q)
            if ours:
                own.append(q)
    for entry in entries:
        key = key_of(entry["question"])
        covers = (worded.get(key) or {}).get("covers") or ()
        found = next((q for q in left if q.get("key") == entry.get("host_question_id")), None)
        if found is None:
            # one identity pointed to from several sessions is one candidate
            candidates = list({str(q.get("key")): q for q in left
                               if key in (q.get("key"), *(q.get("earlier") or ()))
                               or key in (key_of(str(q.get(k) or ""))
                                          for k in ("question", "bare"))}.values())
            if len(candidates) == 1:
                found = candidates[0]
            elif covers:     # SR-362: the agent's wording
                found = next((q for q in left if q.get("key") in covers), None)
            if found is None and not candidates:
                # its work copy went, and its session's file with it: the shared store has it
                stored = [q for q in judge.stored_open(core) if q.get("key") in covers or key in (
                    q.get("key"), key_of(str(q.get("question") or "")),
                    key_of(str(q.get("bare") or "")))]
                if covers or len(stored) == 1:
                    left += stored
                    found = next(iter(stored), None)
        if found is not None and entry["answer"] == owner_text.STUDY_FIRST:
            from iaso import study

            left.remove(found)       # SR-336 EX-2: no answer; the question waits for the study
            matched.append(str(found.get("key")))
            served = study.serving(ctx.root, str(found.get("key")))
            if served is not None:
                study.study_first(ctx.root, ctx.session_id, served["slug"])
                entry["study"] = served["slug"]
        elif found is not None:
            if lines is not None and key != found.get("key") \
                    and key in (found.get("earlier") or ()):   # SR-362: said, never silent
                lines.append(EARLIER_APPLIED.format(
                    answer=" ".join(str(entry["answer"]).split())[:120],
                    new=" ".join(str(found.get("question") or found["key"]).split())[:200]))
            # SR-362 EX-1: an answer to the agent's wording answers every question it covers
            merged = [found, *(q for q in left if q is not found and q.get("key") in covers)]
            if str(found.get("job") or "").startswith("reply:"):
                # a copy the reply reader filed: the answer also closes the real question it
                # duplicates, the one the merge check reads (maybe in a work copy)
                fk, fids = str(found.get("key")), judge._ids_of(found)
                ftopic = key_of(found.get("principle") or "")
                merged += [q for q in left if q is not found and q not in merged
                           and not str(q.get("job") or "").startswith("reply:")
                           and judge.is_twin(fk, fids, ftopic, q)]
            for q in merged:
                left.remove(q)
                matched.append(str(q.get("key")))
            # SR-361 EX-3: the answer to a principle reaches the records of all its questions
            group = [*merged, *(q for q in left if found.get("principle")
                                and q.get("principle") == found.get("principle"))]
            entry["question_id"] = str(found.get("key"))
            entry["purpose"] = "intent"
            entry["request"] = found.get("request") or entry.get("request")
            entry["point"] = found.get("principle") or found.get("question")
            entry["asked"] = {"job": found.get("job"), "key": found.get("key"),
                              "principle": found.get("principle") or "",
                              "scope": found.get("scope", "targeted"),
                              "records": _carried(core, list({
                                  (r.get("id"), r.get("hash")): r for q in group
                                  for r in judge.question_targets(q)
                              }.values()))}
            if covers or len(merged) > 1:
                # every key it covers, whichever checkout's session filed it (report-307d2564)
                entry["asked"]["keys"] = list(dict.fromkeys(
                    [*(q.get("key") for q in merged), *map(str, covers)]))
            if _free_text(entry):
                # SR-212: the owner's own words close the question and go to the judge with it;
                # its copies on the same topic still open here close with it
                entry["free_text"] = True
                about = judge._topics_of(entry["asked"])
                copies = [q.get("key") for q in left if about & judge._topics_of(q)]
                if copies:
                    entry["asked"]["keys"] = list(dict.fromkeys(
                        [*entry["asked"].get("keys", [found.get("key")]), *copies]))
        elif covers and entry["answer"] != owner_text.STUDY_FIRST:
            # none of the questions covered is open in this checkout (another checkout's):
            # no record goes back to the judge here; each key takes the answer
            entry["asked"] = {"job": None, "key": str(covers[0]), "principle": "",
                              "records": [], "keys": list(map(str, covers))}
            if _free_text(entry):
                entry["free_text"] = True
    ctx.extra["waiting"] = [
        next((w for w in worded.values() if q.get("key") in (w.get("covers") or ())), q)
        for q in own if any(q is x for x in left)]
    return matched


def _carried(core: Any, records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """SR-216 EX-9: a record superseded while its question was open takes the answer through
    its replacement (at the replacement's current hash), so the old question is closed by it
    and never asked again; any other record keeps the version asked."""
    index = core.index()
    successors: dict[str, set[str]] = {}
    for record in index.values():
        for link in record.links:
            if link.kind == "supersedes" and link.target.record:
                successors.setdefault(link.target.record, set()).add(record.id)
    out: dict[tuple[str, Any], dict[str, Any]] = {}
    for r in records:
        rid, seen = str(r.get("id")), set()
        item = r
        while rid in index and rid not in seen:
            seen.add(rid)
            newer = successors.get(rid, set())
            if len(newer) != 1:
                break
            later = next(iter(newer))
            rid, item = later, {**r, "id": later, "hash": index[later].hash}
        out.setdefault((rid, item.get("hash")), item)
    return list(out.values())


def _free_text(entry: dict[str, Any]) -> bool:
    """Options were shown and the answer is none of their labels (a multi-select answer joins
    labels): the owner's own words. They close the question and its copies open now
    (report-307d2564), and go to the judge with the record (SR-212)."""
    labels = [str(o.get("label")) for o in entry.get("options") or () if o.get("label")]
    if not labels:
        return False
    rest = str(entry["answer"])
    for label in sorted(labels, key=len, reverse=True):
        rest = rest.replace(label, "")
    return rest.strip(" ,;\n") != ""


def _share_proofs(core, entries: list[dict], elsewhere: list[tuple[Any, dict]],
                  lines: list[str]) -> list[Any]:
    """DEC-116, DEC-257: the owner's yes to a proof is an outcome, committed so it follows the
    record through a merge and a renumber; the answer entry itself (their words) stays local.
    A yes to a question filed in another checkout also goes in that checkout's log, where the
    branch delivering the record carries it; one it can't be written in is named in ``lines``.
    Returns those other checkouts, once each: their logs are staged by the caller, a step that
    can wait."""
    from iaso.capture import proof

    def share(where, entry: dict) -> None:
        tag = entry.get("proof")
        if isinstance(tag, dict) and tag.get("kind") in proof.AGREE:   # SR-341
            if entry.get("answer") == proof.AGREE[tag["kind"]]:
                proof.apply_agreed(where, tag)
        elif isinstance(tag, dict) and entry.get("answer") == proof.YES:
            where.log_append("events", "proof-confirmed", {
                "record": tag.get("record"), "hash": tag.get("hash"),
                "evidence_at": tag.get("evidence_at"), "answer": proof.YES})

    other = {id(entry) for _, entry in elsewhere}
    for entry in entries:
        if id(entry) not in other:       # recorded once, in the checkout that filed the question
            share(core, entry)
    others: list[Any] = []
    for where, entry in elsewhere:
        try:
            share(where, entry)
        except Exception as exc:  # noqa: BLE001 - the answer is logged; it never fails for this
            lines.append(owner_text.PROOF_NOT_SHARED.format(
                question=entry["question"], folder=where.root, why=exc))
            continue
        if not any(where is seen for seen in others):
            others.append(where)
    return others


def _proof_files(core, session: str) -> list[tuple[Path, Path]]:
    """``(root, file)`` of every pending proof question file: the session's own first, then the
    other session folders of this checkout (the CLI's), then those of every other checkout of
    the repository on this machine, where ``iaso proof --ask`` in a worktree files them."""
    from iaso.capture import proof

    return _pending_files(core, session, proof.QUESTIONS_FILE)


def _pending_files(core, session: str, name: str) -> list[tuple[Path, Path]]:
    from iaso import log
    from iaso.understand import files

    own = files.session_dir(Path(core.root), session) / name
    found = [(Path(core.root), own)] if own.exists() else []
    for root in (Path(core.root), *log.sibling_roots(core.paths)):
        found += [(root, path) for path in sorted((state_dir(root) / "session").glob(
            f"*/{name}")) if path != own]
    return found


def _tag_waivers(core, session: str, entries: list[dict], key_of) -> None:
    """SR-254 EX-11: an answer to a pending run-or-waive question (``iaso tests ask-waiver``)
    leaves its file; a WAIVE answer is the owner's ``waiver`` of the digest it was asked on,
    logged in the checkout that filed it, where that merge is checked."""
    from iaso.api import open_core
    from iaso.awareness.answer import _shown, _shown_as
    from iaso.understand import files
    from iaso.verify.policy import (
        WAIVE,
        WAIVER_OPTIONS,
        WAIVER_QUESTIONS_FILE,
        waiver_question,
    )

    for root, path in _pending_files(core, session, WAIVER_QUESTIONS_FILE):
        asked = files.read_json(path)
        asked = [q for q in asked if isinstance(q, dict)] if isinstance(asked, list) else []
        hits = [(e, q) for e in entries if "waiver" not in e for q in asked
                if q.get("key") == key_of(e["question"])]
        if not hits:
            continue
        try:
            where = core if root == Path(core.root) else open_core(root)
        except Exception:  # noqa: BLE001 - a broken checkout never loses the owner's answer
            continue
        for entry, found in hits:
            also = [d for d in found.get("also") or () if isinstance(d, str)]
            if entry.get("preview") or not _shown_as(entry["options"], _shown(WAIVER_OPTIONS)) \
                    or entry["question"] != waiver_question(where, found.get("diff_digest"), also):
                continue    # not iaso's question about that change: ``_say_uncounted``
            if found in asked:
                asked.remove(found)
            if entry["answer"] == WAIVE:
                entry["waiver"] = found.get("diff_digest")
                where.log_append("events", "waiver", {
                    "diff_digest": found.get("diff_digest"), "by": "owner",
                    **({"also": also} if also else {}),
                    "via": "question-tool", "reason": "the owner waived it through the "
                    "question tool"})
        files.write_json_atomic(path, asked)


YES_NOT_COUNTED = ("iaso: the owner's \"{yes}\" to \"{question}\" is not counted as a proof "
                   "answer: that is not a proof question iaso filed for evidence that stands "
                   "now. Tell the owner it was not counted, then ask iaso's own question: run "
                   "iaso proof SR-### --ask for the requirement and put its JSON to the "
                   "question tool, wording unchanged")
WAIVE_NOT_COUNTED = ("iaso: the owner's \"{waive}\" to \"{question}\" is not counted as a "
                     "waiver: that is not the run-or-waive question iaso filed. Tell the owner "
                     "it was not counted, then ask iaso's own question: run iaso tests "
                     "ask-waiver and put its JSON to the question tool, wording unchanged")


def _say_uncounted(entries: list[dict], lines: list[str]) -> None:
    """report-ab5528c0: a yes to a proof or a waiver pick that was bound to nothing iaso filed
    is said in the hook's output, so the agent does not take it as counted."""
    from iaso.capture import proof
    from iaso.verify.policy import WAIVE

    for entry in entries:
        labels = [o.get("label") for o in entry.get("options") or () if isinstance(o, dict)]
        short = " ".join(str(entry["question"]).split())[:120]
        if entry["answer"] == proof.YES and proof.YES in labels and "proof" not in entry:
            lines.append(YES_NOT_COUNTED.format(yes=proof.YES, question=short))
        if entry["answer"] == WAIVE and WAIVE in labels and "waiver" not in entry:
            lines.append(WAIVE_NOT_COUNTED.format(waive=WAIVE, question=short))


REPLACED_NOT_COUNTED = ("iaso: the owner's answer to \"{old}\" was not counted: iaso has since "
                        "replaced that question. Tell the owner, then ask what it asks now: "
                        "{new}")


def _say_replaced(core: Any, entries: list[dict], matched: set[str], key_of: Any,
                  lines: list[str]) -> None:
    """SR-609: an answer to a question the judge replaced (it judged the records again) closes
    nothing; it is said, with the questions asked now, never dropped silently."""
    from iaso import questions

    # every answer matched to no question, linked to the questions now asked or not (one
    # question the judge split in two matches neither): never lost without a word
    entries = [e for e in entries if not e.get("asked") and not e.get("study")]
    if not entries:
        return
    replaced = {str(e.payload.get("key")) for e in core.log_read("events", ["question-withdrawn"])
                if e.payload.get("reason") == "re-judged"}
    for entry in entries:
        key = key_of(str(entry.get("question") or ""))
        now = questions.replacing(core.root, key) if key in replaced else []
        if now:
            lines.append(REPLACED_NOT_COUNTED.format(
                old=" ".join(str(entry["question"]).split())[:120],
                new="; ".join(f'"{" ".join(str(q.get("question") or q["key"]).split())[:200]}"'
                              for q in now)))


UNMATCHED = ("iaso: the owner's answer to \"{asked}\" matches no question iaso waits for, so it "
             "settles none. If you meant to ask one of these, it is still unanswered: ask it now "
             "with the question tool, the question and its options exactly as given here, "
             "nothing added or left out:\n{waiting}")


ALIKE = 0.6   # share of words two texts hold in common to be the same question (12-25 pass:
              # re-askings 0.62 and up, other questions 0.59 and down)


def _alike(asked: str, waiting: str) -> bool:
    from iaso.text import terms

    a, b = terms(asked), terms(waiting)
    return bool(a and b) and len(a & b) >= ALIKE * min(len(a), len(b))


def _say_unmatched(core: Any, entries: list[dict], waiting: Sequence[Any],
                   lines: list[str]) -> None:
    """SR-609: no question stays open with no way to answer it. An answer to a waiting question
    in other words is said at once to have settled nothing, with the text that will match. A
    waiting question the owner was not just asked is not named: they may have dismissed it."""
    from iaso.understand import judge

    lost = [e for e in entries if not any(k in e for k in (
        "study", "proof", "waiver", "conflict", "profile"))
            and not e.get("asked")]
    if not lost or not waiting:
        return
    keys, topics = judge._closures(core)    # another answer of this call may have settled it
    ask = [q for q in waiting if not judge._closed(q, keys, topics)
           and not any(k in keys for k in q.get("covers") or ())]
    for entry in lost:
        near = [q for q in ask if _alike(str(entry["question"]),
                                         str(q.get("bare") or q.get("question") or ""))]
        ask = [q for q in ask if q not in near]     # each is named once
        if near:
            lines.append(UNMATCHED.format(
                asked=" ".join(str(entry["question"]).split())[:120],
                waiting="\n".join(json.dumps(
                    {k: q.get(k) for k in ("question", "header", "options")},
                    ensure_ascii=False) for q in near)))


UNTIED = ("iaso: the owner's answer to \"{asked}\" does not count for {ids} yet: iaso's judge "
          "reads only answers tied to a record. If it is about that wording, run this as it "
          "stands; the judge then reads it, and no terminal is needed:\n{command}")


def _say_untied(core: Any, session: str, entries: list[dict], digests: list[str],
                lines: list[str]) -> None:
    """SR-702: an answer to the agent's own question about an edit that waits, with the one
    command that brings it to the judge. Never tied by iaso itself (SR-613)."""
    import re
    import shlex

    from iaso import log
    from iaso.api import open_core
    from iaso.understand import jobs

    for entry, digest in zip(entries, digests, strict=True):
        named = set(re.findall(r"\b(?:SR|INT|DEC)-\d+\b", str(entry["question"])))
        if not named or not entry.get("request") or any(k in entry for k in (
                "asked", "study", "proof", "waiver", "conflict", "profile")):
            continue
        for root in (Path(core.root), *log.sibling_roots(core.paths)):
            ids = named & {str(r.get("id") if isinstance(r, dict) else r)    # a bare job: ids
                           for job in jobs.queued(root, session) if job.kind == "judge"
                           for r in job.inputs.get("records") or ()}
            if not ids:
                continue
            try:
                where = core if root == Path(core.root) else open_core(root)
                waits = sorted(i for i, s in where.status(sorted(ids)).items()
                               if s.confirmation != "confirmed")
            except Exception:  # noqa: BLE001 - a broken checkout never costs the owner's answer
                continue
            if not waits:
                continue
            doc = json.dumps({"updates": [{"id": i} for i in waits], "answer_links": [
                {"source": digest, "target": i, "point": "its new wording"} for i in waits]})
            lines.append(UNTIED.format(
                asked=" ".join(str(entry["question"]).split())[:120], ids=", ".join(waits),
                command=f"cd {shlex.quote(str(root))} && echo {shlex.quote(doc)} | "
                        f"iaso capture --prompt {entry['request']} --file -"))


NOT_APPLIED = ('iaso: your answer on "{title}" was not applied ({why}). Nothing was decided: the '
               "conflict stays open and still waits for your choice. Next, the agent asks it "
               "again as it stands now: iaso conflict ask {ic}")
WITHOUT_VERSIONS = ("iaso: no answer was applied to {ic}: the question was asked without the two "
                    "versions iaso puts under your words; the conflict stays open, ask it again "
                    "exactly as iaso conflict ask printed it, the versions included")
NOT_FILED = ("iaso: no answer was applied to {ic}: that question was not filed with iaso; the "
             "conflict stays open, file its question with iaso conflict ask {ic} and ask it")


def _note_picks(core, session: str, entries: list[dict]) -> None:
    from iaso.awareness.answer import ASKED_FILE, mark_picked

    mark_picked(_pending_files(core, session, ASKED_FILE), entries)


def _early_answers(core, session: str, entries: list[dict], digests: list[str]) -> list[str]:
    """SR-259: the owner's pick to an early conflict question ``iaso conflict ask`` filed."""
    from iaso.awareness.answer import ASKED_FILE, apply_asked

    return apply_asked(core, _pending_files(core, session, ASKED_FILE), entries, digests)


def _apply_conflicts(core, session: str, entries: list[dict], key_of,
                     lines: list[str], raw: list) -> None:
    """report-cee7804c, report-d719918c, DEC-685: the owner's answer to a conflict question
    filed with ``iaso conflict ask`` is applied in the checkout that filed it, and only when
    what was shown (question, labels, descriptions) is what was filed there and the conflict
    still reads as it did then. Anything else applies nothing, and is said: contradicting
    answers, the same question on file in two checkouts, any checkout holding it that cannot
    be read, a conflict named in a question that was not filed. An answer to a filed question
    closes it, applied or not (SR-212); a mere mention closes nothing. An applied entry
    carries ``conflict: {ic, record, take}``."""
    from iaso.api import open_core
    from iaso.capture import proof
    from iaso.mergedriver import conflicts
    from iaso.understand import files

    pending = [(root, path, q)
               for root, path in _pending_files(core, session, conflicts.QUESTIONS_FILE)
               for q in conflicts.pending(root, path.parent.name)]
    try:
        named = {c.ic: c.title for c in conflicts.open_conflicts(core)}
    except Exception:  # noqa: BLE001 - logging the owner's answers comes first
        named = {}
    named.update({str(q.get("ic")): named.get(str(q.get("ic"))) or q.get("title")
                  for _r, _p, q in pending})
    # a proof question may name a requirement a conflict is on: it is not a conflict question
    proofs = {q.get("key") for root, path in _proof_files(core, session)
              for q in proof.pending(root, path.parent.name)}
    frames = {str(i.get("question")): i for i in raw if isinstance(i, dict)}
    closing: set[tuple[Path, str]] = set()
    refused: dict[tuple[Any, str], str] = {}
    chosen: dict[tuple[Path, str], list[tuple[dict, Any, Any]]] = {}

    def refuse(root: Path, ic: str, why: str) -> None:
        refused.setdefault((root, ic), NOT_APPLIED.format(
            ic=ic, title=named.get(ic) or ic, why=why))

    for entry in entries:
        asked = str(entry["question"])
        hits = [p for p in pending if p[2].get("key") == key_of(asked)]
        if not hits:
            if entry.get("asked") or entry.get("proof") or key_of(asked) in proofs:
                continue
            bare = {str(q.get("ic")) for _r, _p, q in pending if q.get("words") == key_of(asked)}
            for ic in bare:
                refused.setdefault((None, ic), WITHOUT_VERSIONS.format(ic=ic))
            for ic, title in named.items():
                if re.search(rf"\b{re.escape(ic)}\b", asked, re.IGNORECASE) \
                        or title and title.casefold() in asked.casefold():
                    refused.setdefault((None, ic), NOT_FILED.format(ic=ic))
            continue
        shown = conflicts.shown_as(frames.get(asked) or entry)
        good: dict[tuple[Path, str], tuple[Any, Any]] = {}
        unread = False
        for root, path, q in hits:
            ic = str(q.get("ic"))
            closing.add((path, ic))
            try:
                where = core if root == Path(core.root) else open_core(root)
                conflict = conflicts.find(where, ic)
                if q.get("shown") == shown and conflicts.read_by_owner(conflict, shown) \
                        and q.get("version") == conflicts.version_of(conflict):
                    good[(root, ic)] = (where, q.get("version"))
                else:
                    refuse(root, ic, "what was shown is not iaso's own question about it, or "
                           "the two versions changed since")
            except Exception as exc:  # noqa: BLE001 - another checkout loses no answer
                unread = True
                refuse(root, ic, "it cannot be read: " + " ".join(str(exc).split()))
        if unread or len(good) > 1:
            for root, ic in good:
                refuse(root, ic, "a checkout holding it cannot be read" if unread
                       else "the question is on file in more than one checkout")
            continue
        for target, (where, version) in good.items():
            chosen.setdefault(target, []).append((entry, where, version))
    for (root, ic), said in chosen.items():
        if len({entry["answer"] for entry, _w, _v in said}) > 1:
            refuse(root, ic, "the answers contradict each other")
            continue
        entry, where, version = said[0]
        try:
            done = conflicts.answer_asked(where, ic, entry["answer"], version)
        except Exception as exc:  # noqa: BLE001 - the answer is still logged; it stays open
            refuse(root, ic, " ".join(str(exc).split()))
            continue
        if done is None:
            refuse(root, ic, "it is not one of the choices")
        else:
            entry["conflict"] = {k: done.get(k) for k in ("ic", "record", "take")}
            refused.pop((None, ic), None)    # applied: a mention of it needs no line
    lines.extend(refused.values())
    for path in {path for path, _ic in closing}:
        gone = {ic for p, ic in closing if p == path}
        root = next(r for r, p, _q in pending if p == path)
        try:
            files.write_json_atomic(path, [q for q in conflicts.pending(root, path.parent.name)
                                           if str(q.get("ic")) not in gone])
        except OSError as exc:
            lines.append(f"iaso: a conflict question could not be closed in {root}: {exc}")


PROOF_NOT_COUNTED = ("iaso: the answer to the proof question of {record} confirmed nothing: the "
                     "question was not the one iaso words for its current evidence, or \"{yes}\" "
                     "was not among its options. It is still pending: ask it once more exactly "
                     "as `iaso proof {record} --ask` prints it; do not file it again.")


def _tag_proofs(core, session: str, entries: list[dict], key_of,
                closing: list[tuple[Path, list]], lines: list[str] | None = None,
                explained: list[dict] | None = None) -> list[tuple[Any, dict]]:
    """DEC-257: each entry answering a pending proof question gets ``proof`` (when
    ``proof.confirmation`` rebuilds that very question from the record, in the checkout that
    filed it) and that question leaves its ``proof_questions.json``: the caller writes
    each file in ``closing`` after the log write, so a cut before it never loses the yes.
    Returns ``(core, entry)`` for the entries tagged from another checkout."""
    from iaso.api import open_core
    from iaso.capture import proof

    elsewhere: list[tuple[Any, dict]] = []
    for root, path in _proof_files(core, session):
        asked = proof.pending(root, path.parent.name)
        if not asked or all("proof" in e for e in entries):
            continue
        try:
            where = core if root == Path(core.root) else open_core(root)
        except Exception:  # noqa: BLE001 - a broken checkout never loses the owner's answer
            continue
        hits = []
        for e in entries:
            if "proof" in e:
                continue
            for q in asked:
                shown = e["question"]
                if q.get("key") != key_of(shown):
                    # the agent kept iaso's wording and added context after it: the same
                    # question, asked as the record's current evidence words it
                    # (report-ab5528c0: a record this checkout does not hold words nothing)
                    wording = proof.question_of(where.index().get(str(q.get("record"))),
                                                where.root)
                    if not wording or not shown.startswith(wording):
                        continue
                    shown = wording
                hits.append((e, q, shown))
        for entry, found, shown in hits:
            if "proof" in entry or found not in asked:
                continue
            tag = proof.confirmation(where, found.get("record"), shown,
                                     [o["label"] for o in entry["options"]], found)
            if tag is None and str(found.get("record")) in where.index():
                # report-0ac085dc: an answer that confirms nothing leaves the question pending
                # and says why, so it is asked once more as iaso words it, not filed again
                if lines is not None:
                    lines.append(PROOF_NOT_COUNTED.format(record=found.get("record"),
                                                          yes=proof.YES))
                if explained is not None:
                    explained.append(entry)
                continue
            if not (tag is not None and tag.get("kind") in proof.AGREE
                    and entry["answer"] != proof.AGREE[tag["kind"]]):   # a no stays askable
                asked.remove(found)
            if tag is not None:
                entry["proof"] = tag
                if where is not core:
                    elsewhere.append((where, entry))
        closing.append((path, asked))
    return elsewhere


def main(*, stdin: TextIO | None = None, stdout: TextIO | None = None,
         root: Path | str | None = None, watchdog: bool = False,
         start: float | None = None) -> int:
    return run_hook("question-answer", handle, stdin=stdin, stdout=stdout, root=root,
                    budget_ms=hook_budget("post_edit"), json_output=True, watchdog=watchdog,
                    start=start)
