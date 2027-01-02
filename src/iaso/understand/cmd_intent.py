"""The intent loop's commands and state (SR-193, SR-194, SR-197; DEC-082).

``iaso intent open [--wait]`` collects the check of the owner's latest ``/iaso intent
<words>`` (``cmd_clarify.wait``) and opens the loop's state file; an ordinary message opens
none. ``iaso intent gate clarify|plan --intent INT-### --findings FILE`` records a stage's
judge gate: it passes only when no high or medium finding remains, and ``plan`` refuses while
``clarify`` has not passed; a refused gate leaves ``stopped`` (what the loop waits for) in the
state. ``iaso intent progress --task <words> [--done N --total M] [--left <words>]...`` sets the
current step's task the band's bar draws (SR-291) and the tasks left its pane names (SR-305).
``iaso intent sketch --intent INT-### --file FILE --reason <words>`` shows the owner the design
before the clarify gate (SR-631). ``iaso intent done --intent INT-###`` refuses while the plan gate
has not passed or a requirement of the intent lacks proof evidence that passed. ``iaso intent
status`` lists the open loops.

State lives in ``.iaso/session/<id>/intent/<digest12>.json``, with ``step`` (clarify, plan,
build, proven) derived from its stages and ``tasks`` ``{label, done, total|null, started_at}``.
The words ``intent progress`` sets do not outlive the loop's real state: a passing gate clears
them, and in the build step evidence recorded for one of the intent's requirements (``iaso
proof --evidence``, ``on_evidence``) or a refused ``intent done`` redraws the task as the proofs
shown over the proofs required, naming those not shown (report-d7f2612b).
It carries no authority: it confirms nothing, and the records stay proposed until the owner
confirms them.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import os
import re
import sys
import textwrap
import time
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, NoReturn

from iaso import ownerstore, study
from iaso.cliutil import EXIT_FINDINGS, EXIT_USAGE, add_common, emit, resolve_root
from iaso.paths import state_dir
from iaso.study import living, plan_review
from iaso.study import preview as design
from iaso.understand import files, gate, sketch

LOOP_VERBS = ("open", "gate", "done", "status", "progress", "adopt", "drop", "questions",
              "review-plan", "delivery", "reopen", "verify", "sketch")
STAGES = ("clarify", "plan", "build")
LEVELS = ("high", "medium", "low")
BLOCKING = ("high", "medium")
# what a ready check says once the loop is open: its gates are still open, so the next action is
# capture and the judge, never building (report-26082d0f)
EXPLORE = (
    "The check has no question of its own; yours come first. Build nothing yet, and before you "
    "write any record ask the owner about the problem through the question tool, one question "
    "per call: who it is for, the situation, what hurts today, what success looks like, what is "
    "out of scope. Cover all five before anything else, on a small or clear request too: an "
    "overlap with an earlier record, the details of what to build and the proof are asked after "
    "them. Stop when the problem is clear or the owner says go. Next, capture the intent and "
    "its requirements as proposed records and submit them for judgment (iaso intent gate clarify "
    "--intent INT-### --findings FILE); build only after the clarify and plan gates pass.")
# SR-630: a vague request, on which the check has questions about what to build
PROBLEM_FIRST = (
    "The problem comes before the check's own questions. Unless you have done it in this loop, "
    "first ask the owner about it through the question tool, one question per call: who it is "
    "for, the situation, what hurts today, what success looks like, what is out of scope. Cover "
    "all five, then:")
# where the owner is not asked (ask.problem below block)
EXPLORE_ALONE = (
    "The owner is not asked about the problem here. Settle it yourself from their words before "
    "you write any record: who it is for, the situation, what hurts today, what success looks "
    "like, what is out of scope. Write down what you assumed as an assumption, and note it in one "
    "line of your reply. ")
# where they are asked, but no longer one at a time (ask.one-at-a-time below block): a few, once
EXPLORE_ONCE = (
    "Before you write any record, ask the owner about the problem in ONE question-tool call, at "
    "most four questions: of who it is for, the situation, what hurts today, what success looks "
    "like and what is out of scope, only what their words leave open. Settle the rest yourself "
    "and write it down as an assumption. After this call ask nothing more about the problem. ")
NOTHING_TO_ASK = "Nothing in your request needs asking. "
NEXT_CLARIFY = ("Build nothing yet: the intent loop's gates "
                "are open. Next, capture the intent and its requirements as proposed records and "
                "submit them for judgment (iaso intent gate clarify --intent INT-### --findings "
                "FILE); build only after the clarify and plan gates pass.")
NEXT_PLAN = ("Build nothing yet: next, write the plan and "
             "pass the plan gate (iaso intent gate plan --intent INT-### --findings FILE).")
NO_THREAD_REQUEST = ("iaso: Codex recorded no request of yours for this thread, so no intent loop "
                     "opens. Trust iaso's hooks in Codex, then send $iaso-intent again.")
JUDGE_WAIT_S = 75    # longer than the one-minute rate limit; the last retry starts within it
PROOFS_TASK = "proofs shown"     # the build step's task as the loop's real state draws it


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def loop_path(root: Path, session: str, digest: str) -> Path:
    return files.session_dir(root, session) / "intent" / (
        digest.removeprefix("sha256:")[:12] + ".json")


SETUP = ("levels", "recipe", "changes")     # what the loop's page sets (``looppage``)


def save(path: Path, data: dict[str, Any]) -> None:
    """Write the loop state with its ``step``: the first stage not over, ``proven`` after all."""
    data["step"] = next((s for s in STAGES if not _over(data, s)), "proven")
    held = files.read_json(path)    # a gate takes minutes: what the owner set meanwhile stays
    if isinstance(held, Mapping) and len(held.get("changes") or ()) > len(
            data.get("changes") or ()):
        data.update({k: held[k] for k in SETUP if k in held})
    files.write_json_atomic(path, data)
    _mirror_to_handed_copy(path, data)
    if len(path.parents) > 4:       # <root>/.iaso/session/<id>/intent/<file>
        from iaso.understand import loops

        loops.touch(path.parents[4])


_MIRRORED = ("stages", "step", "tasks", "stopped", "intent")


def _mirror_to_handed_copy(path: Path, data: Mapping[str, Any]) -> None:
    """SR-291 EX-10: an adopted loop keeps the copy it was handed from in step, so once the
    worktree it went on in is gone, the band's fallback to that copy shows where the loop
    really got to, not its pre-handover step. Written by the loop's own flow, only while
    that copy still names this one as its taker; ``handed_to`` stays, so the CLI still
    counts the loop once."""
    src = data.get("adopted_from")
    if not isinstance(src, Mapping) or not isinstance(src.get("root"), str) \
            or not isinstance(src.get("session"), str) or not data.get("digest"):
        return
    there = loop_path(Path(src["root"]), src["session"], str(data["digest"]))
    if len(path.parents) <= 4 or not there.is_file():
        return      # the handed copy is gone (or this is no loop file): nothing to keep in step
    old = files.read_json(there)
    to = old.get("handed_to") if isinstance(old, Mapping) else None
    if not isinstance(to, Mapping) or not isinstance(to.get("root"), str) \
            or not isinstance(to.get("session"), str) \
            or loop_path(Path(to["root"]), to["session"], str(data["digest"])).resolve() \
            != path.resolve():
        return      # handed on elsewhere since: that taker keeps it in step, not this one
    mirrored = {**old, **{k: data[k] for k in _MIRRORED if k in data}}
    if "stopped" not in data:
        mirrored.pop("stopped", None)
    if "tasks" not in data:
        mirrored.pop("tasks", None)
    files.write_json_atomic(there, mirrored)


def _stop(path: Path, data: dict[str, Any], what: str) -> None:
    """SR-291 EX-6: the loop's current step waits for ``what`` until the next pass."""
    data["stopped"] = what
    save(path, data)


def _holds(core: Any, path: Path, data: dict[str, Any], check: str, stopped: str,
           lines: Sequence[str], hint: str, points: Sequence[str] = ()) -> bool:
    """Whether ``check`` holds the loop: then ``stopped`` and ``lines`` say why. Where it only
    warns (``levels``) the loop goes on, the agent gets ``hint`` with its ``points``, and the stage
    keeps the check's name, so nothing reads as passed that was let through."""
    from iaso import levels

    if levels.stop(check, "\n".join(lines), core.root, hint=hint, points=points):
        _stop(path, data, stopped)
        print("\n".join(lines), file=sys.stderr)
        return True
    data["let_through"] = sorted({*data.get("let_through", ()), check})
    return False


def _say_hints(core: Any) -> None:
    from iaso import levels

    for line in levels.hints(core.root):
        print(line, file=sys.stderr)


def reset_head(root: Path, session: str) -> None:
    """SR-291: a loop that opens or is done leaves the band's head clean: the session's
    remembered intent, its summary in status.json and the last job's progress go (the next
    turn's end names the intent again)."""
    from iaso.present.cards import INTENT_FILE

    for stale in (files.session_dir(root, session) / INTENT_FILE,
                  files.progress_path(root, session)):
        stale.unlink(missing_ok=True)
    status_path = state_dir(Path(root)) / "session" / "status.json"
    status = files.read_json(status_path)
    if isinstance(status, dict) and status.get("intent_summary"):
        files.write_json_atomic(status_path, {**status, "intent_summary": ""})


def open_loop(root: Path, session: str, digest: str, at: str = "") -> Path:
    """Open the loop state of the commanded message ``digest`` sent at ``at`` (idempotent); the
    same words retyped after the loop opened open a fresh loop (SR-222)."""
    path = loop_path(root, session, digest)
    held = files.read_json(path)
    if not isinstance(held, Mapping) or at > str(held.get("opened_at") or ""):
        reset_head(root, session)
        save(path, {
            "digest": digest, "intent": None, "opened_at": _now(),
            "baseline": design.commit(root, "HEAD"),
            # SR-569: the requirements already there, also those of an intent this loop extends
            "earlier": sorted(p.stem for p in state_dir(Path(root)).glob("requirements/SR-*.md")),
            "stages": {stage: {"state": "open"} for stage in STAGES}, "tasks": None,
            "stopped": None})
        _set_stage(root, "", "clarify")
        from iaso.understand import profile

        profile.bind(root, files.read_json(path))
    return path


def _set_stage(root: Path, intent: str, stage: str) -> str:
    """SR-589: move the loop of this work copy to ``stage`` (never main's: its general
    protection stands). "" when moved or no stage applies, else why the move was refused."""
    from iaso import stages

    if not stages.is_work_copy(root):
        return ""
    try:
        now = stages.current(root, intent)
        if stage == "clarify" or (stage == "proven" and now == "build"):
            # proven: iaso itself records the proofs into the build's frozen records, so no
            # fingerprint check here (turn ends report other changes)
            stages.set_stage(root, intent, stage)
        elif now is not None and stages.STAGES.index(now) + 1 == stages.STAGES.index(stage):
            changed = stages.check_fingerprint(root, intent)
            stages.advance(root, intent)
            if changed:   # SR-703: only the trial lets these pass the gate
                print(f"iaso: changed while {now} locked them, let through by the trial: "
                      + ", ".join(changed[:8]))
    except stages.FrozenChanged as exc:
        return str(exc)
    except (RuntimeError, ValueError, OSError):
        pass   # no git folder: no stage to move
    return ""


def loops(root: Path, session: str | None = None) -> list[tuple[Path, dict[str, Any]]]:
    """Every loop state file (of one session, or all), newest opened last."""
    folder = state_dir(Path(root)) / "session"
    found = []
    for path in sorted(folder.glob(f"{session or '*'}/intent/*.json")):
        data = files.read_json(path)
        if isinstance(data, Mapping) and isinstance(data.get("stages"), Mapping):
            found.append((path, dict(data)))
    return sorted(found, key=lambda item: str(item[1].get("opened_at", "")))


def _find(root: Path, session: str | None, intent: str) -> tuple[Path, dict[str, Any]]:
    """The loop of ``intent``, else this session's newest loop no intent claimed yet (it is
    claimed). With no session known nothing is claimed: another session's loop is not ours."""
    found = [(p, d) for p, d in loops(root, session) if not d.get("handed_to")]
    for path, data in reversed(found):
        if data.get("intent") == intent:
            return path, data
    for path, data in reversed(found if session else []):
        if data.get("intent") is None:
            data["intent"] = intent
            return path, data
    # 2026-12-30, live: an intent captured anew left the loop on the one it replaces, for good
    held = [(p, d) for p, d in reversed(found if session else []) if not _passed(d, "build")]
    for path, data in held:
        # 2027-01-01, live: a loop taken over under a guessed id that no record has was stuck
        if data["intent"] in _replaced_by(root, intent) or (
                _recorded([root], intent) and not _recorded(_checkouts(root), data["intent"])):
            _follow(root, data, intent)
            return path, data
    elsewhere = [r for r in _checkouts(root)[1:] for _p, d in loops(r)
                 if d.get("intent") in (None, intent) and not d.get("handed_to")
                 and not _passed(d, "build")]
    if held and not elsewhere:
        old = held[0][1]["intent"]
        raise LookupError(
            f"this session's loop is on {old}, not on {intent}. If {intent} only corrects it, put "
            f"the changes in {old} (capture with \"updates\") and name {old} here; if {intent} "
            f"replaces it, say so (iaso link {intent} supersedes {old}) and run this again")
    hint = (f"; an open loop is in {elsewhere[0]}: run iaso intent adopt --intent {intent} here"
            if elsewhere else "")
    raise LookupError(f"no open loop for {intent}: iaso intent open comes first{hint}"
                      + ("" if session else " (or name the session with --session)"))


def _recorded(roots: list[Path], intent: str) -> bool:
    from iaso.api import open_core

    return any(open_core(r).index().get(intent) is not None for r in roots)


def _replaced_by(root: Path, intent: str) -> set[str]:
    """Every intent ``intent`` replaces, directly or through another."""
    from iaso.api import open_core

    index = open_core(root).index()
    gone: set[str] = set()
    todo = [intent]
    while todo:
        record = index.get(todo.pop())
        new = {link.target.record for link in (record.links if record else ())
               if link.kind == "supersedes" and link.target.record} - gone
        gone |= new
        todo += new
    return gone


def _follow(root: Path, data: dict[str, Any], intent: str) -> None:
    """The loop goes on with the intent that replaces its own, or with the captured one when no
    record has the loop's; its work copy's stage keeps."""
    from iaso import stages

    old, data["intent"] = data["intent"], intent
    if stages.is_work_copy(root):
        stages.rename(root, old, intent)
    print(f"iaso: the loop goes on with {intent}, in place of {old}", file=sys.stderr)


def _passed(data: Mapping[str, Any], stage: str) -> bool:
    return data["stages"].get(stage, {}).get("state") == "passed"


def _over(data: Mapping[str, Any], stage: str) -> bool:
    """The loop is past ``stage``: its gate passed, or the owner's recipe skips it (SR-713)."""
    return _passed(data, stage) or data["stages"].get(stage, {}).get("state") == "skipped"


def _skips(data: Mapping[str, Any], step: str) -> bool:
    return step in ((data.get("recipe") or {}).get("skip") or ())


def _say_skipped_proof(data: Mapping[str, Any]) -> None:
    if _skips(data, "proof"):
        print(f"iaso: {PROOF_SKIPPED}")


def skips_proof(core: Any, sr_id: str) -> bool:
    """``sr_id``'s intent has an open loop of this session whose recipe skips the proof."""
    root = Path(core.root)
    return any(_skips(d, "proof") and d.get("intent") and sr_id in requirements_of(
        core, d["intent"]) for _, d in loops(root, own_session() or None)
        if not d.get("handed_to") and not _passed(d, "build"))


def _explore(root: Path) -> str:
    """What the agent does about the problem where the questions are not asked one by one; ""
    where they are."""
    from iaso import levels

    if levels.level("ask.problem", root) != levels.BLOCK:
        return EXPLORE_ALONE
    return EXPLORE_ONCE if levels.level("ask.one-at-a-time", root) != levels.BLOCK else ""


def ready_in_loop(root: Path, session: str, outcome: Any) -> Any:
    """report-26082d0f: while the checked message's unbuilt loop has not passed its clarify
    and plan gates, a ready check names the next gate, never "start building", and a failed
    check never "work on" (report-b04c212a). Any other message is untouched (SR-193 EX-4)."""
    from iaso import levels
    from iaso.understand import cmd_clarify

    live = [d for _, d in loops(root, session)
            if d.get("digest") == outcome.digest
            and not d.get("handed_to") and not _passed(d, "build")]
    if outcome.state == "ask" and live and not live[-1].get("intent") \
            and levels.level("ask.problem", root) == levels.BLOCK:
        once = _explore(root)
        return dataclasses.replace(outcome, lines=[
            once + "Then:" if once else PROBLEM_FIRST, *outcome.lines])
    if outcome.state not in ("ready", "couldnt_check") or not live or _over(live[-1], "plan"):
        return outcome
    if _passed(live[-1], "clarify"):
        told = NOTHING_TO_ASK + NEXT_PLAN
    elif live[-1].get("intent"):
        told = NOTHING_TO_ASK + NEXT_CLARIFY
    else:       # SR-630: no record yet
        alone = _explore(root)
        told = alone + NEXT_CLARIFY if alone else EXPLORE
    return dataclasses.replace(outcome, lines=[
        told if line == cmd_clarify.READY
        else line.replace(cmd_clarify.WORK_ON,
                          ". " + told.removeprefix(NOTHING_TO_ASK)) for line in outcome.lines])


def _session(args: argparse.Namespace, root: Path) -> str | None:
    from iaso.stale import SESSION_ENV, current_session

    if args.session:
        from iaso import levels

        levels.LOOP_SESSION = str(args.session)     # that loop's levels count
        return str(args.session)
    return current_session(root) if any(os.environ.get(n) for n in SESSION_ENV) else None


def _intent(core: Any, intent: str) -> None:
    record = core.index().get(intent)
    if record is None or record.kind != "intent":
        raise LookupError(f"no intent {intent}")


def _live_intent(core: Any, intent: str, session: str | None) -> str:
    """``intent``, or the one that replaced it while this session's loop was on it (benchmark
    numer-j, 2027-01-01: the gate kept judging the replaced one against its own replacement).
    ``_find`` then moves the loop."""
    from iaso.query import superseded_ids

    _intent(core, intent)
    root, index = Path(core.root), core.index()
    gone = superseded_ids(index)
    if not session or intent not in gone:
        return intent
    held = {d.get("intent") for _, d in loops(root, session)
            if not d.get("handed_to") and not _passed(d, "build")}
    heirs = [r.id for r in index.values() if r.kind == "intent" and r.id not in gone
             and intent in _replaced_by(root, r.id)]
    return heirs[0] if intent in held and len(heirs) == 1 else intent


def requirements_of(core: Any, intent: str) -> list[str]:
    """The live requirements linked to ``intent`` (derives_from or decides). A superseded one
    no longer counts; the requirement that replaces it does, wherever it was captured."""
    from iaso.query import superseded_ids

    index = core.index()
    own = {r.id for r in index.values() if r.kind == "requirement" and any(
        link.kind in ("derives_from", "decides") and link.target.record == intent
        for link in r.links)}
    heirs: set[str] = set()
    while True:   # a heir may itself be superseded: follow the chain to its end
        more = {r.id for r in index.values() if r.kind == "requirement" and any(
            link.kind == "supersedes" and link.target.record in own | heirs for link in r.links)}
        if more <= heirs:
            break
        heirs |= more
    return sorted((own | heirs) - superseded_ids(index))


def _draw_proofs(core: Any, data: dict[str, Any]) -> bool:
    """report-d7f2612b: the build step's task from the loop's real state, not the words last
    set with ``intent progress``: the proofs shown over the proofs the intent requires, the
    requirements not shown left (the pane names them). Nothing outside the build step: the
    clarify and plan steps' tasks are their own words. Returns whether it drew."""

    if data.get("step") != "build" or not data.get("intent"):
        return False
    held = data.get("tasks") if isinstance(data.get("tasks"), Mapping) else {}
    required = requirements_of(core, data["intent"])
    missing = _owed(core, required)
    data["tasks"] = {
        "label": PROOFS_TASK, "done": len(required) - len(missing), "total": len(required) or None,
        "started_at": held.get("started_at") if held.get("label") == PROOFS_TASK else _now(),
        "left": [f"{row['id']} ({row['title']}): proof {row['why']}" for row in missing]}
    return True


def on_evidence(core: Any, sr_id: str) -> None:
    """Evidence recorded for the requirement ``sr_id`` moves every open loop (any session of
    this checkout) whose intent it serves: the band's task line follows the loop's real state
    (report-d7f2612b)."""
    root = Path(core.root)
    for path, data in loops(root):
        if data.get("handed_to") or _passed(data, "build") or not data.get("intent"):
            continue
        if sr_id in requirements_of(core, data["intent"]) and _draw_proofs(core, data):
            save(path, data)


def _untested(review: Mapping[str, Any]) -> list[dict[str, str]]:
    """What the reviewer listed as untested and in no finding: seen in a replay, a gap named
    there alone would have passed the gate and been lost to the next review. Its notes on the
    examples are not read: "checked: correct code passes" was once counted as a gap."""
    said = " ".join(str(f.get("what")) for f in review["findings"] if isinstance(f, Mapping))
    gaps = review.get("untested")
    return [{"level": "medium", "what": f"{name}: {gap}"}
            for name, gap in (gaps.items() if isinstance(gaps, Mapping) else ())
            if str(gap or "").strip().lower().rstrip(".") not in ("", "none", "nothing")
            and not re.search(rf"{re.escape(str(name))}(?!\d)", said)]


def _take_prepared(args: argparse.Namespace, path: Path) -> bool:
    """The plan, brief and baseline the loop's agent last named for a review."""
    held = plan_review.given(path).get("files")
    if held:
        args.plan_file, args.preview_file = Path(held["plan"]), Path(held["brief"])
        args.baseline, args.baseline_source = held["baseline"], held["sources"]
    return bool(held)


def _answers_a_review(path: str) -> bool:
    """Whether the findings file names a revision, as a reviewer's answer does."""
    try:
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return isinstance(raw, dict) and bool(raw.get("revision"))


def findings_from(path: str, revision: str = "", todo: str = "") -> list[dict[str, str]]:
    """The findings file: a JSON list of ``{level: high|medium|low, what}``. ``todo``: the next
    step where it answers no review of ``revision``."""
    try:
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError(f"--findings {path}: {exc}") from exc
    if revision:
        named = raw.get("revision") if isinstance(raw, dict) else None
        if named != revision:
            raise ValueError(
                "the review does not match this plan, brief and evidence revision "
                f"({revision[:12]}): {path} names {str(named)[:60] if named else 'none'}. {todo}")
        raw = [*raw["findings"], *_untested(raw)] if isinstance(raw.get("findings"), list) else None
    if not isinstance(raw, list) or not all(isinstance(f, Mapping) for f in raw):
        raise ValueError(f"--findings {path}: a JSON list of {{level, what}}")
    out = []
    for finding in raw:
        level = str(finding.get("level") or "").lower()
        if level not in LEVELS:
            raise ValueError(f"--findings {path}: level is one of {', '.join(LEVELS)}")
        out.append({"level": level, "what": str(finding.get("what") or ""),
                    **({"owner": str(finding["owner"])} if finding.get("owner") else {})})
    return out


def _owner_said(core: Any, path: Path, data: dict[str, Any]) -> list[dict[str, str]]:
    """The owner's messages and answers of this loop: ``words``, and the question ``asked``."""
    from iaso.understand import coverage

    session, since = path.parent.parent.name, _since(core, data)
    return [*({"words": w} for w in coverage.owner_words(core, session, since)),
            *({"asked": a["question"], "words": " ".join(filter(None, [
                a["answer"], a.get("meaning")]))}
              for a in coverage._answers(core, session, since))]


def _still_against(core: Any, path: Path, data: dict[str, Any]) -> bool:
    """Whether the last review found the plan going against the owner's own words."""
    found = plan_review.given(path).get("findings") or []
    return bool(_against_their_words(
        core, path, data, [f for f in found if f["level"] in BLOCKING])[0])


NO_READER = [
    "iaso: the plan gate does not pass: an answer is there, and iaso saw no subagent that read "
    "this plan. Start design-brief-reviewer, as review-plan says, and let it save its own answer.",
    "  One did read it? Nothing has to be reviewed again: send that same subagent one line, \"say "
    "done\", and run this gate again once it ended. iaso looks at each subagent as it ends, and at "
    "what it opened: one that never opened its task has to open both files first."]


def _to_a_review(core: Any, args: argparse.Namespace, path: Path, data: dict[str, Any]) -> str:
    """The next step from a plan nobody reviewed to one the gate can take."""
    gate = f"iaso intent gate plan --intent {args.intent} --findings {plan_review.answer(path)}"
    if plan_review.spent(path, design.records(core, args.intent)) \
            and not _still_against(core, path, data):
        if plan_review.changed(path) \
                or plan_review.given(path)["records"] != design.records(core, args.intent):
            return ("The plan had its two reviews, and something was changed since. Start no "
                    f"reviewer: run iaso intent review-plan --intent {args.intent} --plan-file "
                    "<plan> --preview-file <brief>, which checks the changed lines in seconds")
        return f"The plan had its two reviews. Change nothing and run {gate}"
    again = f"iaso intent review-plan --intent {args.intent} --plan-file <plan> --preview-file " \
            "<brief>"
    held = plan_review.given(path)
    if not held.get("files"):
        return f"Run {again}, settle what its `first` lists, then start design-brief-reviewer."
    if "findings" not in held and held.get("revision") and not held.get("first"):
        return ("Start design-brief-reviewer with the one line: Review the plan of "
                f"{args.intent} in {path.parents[4]}. Then pass its answer: --findings "
                f"{plan_review.answer(path)}")
    return (f"Run {again} again; when its `first` list is empty, start design-brief-reviewer "
            f"and pass its answer: --findings {plan_review.answer(path)}")


def _in_their_words(quote: str, entry: str) -> bool:
    """Whether ``quote`` is made of pieces of ``entry``, one message or answer with its question.
    Reviewers join the question, the answer and what the option meant (numer-r, 2027-01-01), so
    a word or two between the pieces ("Answer:") pass; three that stand nowhere in it do not."""
    words, held = (re.findall(r"\w+", t.casefold()) for t in (quote, entry))
    text, at, loose, found = f" {' '.join(held)} ", 0, 0, False
    while at < len(words):
        end = at
        while end < len(words) and f" {' '.join(words[at:end + 1])} " in text:
            end += 1
        if end - at >= 3:
            at, loose, found = end, 0, True
        else:
            at, loose = at + 1, loose + 1
            if loose > 2:
                return False
    return found


def _against_their_words(
        core: Any, path: Path, data: dict[str, Any], blocking: list[dict[str, str]]
) -> tuple[list[dict[str, str]], list[dict[str, str]]]:
    """SR-725: what still holds a plan after its second review (a finding that quotes
    the owner's own words), and what goes to its builder. Later reviews kept finding new details
    and nothing got built (numer-q, 2027-01-01: eight reviews, no end)."""
    from iaso.approvals import quote_in_prompt
    from iaso.normalize import normalize_text

    said = _owner_said(core, path, data)
    against = [f for f in blocking if f.get("owner") and any(
        quote_in_prompt(normalize_text(f["owner"]), normalize_text(s["words"]))
        or _in_their_words(f["owner"], f"{s.get('asked', '')} {s['words']}") for s in said)]
    return against, [f for f in blocking if f not in against]


def _say_open(data: Mapping[str, Any]) -> None:
    left = (data["stages"].get("plan") or {}).get("open")
    if left:
        print("iaso: the plan had its two reviews, and these findings are still open. Settle "
              "each while you build, or say in one line of your reply why it stays:\n"
              + "\n".join(f"  {f['level']}: {f['what']}" for f in left))


# --------------------------------------------------------------------------- verbs


def codex_thread() -> str | None:
    """DEC-667: the Codex thread an agent's command runs in, else None. Claude Code started
    from a Codex shell inherits CODEX_THREAD_ID, so a Claude session id lifts the guard (a Codex
    agent setting one itself: accepted); --session and IASO_SESSION_ID do not."""
    from iaso.stale import _safe_session

    thread = os.environ.get("CODEX_THREAD_ID", "").strip()
    claude = any(os.environ.get(n) for n in ("CLAUDE_CODE_SESSION_ID", "CLAUDE_SESSION_ID"))
    return _safe_session(thread) if thread and not claude else None


def own_session() -> str | None:
    """The session of the agent running this command as its host names it (Codex's thread,
    else Claude Code's id), whatever IASO_SESSION_ID says; None outside both."""
    from iaso.stale import _safe_session

    for name in ("CLAUDE_CODE_SESSION_ID", "CLAUDE_SESSION_ID"):
        if named := os.environ.get(name, "").strip():
            return _safe_session(named)
    return codex_thread()


NO_LOOP = "iaso: No intent loop opened: the latest message is not a /iaso intent command."
NO_CHANGE = ("iaso: No intent loop opened: these words ask for no change to what is built. Do what "
             "they ask, or answer them; ask the owner nothing and write no record. If you do read "
             "a change in them, say so in one line, so that the owner can type it as one.")
LOOP_GOES_ON = ("iaso: this session's intent loop is already open ({intent}), at its {step} step: "
                "go on with it there; the latest message opens no second one.")


def cmd_open(core: Any, args: argparse.Namespace) -> int:
    from iaso.understand import clarify, cmd_clarify

    root = Path(core.root)
    session = _session(args, root)
    if thread := codex_thread():   # only what Codex's own hook recorded for this thread
        session = thread
        held = cmd_clarify.latest_prompt(core, session)
        if held is None or held.get("via") != "hook":
            if args.as_json:
                emit({"loop": None, "lines": [NO_THREAD_REQUEST]}, True)
            else:
                print(NO_THREAD_REQUEST, file=sys.stderr)
            return EXIT_FINDINGS
    elif args.session and cmd_clarify.latest_prompt(core, session) is None:
        line = (f"iaso: no loop opened: no message of session {session} is logged. Run it "
                "without --session, or name this session.")
        if args.as_json:
            emit({"loop": None, "lines": [line]}, True)
        else:
            print(line, file=sys.stderr)
        return EXIT_FINDINGS
    from iaso import levels

    if args.profile:
        from iaso import recipes

        if (named := recipes.find(args.profile)) is None:
            raise ValueError(f"there is no recipe {args.profile!r}")
        args.profile = named.name
    # before the loop exists: the check of the request has a level too
    wanted = levels.asked(args.levels, args.models)
    before = levels._open_loop(root)
    if not (before and (before[1].get("profile") or {}).get("picked")):
        levels.OPENING = wanted
    outcome = cmd_clarify.wait(core, session, timeout=args.timeout, stream=sys.stderr)
    logged = cmd_clarify.latest_prompt(core, session)
    opened = None
    checked = gate.state(root, str((logged or {}).get("session") or session or "default"))
    no_change = bool(outcome.digest) and (checked.message_digest, checked.reason) == (
        outcome.digest, clarify.NO_REQUEST)
    # the words are read from the moment they are typed: with nothing to build, ask nothing
    if not no_change and (question := _profile_question(core, session, args)):
        levels.OPENING = {}
        lines = [json.dumps(question, ensure_ascii=False), ASK_PROFILE]
        emit({"loop": None, "question": question, "lines": lines} if args.as_json else lines,
             args.as_json)
        return 0
    if no_change:       # SR-223 EX-7; the question on the checks may have made its file already
        loop_path(root, str(logged.get("session") or session or "default"),
                  outcome.digest).unlink(missing_ok=True)
    # SR-193 EX-4: an ordinary message opens no loop
    elif logged is not None and logged.get("digest") == outcome.digest and outcome.digest \
            and clarify.commanded_words(str(logged.get("text") or "")) is not None:
        opened = open_loop(root, str(logged.get("session") or session or "default"),
                           outcome.digest, str(logged.get("at") or ""))
    if opened:
        outcome = ready_in_loop(root, str(logged.get("session") or session or "default"), outcome)
    if opened:
        lines = [*outcome.lines, "iaso: intent loop open: " + opened.as_posix()]
        levels.OPENING = {}
        if wanted:
            levels.LOOP_SESSION = opened.parent.parent.name     # the loop just opened, no other
            try:
                levels.set_loop(root, args.levels, args.models)
            except ValueError as exc:       # the owner's pick stands, and the loop is open
                lines.append(f"iaso: {exc}")
        lines += [*filter(None, [levels.notice(root)]), *levels.hints(root)]
    else:   # report-b04c212a: with no loop, never "start building"
        said = NO_CHANGE if no_change else NO_LOOP
        if held := [d for _, d in loops(root, session) if session and not d.get("handed_to")
                    and not _passed(d, "build")]:
            step = next((s for s in STAGES if not _over(held[-1], s)), STAGES[-1])
            said = LOOP_GOES_ON.format(
                intent=held[-1].get("intent") or "no intent recorded yet", step=step)
        lines = [said if line == cmd_clarify.READY else line for line in outcome.lines]
    emit({**outcome.as_json(), "loop": opened.as_posix() if opened else None, "lines": lines}
         if args.as_json else lines, args.as_json)
    return 0


PLAN_SKIPPED = ("the plan review is skipped, as the owner's recipe for this loop says: it is not "
                "passed; build next")
PROOF_SKIPPED = ("the proof is skipped, as the owner's recipe for this loop says: show and record "
                 "none, and tell the owner it was skipped, never that it was shown")
ASK_PROFILE = ("iaso: ask the owner exactly this with the question tool, the text and options "
               "unchanged and nothing beside it: it sets how hard every check bites in this loop. "
               "Then run iaso intent open --wait again, answered or not: with no answer, this "
               "machine's settings hold.")


def _profile_question(core: Any, session: str | None, args: argparse.Namespace) -> Any:
    """The question a loop opens with, asked before anything else iaso asks or checks: those follow
    the answer. None when it was asked, when nobody is there, or when no loop was commanded."""
    from iaso import levels, recipes
    from iaso.understand import clarify, cmd_clarify, profile

    logged = cmd_clarify.latest_prompt(core, session)
    words = clarify.commanded_words(str((logged or {}).get("text") or ""))
    if words is None or not logged.get("digest") or not profile.attended():
        return None
    path = open_loop(Path(core.root), str(logged.get("session") or session or "default"),
                     str(logged["digest"]), str(logged.get("at") or ""))
    for line in recipes.owners()[1]:
        print(f"iaso: {line}", file=sys.stderr)
    question = profile.ask(path, words, args.profile, args.why, again=args.ask_again)
    if question and args.models:
        levels.LOOP_SESSION = path.parent.parent.name
        levels.set_loop(core.root, (), args.models)
    return question


def _reviewer_asks(core: Any, args: argparse.Namespace) -> Any:
    """The reviewer's own call names the intent alone: the files are those the loop's agent last
    named, read as they are now. Benchmark numer-q, 2027-01-01: the agent described the review in
    its own words eight times, so no reviewer had a revision, nor the earlier findings."""
    from iaso.api import open_core
    from iaso.boundary.landing import worktrees

    here = Path(core.root).resolve()
    held = {r: path for r in dict.fromkeys([here, *(w.resolve() for w in worktrees(here))])
            for path, data in loops(r)
            if data.get("intent") == args.intent and not data.get("handed_to")
            and not _passed(data, "build") and plan_review.given(path).get("files")}
    if not held:
        raise LookupError(f"no plan of {args.intent} was prepared for a review: the loop's agent "
                          "runs iaso intent review-plan with --plan-file and --preview-file first")
    if here not in held and len(held) > 1:
        raise LookupError(f"several work copies have a plan of {args.intent}: run this in the one "
                          f"your task is about: {', '.join(map(str, held))}")
    root = here if here in held else next(iter(held))
    _take_prepared(args, held[root])
    args.session = None     # a reviewer may run under a session of its own
    return core if root == here else open_core(root)


def _unseen(core: Any, path: Path, revision: str) -> bool:
    """Whether the gate refuses an answer on ``revision`` as nobody was seen reading it."""
    from iaso import levels

    return plan_review.read_by(path, revision) == "" \
        and levels.level("gate.findings", core.root) == levels.BLOCK


def _read_answer(core: Any, path: Path, given: str | None = None) -> None:
    """Keep what the last reviewer found, from ``given`` or from where iaso has it saved."""
    plan_review.claim(path)
    answer = given or plan_review.answer(path)
    if Path(answer).is_file() or given:
        last = str(plan_review.given(path).get("revision") or "no review was given yet")
        try:
            plan_review.found(path, last, findings_from(str(answer), last),
                              not _unseen(core, path, last))
        except ValueError:
            if given:       # a saved one that is broken or older only narrows nothing
                raise


def _checked_quickly(core: Any, args: argparse.Namespace, path: Path, data: dict[str, Any],
                     found: dict[str, Any]) -> dict[str, Any]:
    """Instead of a third review: the lines changed since the last one, and the next step."""
    if plan_review.given(path).get("revision") == found["revision"]:
        return {"answer": str(plan_review.answer(path)),
                "next": "No third review. " + _to_a_review(core, args, path, data)}
    quick = plan_review.check_quickly(core, path, found, _owner_said(core, path, data))
    answer = str(plan_review.quick(path))
    against = [f["what"] for f in quick["findings"] if f.get("owner")]
    if against:
        step = ("these go against the owner's own words: " + "; ".join(against) + ". Change them "
                "to what the owner chose and run this again")
    else:
        unsure = len(quick["findings"])
        step = (f"{f'{unsure} go to the builder as open' if unsure else 'all clear'}. Change "
                f"nothing more and run iaso intent gate plan --intent {args.intent} --findings "
                f"{answer}")
    return {"answer": answer, "next": "No third review. Checked quickly, not reviewed: "
                                      f"{quick['changed']} changed line(s), {step}"}


def cmd_review_plan(core: Any, args: argparse.Namespace) -> int:
    asked = not (args.plan_file or args.preview_file)
    if not asked and not (args.plan_file and args.preview_file):
        raise ValueError("review-plan takes --plan-file and --preview-file together")
    if asked:
        core = _reviewer_asks(core, args)
    root = Path(core.root)
    args.intent = _live_intent(core, args.intent, _session(args, root))
    path, data = _find(root, None if asked else _session(args, root), args.intent)
    if not _passed(data, "clarify"):
        raise ValueError("the clarify gate has not passed")
    _read_answer(core, path, args.findings)
    found = design.candidate(core, path, data, args)
    plan_review.anew(path, found["records"])
    if plan_review.spent(path, found["records"]) and not _still_against(core, path, data):
        ready = {"first": [], "terms": [], "review": None,
                 **_checked_quickly(core, args, path, data, found)}
    else:
        ready = plan_review.prepare(core, path, found, args, _owner_said(core, path, data))
        ready["next"] = ("Settle `first` and run this again." if not ready["review"] else
                         "Start design-brief-reviewer. Then give its answer to the gate before you "
                         f"change the plan: iaso intent gate plan --intent {args.intent} "
                         f"--findings {ready['answer']}")
    # the reviewer reads the brief alone first: its own call shows nothing of the plan
    emit({k: ready[k] for k in ("first", "review", *(["next"] if not ready["review"] else []))}
         if asked else {**found, **ready}, True)
    _say_hints(core)
    return 0


def cmd_delivery(core: Any, args: argparse.Namespace) -> int:
    root = Path(core.root)
    loop_file, data = _find(root, _session(args, root), args.intent)
    held = data.get("presentation") or {}
    if not _passed(data, "plan") or held.get("revision") != args.revision:
        raise ValueError("this delivery belongs to a different plan revision")
    if Path(held["worktree"]) != root.resolve():
        raise ValueError(f"record delivery from the reviewed worktree at {held['worktree']}")
    body = design.text(args.file)
    design.committed(root, args.source)     # refused before the draft becomes the final design
    held["slug"] = living.finish(root, data["preview_loop"])
    save(loop_file, data)
    design.save_delivery(core, held, body, args.source)
    path = design.delivery_path(root, held["slug"]).relative_to(root)
    print(f"iaso: delivery recorded in {path}")
    return 0


def cmd_verify(core: Any, args: argparse.Namespace) -> int:
    """SR-620: show the verification plan, or change one line of it (the owner's change)."""
    from iaso import levels
    from iaso.understand import verification

    root = Path(core.root)
    args.intent = _live_intent(core, args.intent, _session(args, root))
    path, data = _find(root, _session(args, root), args.intent)
    if args.probe_output and not Path(args.probe_output).is_file():
        raise ValueError(f"--probe-output {args.probe_output}: no such file")
    if args.ask and not args.show:
        raise ValueError("--ask words the question --show prints: give both")
    if args.line:
        verification.change(core, args.intent, data, args.line, check=args.check, by=args.by,
                            when=args.when, reason=None if args.ask_skip else args.reason,
                            summary=args.probe_summary, runs_on=args.runs_on,
                            env=args.env,
                            output=str(Path(args.probe_output).resolve())
                            if args.probe_output else None)
    if args.ask_skip:
        question = verification.ask_skip(core, args.intent, data, args.line, args.reason or "",
                                         args.cost or "", args.unchecked or "")
        if levels.level("gate.probe", root) == levels.BLOCK:
            print(json.dumps(question))
        else:
            print("iaso: the owner is not asked here: leave the probe out if its cost is not worth "
                  "it, and note that choice in one line of your reply")
    if args.show:
        print("\n".join(verification.show(core, args.intent, data, args.ask or "")))
    save(path, data)
    return 0


class _JudgeAway(Exception):
    """No judge answered; ``retry_s`` is when asking again can help, None when it cannot."""

    def __init__(self, said: str, retry_s: float | None) -> None:
        super().__init__(said)
        self.retry_s = retry_s


def cmd_gate(core: Any, args: argparse.Namespace) -> int:
    """SR-594 EX-2: with no judge reachable the gate waits and asks again, the whole gate each
    time since edits go on meanwhile. Past ``JUDGE_WAIT_S`` the change stays pending."""
    from iaso.api import open_core

    until = time.monotonic() + JUDGE_WAIT_S
    waited = False
    while True:
        try:
            return _one_gate(core, args)
        except _JudgeAway as away:
            if away.retry_s is None or time.monotonic() + away.retry_s > until:
                print(away, file=sys.stderr)
                return EXIT_FINDINGS
            if not waited:
                print("iaso: no judge answers; waiting for it and asking again", file=sys.stderr,
                      flush=True)
            waited = True
            time.sleep(away.retry_s)
            core = open_core(core.root)


def _one_gate(core: Any, args: argparse.Namespace) -> int:
    if args.stage != "plan":
        return _gate(core, args)
    from iaso.log import LogLockTimeout, _Lock

    root = Path(core.root)
    try:
        with _Lock(core.paths, path=state_dir(root) / "cache" / "plan-publication.lock"):
            return _gate(core, args)
    except LogLockTimeout as exc:
        raise ValueError("another plan publication is in progress; retry the gate") from exc


def _gate(core: Any, args: argparse.Namespace) -> int:
    root = Path(core.root)
    args.intent = _live_intent(core, args.intent, _session(args, root))
    path, data = _find(root, _session(args, root), args.intent)
    if (args.preview_file or args.plan_file) and args.stage != "plan":
        raise ValueError("the design preview belongs to the plan review")
    if args.plan_file and not args.preview_file:
        raise ValueError("a reviewed plan needs a --preview-file")
    # SR-607: a benchmark run (the evaluator's sandbox) publishes no presentation and writes no note
    bench = sketch.off(core)
    if args.stage == "plan":
        _read_answer(core, path)
    if args.stage == "plan" and not args.plan_file and not bench \
            and _answers_a_review(args.findings):
        _take_prepared(args, path)
    candidate = design.candidate(core, path, data, args) if args.plan_file and not bench else None
    if args.stage == "plan" and _passed(data, "clarify") and not _passed(data, "plan") \
            and _skips(data, "plan"):
        if not _over(data, "plan"):     # the owner skipped it on the page while it was due
            if refused := _set_stage(root, args.intent, "build"):
                _stop(path, data, "the plan gate: frozen files changed")
                print(refused, file=sys.stderr)
                return EXIT_FINDINGS
            data["stages"]["plan"] = {"state": "skipped", "at": _now()}
            data.update(tasks=None, stopped=None)
            save(path, data)
        print(f"iaso: {args.intent}: {PLAN_SKIPPED}")
        _say_skipped_proof(data)
        return 0
    findings = findings_from(args.findings, candidate["revision"] if candidate else "",
                             _to_a_review(core, args, path, data) if candidate else "")
    if candidate:
        plan_review.found(path, candidate["revision"], findings,
                          not _unseen(core, path, candidate["revision"]))
    data["files"] = sorted({*data.get("files", ()), str(Path(args.findings).resolve())})
    data.pop("let_through", None)       # an earlier try's
    if args.stage == "plan" and not _passed(data, "clarify"):
        _stop(path, data, "the clarify gate")
        print("iaso: the clarify gate has not passed; iaso intent gate clarify comes first",
              file=sys.stderr)
        return EXIT_FINDINGS
    blocking = [f for f in findings if f["level"] in BLOCKING]
    low, still_open = len(findings) - len(blocking), []
    enough = bool(candidate) and plan_review.rounds(path) >= plan_review.ROUNDS
    if enough:
        blocking, still_open = _against_their_words(core, path, data, blocking)
    high = [f["what"] for f in blocking if f["level"] == "high"]
    if blocking and _holds(
            core, path, data, "gate.findings",
            f"the {args.stage} gate: {len(blocking)} finding(s) to fix",
            [f"iaso: the {args.stage} gate does not pass: {len(blocking)} finding(s) above low "
             + ("go against the owner's words" if enough else "remain")
             + "; fix them and judge again",
             *(f"  {f['level']}: {f['what']}" for f in blocking)],
            f"{len(blocking)} of your own findings are above low; fix them as you go. All are in "
            f"{args.findings}" + (", the high ones:" if high else ""), high):
        if candidate and candidate["revision"] != (data.get("presentation") or {}).get("revision"):
            data["stages"]["plan"] = {"state": "open"}
            save(path, data)
        return EXIT_FINDINGS
    held = _questions_open(core, args.intent, path.parent.parent.name)
    if held and _read_first(core, path.parent.parent.name):
        from iaso.api import open_core

        core = open_core(core.root)
        held = _questions_open(core, args.intent, path.parent.parent.name)
    if held and _holds(     # SR-594: a judge question holds the next stage change, never an edit
            core, path, data, "gate.questions",
            f"the {args.stage} gate: {len(held)} question(s) to answer",
            [f"iaso: the {args.stage} gate does not pass: {len(held)} question(s) on "
             f"{args.intent}'s records wait for the owner's answer:", *(f"  {k}" for k in held)],
            f"{len(held)} question(s) on the records stay open. Settle each yourself and note "
            "your choice in one line:", _question_points(core, data, args.intent, held,
                                                         args.stage)):
        return EXIT_FINDINGS
    if _against_the_owner(core, path, data, args.intent, args.stage) \
            or _held_earlier(core, path, data, args.intent, STAGES[:STAGES.index(args.stage)]) \
            or _disagreeing(core, path, data, args.intent, args.stage):
        return EXIT_FINDINGS
    if args.stage == "clarify" and sketch.holds(core, args, path, data):
        return EXIT_FINDINGS
    verdicts: list[dict[str, Any]] = []
    if args.stage == "clarify" and _contradictions(core, args.intent, path, data, verdicts):
        return EXIT_FINDINGS
    if args.stage == "clarify" and _coverage(core, args, path, data):
        return EXIT_FINDINGS
    if args.stage == "plan" and _plan_checks(core, args, path, data):
        return EXIT_FINDINGS
    quick = bool(candidate) and plan_review.checked(path, candidate["revision"])
    # benchmark numer-r, 2027-01-01: [] with no plan named passed the gate, and nobody had read it
    unread = args.stage == "plan" and not quick and (
        not candidate or plan_review.given(path).get("revision") != candidate["revision"])
    if unread and not bench and _holds(
            core, path, data, "gate.findings", "the plan gate: no review of this plan",
            [f"iaso: the plan gate does not pass: {args.findings} is no reviewer's answer on this "
             "plan.", "  " + _to_a_review(core, args, path, data)],
            "no reviewer's answer on this plan was given. "
            + _to_a_review(core, args, path, data)):
        return EXIT_FINDINGS
    if not (unread or quick or bench) and candidate:
        reader = plan_review.read_by(path, candidate["revision"])
        if reader == "" and _holds(
                core, path, data, "gate.findings", "the plan gate: no reviewer was seen",
                NO_READER, "iaso saw no subagent that read this plan: name who reviewed it in "
                           "one line, or say that nobody did"):
            return EXIT_FINDINGS
        if reader is None:
            print("iaso: iaso sees no subagents in this session, so it is not known who wrote the "
                  "review")
    data.pop("judge_down", None)   # an owner's /iaso go lets one stage change pass
    _critic(core, args, path, data)
    preview = None
    previous = data.get("presentation")
    if candidate:
        held = design.publish(root, candidate, core.index()[args.intent].title)
        data.update(presentation=held, preview_loop=candidate["loop"])
        if candidate["baseline"]:
            data["baseline"] = candidate["baseline"]
        preview = held["slug"]
    elif args.preview_file and not bench:
        try:
            body = args.preview_file.read_text(encoding="utf-8")
        except (OSError, UnicodeError) as exc:
            raise ValueError(f"could not read the design preview: {exc}") from exc
        from iaso.study import brief_check

        brief_check.check(root, body)
        data["preview_loop"] = design.identity(root, path, data)
        preview = living.publish(root, loop=data["preview_loop"], stage="plan",
                                 title=core.index()[args.intent].title, body=body,
                                 records=design.records(core, args.intent))
    if candidate and previous == data["presentation"] and _passed(data, "plan") \
            and not data.get("stopped"):
        # Retry a failed browser launch but never open a study twice.
        _open_preview(root, preview)
        print(f"iaso: design preview: {preview}")
        return 0
    let_through = data.pop("let_through", [])
    refused = _set_stage(root, args.intent, {"clarify": "plan", "plan": "build"}[args.stage])
    if refused:   # SR-591: a frozen file changed by other means holds the stage change
        _stop(path, data, f"the {args.stage} gate: frozen files changed")
        print(refused, file=sys.stderr)
        return EXIT_FINDINGS
    if args.stage == "clarify":
        from iaso import concepts

        concepts.pin(root)
    # SR-305: the pane names the low findings left
    data["stages"][args.stage] = {"state": "passed", "at": _now(), "findings": len(findings),
                                  "left": [f["what"] for f in findings],
                                  **{k: v for k, v in data["stages"][args.stage].items()
                                     if k == "assumptions"},
                                  **({"open": still_open} if still_open else {}),
                                  **({"let_through": let_through} if let_through else {}),
                                  "check": _check_record(core, args.intent, data, findings,
                                                         verdicts)}
    data.update(tasks=None, stopped=None)   # the next step starts with no task drawn
    skipped = args.stage == "clarify" and _skips(data, "plan") \
        and not _set_stage(root, args.intent, "build")
    if skipped:
        data["stages"]["plan"] = {"state": "skipped", "at": _now()}
    save(path, data)
    core.log_append("events", "intent-gate", {"intent": args.intent, "digest": data["digest"],
                                              "stage": args.stage, "findings": len(findings),
                                              **({"skipped": ["plan"]} if skipped else {}),
                                              **({"let_through": let_through}
                                                 if let_through else {})})
    print(f"iaso: {args.intent}: the {args.stage} gate passed "
          f"({low} low finding(s) left)"
          + (f", with only a hint from: {', '.join(let_through)}" if let_through else ""))
    if skipped:
        print(f"iaso: {PLAN_SKIPPED}")
    if unread:
        print("iaso: no reviewer read this plan")
    if quick:
        print("iaso: this plan was changed after its last review: checked quickly, not reviewed")
    if skipped or args.stage == "plan":
        _say_skipped_proof(data)
        _say_open(data)
    _say_hints(core)
    if preview and (not previous or previous.get("slug") != preview):
        _open_preview(root, preview)
        print(f"iaso: design preview: {preview}")
    _study_hint(root, path, data)
    return 0


def _since(core: Any, data: dict[str, Any]) -> str:
    """Where the owner's words of the loop start: its opening message, logged before the loop
    opened, else the loop's opening time."""
    opened = str(data.get("opened_at") or "")
    for line in core.paths.prompt_lines():
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if isinstance(entry, dict) and entry.get("digest") == data.get("digest"):
            return min(opened, str(entry.get("at") or opened))
    return opened


def _released(core: Any, path: Path, data: Mapping[str, Any]) -> bool:
    """The owner typed /iaso go since the judge was first found away."""
    return bool(data.get("judge_down")) and _owner_go_since(core, path.parent.parent.name,
                                                            data["judge_down"])


def _await_judge(path: Path, data: dict[str, Any], stage: str, what: str, notes: Sequence[str],
                 retry_s: float | None) -> NoReturn:
    """SR-594: no judge answered, so the change waits (``_JudgeAway``), naming the next step."""
    data.setdefault("judge_down", _now())    # the first one: a go typed since then counts
    _stop(path, data, f"the {stage} gate: no judge reachable")
    raise _JudgeAway("\n".join([
        *notes, f"iaso: the {stage} gate waits: no judge could be reached to check {what} "
        "Run the gate again (retry), at the time named above if there is one: it waits for the "
        "judge again, and passes once the judge answers and nothing is left to settle. The "
        "owner has nothing to do, but can type /iaso go to pass it without the judge; edits "
        "go on meanwhile."]), retry_s)


def _stage_judge(core: Any, args: argparse.Namespace, path: Path, data: dict[str, Any],
                 **kind: Any) -> list[dict[str, Any]] | None:
    """``coverage.judge``'s findings, or None when the owner lets the change pass without it."""
    from iaso.judgment import JudgmentUnavailable
    from iaso.judgment.decider import RETRY_S
    from iaso.understand import coverage

    try:
        return coverage.judge(core, path.parent.parent.name, args.intent,
                              requirements_of(core, args.intent), _since(core, data), **kind)
    except JudgmentUnavailable as exc:
        if _released(core, path, data):
            print(f"iaso: {exc}; passed without it at the owner's word", file=sys.stderr)
            return None
        _await_judge(path, data, args.stage, f"{args.intent} against the owner's words.",
                     [f"iaso: {exc}"], None if exc.code == "absent" else RETRY_S)


def _coverage(core: Any, args: argparse.Namespace, path: Path, data: dict[str, Any]) -> bool:
    """SR-568: whether the coverage judge's findings hold the clarify gate. Each round's findings
    are printed as questions, all at once; the owner's go lets the gate pass and the findings
    left become labelled assumptions in the stage's summary."""

    from iaso import levels
    from iaso.understand import verification

    if levels.off("gate.coverage", core.root):
        return False
    held = data["stages"]["clarify"].get("coverage")
    go = getattr(args, "go", False)
    raised = data.setdefault("coverage_raised", [])
    asked = levels.level("ask.problem", core.root) == levels.BLOCK
    if go and held is not None:     # EX-4: only what is still open becomes an assumption
        found = [f for f in held if f.get("kind") == "unwritten" or not verification.answered(
            core, str(f.get("question") or ""), since=str(data.get("at") or ""))]
    else:   # a judge that forgot its earlier rounds found something else each time (2026-12-23)
        found = _stage_judge(core, args, path, data, extra={
            **({"raised_before": list(raised)} if raised else {}),
            **({"problem_asked": True} if asked else {})})
        if found is None:
            return False
        found = (_unanswered(core, args.intent) if asked else []) + found
    raised += [{k: f.get(k) for k in ("kind", "what", "question")} for f in found if not go]
    details = [f for f in found if f.get("kind") == "detail"]
    if details:     # the owner, 2026-12-31: "Yes, settle and list them"
        found = [f for f in found if f not in details]
        data.setdefault("details", []).extend(
            {"what": str(f.get("question") or f.get("what")),
             "choice": str((f.get("options") or ["the usual way"])[0])} for f in details)
        print("iaso: small edge cases settled the usual way: ask the owner nothing about them, "
              "leave the records as they are and build them so; the plan's checks list them for "
              "the owner: " + "; ".join(verification.details(data)[-len(details):]))
    if found and not go:
        data["stages"]["clarify"] = {**data["stages"]["clarify"], "coverage": found}
        settled = [f for f in found if f.get("kind") == "settle"]
        unwritten = [f for f in found if f.get("kind") == "unwritten"]
        ask = [f for f in found if f not in settled and f not in unwritten]
        if _holds(core, path, data, "gate.coverage",
                  f"the clarify gate: {len(ask)} question(s) for the owner" if ask else
                  "the clarify gate: answers to write into the intent", [
                *(["iaso: the clarify gate does not pass: the intent keeps no answer to these "
                   "questions about the problem. Where the owner answered one in this loop, ask "
                   "nothing: write their answer in the intent with iaso capture, under "
                   '"updates": [{"id": "' + str(args.intent) + '", "problem": {'
                   + ", ".join(f'"{f["topic"]}": "..."' for f in unwritten) + "}}]. Ask only "
                   "those they never answered, one question per call, then judge again:",
                   *(f"  {f['topic']}: {f['question']}" for f in unwritten)]
                  if unwritten else []),
                *([f"iaso: the clarify gate does not pass: the records leave {len(ask)} part(s) "
                   "uncovered, under-specified or beyond the owner's words. Ask the owner these "
                   "in ONE question-tool call (recommendation first). Before you judge again, "
                   "write each answer into the requirement it is about, in its statement or an "
                   "example, and correct every example, word note and design line that says "
                   "otherwise; when the owner says go, run the gate with --go:",
                   *map(_as_question, ask)] if ask else []),
                *(["iaso: the clarify gate does not pass yet: the owner already settled these. "
                   "Write them down, ask the owner nothing about them, list them in one line of "
                   "your reply and judge again:",
                   *(f"  {f.get('what')}: {f.get('question')}" for f in settled)]
                  if settled else [])],
                # numer-r, 2027-01-01: joined in one line, the agent was shown one of seven
                f"the records may leave out or add {len(found)} part(s) of the owner's words; "
                "decide each and note it in one line:", [_as_point(f) for f in found]):
            return True
        go = True       # nobody is asked: what is left is an assumption, and says so
    data["stages"]["clarify"] = {
        **data["stages"]["clarify"], "coverage": None if go else found,
        **({"assumptions": [f"assumption: {f.get('what')}" for f in found]} if go else {})}
    return False


TOPICS = {"who": "Who is this for?", "situation": "What is the situation they are in today?",
          "hurts": "What hurts today?", "success": "What does success look like?",
          "out_of_scope": "What stays out of this change?"}


def _unanswered(core: Any, intent: str) -> list[dict[str, Any]]:
    """SR-630: a plain check, no model: each problem topic the intent holds no answer to. The
    owner may have answered it and the agent not kept it: asked again in two loops (2027-01-01)."""
    said = core.index()[intent].fields.get("problem") or {}
    return [{"kind": "unwritten", "topic": topic, "what": f"the problem: {topic.replace('_', ' ')}",
             "question": question}
            for topic, question in TOPICS.items() if not said.get(topic)]


def _as_point(f: Mapping[str, Any]) -> str:
    """A finding the agent decides itself: its question, with what iaso recommends."""
    best = next(iter(f.get("options") or ()), "")
    return str(f.get("question") or f.get("what")) + (f" (iaso recommends: {best})" if best else "")


def _as_question(f: Mapping[str, Any]) -> str:
    kind = f"[{f['kind']}] " if f.get("kind") else ""
    return (f"  {kind}{f.get('what')}: {f.get('question')} "
            f"options: {' | '.join(map(str, f.get('options') or []))}")


def _plan_checks(core: Any, args: argparse.Namespace, path: Path, data: dict[str, Any]) -> bool:
    """SR-571: whether the plan gate holds. A plain check names each example of the intent's
    requirements the plan gives no acceptance test; then one judge run names plan items beyond
    the records or the owner's words, each an owner question."""
    from iaso import levels
    from iaso.understand import verification

    for check, why, hint, points in verification.holds(
            core, args.intent, data, path.parent.parent.name):
        if _holds(core, path, data, check, "the plan gate: the verification plan is not agreed",
                  ["iaso: the plan gate does not pass: " + "; ".join(why)], hint, points):
            return True
    if not args.plan_file:
        return False
    try:
        plan = args.plan_file.read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return False
    bare = plan_review.untested(core.index(), requirements_of(core, args.intent), plan)
    if bare and _holds(core, path, data, "gate.examples",
                       f"the plan gate: {len(bare)} example(s) without an acceptance test",
                       ["iaso: the plan gate does not pass: these examples have no acceptance "
                        "test in the plan: " + ", ".join(bare)],
                       f"{len(bare)} example(s) have no test in the plan:",
                       levels.by_record(bare)):
        return True
    if levels.off("gate.scope", core.root):
        return False
    found = _stage_judge(core, args, path, data, kind="planscope", extra={"plan": plan})
    return bool(found) and _holds(
        core, path, data, "gate.scope",
        f"the plan gate: {len(found)} plan item(s) beyond the records",
        ["iaso: the plan gate does not pass: the plan holds items beyond the records or the "
         "owner's words. Ask the owner these in ONE question-tool call (recommendation first), "
         "then fix the plan or the records and judge again:",
         *(_as_question({**f, "kind": ""}) for f in found)],
        "the plan does more than the records say; drop each or add it to them:",
        [str(f.get("what")) for f in found])


def _critic(core: Any, args: argparse.Namespace, path: Path, data: dict[str, Any]) -> None:
    """SR-570: the critic's important suggestions are asked, the others listed for the owner to
    take or leave; none holds the gate. It speaks once at each gate: an answer changed the
    records, the gate ran again, and new points at every pass kept a loop from ending."""
    from iaso import levels
    from iaso.understand import critic

    spoke = data.setdefault("critic_spoke", [])
    if args.stage in spoke or levels.off("gate.critic", core.root):
        return
    plan = None
    if args.stage == "plan":
        try:
            plan = args.plan_file.read_text(encoding="utf-8") if args.plan_file else None
        except (OSError, UnicodeError):
            plan = None
    raised = data.setdefault("critic_raised", [])
    fresh = critic.suggest(core, path.parent.parent.name, args.intent,
                           requirements_of(core, args.intent), _since(core, data),
                           plan, raised)
    if fresh:
        spoke.append(args.stage)
    for s in fresh:
        raised.append(s.get("point"))
        options = [*map(str, s.get("options") or []), critic.KEEP]
        do = ("important suggestion: ask the owner this now through the question tool, before you "
              "go on; the gate does not wait for it" if s["important"] else
              "suggestion: list it in your reply for the owner to take or leave, ask nothing and "
              "go on")
        said = (f"iaso: {do}; the step stays passed unless they take it: "
                f"{s.get('question')} options: {' | '.join(options)}")
        if levels.stop("gate.critic", said, core.root, hint=(
                f"a second model would weigh this; take it or leave it: {s.get('question')}")):
            print(said)


# --------------------------------------------------------------------------- SR-608 check record


def _checked(core: Any, intent: str, data: Mapping[str, Any]) -> tuple[list[dict[str, str]], str]:
    """What a gate checks: the intent's records at their version (their proof evidence with
    them) and the plan's reviewed revision (its brief and evidence: the plan gate's
    revision binding); and the fingerprint of it all."""
    import hashlib

    index = core.index()
    checked = [{"id": i, "hash": index[i].hash} for i in [intent, *requirements_of(core, intent)]
               if i in index]
    revision = str((data.get("presentation") or {}).get("revision") or "")
    blob = json.dumps([checked, revision], sort_keys=True).encode("utf-8")
    return checked, hashlib.sha256(blob).hexdigest()


def _logged_verdicts(core: Any, ids: Sequence[str]) -> dict[tuple[str, str, str], list[dict]]:
    """Every judge verdict the log holds on ``ids``, by (record, action, pair), oldest first."""
    wanted, out = set(ids), {}
    for entry in core.log_read("events", ["judgment"], having=[f'"{i}"' for i in ids]):
        p = entry.payload
        if p.get("subject") in wanted:
            # a contradiction verdict is on a pair: each pair is its own question
            key = (str(p["subject"]), str(p.get("action") or ""), str(p.get("pair") or ""))
            out.setdefault(key, []).append({
                "record": p["subject"], "action": p.get("action"), "verdict": p.get("verdict"),
                "model": str(p.get("backend") or ""),
                "version": str(p.get("model_version") or p.get("backend") or ""),
                "confidence": p.get("confidence")})
    return out


def _check_record(core: Any, intent: str, data: Mapping[str, Any],
                  findings: Sequence[Mapping[str, str]],
                  verdicts: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """SR-608 EX-2: what the gate checked, by which models and versions, their verdicts and
    the findings."""
    checked, fingerprint = _checked(core, intent, data)
    logged = _logged_verdicts(core, [c["id"] for c in checked])
    return {"at": _now(), "checked": checked, "fingerprint": fingerprint,
            "verdicts": [*verdicts, *(v[-1] for v in logged.values())],
            "findings": [dict(f) for f in findings]}


def _stale(core: Any, intent: str, data: Mapping[str, Any], stage: str) -> bool:
    """SR-608 EX-1: a passed gate whose checked inputs changed since (a reopen, a reword, a
    repin, iaso's own writes all change a record's version or the plan's revision)."""
    check = data["stages"].get(stage, {}).get("check")
    return bool(_passed(data, stage) and isinstance(check, Mapping)
                and check.get("fingerprint") != _checked(core, intent, data)[1])


def _with_staleness(core: Any, data: Mapping[str, Any]) -> dict[str, Any]:
    """The loop state as status shows it: each stale gate's check marked stale."""
    intent = data.get("intent")
    if not intent or intent not in core.index():
        return dict(data)
    stages_ = {s: dict(v) for s, v in data["stages"].items()}
    for stage, held in stages_.items():
        if _stale(core, intent, data, stage):
            held["stale"] = True
            held["check"] = {**held["check"], "stale": True}
    return {**data, "stages": stages_}


# the judge was asked about something else, a commit's paths, the owner's message or another
# record's change, and only names the record: two such answers are to two questions
ABOUT_ELSE = frozenset({"ownership", "intent-change", "dependency"})


def _disagreeing(core: Any, path: Path, data: dict[str, Any], intent: str, stage: str) -> bool:
    """SR-608 EX-3: two models (the judge and its fallback, or the judge and the evaluator)
    that last judged a record of ``intent`` differently hold the gate as one owner question;
    no edit waits on it."""
    from iaso import stages
    from iaso.understand import judge

    checked, _ = _checked(core, intent, data)
    found = []
    for (record, action, pair), seen in _logged_verdicts(core, [c["id"] for c in checked]).items():
        if action in ABOUT_ELSE or (action == "contradiction" and not pair):
            continue        # an older contradiction verdict does not say which pair it was on
        # shortcut: the last two verdicts on a record stand for the same version of it (the
        # log names no record hash, but for a contradiction's pair); upgrade when every
        # judgment event carries the record's hash
        last = seen[-2:]
        if len(last) == 2 and last[0]["version"] != last[1]["version"] \
                and last[0]["verdict"] != last[1]["verdict"]:
            found.append((record, action, last))
    answered = judge._answered_keys(core)

    def text(record: str, action: str, a: Mapping[str, Any], b: Mapping[str, Any]) -> str:
        return (f"The models disagree on {record} ({action}): {a['version']} says "
                f"{a['verdict']}, {b['version']} says {b['verdict']}. Which one stands?")

    # the owner's answer settles a disagreement: it holds the gate no more (SR-608 EX-3)
    found = [f for f in found if judge.question_key(text(*f[:2], *f[2])) not in answered]
    if not found:
        return False
    records = ", ".join(r for r, _, _ in found)
    if not _holds(core, path, data, "gate.disagreement", f"the {stage} gate: two models disagree",
                  [f"iaso: the {stage} gate does not pass: two models disagree on {records}; the "
                   "owner is asked which verdict stands (edits go on meanwhile)"],
                  "two models judge these records differently; the newer verdict stands:",
                  [r for r, _, _ in found]):
        return False
    session = path.parent.parent.name
    for record, action, (a, b) in found:
        stages.file_question(core.root, session, text(record, action, a, b), record,
                             "Disagreement", [
                                 (f"{a['version']}: {a['verdict']}", "That verdict stands."),
                                 (f"{b['version']}: {b['verdict']}", "That verdict stands.")])
    return True


def _against_the_owner(core: Any, path: Path, data: dict[str, Any], intent: str,
                       stage: str) -> bool:
    """report-092e2947: whether the gate is held because the judge last ruled that a record of
    ``intent``, worded as it stands now, contradicts the owner's words. The agent was told once,
    in passing; a reword (another hash) or a newer ruling settles it."""
    index = core.index()
    standing: dict[str, Any] = {}
    for entry in core.log_read("events", ["verdict"]):
        standing[str(entry.payload.get("id"))] = entry.payload
    found = {i: "; ".join(map(str, said["contradicts"]))
             for i in (intent, *requirements_of(core, intent))
             if (said := standing.get(i)) and said.get("contradicts") and i in index
             and said.get("hash") == index[i].hash}
    return bool(found) and _holds(
        core, path, data, "gate.contradiction",
        f"the {stage} gate: {', '.join(found)} against the owner's words",
        [f"iaso: the {stage} gate does not pass: the owner's words contradict {len(found)} "
         "record(s). Reword each to agree with them, then judge again:",
         *(f"  {i}: {why}" for i, why in found.items())],
        "the owner's words contradict these; reword each to agree with them:",
        [f"{i} ({why})" for i, why in found.items()])


def _held_earlier(core: Any, path: Path, data: dict[str, Any], intent: str,
                  stages_: Sequence[str]) -> bool:
    """SR-608 EX-1: the next stage change first re-runs each stale gate of ``stages_``: its
    open questions, its model disagreements and, for clarify, its contradictions; a pass
    refreshes the gate's check record. Whether one is held (it names the next step)."""
    for stage in stages_:
        if not _stale(core, intent, data, stage):
            continue
        print(f"iaso: the {stage} gate is stale (what it checked changed since it passed); "
              "re-running it first", file=sys.stderr)
        held = _questions_open(core, intent)
        if held and _holds(
                core, path, data, "gate.questions",
                f"the {stage} gate: {len(held)} question(s) to answer",
                [f"iaso: the re-run {stage} gate does not pass: {len(held)} question(s) on "
                 f"{intent}'s records wait for the owner's answer"],
                f"{len(held)} question(s) on the records stay open:",
                _question_points(core, data, intent, held)):
            return True
        verdicts: list[dict[str, Any]] = []
        if _disagreeing(core, path, data, intent, stage) or (
                stage == "clarify" and _contradictions(core, intent, path, data, verdicts)):
            return True
        old = data["stages"][stage]["check"]
        data["stages"][stage]["check"] = _check_record(core, intent, data,
                                                       old.get("findings") or (), verdicts)
        save(path, data)
        print(f"iaso: the {stage} gate re-ran and passed", file=sys.stderr)
    return False


def _open_preview(root: Path, slug: str) -> None:
    import webbrowser

    from iaso.browser.launch import open_design_preview
    from iaso.evaluate.run import EVAL_JUDGE_ENV

    if EVAL_JUDGE_ENV in os.environ:    # an evaluator's case: nobody looks at its page
        return
    try:
        open_design_preview(root, slug)
    except (OSError, webbrowser.Error):
        print(f"iaso: the browser did not open; the study room still has {slug}",
              file=sys.stderr)


def _read_first(core: Any, session: str) -> bool:
    """Wait, up to ``JUDGE_WAIT_S``, for the background reading of the owner's message, which may
    answer what holds the gate. Whether one was waited for."""
    from iaso.understand import read, worker

    root, until = Path(core.root), time.monotonic() + JUDGE_WAIT_S
    if not read.reading(root, session):
        return False
    worker.start_detached(root, session)
    while time.monotonic() < until and read.reading(root, session):
        time.sleep(0.5)
    time.sleep(1.0)     # the result is written just before what it changes
    return True


def _questions_open(core: Any, intent: str, session: str = "") -> list[str]:
    """SR-594: every open question concerning ``intent`` or its requirements, whoever raised
    it, in every session store of this checkout (``cli`` among them): open as the judge counts
    it (``judge.open_questions``: asked, not answered, not withdrawn, the log's answers too)
    and put to the owner (``judge.askable``), so the gate never holds on a question nobody
    asks. A question on other loops' records only holds nothing."""
    from iaso import questions
    from iaso.understand import judge

    own = {intent, *requirements_of(core, intent)}
    if session:   # SR-609 EX-3: what an ended session left here passes to this loop's
        try:
            questions.for_session(core.root, session, own)
        except (OSError, ValueError, RuntimeError):
            pass
    shown: dict[str, str] = {}
    ours = judge.work_ids(core)
    read = judge.QuestionRead(core)     # statuses and closures read once for every session
    for store in sorted((state_dir(Path(core.root)) / "session").glob("*")):
        if not judge.questions_path(core.root, store.name).is_file():
            continue
        try:
            asked = judge.open_questions(core, store.name, read=read)
        except (OSError, ValueError, RuntimeError):
            continue
        for q in asked:
            if own & {str(r.get("id")) for r in q.get("records") or () if isinstance(r, Mapping)} \
                    and judge.askable(q, ours):
                shown.setdefault(str(q.get("key")), str(q.get("question") or q.get("key")))
    return list(shown.values())


_QUOTED = re.compile(r'^On [^"]{1,40}"[^"]*"\s*')  # how the judge often opens: no question yet


def _question_points(core: Any, data: dict[str, Any], intent: str, held: Sequence[str],
                     stage: str = "") -> list[str]:
    """The open questions as a hint's points: in full the first time in the loop, then by their
    first words with the gate that told them (three questions at three gates were 4400
    characters, 2027-01-02). ``stage``: the gate that tells them now."""
    from iaso import levels

    told = data.get("questions_told") or {}
    points = [q for q in held if q not in told]
    for at in STAGES:
        if old := [q for q in held if told.get(q) == at]:
            points.append(f"{len(old)} told in full at the {at} gate (iaso intent questions "
                          f"--intent {intent} shows them again): "
                          + "; ".join(textwrap.shorten(_QUOTED.sub("", q), 60,
                                                       placeholder="...") for q in old))
    if stage and levels.level("gate.questions", core.root) == levels.WARN:
        data["questions_told"] = {q: told.get(q, stage) for q in held}
    return points


def cmd_questions(core: Any, args: argparse.Namespace) -> int:
    """The open questions on an intent's records, each in full, also once its loop is done."""
    held = _questions_open(core, args.intent)
    for n, question in enumerate(held, 1):
        print(f"{n}. {question}")
    if not held:
        print(f"iaso: no question is open on {args.intent}'s records")
    return 0


def _owner_go_since(core: Any, session: str, since: str) -> bool:
    """Whether the owner typed ``/iaso go`` in ``session`` after ``since``."""
    from iaso.approvals import is_owner_entry
    from iaso.understand import clarify

    for line in core.paths.prompt_lines():
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if isinstance(entry, Mapping) and entry.get("session") == session \
                and str(entry.get("at") or "") > since and is_owner_entry(entry) \
                and clarify.is_typed_go(str(entry.get("text") or "")):
            return True
    return False


def _contradictions(core: Any, intent: str, path: Path, data: dict[str, Any],
                    verdicts: list[dict[str, Any]] | None = None) -> bool:
    """report-0ac085dc: whether the clarify gate is held because ``intent`` or one of its
    requirements contradicts a live intent or requirement, confirmed or not, that nothing
    settles; each one is printed with the way out. The agent's findings file does not decide
    this: the records are judged here. SR-594: a judge that cannot be reached raises
    ``_JudgeAway``, naming the next step (retry, or the owner's /iaso go); nothing stands in for
    it (INT-029) and no edit waits."""
    from iaso import levels
    from iaso.awareness import early

    if levels.off("gate.contradiction", core.root):
        return False
    waits = levels.level("gate.contradiction", core.root) == levels.BLOCK
    try:
        judge = early._backend(core, None)
        found, notes = early.intent_conflicts(core, intent, backend=judge, verdicts=verdicts,
                                              earlier=data.get("earlier") or ())
    except Exception as exc:  # noqa: BLE001 - a broken check is said, never a crash of the gate
        print(f"iaso: {intent} was not checked against the live records ({exc})",
              file=sys.stderr)
        return False
    down = [n for n in notes if early.could_not_judge(n.removeprefix("iaso: "))]
    if down and waits and not _released(core, path, data):
        judged = sum(not early.could_not_judge(str(v.get("why") or "")) for v in verdicts or ())
        kept = f" The {judged} pair(s) judged so far are kept." if judged else ""
        _await_judge(path, data, "clarify", f"{intent} against all the live records.{kept}",
                     notes, getattr(judge, "retry_s", None))
    for note in notes:
        print(note, file=sys.stderr)
    if not found:
        return False
    index = core.index()
    lines = [f"iaso: the clarify gate does not pass: {intent} overlaps or contradicts "
             f"{len(found)} live record(s) and nothing settles it. Ask the owner each one with "
             "the question tool, naming the earlier record and its example, with the options "
             "replace, keep both and merge; then record the answer and judge again:"]
    for item in found:
        lines.append("  " + early.settle_line(index, item["new"], index[item["old"]],
                                              item["kind"], item["why"]))
    return _holds(core, path, data, "gate.contradiction",
                  "the clarify gate: a contradicted record to settle", lines,
                  "these pull against live records; settle each from the owner's newest words:",
                  [f"{i['new']} and {i['old']}" for i in found])


def _study_hint(root: Path, path: Path, data: Mapping[str, Any]) -> None:
    """SR-293 EX-6: the step that starts picks its study on the agent's own initiative; nothing
    once the step has its idea."""
    from iaso import levels, study

    if levels.level("ask.study", root) != levels.BLOCK or any(
            s.get("loop") == path.stem and s.get("step") == data["step"]
            for s in study.studies(root)):
        return
    print(f"iaso: pick the {data['step']} step's study: run iaso study candidates, then "
          "iaso study propose --title --why --depth for one idea, or nothing when nothing "
          "valuable stands out")


def _owed(core: Any, required: Sequence[str]) -> list[dict[str, Any]]:
    """SR-341: the proofs the loop still owes before it closes. A post-merge proof can only be
    shown once the branch has landed, which comes after the loop closes, so it never holds it."""
    from iaso.capture import proof

    index = core.index()
    return [row for row in proof.not_shown(core, required)
            if not proof.post_merge(index[row["id"]])]


def _untraced_source(core: Any, root: Path) -> list[str]:
    """Source paths the loop's branch changed (from the merge-base with the default branch)
    that no requirement owns (SR-506); empty when git cannot say."""
    from iaso.boundary.premerge import default_branch_of
    from iaso.merge import GitError, changed_paths
    from iaso.trace import untraced_paths

    try:
        paths, _ = changed_paths(core, default_branch_of(root))
    except (GitError, OSError):
        return []
    return untraced_paths(core, paths)


def _uncommitted_work(core: Any, root: Path) -> dict[str, str]:
    """``{path from the top: blob id}`` of what is not committed outside .iaso, a deleted path
    as zeros. Raises when a path cannot be read as a plain file."""
    from iaso.merge import _git

    status = _git(core, "status", "--porcelain", "-z", "--no-renames", "--untracked-files=all",
                  "--", ".", ":(exclude).iaso")
    cdup = _git(core, "rev-parse", "--show-cdup").strip()
    paths = [entry[3:] for entry in status.split("\0") if entry]
    there = [p for p in paths if os.path.lexists(root / (cdup + p))]
    if any((root / (cdup + p)).is_symlink() for p in there):
        raise ValueError("a symlink's blob is not its target's")
    blobs = _git(core, "hash-object", "--", *(cdup + p for p in there)).split() if there else []
    return {**dict.fromkeys(paths, "0" * 40), **dict(zip(there, blobs, strict=True))}


def _record_closed(core: Any, root: Path, intent: str) -> None:
    """Log the branch this loop closed, for the merge check to read (SR-506)."""
    from iaso.merge import GitError, _git

    try:
        branch = _git(core, "rev-parse", "--abbrev-ref", "HEAD").strip()
        head = _git(core, "rev-parse", "HEAD").strip()
        dirty = _git(core, "status", "--porcelain", "--", ".", ":(exclude).iaso").strip()
    except (GitError, OSError):
        return
    payload: dict[str, Any] = {"intent": intent, "branch": branch, "head": head}
    if intent in (index := core.index()):   # the loop list names it before main holds the record
        payload["title"] = index[intent].title
    if dirty:       # SR-222 EX-8: ``head`` is not the work, so it cannot say the work landed
        payload["uncommitted"] = True
        try:    # what the work was, so it can be seen to have landed
            payload["work"] = _uncommitted_work(core, root)
        except (GitError, OSError, ValueError):
            pass    # only the branch or the owner can say then
    # the merge lets untraced code through for a closed loop, so it asks for the receipt
    ownerstore.record(core.root, core.log_append("events", "intent-closed", payload))


def cmd_done(core: Any, args: argparse.Namespace) -> int:
    from iaso.capture import proof

    root = Path(core.root)
    args.intent = _live_intent(core, args.intent, _session(args, root))
    path, data = _find(root, _session(args, root), args.intent)
    if _held_earlier(core, path, data, args.intent, ("clarify", "plan")):
        return EXIT_FINDINGS    # SR-608: a stale gate re-ran first and did not pass
    data.pop("let_through", None)
    from iaso import levels

    missing = [] if _over(data, "plan") else ["the plan gate has not passed"]
    required = requirements_of(core, args.intent)
    from iaso.understand import verification

    held = _questions_open(core, args.intent)
    owed = {
        # SR-197 EX-2: nothing captured is no proof shown
        "gate.proof": [
            *([] if required else [f"no requirement derives from {args.intent}: no proof to show"]),
            *(f"{row['id']} ({row['title']}): proof {row['why']}"
              for row in _owed(core, required)),
            *(f"{row['id']} ({row['title']}): proof {row['why']} "
              f"(iaso evaluate proof {args.intent}: one evaluator for the intent)"
              for row in proof.unverified(core, required))],
        "gate.untraced": [f"{rel}: untraced source, no requirement owns it (link a requirement)"
                          for rel in _untraced_source(core, root)],
        "gate.assumptions": [
            f"{rid}: assumption unchecked (its check: {check}; record the result with "
            f"iaso intent verify --intent {args.intent} --line {rid} --saw TEXT)"
            for rid, check in verification.unchecked(core, args.intent, data)],
        "gate.questions": [f"question open on {args.intent}'s records: {key}"     # SR-594
                           for key in held]}
    # SR-713: what the owner's recipe skips is left out, never shown: the loop is not closed for
    # the merge check, which looks for each proof itself
    let_through = ["plan (skipped)"] if not _passed(data, "plan") and not missing else []
    if _skips(data, "proof"):
        owed.pop("gate.proof")
        let_through.append("proof (skipped)")
    for check, rows in owed.items():
        if rows and levels.stop(check, "\n".join(rows), root,
                                hint=f"{args.intent} is done with {len(rows)} thing(s) open:",
                                points=rows if check != "gate.questions" else
                                _question_points(core, data, args.intent, held)):
            missing += rows
        elif rows:
            let_through.append(check)
    if missing:
        _draw_proofs(core, data)    # the task the band keeps is the real state, not stale words
        _stop(path, data, "proof shown" if _over(data, "plan") else "the plan gate")
        print(f"iaso: {args.intent} is not done; the intent stays open:", file=sys.stderr)
        for line in missing:
            print(f"  {line}", file=sys.stderr)
        return EXIT_FINDINGS
    if data.get("preview_loop") and (study.folder(root) / (
            living.draft(data["preview_loop"]) + ".md")).is_file():
        # SR-632 EX-5: no delivery was recorded, the last draft is the design the project keeps
        print(f"iaso: the loop's final design: {living.finish(root, data['preview_loop'])}; "
              "commit it with the loop's work")
    _set_stage(root, args.intent, "proven")   # SR-589: code, tests and records locked to landing
    data["stages"]["build"] = {"state": "passed", "at": _now()}
    data.update(tasks=None, stopped=None)   # step proven: the loop is closed, the band one line
    save(path, data)
    reset_head(root, path.parent.parent.name)
    core.log_append("events", "intent-done", {
        "intent": args.intent, "digest": data["digest"],
        **({"changes": data["changes"]} if data.get("changes") else {}),    # no plain recipe's run
        **({"let_through": let_through} if let_through else {})})
    from iaso import stages

    if stages.is_work_copy(root):
        stages.keep_loop(root, data)
    _clean_up(root, path, data)     # first: its scratch files are no uncommitted work
    if not let_through:     # the merge check takes a closed loop for a proven one
        _record_closed(core, root, args.intent)
    from iaso import levels

    levels.loop_ended(root, path.parent.parent.name, data.get("levels") or {})
    later = [row["id"] for row in proof.not_shown(core, required)]     # only after-merge ones left
    print(f"iaso: {args.intent} done: " + (
        f"with only a hint from, or skipped: {', '.join(let_through)}" if let_through else
        "every proof due before the landing shown; still to show after it: " + ", ".join(later)
        if later else "every proof shown") + " (the records stay as they are)")
    _say_hints(core)
    return 0


def cmd_progress(core: Any, args: argparse.Namespace) -> int:
    """The current step's task in the owner's words, and how far it is (SR-291)."""
    root = Path(core.root)
    session = _session(args, root)
    found = [(p, d) for p, d in loops(root, session) if not _passed(d, "build")] if session else []
    if not found:
        # SR-291 EX-7: a workflow's agent may run under another session id (or none): the open
        # loop is the owning session's, so its band moves; two sessions' loops are ambiguous
        found = [(p, d) for p, d in loops(root) if not _passed(d, "build")]
        if len({p.parent.parent.name for p, _ in found}) > 1:
            raise LookupError("intent loops are open in more than one session: "
                              "name the session with --session")
    if not found:
        raise LookupError("no open intent loop in this session: iaso intent open comes first")
    if args.done is not None and args.done < 0 or args.total is not None and args.total < 1:
        raise ValueError("--done is 0 or more and --total 1 or more")
    path, data = found[-1]
    held = data.get("tasks") if isinstance(data.get("tasks"), Mapping) else {}
    data["tasks"] = {"label": args.task, "done": args.done or 0, "total": args.total,
                     "started_at": held.get("started_at") if held.get("label") == args.task
                     else _now(), "left": list(args.left or ())}
    save(path, data)
    total = f"/{args.total}" if args.total else ""
    print(f"iaso: {data['step']}: {args.task} · {args.done or 0}{total}")
    return 0


def _pane(core: Any, data: Mapping[str, Any]) -> dict[str, Any]:
    """SR-305: what the band's loop pane adds to the state: the records of the loop's intent
    (the intent and the requirements and decisions linked to it) by title, and each
    requirement's proof shown or not."""

    intent = data.get("intent")
    index = core.index()
    if not intent or intent not in index:
        return {"records": [], "proofs": []}
    linked = sorted(r.id for r in index.values() if any(
        link.kind in ("derives_from", "decides") and link.target.record == intent
        for link in r.links))
    required = requirements_of(core, intent)
    missing = {row["id"] for row in _owed(core, required)}
    return {"records": [{"id": i, "kind": index[i].kind, "title": index[i].title}
                        for i in [intent, *linked]],
            "proofs": [{"id": i, "title": index[i].title, "shown": i not in missing}
                       for i in required]}


def _clean_up(root: Path, path: Path, data: Mapping[str, Any]) -> None:
    """SR-308: remove the ended loop's own working files: the findings and plan files its gates
    were given, its state file and, when no other loop of its session is open, the session's
    judge results. Records and log entries stay."""
    import shutil

    session = path.parent.parent.name
    for name in data.get("files", ()):
        Path(name).unlink(missing_ok=True)
    plan_review.forget(path)
    path.unlink(missing_ok=True)
    if any(not _passed(d, "build") and not d.get("handed_to") for _, d in loops(root, session)):
        return      # another loop of this session still needs them
    shutil.rmtree(files.results_dir(root, session), ignore_errors=True)


def cmd_status(core: Any, args: argparse.Namespace) -> int:
    root = Path(core.root)
    found = [(p, d) for p, d in loops(root, _session(args, root)) if not _passed(d, "build")
             and not d.get("handed_to")]
    from iaso import stages

    now = stages.describe(root)   # SR-592: the agent learns its stage before a refusal
    if args.as_json:
        emit([{**_with_staleness(core, d), **_pane(core, d), "stage_now": now}
              for _, d in found], True)
        if left := left_in_main(root, _session(args, root)):    # the list says nothing of it
            print(left, file=sys.stderr)
        return 0
    if now and found:
        print(now)
    for _, data in found:
        states = ", ".join(f"{s} " + (
            "skipped" if _skips(data, s) and not _passed(data, s)
            else data["stages"].get(s, {}).get("state", "open")) for s in STAGES)
        print(f"{data.get('intent') or data['digest'].removeprefix('sha256:')[:12]}: {states}")
        # said when the loop opened too: an agent that goes on with the loop never saw that
        if not data.get("intent") and (alone := _explore(root)):
            print("iaso: " + alone.strip())
        _say_skipped_proof(data)
        _say_open(data)
        if data.get("presentation"):
            print("  " + presentation_command(data["presentation"]))
    left = left_in_main(root, _session(args, root))
    if left or not found:
        print(left or "iaso: no intent loop is open")
    from iaso.boundary.landing import _level_models

    if found and (models := _level_models(root)):  # SR-389, DEC-687: the workflows' levels
        print(f"iaso: workflow models {json.dumps(models)}: pass them as `models` to "
              "iaso:intent-build and iaso:land")
    return 0


def presentation_command(held: Mapping[str, str]) -> str:
    import shlex

    return shlex.join(["iaso", "study", "open", held["slug"], "--root", held["worktree"]])


def _checkouts(root: Path) -> list[Path]:
    """This checkout, then the main checkout when this is a worktree (SR-302 EX-2)."""
    from iaso.awareness import gitfiles

    common = gitfiles.common_dir(root)
    main = common.parent if common is not None and common.name == ".git" else root
    return [root, main] if main.resolve() != root.resolve() else [root]


def left_in_main(root: Path, session: str | None) -> str:
    """What to do about this session's open loop that is still in main's checkout while the work
    goes on in the work copy ``root``, or "" (benchmark numer-t, 2027-01-01: a second request went
    on in the first one's work copy, which said that no loop was open and locked no code)."""
    main = _checkouts(root)[1:]
    if not session or not main or not (found := _live(main[0], session)):
        return ""
    digest = _short(found[-1])
    said = (f"iaso: this session's intent loop {digest} is open in main's checkout, at "
            f"{found[-1].get('step') or 'clarify'}, and not in this work copy: its gates and "
            "locks do not count here. ")
    if here := _live(root, session):    # two requests stay apart
        return said + (f"This work copy is for {here[-1].get('intent') or _short(here[-1])}: "
                       "give the other request a work copy of its own (iaso workcopy) and run "
                       f"iaso intent adopt --digest {digest} there")
    return said + ("If you do its work here, run iaso intent adopt --digest "
                   f"{digest} here before you change code; else do that in its own work copy")


def _live(root: Path, session: str) -> list[dict[str, Any]]:
    """This session's loops in ``root`` that are neither built nor handed over."""
    return [d for _, d in loops(root, session)
            if not d.get("handed_to") and not _passed(d, "build")]


def request_for(core: Any, given: str | None) -> str | None:
    """The request a quote counts for. Inside an open loop of this session that is the loop's own,
    or a message the owner sent in it since; the agent does not choose another (benchmark round
    lean, 2027-01-02: a quote with no request was never approved and nobody was told; later an
    old request was named). Outside a loop: ``given``."""
    from iaso.approvals import Refused, find_prompt
    from iaso.capture.records import CaptureError
    from iaso.stale import SESSION_ENV, current_session

    session = own_session() or (current_session(core.root)
                                if any(os.environ.get(n) for n in SESSION_ENV) else None)
    found = next((live for r in _checkouts(Path(core.root)) if (
        live := [d for d in _live(r, session) if d.get("digest")])), None) if session else None
    if not found:
        return given
    if not given:
        return str(found[-1]["digest"])
    try:
        entry = find_prompt(core, given)
    except Refused as exc:
        raise CaptureError(str(exc)) from exc
    if any(entry["digest"] == d["digest"] or entry.get("session") == session
           and str(entry.get("at") or "") >= str(d.get("opened_at") or "~") for d in found):
        return given
    raise CaptureError(f"{given} is a request from before this loop. The loop's own request is "
                       f"{found[-1]['digest']}: leave --prompt out and iaso takes it")


def _short(data: Mapping[str, Any]) -> str:
    return str(data["digest"]).removeprefix("sha256:")[:12]


def _matching(root: Path, args: argparse.Namespace) -> list[tuple[Path, Path, dict[str, Any]]]:
    """The open loops of every checkout that --from-session, --intent and --digest name
    exactly (a drop never takes an unclaimed loop for the intent named)."""
    return [(r, p, d) for r in _checkouts(root) for p, d in loops(r)
            if not d.get("handed_to") and not _passed(d, "build")
            and (not args.from_session or p.parent.parent.name == args.from_session)
            and (not args.intent or d.get("intent") == args.intent)
            and (not args.digest or str(d["digest"]).removeprefix("sha256:").startswith(
                args.digest.removeprefix("sha256:")))]


def cmd_adopt(core: Any, args: argparse.Namespace) -> int:
    """SR-302: take over an open loop of another session: copy it into this session, mark the
    old copy handed over and open the old session's gate. With none here or in main, the loop
    may be in any other work copy, once its session is known to be gone."""
    from iaso import stages
    from iaso.api import open_core
    from iaso.understand.loops import checkouts

    root = Path(core.root)
    session = _session(args, root)
    if session is None:
        print("iaso: name the session that takes the loop over with --session", file=sys.stderr)
        return EXIT_USAGE

    def open_in(roots: list[Path]) -> list[tuple[Path, Path, dict[str, Any]]]:
        return [(r, p, d) for r in roots for p, d in loops(r)
                if not d.get("handed_to") and not _passed(d, "build")
                and (r != root or p.parent.parent.name != session)
                and (not args.from_session or p.parent.parent.name == args.from_session)
                and (not args.intent or d.get("intent") in (None, args.intent))
                and (not args.digest or str(d["digest"]).removeprefix("sha256:").startswith(
                    args.digest.removeprefix("sha256:")))]

    near = _checkouts(root)
    found = open_in(near)
    elsewhere = not found
    if elsewhere:
        seen = {r.resolve() for r in near}
        found = open_in([w.path for w in checkouts(root) if w.path.resolve() not in seen])
    if not found:
        print("iaso: no open loop matches; nothing taken over", file=sys.stderr)
        return EXIT_FINDINGS
    if len(found) > 1:  # never guess: the others may be loops other sessions still run
        print("iaso: more than one open loop matches; name one with --from-session, --intent "
              "or --digest; nothing taken over:", file=sys.stderr)
        for _r, p, d in found:
            print(f"  session {p.parent.parent.name}: {d.get('intent') or 'no intent yet'} "
                  f"({str(d['digest']).removeprefix('sha256:')[:12]})", file=sys.stderr)
        return EXIT_FINDINGS
    old_root, path, data = found[0]
    old_session = path.parent.parent.name
    if args.intent and not data.get("intent") and not _recorded([root, old_root], args.intent):
        print(f"iaso: there is no record {args.intent}; nothing taken over. This loop has no "
              "intent yet: leave --intent out, it takes the one you capture", file=sys.stderr)
        return EXIT_FINDINGS
    if elsewhere and old_session != session and (held_by := _holder(root, old_session)):
        print(f"iaso: {held_by} (its loop is in {old_root}); nothing taken over",
              file=sys.stderr)
        return EXIT_FINDINGS
    if data.get("opening"):   # SR-650: started on an idea: its opening words come along
        from iaso import ideas

        try:
            ideas.taken_over(core, session, data)
        except (OSError, ValueError) as exc:
            print(f"iaso: {exc}; nothing taken over", file=sys.stderr)
            return EXIT_FINDINGS
    mine = loop_path(root, session, data["digest"])
    files.write_json_atomic(mine, {**data, "intent": data.get("intent") or args.intent,
                                "adopted_from": {"root": old_root.as_posix(),
                                                           "session": old_session}})
    files.write_json_atomic(path, {**data, "handed_to": {"root": root.as_posix(),
                                                         "session": session, "at": _now()}})
    from iaso.understand.loops import touch

    if data.get("preview_loop"):
        from iaso.study import comments

        if old_root.resolve() != root.resolve():
            living.carry(old_root, root, data["preview_loop"])
        comments.hand_over(root, data["preview_loop"], old_session, session)
    touch(root)
    for other in _live(root, session) if stages.active(root) else ():
        if other["digest"] != data["digest"]:
            print(f"iaso: this work copy was at work on {other.get('intent') or _short(other)}, "
                  "which is still open: its stage gives way to the loop taken over now. Give "
                  "each request a work copy of its own (iaso workcopy)", file=sys.stderr)
    _carry_stage(root, data.get("intent") or args.intent or "", data)
    held = gate.state(old_root, old_session)
    if held.state == "closed":
        gate.open(open_core(old_root), old_session, held.message_digest, "handover",
                  f"the loop was taken over by session {session}")
    print(f"iaso: {data.get('intent') or 'the loop'} taken over from session {old_session}")
    from iaso.understand import profile

    profile.bind(root, data)
    # opened on an idea: nobody was asked yet
    if not data.get("profile") and data.get("idea") and profile.attended():
        print(json.dumps(profile.ask(mine, str(data["idea"].get("text") or "")),
                         ensure_ascii=False), ASK_PROFILE.split(" Then run")[0], sep="\n")
    return 0


def _holder(root: Path, session: str) -> str:
    """SR-302: why ``session`` may still hold its loop, "" once it is known to be gone."""
    from iaso.understand import backlog
    from iaso.understand.loops import checkouts, claude_sessions

    running = claude_sessions()
    if running is not None and session in running:
        return f"running session {session} holds it"
    ended = any((files.session_dir(w.path, session) / backlog.ENDED).is_file()
                for w in checkouts(root))
    if ended or (running is not None and backlog._killed(session, running)):
        return ""
    return f"can't tell whether session {session}, which holds it, still runs"


def _carry_stage(root: Path, intent: str, data: Mapping[str, Any]) -> None:
    """SR-589: the adopted loop's stage goes with it: the work copy taking it over freezes what
    that stage freezes (a loop opened in main had no stage there). A work copy it leaves keeps
    its lock: only a reopen, a drop or the landing lifts one (SR-590), never a takeover."""
    from iaso import stages

    stage = "build" if _over(data, "plan") else "plan" if _passed(data, "clarify") \
        else "clarify"
    if stages.is_work_copy(root):
        try:
            stages.set_stage(root, intent, stage)
        except (RuntimeError, ValueError, OSError):
            pass   # no git folder here: no stage to keep


def _close_landed(root: Path, intent: str | None, commit: str) -> int:
    """Close a built loop still listed as waiting for its landing: the owner names the commit of
    the default branch it landed with. After-merge checks still owed keep it listed."""
    from iaso.awareness.publish import default_branch
    from iaso.merge import GitError, _git
    from iaso.understand.loops import closed_loops, closed_rows, touch

    if not any(r["intent"] == intent and r["waits"].startswith("the landing of ")
               for r in closed_rows(root)):
        print("iaso: --landed-with takes --intent naming a built loop that waits for its "
              "landing; nothing closed", file=sys.stderr)
        return EXIT_FINDINGS
    core, latest = closed_loops(root)
    base = default_branch(core)
    try:
        sha = _git(core, "rev-parse", "--verify", "--end-of-options",
                   f"{commit}^{{commit}}").strip()
        _git(core, "merge-base", "--is-ancestor", sha, base)
    except (GitError, OSError):
        print(f"iaso: {commit} is not a commit in {base}; nothing closed", file=sys.stderr)
        return EXIT_FINDINGS
    core.log_append("events", "intent-closed",
                    {**latest[str(intent)].payload, "landed_with": sha})
    touch(root)
    print(f"iaso: {intent} closed: it landed with {sha[:12]}")
    return 0


def cmd_drop(core: Any, args: argparse.Namespace) -> int:
    """The owner drops an open loop they no longer want: every copy of it goes (handed-over
    ones too, so no new session reopens it), and the session it held is let go."""
    from iaso.api import open_core
    from iaso.understand.loops import touch

    root = Path(core.root)
    if args.landed_with:
        return _close_landed(root, args.intent, args.landed_with)
    found = _matching(root, args)
    if not found:
        print("iaso: no open loop matches; nothing dropped", file=sys.stderr)
        return EXIT_FINDINGS
    if len(found) > 1:  # never guess: the others may be loops other sessions still run
        print("iaso: more than one open loop matches; name one with --from-session, --intent "
              "or --digest; nothing dropped:", file=sys.stderr)
        for _r, p, d in found:
            print(f"  session {p.parent.parent.name}: {d.get('intent') or 'no intent yet'} "
                  f"({str(d['digest']).removeprefix('sha256:')[:12]})", file=sys.stderr)
        return EXIT_FINDINGS
    _r, path, data = found[0]
    holders = []  # every session that held a copy, the one it was taken over from too
    for r in _checkouts(root):
        for p, d in loops(r):
            if d.get("digest") == data["digest"]:
                plan_review.forget(p)
                p.unlink(missing_ok=True)
                holders.append((r, p.parent.parent.name))
        touch(r)
    from iaso import stages

    for r in {_r, *(r for r, _ in holders)}:
        stages.close(r, landed=False)   # SR-589: a dropped loop leaves nothing locked either
    for r, held_by in holders:
        reset_head(r, held_by)
        held = gate.state(r, held_by)
        if held.state == "closed":
            gate.open(open_core(r), held_by, held.message_digest, "handover",
                      "the owner dropped the loop")
    print(f"iaso: {data.get('intent') or 'the loop'} of session {path.parent.parent.name} dropped")
    if data.get("idea"):   # SR-649: what becomes of the idea is the owner's to say
        from iaso import ideas

        try:
            print("\n".join(ideas.dropped(root, data["idea"]["id"])))
        except (OSError, ValueError) as exc:
            print(f"iaso: its idea is not back on the list: {exc}", file=sys.stderr)
    return 0


def cmd_reopen(core: Any, args: argparse.Namespace) -> int:
    from iaso import stages

    root = Path(core.root)
    session = _session(args, root)
    kept = stages.kept_loop(root, args.intent)      # the stage's next write drops it
    got = stages.reopen(root, args.intent, args.to, args.reason, session=session)
    print(f"iaso: {got.intent} reopened at {got.to}; reason recorded; built work is kept")
    held = [(p, d) for r in _checkouts(root) for p, d in loops(r)
            if d.get("intent") == args.intent and not d.get("handed_to")]
    if kept and not held:   # forge-j, 2027-01-01: closed by ``done``, so every gate refused it
        held = [(loop_path(root, session or files.CLI_SESSION, kept["digest"]), kept)]
    if held:
        path, data = next((h for h in held if h[0].parent.parent.name == session), held[-1])
        for stage in STAGES[STAGES.index(got.to):]:
            data["stages"][stage] = {"state": "open"}
        path.parent.mkdir(parents=True, exist_ok=True)
        save(path, data)
    else:
        print("iaso: its loop is gone, so no gate runs on it: tell the owner that /iaso intent "
              "with their words opens one again")
    if got.changed:
        print("iaso: frozen files changed by other means: " + ", ".join(got.changed[:8]))
    print(f"question for the owner: {got.questions[0]}")
    return 0


def run(command: str, argv: list[str]) -> int:
    if not argv or argv[0] not in LOOP_VERBS:
        from iaso.capture import cli as capture_cli

        return int(capture_cli.run(command, argv) or 0)
    parser = argparse.ArgumentParser(
        prog="iaso intent",
        description="The intent loop: open it on the owner's /iaso intent <words>, record "
                    "each stage's judge gate, call it done once every proof is shown, or list "
                    "the open loops. Confirms nothing.")
    verbs = parser.add_subparsers(dest="verb", required=True)
    opener = verbs.add_parser("open")
    opener.add_argument("--wait", action="store_true", help="(always waits)")
    opener.add_argument("--timeout", type=float, default=None)
    opener.add_argument("--levels", action="append", default=[], metavar="NAME=LEVEL|PRESET",
                        help="how hard iaso's checks bite in this loop (repeat; iaso levels "
                             "lists them)")
    opener.add_argument("--models", default="", help="the models the loop will run on")
    opener.add_argument("--profile", default="", metavar="NAME",
                        help="what you recommend in the question the loop opens with: trial, "
                             "landing, full or a recipe of the owner's")
    opener.add_argument("--ask-again", action="store_true",
                        help="put that question again: the owner wants another profile")
    opener.add_argument("--why", default="", help="why you recommend it, in one short sentence")
    gater = verbs.add_parser("gate")
    gater.add_argument("stage", choices=("clarify", "plan"))
    gater.add_argument("--intent", required=True, metavar="INT-###")
    gater.add_argument("--findings", required=True, metavar="FILE",
                       help="JSON list of {level: high|medium|low, what}")
    gater.add_argument("--preview-file", type=Path, metavar="MARKDOWN",
                       help="publish and open this design preview when the plan passes")
    gater.add_argument("--go", action="store_true",
                       help="the owner said go: the coverage findings left become assumptions")
    gater.add_argument("--no-sketch", metavar="REASON",
                       help="why this loop has no design sketch, in one line")
    sketcher = verbs.add_parser("sketch", help="show the owner the design before the clarify "
                                               "gate; again after each correction")
    sketcher.add_argument("--intent", required=True, metavar="INT-###")
    sketcher.add_argument("--file", type=Path, required=True, metavar="MARKDOWN")
    sketcher.add_argument("--reason", required=True, metavar="TEXT",
                          help="why this loop gets a sketch, in one line")
    review = verbs.add_parser("review-plan", help="read the inputs bound to a plan review")
    review.add_argument("--intent", required=True)
    review.add_argument("--preview-file", type=Path,
                        help="with --plan-file; the reviewer names neither: the last ones count")
    review.add_argument("--findings", metavar="FILE",
                        help="the last review's answer, when the reviewer did not save it: the "
                             "next one checks it and reads only what changed since")
    for sub in (gater, review):
        sub.add_argument("--plan-file", type=Path)
        sub.add_argument("--baseline", help="full Git commit ID of a recovered historical baseline")
        sub.add_argument("--baseline-source", action="append", default=[], metavar="PATH")
    delivery = verbs.add_parser("delivery", help="attach the delivered comparison to the plan")
    delivery.add_argument("--intent", required=True)
    delivery.add_argument("--revision", required=True)
    delivery.add_argument("--file", type=Path, required=True)
    delivery.add_argument("--source", action="append", required=True, metavar="PATH")
    verify = verbs.add_parser("verify", help="show or change the verification plan (SR-620)")
    verify.add_argument("--intent", required=True, metavar="INT-###")
    verify.add_argument("--show", action="store_true")
    verify.add_argument("--ask", metavar="QUESTION",
                        help="with --show: your own short question, for a plan too long to ask")
    verify.add_argument("--line", metavar="ID", help="the requirement or assumption to change")
    verify.add_argument("--check")
    verify.add_argument("--by")
    verify.add_argument("--when")
    verify.add_argument("--env", action=argparse.BooleanOptionalAction, default=None,
                        help="whether the assumption depends on the real environment (a terminal "
                        "UI, another host or OS), and so needs a probe")
    verify.add_argument("--probe-summary", "--saw", metavar="TEXT",
                        help="what the line's check or probe showed")
    verify.add_argument("--probe-output", metavar="FILE")
    verify.add_argument("--runs-on", help="where the probe runs: this-machine, cloud-vm, "
                        "docker or unavailable (SR-622)")
    verify.add_argument("--ask-skip", action="store_true",
                        help="print the question asking the owner to skip this line's probe")
    verify.add_argument("--reason")
    verify.add_argument("--cost")
    verify.add_argument("--unchecked")
    doner = verbs.add_parser("done")
    doner.add_argument("--intent", required=True, metavar="INT-###")
    reopener = verbs.add_parser("reopen", help="go back a stage, with a reason; undoes nothing")
    reopener.add_argument("--intent", required=True, metavar="INT-###")
    reopener.add_argument("--to", required=True, choices=("clarify", "plan", "build"))
    reopener.add_argument("--reason", required=True, metavar="TEXT")
    verbs.add_parser("status")
    asker = verbs.add_parser("questions", help="the open questions on an intent's records")
    asker.add_argument("--intent", required=True)
    progress = verbs.add_parser("progress", help="the current step's task, as the band draws it")
    progress.add_argument("--task", required=True, metavar="WORDS")
    progress.add_argument("--done", type=int, default=None)
    progress.add_argument("--total", type=int, default=None)
    progress.add_argument("--left", action="append", metavar="WORDS",
                          help="a task still to do (repeat); the loop pane names them")
    adopter = verbs.add_parser("adopt")
    dropper = verbs.add_parser("drop", help="the owner drops an open loop; on their word only")
    for sub in (adopter, dropper):
        sub.add_argument("--from-session", default=None)
        sub.add_argument("--intent", default=None, metavar="INT-###")
        sub.add_argument("--digest", default=None)
    dropper.add_argument("--landed-with", default=None, metavar="COMMIT",
                         help="close a built loop (--intent) that landed through another "
                              "branch, naming that commit; on the owner's word only")
    for sub in verbs.choices.values():
        add_common(sub)
        sub.add_argument("--session", default=None)
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return int(exc.code) if isinstance(exc.code, int) else EXIT_USAGE
    from iaso.api import open_core

    core = open_core(resolve_root(args.root))
    try:
        return {"open": cmd_open, "gate": cmd_gate, "done": cmd_done, "status": cmd_status,
                "progress": cmd_progress, "adopt": cmd_adopt, "drop": cmd_drop,
                "questions": cmd_questions,
                "review-plan": cmd_review_plan, "reopen": cmd_reopen, "delivery": cmd_delivery,
                "verify": cmd_verify, "sketch": sketch.cmd_sketch}[
            args.verb](core, args)
    except (LookupError, ValueError) as exc:
        print(f"iaso: {exc}", file=sys.stderr)
        return EXIT_FINDINGS if isinstance(exc, LookupError) else EXIT_USAGE
