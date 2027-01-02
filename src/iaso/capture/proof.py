"""A requirement's proof (SR-127, DEC-037): how the owner will see it working, and the evidence
once it has run.

``proof`` is ``{plan, kind}``: the plan says, matched to what changed, how the owner will see
the change working (a UI change: a live session capture; a hook: the hook firing and its
output; a CLI change: the command and its output); ``kind`` is one of ``KINDS``. ``evidence``
is ``{at, summary, where, passed}``: when it ran, what it showed, the path or link of the
captured output, and whether it showed the change working.

Both are the agent's notes, never the owner's word: they stay out of the record hash
(``model.UNHASHED``), so recording them neither confirms nor unconfirms anything. A missing
proof is named (``iaso show``, ``iaso merge-check``); it holds only a merge into the default
branch that delivers the requirement (an incoming commit's SR trailer), until the agent has
shown it working and the owner confirmed it (SR-260, DEC-256, DEC-257).

The owner's confirmation (DEC-257): ``iaso proof SR-### --ask`` (the agent, once the evidence
passed) files a pending question in ``.iaso/session/<session>/proof_questions.json`` and
prints the question-tool JSON; the question-answer hook tags the owner's answer to it with
``proof: {record, hash, evidence_at}`` (``owner_confirmed`` reads it). The agent writes that
log entry only through the hook.

A proof that can only be shown once its branch is in the default branch (a live session of
the plugin reloaded from main) is agreed as post-merge when it is chosen (SR-341):
``post_merge: true`` in the proof. The merge check does not hold on it; the landing names it
and the next turn tells the agent to show it and ask the owner.

``iaso proof SR-### [--plan TEXT] [--kind KIND] [--post-merge | --no-post-merge]``
``iaso proof SR-### --evidence PATH_OR_LINK --summary TEXT (--passed | --failed)``
``iaso proof SR-### --ask`` puts "Did you see it working?" to the owner.
``iaso proof SR-###`` alone prints the proof.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import shlex
import sys
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from iaso import ownerstore
from iaso.capture.records import CaptureError, only
from iaso.normalize import scrub_paths

if TYPE_CHECKING:
    from iaso.api import Core
    from iaso.contracts import Record

KINDS = ("live-session", "hook", "command", "other")
NOT_SHOWN = "not shown working yet"
WAITING = "waiting for the owner's check"   # a guided check not answered yet (``not_shown``)
QUESTIONS_FILE = "proof_questions.json"
VERIFIED = "proof-verified"
NOT_VERIFIED = "proof-not-verified"
OVERRULED = "proof-overruled"
UNCHECKED = "proof-unchecked"   # SR-472: the evaluator ended on could not check
YES = "Yes, I saw it working"
NO = "No, not yet"
COULDNT_RUN = "I couldn't run it"   # SR-472: the guided check's third answer
EVALUATOR_OPTION = "An independent evaluator checks it for me"   # the loop's proof question
# report-fe984f8c: the last line of an opening request that picks the evaluator
REQUEST_PICK = "Evaluator: yes"


def _flat(value: Any) -> str:
    return " ".join(str(value or "").split())


def proof_entry(raw: Any, name: str = "proof") -> dict[str, str]:
    """The checked ``{plan, kind}`` of a capture document's or a command's proof."""
    if not isinstance(raw, Mapping):
        raise CaptureError(f"{name} must be a mapping with plan and kind")
    only(("plan", "kind", "post_merge", "post_merge_reason", "evaluator", "owner"), raw, name)
    plan = _flat(raw.get("plan"))
    kind = _flat(raw.get("kind")) or "other"
    if not plan:
        raise CaptureError(f"{name} needs a plan: how the owner will see it working")
    if kind not in KINDS:
        raise CaptureError(f"{name}.kind is one of {', '.join(KINDS)}")
    entry: dict[str, Any] = {"plan": plan, "kind": kind}
    if raw.get("post_merge") is True:  # SR-341: shown only once the branch has landed
        entry["post_merge"] = True
        if _flat(raw.get("post_merge_reason")):    # the reason the owner agreed to
            entry["post_merge_reason"] = _flat(raw.get("post_merge_reason"))
    if raw.get("evaluator") is True:    # DEC-469: the owner's pick lives on this proof
        entry["evaluator"] = True
    if raw.get("owner") == "ui":    # SR-472: only the owner's eyes or hands can judge it
        entry["owner"] = "ui"
    return entry


def owner_judges(record: Record) -> bool:
    """SR-472: the proof is for the owner's eyes or hands (UI, wording, hands-only), judged
    on the evaluator's captures first."""
    return (proof_of(record) or {}).get("owner") == "ui"


def evaluator_picked(record: Record, core: Core | None = None) -> bool:
    """SR-396: whether the owner picked the independent evaluator for ``record``'s proof;
    SR-434: with ``core``, also whenever their standing choice is on."""
    proof = proof_of(record)
    if proof is not None and proof.get("evaluator") is True:
        return True
    if core is None:
        return False
    from iaso.capture import evaluatorpref

    return proof is not None and evaluatorpref.always(core)


def request_picks_evaluator(text: str) -> bool:
    """Whether the last line of ``text`` is exactly ``Evaluator: yes`` (the owner's choice of
    one exact line): no other wording is read, so anything else gets the owner asked."""
    return text.rstrip().split("\n")[-1] == REQUEST_PICK


def _owner_said(core: Core, session: str) -> list[Mapping[str, Any]]:
    """What the host's prompt hook recorded the owner typing in ``session``. A turn the agent
    recorded never counts (SR-210)."""
    from iaso import ideas
    from iaso.approvals import is_owner_entry

    said: list[Mapping[str, Any]] = []
    for line in core.paths.prompt_lines():
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if isinstance(entry, Mapping) and entry.get("session") == session \
                and entry.get("via") == "hook" and is_owner_entry(entry) \
                and not ideas.in_passing(entry):   # SR-646: an idea chooses nothing
            said.append(entry)
    return said


def _typed_since(core: Core, session: str, since: str) -> bool:
    """Whether the owner's last message after ``since`` that names the evaluator picks it with
    the exact line. A message that opens a loop picks for that loop alone (``_bound_pick``)."""
    from iaso.understand import clarify

    named = [str(e.get("text")) for e in sorted(_owner_said(core, session),
                                                key=lambda e: str(e.get("at") or ""))
             if str(e.get("at") or "") >= since
             and clarify.commanded_words(str(e.get("text"))) is None
             and "evaluat" in str(e.get("text")).lower()]
    return bool(named) and request_picks_evaluator(named[-1])


def _picked_in_request(core: Core, session: str, digest: str) -> bool:
    """report-fe984f8c: the loop's opening request picks the evaluator, and no later message of
    the owner's names it without picking it."""
    from iaso.understand import clarify

    said = _owner_said(core, session)
    opening = [e for e in said if e.get("digest") == digest
               and "sha256:" + hashlib.sha256(str(e.get("text")).encode("utf-8")).hexdigest()
               == digest and clarify.commanded_words(str(e.get("text"))) is not None
               and request_picks_evaluator(str(e.get("text")))]
    if not opening:
        return False
    since = min(str(e.get("at") or "") for e in opening)
    return all(request_picks_evaluator(str(e.get("text"))) for e in said
               if e.get("digest") != digest and str(e.get("at") or "") >= since
               and "evaluat" in str(e.get("text")).lower())


def intents_of(core: Core, sr_id: str) -> list[tuple[str | None, str]]:
    """``(intent, the digest prefix of the request it was captured from)`` for each intent
    the requirement derives from."""
    index = core.index()
    out: list[tuple[str | None, str]] = []
    for link in index[sr_id].links if sr_id in index else ():
        target = index.get(link.target.record or "")
        if link.kind == "derives_from" and target is not None and target.kind == "intent":
            out.append((str(target.id), str(target.fields.get("prompt") or "")))
    return out


def _bound_pick(core: Core, session: str, held: Sequence[Mapping[str, Any]],
                intent: str | None, prompt: str, declined: Sequence[str]) -> bool:
    """Whether the request that opened this intent's own loop picked the evaluator: the loop
    claimed by ``intent``, else an unclaimed one opened by the request it was captured from."""
    prefix = prompt.removeprefix("sha256:")
    own = [d for d in held
           if (intent is not None and d.get("intent") == intent)
           or (d.get("intent") is None and prefix
               and str(d.get("digest")).removeprefix("sha256:").startswith(prefix))]
    if not own:
        return False
    loop = own[-1]
    return not any(at >= str(loop.get("opened_at") or "") for at in declined) \
        and _picked_in_request(core, session, str(loop.get("digest")))


def is_evaluator_option(label: Any) -> bool:
    """report-0ac085dc: whether a question's option is the evaluator's: iaso's label, whatever
    its case or end punctuation and whatever mark the agent put after it ("(Recommended)"), so
    the owner's pick registers."""
    bare = re.sub(r"\s*\([^()]*\)\s*$", "", " ".join(str(label or "").split()))
    return bare.rstrip(" .!").casefold() == EVALUATOR_OPTION.casefold()


def _evaluator_answers(core: Core, session: str) -> list[tuple[str, bool]]:
    """``(at, picked)`` for each of ``session``'s question-tool answers to a question offering
    the evaluator, oldest first: picked unless the answer is another option's label. A loop
    opened in main keeps its answers in main's log, so every checkout's log is read."""
    from iaso.api import open_core
    from iaso.understand import cmd_intent

    found: list[tuple[str, bool]] = []
    for n, checkout in enumerate(cmd_intent._checkouts(Path(core.root))):
        for e in (core if n == 0 else open_core(checkout)).events():
            if e.kind != "question-answer" or e.payload.get("session") != session \
                    or e.payload.get("non_answer") \
                    or e.payload.get("via") != "question-tool":
                continue
            labels = [o.get("label") for o in e.payload.get("options") or []
                      if isinstance(o, Mapping)]
            # shortcut: a free-text answer counts as a pick unless it is another option's
            # label; judge the answer if a free-text "no" is ever taken as a pick
            offered = {label for label in labels if is_evaluator_option(label)}
            if offered:
                found.append((e.at, e.payload.get("answer") not in set(labels) - offered))
    return found


def require_owner_to_clear(core: Core, record: Record) -> None:
    """report-59f4d97f: an agent never clears the owner's pick of the evaluator (their answer,
    their opening request's ``Evaluator: yes``, or their standing choice): ``--no-evaluator``
    is refused unless the owner, in this session and since its open loop opened, answered a
    question offering the evaluator with another option. A proof the evaluator could not check
    goes to the owner as a guided check instead (SR-397 EX-3)."""
    from iaso.stale import current_session
    from iaso.understand import cmd_intent

    if not evaluator_picked(record, core):
        return
    root = Path(core.root)
    session = cmd_intent.own_session() or current_session(root)
    held = [d for _, d in cmd_intent.loops(root, session)
            if not d.get("handed_to") and not cmd_intent._passed(d, "build")]
    since = str(held[-1].get("opened_at") or "") if held else ""
    if any(not picked and at >= since for at, picked in _evaluator_answers(core, session)):
        return
    raise CaptureError(f"the owner picked the independent evaluator for {record.id}; only their "
                       "own answer clears it. When the evaluator could not check, give them "
                       f"the guided check (iaso proof {record.id} --guided SCRIPT --expect ... "
                       f"--failure ...) and ask them (iaso proof {record.id} --ask)")


def require_pick(core: Core, targets: Sequence[tuple[str | None, str]] = ()) -> None:
    """SR-396 EX-3: a new evaluator pick is refused unless the owner, in this session and since
    its open loop opened, answered a question offering the evaluator or typed the exact line,
    or, for every one of ``targets`` (``intents_of``), the request that opened that intent's
    loop picked it. A loop opened in main keeps its answers in main's log, so that log is read
    too."""
    from iaso.capture import evaluatorpref
    from iaso.stale import current_session
    from iaso.understand import cmd_intent

    if evaluatorpref.always(core):     # SR-434: the owner's standing choice is the pick
        return
    root = Path(core.root)
    # DEC-667: an agent reads its own session only; no setting points it at another's pick
    session = cmd_intent.own_session() or current_session(root)
    held = [d for _, d in cmd_intent.loops(root, session)
            if not d.get("handed_to") and not cmd_intent._passed(d, "build")]
    since = str(held[-1].get("opened_at") or "") if held else ""
    declined: list[str] = []
    for at, picked in _evaluator_answers(core, session):
        if not picked:
            declined.append(at)
        elif at >= since:
            return
    if since and _typed_since(core, session, max([since, *declined])):
        return
    if targets and all(_bound_pick(core, session, held, intent, prompt, declined)
                       for intent, prompt in targets):
        return
    raise CaptureError("the owner did not pick the evaluator in this loop: offer it at the "
                       f'proof question (first option "{EVALUATOR_OPTION}") and set it only '
                       "on their answer, or on a message of theirs whose last line is exactly "
                       f'"{REQUEST_PICK}" (the way without a question picker); a pick of an '
                       "earlier loop does not carry over")


def post_merge(record: Record) -> bool:
    """SR-341: whether ``record``'s proof was agreed as shown only after its branch lands."""
    proof = proof_of(record)
    return proof is not None and proof.get("post_merge") is True


def proof_of(record: Record) -> Mapping[str, Any] | None:
    raw = record.fields.get("proof")
    return raw if isinstance(raw, Mapping) else None


def evidence_of(record: Record) -> Mapping[str, Any] | None:
    raw = record.fields.get("evidence")
    return raw if isinstance(raw, Mapping) else None


def shown_working(record: Record) -> bool:
    """Whether the evidence recorded for ``record`` showed it working."""
    evidence = evidence_of(record)
    return evidence is not None and evidence.get("passed") is True


# SR-127 EX-1: code that changes what Claude Code draws (iaso's panel: the mod's modules). A
# requirement implemented there is shown working by a live session capture of the drawing.
DRAWN_UNDER = "plugin/hooks/"
DRAWN_SUFFIXES = (".tsx", ".ts")
DRAWN_NOT = ("guard.gen.ts",)     # the mod's guard table: no drawing


def draws(path: str) -> bool:
    """Whether the repository path ``path`` is code that changes what Claude Code draws."""
    path = path.replace("\\", "/")
    return (path.startswith(DRAWN_UNDER) and path.endswith(DRAWN_SUFFIXES)
            and not path.endswith(DRAWN_NOT))


def kind_hint(record: Record) -> str | None:
    """SR-127 EX-1: the line naming a requirement implemented by code that changes what Claude
    Code draws whose proof is not a live session capture (never a hold), or None."""
    if record.kind != "requirement":
        return None
    drawn = [link.target.path for link in record.links
             if link.kind == "implemented_by" and link.target.path and draws(link.target.path)]
    proof = proof_of(record)
    if not drawn or (proof is not None and proof.get("kind") == "live-session"):
        return None
    return (f"{record.id} changes what Claude Code draws ({drawn[0]}): its proof is a live "
            f"session capture showing the drawing (iaso proof {record.id} --plan ... "
            "--kind live-session)")


def proof_lines(record: Record, *, guided_seen: bool = False) -> list[str]:
    """``iaso show``'s proof lines of a requirement (none for other kinds)."""
    if record.kind != "requirement":
        return []
    rid = record.id
    proof = proof_of(record)
    lines = [f"{rid} proof ({_flat(proof.get('kind')) or 'other'}"
             f"{', post-merge' if proof.get('post_merge') is True else ''}"
             f"{', evaluator' if proof.get('evaluator') is True else ''}): "
             f"{_flat(proof.get('plan'))}"
             if proof else f"{rid} proof: none planned"]
    evidence = evidence_of(record)
    if evidence is None:
        lines.append(f"{rid} evidence: {NOT_SHOWN}")
    else:
        verdict = "shown working" if evidence.get("passed") is True or guided_seen else \
            "guided check for the owner" if evidence.get("guided") else "did NOT show it working"
        lines.append(f"{rid} evidence ({verdict}, {_flat(evidence.get('at'))}): "
                     f"{_flat(evidence.get('summary'))}")
        lines.append(f"{rid} evidence at: {_flat(evidence.get('where'))}")
    return lines


# --------------------------------------------------------------------------- the guided check


def _digest(root: Any, where: str) -> str | None:
    try:
        data = (Path(root) / where).read_bytes()
    except OSError:
        return None
    return hashlib.sha256(data).hexdigest()


CHECK_LINES = 150   # the script lines the question shows
# shortcut: a deny list of the obvious ways a script harms the owner's machine, not a sandbox;
# the owner reads the script in the question before running it
HARMFUL = re.compile(
    r"\bsudo\b|\bmkfs|\bdd\s+if=|>\s*/dev/sd|\bshutdown\b|\breboot\b|\bgit\s+push\b"
    r"|\b(curl|wget|scp|ssh|nc)\b|\bprintenv\b|\.ssh\b|secrets"
    r"|\brm\s+(-[a-zA-Z]+\s+)*-[a-zA-Z]*[rR][a-zA-Z]*\s+(-\S+\s+)*[\"']?(/|~|\.|\$HOME|\$\{HOME|\$REPO)")


# report-16fc558a: iaso's own first lines of a guided check that runs iaso. They make `iaso`
# the checkout's own tool under a python that can load it (the git hooks it installs use the
# same one), stop the script loudly when it cannot run (a hook dying on "No module named iaso"
# reads as the refusal the owner was told to expect), and cut the script off from the real
# repository's plugin, home and git settings.
GUIDED_PRELUDE = r"""# iaso guided check: iaso's own lines, keep them as they are
unset IASO_PLUGIN_ROOT CLAUDE_PLUGIN_DATA IASO_HOME GIT_DIR GIT_WORK_TREE GIT_INDEX_FILE
unset GIT_COMMON_DIR GIT_OBJECT_DIRECTORY GIT_ALTERNATE_OBJECT_DIRECTORIES GIT_NAMESPACE
unset GIT_PREFIX GIT_CEILING_DIRECTORIES
export GIT_CONFIG_GLOBAL=/dev/null
iaso_check_stop() {
  echo "CHECK COULD NOT RUN: $1. This is not the result of the check." >&2
  exit 97
}
IASO_CHECK_REPO=$(git rev-parse --show-toplevel 2>/dev/null) \
  || iaso_check_stop "run it from inside the repository"
if [ -d "$IASO_CHECK_REPO/src/iaso" ]; then
  IASO_CHECK_MAIN=$(cd "$IASO_CHECK_REPO" 2>/dev/null \
    && cd "$(git rev-parse --git-common-dir 2>/dev/null)/.." 2>/dev/null && pwd)
  export PYTHONPATH="$IASO_CHECK_REPO/src${PYTHONPATH:+:$PYTHONPATH}"
  IASO_CHECK_PY=
  for p in "$IASO_CHECK_REPO/.venv/bin/python" "$IASO_CHECK_MAIN/.venv/bin/python" \
      "$(command -v python3)" "$(command -v python)"; do
    if [ -x "$p" ] && "$p" -c "import iaso.cli" 2>/dev/null; then IASO_CHECK_PY=$p; break; fi
  done
  [ -n "$IASO_CHECK_PY" ] || iaso_check_stop \
    "no python here can run iaso from $IASO_CHECK_REPO/src (tried .venv, python3, python)"
  IASO_CHECK_BIN=$(mktemp -d)
  printf '#!/bin/sh\nexec "%s" -m iaso "$@"\n' "$IASO_CHECK_PY" > "$IASO_CHECK_BIN/iaso"
  for p in python python3; do   # the project's interpreter, which has pytest
    printf '#!/bin/sh\nexec "%s" "$@"\n' "$IASO_CHECK_PY" > "$IASO_CHECK_BIN/$p"
  done
  printf '#!/bin/sh\nexec "%s" -m pytest "$@"\n' "$IASO_CHECK_PY" > "$IASO_CHECK_BIN/pytest"
  chmod +x "$IASO_CHECK_BIN/iaso" "$IASO_CHECK_BIN/python" "$IASO_CHECK_BIN/python3" \
    "$IASO_CHECK_BIN/pytest"
  export PATH="$IASO_CHECK_BIN:$PATH"
fi
iaso --version >/dev/null 2>&1 || iaso_check_stop "the iaso command does not run here"
# iaso guided check: end of iaso's own lines
"""
_IASO_STOP = ('iaso --version >/dev/null 2>&1 || iaso_check_stop '
              '"the iaso command does not run here"\n')
# a script that runs python or pytest but no iaso gets the project's interpreter (system
# python3 may lack pytest), without the stop for an iaso command it never calls
PYTHON_PRELUDE = GUIDED_PRELUDE.replace(_IASO_STOP, "")
_RUNS_IASO = re.compile(r"(?m)(?:^|[\s;&|(`])iaso\s+[a-z-]")
_RUNS_PYTHON = re.compile(r"(?m)(?:^|[\s;&|(`])(?:python3?|pytest)\s")
# any python, any installed copy
_OWN_WRAPPER = re.compile(r"-m\s+iaso\b|\b(?:bin|scripts)/iaso\b")
_HOOKS_INSTALL = re.compile(r"\bhooks\s+install\b")
_LANDING_HOOK_GONE = re.compile(r"\brm\s+(-f\s+)?\S*hooks/post-commit")


def with_prelude(text: str) -> str:
    """``text`` with ``GUIDED_PRELUDE`` after its ``#!`` line when it runs iaso, else
    ``PYTHON_PRELUDE`` when a line that is no comment runs python or pytest; unchanged when it
    holds either already or runs none of them."""
    if GUIDED_PRELUDE in text or PYTHON_PRELUDE in text:
        return text
    if _RUNS_IASO.search(text):
        prelude = GUIDED_PRELUDE
    elif _RUNS_PYTHON.search(re.sub(r"(?m)^\s*#.*$", "", text)):
        prelude = PYTHON_PRELUDE
    else:
        return text
    first, sep, rest = text.partition("\n")
    if first.startswith("#!"):
        return first + sep + prelude + rest
    return prelude + text


def guided_faults(text: str) -> str:
    """Why the script ``text`` is no guided check to offer, read without running it; ``""``
    when nothing is found (report-16fc558a)."""
    own = text.replace(GUIDED_PRELUDE, "").replace(PYTHON_PRELUDE, "")
    body = re.sub(r"(?m)^\s*#.*$", "", own)   # a comment satisfies and breaks no check below
    # comments and here-documents included: a "#" line there may still be written out and run
    if found := HARMFUL.search(own):
        return f"it holds '{found.group(0)}', which a check may not run"
    if _OWN_WRAPPER.search(body):
        return ("it calls python -m iaso itself: on the owner's shell that python may not "
                "have iaso and the failure reads as a result; call plain iaso under iaso's "
                "own first lines")
    if _RUNS_IASO.search(body) and GUIDED_PRELUDE not in text:
        return ("it runs iaso without iaso's own first lines, which make iaso the checkout's "
                "tool and stop loudly when it cannot run; put these right after the #! "
                "line:\n" + GUIDED_PRELUDE)
    if _HOOKS_INSTALL.search(body) and not _LANDING_HOOK_GONE.search(body):
        return ("it runs iaso hooks install and keeps the post-commit hook, so a merge in "
                "its throwaway repository starts the landing job; remove that repository's "
                ".git/hooks/post-commit right after the install (rm -f)")
    return ""


def _open_to_guided(core: Core, record: Any) -> None:
    """SR-472: a guided check is for a proof checked by hand, or one whose picked evaluator
    last ended on could not check (or whose verdict the owner overruled), nothing else."""
    if evaluator_said_no(core, record):
        raise CaptureError(f"{record.id}: the evaluator said not verified; no guided check is "
                           "offered for it. Fix it and run the evaluator again")
    if not evaluator_picked(record, core):
        return
    # SR-472: the builder writes the script the evaluator then runs; only a verdict closes it
    if _last_verdict(core, record) in (VERIFIED, NOT_VERIFIED):
        raise CaptureError(f"{record.id}: the evaluator is picked and has not ended on could "
                           f"not check for these words: run iaso evaluate proof {record.id}")


def _outcomes(core: Core, kinds: Sequence[str], record_id: str) -> list[Any]:
    """The entries of ``kinds`` on ``record_id``, in order. What lets a proof go further (the
    evaluator's yes, or its could not check) counts only with a receipt or from the shared
    default branch: anyone can write a file of that shape."""
    named = [e for e in core.events() if e.kind in kinds and e.payload.get("record") == record_id]
    own = {e.name for e in ownerstore.counted(
        core.root, [e for e in named if e.kind in (VERIFIED, UNCHECKED)])}
    return [e for e in named if e.kind not in (VERIFIED, UNCHECKED) or e.name in own]


def _last_verdict(core: Core, record: Record) -> str | None:
    last = None
    for entry in _outcomes(core, (VERIFIED, NOT_VERIFIED, OVERRULED, UNCHECKED), record.id):
        if entry.payload.get("hash") == record.hash:
            last = entry.kind
    return last


def set_guided(core: Core, sr_id: str, script: str, expect: str, failure: str,
               why: str = "") -> Record:
    """SR-472: record the guided check of a proof the owner runs by hand: a script in the
    repository, what working and failure look like. It shows nothing yet (``passed`` false);
    only the owner's yes to ``question_of`` it does (``seen_by_owner``)."""
    from iaso.capture.records import record_fields

    record = _requirement(core, sr_id)
    _open_to_guided(core, record)
    where = _where(core, script)
    digest = _digest(core.root, where)
    if digest is None:
        raise CaptureError(f"--guided {script}: a script file in the repository")
    found = HARMFUL.search((Path(core.root) / where).read_text(encoding="utf-8",
                                                               errors="replace"))
    if found:
        raise CaptureError(f"--guided {script}: the owner is not asked to run a script holding "
                           f"'{found.group(0)}'; a check only reads and works in its own "
                           "temporary folder")
    expect, failure = _flat(expect), _flat(failure)
    if not expect or not failure:
        raise CaptureError("--guided needs --expect (what working looks like) and --failure "
                           "(what would mean it failed)")
    fault = guided_faults((Path(core.root) / where).read_text(encoding="utf-8",
                                                              errors="replace"))
    if fault:
        raise CaptureError(f"--guided {script}: {fault}")
    fields = record_fields(record)
    fields["evidence"] = {
        "at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"), "where": where,
        # report-ab5528c0: a check nobody ran yet reads as waiting, not as a failure
        "summary": f"Guided check, not run yet. Working looks like: {expect} "
                   f"It failed if: {failure}", "passed": False,
        "guided": {"expect": expect, "failure": failure, "digest": digest,
                   **({"why": _flat(why)} if _flat(why) else {})}}
    core.write_record("requirement", fields, record.body, record_id=record.id)
    return core.index()[record.id]


def guided_question(record: Any, root: Any) -> str | None:
    """The question of ``record``'s guided check; None when it has none or its script is no
    longer the one recorded (SR-472 EX-7)."""
    evidence = evidence_of(record)
    guided = (evidence or {}).get("guided")
    if not isinstance(guided, Mapping):
        return None
    where = str(evidence.get("where") or "")
    if _digest(root, where) != guided.get("digest"):
        return None
    lines = (Path(root) / where).read_text(encoding="utf-8", errors="replace").splitlines()
    more = "" if len(lines) <= CHECK_LINES else (
        f"\n    ... {len(lines) - CHECK_LINES} more lines: read them all first with "
        f"cat {shlex.quote(where)}")
    shown = "\n".join("    " + line for line in lines[:CHECK_LINES]) + more
    why = f"Why it matters: {guided['why']}\n" if guided.get("why") else ""
    return (f"Check {record.title} yourself. In another terminal, run:\n\n"
            # from its own checkout: the script tests the one it is run in (report-746f4d33)
            f"    cd {shlex.quote(str(root))} && bash {shlex.quote(str(Path(root) / where))}\n\n"
            f"Working looks like: {guided.get('expect')}\n"
            f"It failed if: {guided.get('failure')}\n{why}It proves: {record.id}\n\n"
            f"The script it runs:\n\n{shown}\n\n"
            "What did you see?")


def seen_by_owner(core: Core, record: Any) -> bool:
    """SR-472: the owner said yes to the guided check as its script and the words stand."""
    # the guided check first: it reads one file, the other two the whole log (report-328dc393)
    return guided_question(record, core.root) is not None \
        and not evaluator_said_no(core, record) and owner_confirmed(core, record.id)


def not_shown(core: Core, ids: Sequence[str]) -> list[dict[str, Any]]:
    """The requirements of ``ids`` not shown working: ``{id, title, why}``, ``why`` one of
    ``no proof`` (none planned), ``not run`` (planned, no evidence), ``failed``."""
    index = core.index()
    rows: list[dict[str, Any]] = []
    for record_id in ids:
        record = index.get(record_id)
        if record is None or record.kind != "requirement" or shown_working(record) \
                or seen_by_owner(core, record) or sandbox_allowed(core, record):
            continue
        evidence = evidence_of(record)
        # report-ab5528c0: a guided check the owner has not answered yet failed nothing
        why = (WAITING if evidence is not None and evidence.get("guided")
               and not evaluator_said_no(core, record)
               else "failed" if evidence is not None
               else "not run" if proof_of(record) is not None else "no proof")
        rows.append({"id": record_id, "title": record.title, "why": why})
    return rows


# --------------------------------------------------------------------------- the owner's yes


def questions_path(root: Any, session: str) -> Path:
    """The session's pending proof questions (DEC-257); ``--ask`` adds, the hook removes."""
    from iaso.understand import files

    return files.session_dir(Path(root), session) / QUESTIONS_FILE


def pending(root: Any, session: str) -> list[dict[str, Any]]:
    from iaso.understand import files

    raw = files.read_json(questions_path(root, session))
    return [dict(q) for q in raw if isinstance(q, Mapping)] if isinstance(raw, list) else []


def ask(core: Core, sr_id: str, session: str) -> dict[str, Any]:
    """DEC-257: file the owner's "Did you see it working?" for ``sr_id`` as a pending proof
    question ``{key, record, hash, evidence_at}`` and return the question-tool JSON; refused
    (``CaptureError``) unless its evidence passed."""
    from iaso.understand import files
    from iaso.understand.judge import question_key

    record = _requirement(core, sr_id)
    # SR-397: the owner is told, not asked (unless SR-472 makes them the judge of a capture)
    if evaluator_confirmed(core, sr_id) and not owner_judges(record):
        raise CaptureError(f"{sr_id} is verified by the evaluator the owner picked: tell the "
                           "owner the verdict and where the evidence is; ask nothing (they "
                           f"overrule it by saying so: iaso proof {sr_id} --overrule)")
    if evaluator_said_no(core, record):
        raise CaptureError(f"{sr_id}: the evaluator said not verified; the owner is not asked "
                           "to turn that into a yes. Fix it and run the evaluator again")
    guided = guided_question(record, core.root)
    if guided is not None and evaluator_picked(record, core) and not owner_judges(record) \
            and _last_verdict(core, record) not in (UNCHECKED, OVERRULED):
        raise CaptureError(f"{sr_id}: the evaluator runs the builder's guided-check script; "
                           f"the owner is asked to run nothing: iaso evaluate proof {sr_id}")
    if guided is None and not shown_working(record):
        raise CaptureError(f"{sr_id} is not shown working: record passing evidence first "
                           f"(iaso proof {sr_id} --evidence ... --summary ... --passed)")
    question = question_of(record, core.root)
    if question is None:
        raise CaptureError(f"{sr_id}: its evidence shows the owner nothing to look at; record "
                           "the run's captured output (a file in the repository) or a link "
                           "where it is watched, not the requirement's own code or text")
    entry = {"key": question_key(question), "record": record.id, "hash": record.hash,
             "evidence_at": _stamp(evidence_of(record))}
    kept = [q for q in pending(core.root, session) if q.get("record") != record.id]
    files.write_json_atomic(questions_path(core.root, session), [*kept, entry])
    options = [{"label": YES, "description": "you watched the proof show it working; a "
                "merge into the default branch that delivers it no longer waits on it"},
               {"label": NO, "description": "a merge into the default branch that delivers "
                "it keeps waiting until you have seen it working"}]
    if guided is not None:
        options.append({"label": COULDNT_RUN, "description": "the check did not run for "
                        "you; the merge keeps waiting"})
    return {"questions": [{"question": question, "header": "Proof", "multiSelect": False,
                           "options": options}]}


AGREE = {"post-merge": "Yes, show it after the merge",
         "sandbox": "Yes, let it land without anyone having seen it work"}
# DEC-620: the evaluator's limit, shown to be the sandbox's
LIMIT_CONFIRMED = "proof-limit-confirmed"
SANDBOX_ALLOWED = "proof-sandbox-allowed"    # the owner's yes to landing it unseen


def _agree_question(record: Record, kind: str, reason: str) -> str:
    if kind == "post-merge":
        return (f"Agree that the proof of {record.title} is shown only after its branch "
                f"lands?\n\nWhy it cannot be shown before: {_flat(reason)}")
    # the attempt is the agent's free text: never state where it ran as iaso's own finding
    return (f"The evaluator could not check {record.title} only because of its own sandbox. "
            "Let it land without anyone having seen it work?\n\nWhat the agent says was tried "
            f"instead (iaso has not checked this): {_flat(reason)}")


def _ask_agree(core: Core, record: Record, session: str, kind: str, reason: str
               ) -> dict[str, Any]:
    from iaso.understand import files
    from iaso.understand.judge import question_key

    question = _agree_question(record, kind, reason)
    entry = {"key": question_key(question), "record": record.id, "hash": record.hash,
             "kind": kind, "reason": _flat(reason)}
    kept = [q for q in pending(core.root, session)
            if not (q.get("record") == record.id and q.get("kind") == kind)]
    files.write_json_atomic(questions_path(core.root, session), [*kept, entry])
    no = ("keep the proof owed before the merge" if kind == "post-merge"
          else "the proof keeps holding the merge")
    return {"questions": [{"question": question, "header": "Proof", "multiSelect": False,
                           "options": [{"label": AGREE[kind], "description": "your yes"},
                                       {"label": "No", "description": no}]}]}


def propose_post_merge(core: Core, sr_id: str, session: str, reason: str) -> dict[str, Any]:
    """SR-341 EX-5: the question-tool JSON asking the owner to agree that ``sr_id``'s proof is
    shown only after the merge, for ``reason``; their yes records it (the question-answer hook)."""
    if not _flat(reason):
        raise CaptureError(f"{sr_id}: state why the proof cannot be shown before the merge")
    return _ask_agree(core, _requirement(core, sr_id), session, "post-merge", reason)


def _limit_state(core: Core, record: Record) -> tuple[bool, str]:
    """(the last evaluator run ended on its own sandbox limit, the attempt that confirmed it)."""
    limited, attempt = False, ""
    for e in _outcomes(core, (VERIFIED, NOT_VERIFIED, OVERRULED, UNCHECKED, LIMIT_CONFIRMED),
                       record.id):
        p = e.payload
        if p.get("hash") != record.hash:
            continue
        if e.kind in (VERIFIED, NOT_VERIFIED, OVERRULED, UNCHECKED):
            limited, attempt = e.kind == UNCHECKED and p.get("limit") is True, ""
        elif e.kind == LIMIT_CONFIRMED:
            attempt = _flat(p.get("attempt"))
    return limited, attempt


def confirm_sandbox_limit(core: Core, sr_id: str, attempt: str) -> None:
    """DEC-620: the failure is the sandbox's: ``attempt`` names the cloud VM or Docker run that
    could not do it either. Needed before the exception may be offered."""
    record = _requirement(core, sr_id)
    if not _limit_state(core, record)[0]:
        raise CaptureError(f"{sr_id}: the evaluator did not end on its own sandbox limit")
    if not _flat(attempt):
        raise CaptureError(f"{sr_id}: name the cloud VM or Docker attempt that could not do "
                           "it either (what ran, what it showed)")
    core.log_append("events", LIMIT_CONFIRMED, {"record": record.id, "hash": record.hash,
                                                "attempt": _flat(attempt)})


def ask_sandbox_exception(core: Core, sr_id: str, session: str) -> dict[str, Any]:
    """DEC-620, SR-341 EX-6: the question-tool JSON offering the owner to let ``sr_id`` land
    unseen; refused until the sandbox limit is confirmed."""
    record = _requirement(core, sr_id)
    limited, attempt = _limit_state(core, record)
    if not limited or not attempt:
        raise CaptureError(f"{sr_id}: confirm the sandbox limit first (a cloud VM or Docker "
                           f"run that failed too): iaso proof {sr_id} --confirm-limit ATTEMPT")
    return _ask_agree(core, record, session, "sandbox", attempt)


def sandbox_allowed(core: Core, record: Record) -> bool:
    """The owner said yes to landing ``record`` unseen, for its current words."""
    return any(True for _ in ownerstore.counted(core.root, [
        e for e in core.log_read("events", kinds=[SANDBOX_ALLOWED])
        if e.payload.get("record") == record.id and e.payload.get("hash") == record.hash]))


def apply_agreed(core: Core, tag: Mapping[str, Any]) -> None:
    """The owner's yes to a question of ``_ask_agree``, as ``confirmation`` tagged it."""
    if tag.get("kind") == "post-merge":
        set_plan(core, str(tag["record"]), None, None, True, post_reason=tag.get("reason"))
    else:
        core.log_append("events", SANDBOX_ALLOWED, {"record": tag["record"],
                                                    "hash": tag["hash"]})


SHOWN_LINES = 30   # the end of a captured output the proof question shows


def shown_proof(root: Any, record: Any) -> str | None:
    """report-251bc353: what the owner can look at for ``record``'s evidence: the link where
    it is watched, or the end of the captured output it printed (a file kept in the
    repository). None when there is nothing to look at: no kept file, or a file that is the
    requirement's own code, test or skill text (that is not a run)."""
    from iaso.hashing import clean_rel_path, target_path

    evidence = evidence_of(record)
    where = _flat((evidence or {}).get("where"))
    if not where or where.endswith("(not kept)"):
        return None
    if "://" in where:
        return f"Watch it at {where}"
    rel = clean_rel_path(where) or where
    own = {clean_rel_path(target_path(link.target) or "") for link in record.links
           if link.kind in ("implemented_by", "verified_by")}
    if rel in own:
        return None
    try:
        raw = (Path(root) / rel).read_bytes()
    except OSError:
        return None
    if b"\0" in raw:      # a picture or a recording: its bytes say nothing in a question
        return f"Open it: {rel}"
    text = raw.decode("utf-8", errors="replace")
    printed = "\n".join(text.strip("\n").splitlines()[-SHOWN_LINES:])
    return f"What it printed ({rel}):\n{printed}" if printed.strip() else None


def evaluator_said_no(core: Core, record: Any) -> bool:
    """report-251bc353: the last evaluator verdict on ``record`` (at its current words) is
    ``not verified``. Hand-recorded passing evidence does not turn it into an owner yes/no:
    only another evaluator run (or a change of the requirement) opens it again."""
    last = None
    for entry in _outcomes(core, (VERIFIED, NOT_VERIFIED, OVERRULED), record.id):
        last = (entry.kind, entry.payload.get("hash"))
    return last is not None and last[0] == NOT_VERIFIED and last[1] == record.hash


def question_of(record: Any, root: Any = None) -> str | None:
    """The owner's question for ``record``'s current passing evidence: its title, what the
    evidence showed, and the proof itself (``shown_proof``: where to watch it or what it
    printed); None unless it is shown working and there is a proof to show."""
    if record is None:     # report-ab5528c0: a record this checkout does not hold
        return None
    root = root if root is not None else "."
    guided = guided_question(record, root)
    if guided is not None:
        return guided
    evidence = evidence_of(record)
    if evidence is None or not shown_working(record):
        return None
    shown = shown_proof(root, record)
    if shown is None:
        return None
    capture = ("The evaluator captured this for you to judge.\n\n"
               if owner_judges(record) else "")
    return (f"Did you see {record.title} working?\n\n{capture}"
            f"{_flat(evidence.get('summary'))}\n\n{shown}")


def _stamp(evidence: Mapping[str, Any]) -> str:
    """What an owner's yes names of ``evidence``: its time, and for a guided check the
    script's digest too, so a script recorded again in the same second ends the yes."""
    guided = evidence.get("guided")
    at = _flat(evidence.get("at"))
    return f"{at} {guided.get('digest')}" if isinstance(guided, Mapping) else at


def confirmation(core: Core, record_id: Any, question: str,
                 labels: Sequence[Any], asked: Mapping[str, Any] | None = None
                 ) -> dict[str, Any] | None:
    """The ``proof`` the question-answer hook puts on an answer (DEC-257): ``{record, hash,
    evidence_at}`` only when the question asked is ``question_of`` that record now and YES was
    among the options shown, so a pending entry written by hand cannot point the owner's yes
    at another record, another question or evidence that did not pass."""
    record = core.index().get(str(record_id))
    kind = (asked or {}).get("kind")
    if kind in AGREE:       # SR-341: a post-merge reason or the sandbox exception
        if record is None or AGREE[kind] not in labels \
                or _agree_question(record, kind, asked.get("reason", "")) != question:
            return None
        return {"record": record.id, "hash": record.hash, "kind": kind,
                "reason": _flat(asked.get("reason"))}
    if record is None or record.kind != "requirement" or YES not in labels \
            or question_of(record, core.root) != question:
        return None
    return {"record": record.id, "hash": record.hash,
            "evidence_at": _stamp(evidence_of(record))}


def owner_confirmed(core: Core, record_id: str) -> bool:
    """DEC-257, DEC-116: a ``proof-confirmed`` entry (committed: the outcome only) or a
    question-answer entry (local: the owner's words), both written by the question-answer hook,
    says the owner saw ``record_id`` working at its current hash and evidence (``record``,
    ``hash``, ``evidence_at``, answer ``YES``), and counts as the owner's word does: with its
    receipt, or from the shared default branch (SR-537). A yes given under the old id of a
    renumber (``ids.approval_aliases``) counts while the words are still the ones it saw."""
    from iaso.ids import approval_aliases

    record = core.index().get(record_id)
    evidence = evidence_of(record) if record is not None else None
    if record is None or evidence is None:
        return False
    at = _stamp(evidence)
    seen = {(record_id, record.hash)}
    carried = approval_aliases(core).get((record_id, record.hash))
    if carried:
        seen.add(carried)
    yes = []
    for entry in core.events():
        # DEC-116: the committed ``proof-confirmed`` outcome; a ``question-answer`` carrying the
        # tag is the same yes on the machine that heard it
        proof = entry.payload.get("proof") if entry.kind == "question-answer" else (
            entry.payload if entry.kind == "proof-confirmed" else None)
        if isinstance(proof, Mapping) and (proof.get("record"), proof.get("hash")) in seen \
                and proof.get("evidence_at") == at \
                and entry.payload.get("answer") == YES:
            yes.append(entry)
    return any(True for _ in ownerstore.counted(core.root, yes))


def unverified(core: Core, ids: Sequence[str]) -> list[dict[str, Any]]:
    """SR-397 EX-5: the requirements of ``ids`` whose proof has the evaluator picked, is shown
    working and is not post-merge, yet no evaluator run confirmed it (nor the owner)."""
    index = core.index()
    rows: list[dict[str, Any]] = []
    for record_id in ids:
        record = index.get(record_id)
        if record is None or record.kind != "requirement" or not evaluator_picked(record, core) \
                or post_merge(record) or not shown_working(record) or confirmed(core, record_id):
            continue
        rows.append({"id": record_id, "title": record.title,
                     "why": "not verified by the evaluator the owner picked"})
    return rows


def evaluator_confirmed(core: Core, record_id: str) -> bool:
    """SR-397: the last ``proof-verified`` / ``proof-overruled`` entry for ``record_id`` at its
    current hash (or the one a renumber carries) and current evidence is ``proof-verified``.
    Hand-recorded evidence that differs changes ``at`` and a reword the hash: both end it. A
    yes counts only with its receipt or from the shared default branch, as in ``_outcomes``."""
    from iaso.ids import approval_aliases

    record = core.index().get(record_id)
    evidence = evidence_of(record) if record is not None else None
    if record is None or evidence is None:
        return False
    at = _flat(evidence.get("at"))
    seen = {(record_id, record.hash)}
    carried = approval_aliases(core).get((record_id, record.hash))
    if carried:
        seen.add(carried)
    # ``at`` has whole seconds; the entry file's stamp (microseconds) orders a verdict and the
    # overrule that follows it in the same second
    entries = sorted((*core.events_of((VERIFIED, OVERRULED)), *_sibling_verdicts(core)),
                     key=lambda e: (e.at, e.name.rpartition("/")[2]))
    named = [e for e in entries if (e.payload.get("record"), e.payload.get("hash")) in seen
             and e.payload.get("evidence_at") == at]
    last = next((n for n in range(len(named), 0, -1) if named[n - 1].kind == OVERRULED), 0)
    return any(True for _ in ownerstore.counted(core.root, named[last:]))


def _sibling_verdicts(core: Core) -> list[Any]:
    """The evaluator's verdicts (and overrules) the repository's other checkouts logged: the
    evaluator checks a branch in its worktree, whose log stays there, and the merge is checked
    in the main checkout. Only those the owner store holds count (SR-537), as for waivers:
    ``record_verdict`` keeps each one there, outside every work copy, so a file written into a
    sibling's log does not count (tamper-evident, not tamper-proof). Read once per log pass."""
    from iaso.log import kinds_of_other_checkouts

    key = ("_sibling_verdicts", getattr(core, "_log_generation", 0))
    cache = core.__dict__.setdefault("_sibling_verdicts_cache", {})
    if key not in cache:
        cache.clear()
        cache[key] = [e for e in kinds_of_other_checkouts(core.paths, (VERIFIED, OVERRULED))
                      if ownerstore.holds(core.paths.root, e)]
    return cache[key]


def confirmed(core: Core, record_id: str) -> bool:
    """Confirmed by the owner's yes or by the evaluator's verdict (SR-397)."""
    return owner_confirmed(core, record_id) or evaluator_confirmed(core, record_id)


def record_verdict(core: Core, sr_id: str, verdict: str, summary: str,
                   where: str, limit: bool = False, example: str = "",
                   wording: Mapping[str, str] | None = None) -> dict[str, Any]:
    """SR-397, SR-398: the only writer of an evaluator's verdict (the evaluator run calls it).
    ``verified`` records passing evidence and logs ``proof-verified``; ``not verified`` records
    failing evidence and logs ``proof-not-verified`` (``retry_left`` only on the first; one for an
    ``example`` at fault, as in "SR-001 EX-2", with its right ``wording``, is none of the
    builder's tries);
    ``could not check`` leaves the record as it is and logs ``proof-unchecked``."""
    if verdict == "could not check":
        record = _requirement(core, sr_id)
        ownerstore.record(core.root, core.log_append(
            "events", UNCHECKED, {"record": record.id, "hash": record.hash, "limit": limit}))
        return {"verdict": verdict}
    if verdict not in ("verified", "not verified"):
        raise CaptureError(f"unknown verdict {verdict!r}")
    ok = verdict == "verified"
    first = not ok and not _failures_since_verified(core, sr_id)
    record = set_evidence(core, sr_id, where, summary, passed=ok, by_evaluator=True)
    payload = {"record": record.id, "hash": record.hash,
               "evidence_at": _flat(evidence_of(record).get("at"))}
    entry = core.log_append("events", VERIFIED if ok else NOT_VERIFIED,
                            {**payload, "where": evidence_of(record).get("where")} if ok
                            else {**payload, **({"example": example, "wording": dict(wording or {})}
                                                if example else {})})
    # kept outside every work copy: the merge check in main trusts it from there, and iaso
    # commits what it wrote itself (``ownresults``)
    ownerstore.record(core.root, entry)
    return {"verdict": verdict} if ok else {"verdict": verdict, "retry_left": first}


def _failures_since_verified(core: Core, sr_id: str) -> int:
    count = 0
    for entry in core.events():
        if entry.payload.get("record") == sr_id:
            if entry.kind == VERIFIED:
                count = 0
            elif entry.kind == NOT_VERIFIED and not entry.payload.get("example"):
                count += 1
    return count


def overrule(core: Core, sr_id: str) -> None:
    """SR-397 EX-4: the owner does not accept the evaluator's verdict; the proof is open again."""
    if not evaluator_confirmed(core, sr_id):
        raise CaptureError(f"{sr_id} has no evaluator verdict to overrule")
    record = core.index()[sr_id]
    ownerstore.record(core.root, core.log_append("events", OVERRULED, {
        "record": sr_id, "hash": record.hash,
        "evidence_at": _flat(evidence_of(record).get("at"))}))


def unconfirmed_proofs(core: Core, ids: Sequence[str]) -> list[dict[str, Any]]:
    """SR-260 (d), DEC-256: the requirements of ``ids`` (those a merge into the default
    branch delivers) whose proof is not shown working or not confirmed by the owner:
    ``{id, title, why}``, ``why`` ``not shown working`` or ``not confirmed by you``; with the
    evaluator picked, an evaluator ``why`` and ``evaluate`` (what to run it on) instead. One
    the evaluator checked and did not pass also has its ``reason``; the others are not
    checked yet. A post-merge proof (SR-341) is none of them: it is shown after the landing.
    Nor is a requirement a later one superseded on the way (SR-164): the merge delivers the one
    that replaced it, and that one owes the proof."""
    from iaso.query import retired_ids

    index = core.index()
    retired = retired_ids(index)
    rows: list[dict[str, Any]] = []
    for record_id in dict.fromkeys(ids):
        record = index.get(record_id)
        if record is None or record.kind != "requirement" or post_merge(record) \
                or record_id in retired or sandbox_allowed(core, record):
            continue
        if seen_by_owner(core, record):
            continue
        if evaluator_said_no(core, record):
            # report-251bc353: an evaluator's no is not shown working, whatever was recorded
            rows.append({"id": record_id, "title": record.title, "why": "not shown working",
                         "reason": _no_reason(core, record)})
        elif not shown_working(record):
            rows.append({"id": record_id, "title": record.title, "why": "not shown working"})
        elif not confirmed(core, record_id) and evaluator_picked(record, core):
            # the evaluator's verdict is owed, not the owner's yes: the agent reruns it
            intents = [i for i, _ in intents_of(core, record_id) if i]
            earlier = any(e.kind == VERIFIED and e.payload.get("record") == record_id
                          and e.payload.get("hash") != record.hash for e in core.events())
            rows.append({"id": record_id, "title": record.title,
                         "why": ("the evaluator's verdict is for an earlier wording" if earlier
                                 else "not verified by the evaluator yet"),
                         "evaluate": intents[0] if intents else record_id})
        elif not confirmed(core, record_id):
            rows.append({"id": record_id, "title": record.title,
                         "why": "not confirmed by you"})
    return rows


def _no_reason(core: Core, record: Any) -> str:
    """Why the evaluator's last ``not verified`` on ``record`` said no, in one line: the summary
    of its evidence, unless evidence recorded since has replaced it (the log keeps outcomes
    only)."""
    at = ""
    for entry in core.events():
        if entry.kind == NOT_VERIFIED and entry.payload.get("record") == record.id \
                and entry.payload.get("hash") == record.hash:
            at = _flat(entry.payload.get("evidence_at"))
    evidence = evidence_of(record) or {}
    return ((_flat(evidence.get("summary")) if _flat(evidence.get("at")) == at else "")
            or "its reason is no longer recorded")


def _where(core: Core, where: str) -> str:
    """A link as given; a path that exists as a repository-relative path, or, outside the
    repository, as ``<name> (not kept)``."""
    where = where.strip()
    if "://" in where:
        return scrub_paths(where, core.root)
    path = Path(where)
    if not path.is_absolute():
        path = Path(core.root) / path
    if not path.exists():
        raise CaptureError(f"--evidence {where}: no such file; give the captured output's "
                           "path or a link")
    try:
        return path.resolve().relative_to(Path(core.root).resolve()).as_posix()
    except ValueError:  # report-bb6888e4: a tracked record names no machine path
        return f"{path.name} (not kept)"


def _requirement(core: Core, sr_id: str) -> Record:
    record = core.index().get(sr_id)
    if record is None or record.kind != "requirement":
        raise CaptureError(f"no requirement {sr_id}")
    return record


def set_plan(core: Core, sr_id: str, plan: str | None, kind: str | None,
             post: bool | None = None, evaluator: bool | None = None,
             owner: str | None = None, *, post_reason: str | None = None
             ) -> tuple[Record, bool]:
    """Record the proof plan; returns the record and whether earlier evidence was dropped
    (evidence of another plan does not show this one)."""
    from iaso.capture.records import record_fields

    record = _requirement(core, sr_id)
    old = dict(proof_of(record) or {})
    if post is True and not _flat(post_reason or old.get("post_merge_reason")):
        # SR-341 EX-4: a post-merge proof is agreed with a stated reason, or not recorded
        raise CaptureError(f"{sr_id}: a post-merge proof needs the reason it cannot be shown "
                           "before the merge, and the owner's yes through the question tool "
                           "(propose_post_merge)")
    entry = proof_entry({"plan": plan if plan is not None else old.get("plan"),
                         "kind": kind or old.get("kind"),
                         "post_merge": old.get("post_merge") if post is None else post,
                         "post_merge_reason": post_reason or old.get("post_merge_reason"),
                         "evaluator": old.get("evaluator") if evaluator is None else evaluator,
                         "owner": owner or old.get("owner")})
    fields = record_fields(record)
    fields["proof"] = entry
    dropped = bool(old) and old.get("plan") != entry["plan"] and "evidence" in fields
    if dropped:
        fields.pop("evidence")
    core.write_record("requirement", fields, record.body, record_id=record.id)
    return core.index()[record.id], dropped


def set_evidence(core: Core, sr_id: str, where: str, summary: str, passed: bool,
                 at: str | None = None, *, by_evaluator: bool = False) -> Record:
    from iaso.capture.records import record_fields

    record = _requirement(core, sr_id)
    if passed and not by_evaluator and evaluator_said_no(core, record):
        raise CaptureError(f"{sr_id}: the evaluator said not verified; passing evidence "
                           "recorded by hand does not overrule it. Fix it and run the "
                           "evaluator again")
    summary = scrub_paths(_flat(summary), core.root)
    if not summary:
        raise CaptureError("--summary says what the evidence shows")
    fields = record_fields(record)
    where = _where(core, where)
    if passed and not by_evaluator and where.endswith("(not kept)"):
        # report-ab5528c0: refused here, not later at --ask: a file outside the repository
        # shows the owner nothing, so it never counts as shown working
        raise CaptureError(f"--evidence {where.removesuffix(' (not kept)')}: a file outside "
                           "the repository shows the owner nothing to look at, so it is not "
                           "recorded as shown working; keep the run's captured output in a "
                           "file in the repository (or give a link where it is watched) and "
                           "record that")
    if at is None:
        # report-c7619a26: the same evidence recorded again (same place, summary and outcome)
        # keeps its time, so the owner's yes or a verdict given on it still stands
        old = evidence_of(record) or {}
        if (_flat(old.get("at")) and old.get("where") == where
                and _flat(old.get("summary")) == summary
                and old.get("passed") is bool(passed)):
            at = _flat(old.get("at"))
    fields["evidence"] = {
        "at": at or datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "summary": summary, "where": where, "passed": bool(passed)}
    core.write_record("requirement", fields, record.body, record_id=record.id)
    # report-d7f2612b: an open intent loop building this requirement redraws its band task
    # from the proofs now shown; the evidence stands even when no loop file could be written
    from contextlib import suppress

    from iaso.understand import cmd_intent

    with suppress(OSError):
        cmd_intent.on_evidence(core, record.id)
    return core.index()[record.id]


# --------------------------------------------------------------------------- command


def run(command: str, argv: list[str]) -> int:
    from iaso import levels
    from iaso.api import open_core
    from iaso.cliutil import EXIT_USAGE, add_common, emit, resolve_root
    from iaso.understand import cmd_intent

    parser = argparse.ArgumentParser(
        prog=f"iaso {command}",
        description="Record how the owner will see a requirement working (--plan, --kind) "
                    "and, once run, the evidence (--evidence, --summary, --passed or "
                    "--failed); --ask puts 'Did you see it working?' to the owner once the "
                    "evidence passed. Never confirms a record; a proof holds only a merge "
                    "into the default branch that delivers it. With the ID alone, print the "
                    "proof.")
    parser.add_argument("sr", metavar="SR-###")
    parser.add_argument("--plan", default=None,
                        help="how the owner will see it working, matched to what changed")
    parser.add_argument("--kind", choices=KINDS, default=None)
    parser.add_argument("--post-merge", action=argparse.BooleanOptionalAction, default=None,
                        help="SR-341: the proof can only be shown once the branch has landed "
                             "(agreed when the proof is chosen); the merge check does not "
                             "hold on it and the next turn after the landing asks for it")
    parser.add_argument("--post-reason", default="",
                        help="with --post-merge: why it cannot be shown before; prints the "
                             "question asking the owner to agree (their yes records it)")
    parser.add_argument("--confirm-limit", default=None, metavar="ATTEMPT",
                        help="DEC-620: the cloud VM or Docker run that could not do it either")
    parser.add_argument("--ask-sandbox", action="store_true",
                        help="print the question offering to let it land unseen (refused "
                             "until --confirm-limit)")
    parser.add_argument("--evaluator", action=argparse.BooleanOptionalAction, default=None,
                        help="the owner picked the independent evaluator for this proof at "
                             "the proof question")
    parser.add_argument("--overrule", action="store_true",
                        help="the owner said they do not accept the evaluator's verdict; the "
                             "proof is open again")
    parser.add_argument("--evidence", default=None, metavar="PATH_OR_LINK",
                        help="where the captured output is")
    parser.add_argument("--summary", default=None, help="what the evidence shows")
    outcome = parser.add_mutually_exclusive_group()
    outcome.add_argument("--passed", action="store_true", default=None)
    outcome.add_argument("--failed", action="store_false", dest="passed", default=None)
    parser.add_argument("--guided", default=None, metavar="SCRIPT",
                        help="a guided check the owner runs by hand: a script in the "
                             "repository (with --expect and --failure), then --ask")
    parser.add_argument("--expect", default=None, help="what the owner sees when it works")
    parser.add_argument("--failure", default=None, help="what would mean it failed")
    parser.add_argument("--why", default="", help="why the guided check matters")
    parser.add_argument("--owner", choices=("ui",), default=None,
                        help="SR-472: only the owner's eyes or hands can judge this proof "
                             "(UI, wording); the evaluator captures first")
    parser.add_argument("--ask", action="store_true",
                        help="print the question-tool JSON asking the owner whether they saw "
                             "it working (refused unless the evidence passed)")
    parser.add_argument("--host", choices=("claude-code", "codex"), default="claude-code",
                        help="question format for --ask; Codex uses request_user_input")
    add_common(parser)
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return int(exc.code) if isinstance(exc.code, int) else EXIT_USAGE
    core = open_core(resolve_root(args.root))
    lines: list[str] = []
    try:
        record = _requirement(core, args.sr)
        if args.evaluator is False:
            require_owner_to_clear(core, record)
        if args.evaluator is False and any(
                e.kind in (VERIFIED, NOT_VERIFIED) and e.payload.get("record") == args.sr
                for e in core.events()):
            raise CaptureError(f"the evaluator already gave a verdict on {args.sr}: the pick "
                               f"stays; the owner's yes still confirms it (iaso proof "
                               f"{args.sr} --ask)")
        if args.evaluator and not evaluator_picked(record, core):
            require_pick(core, intents_of(core, args.sr) or [(None, "")])
        post, proposal = args.post_merge, None
        if post is True:    # SR-341: only the owner's yes through the question tool records it
            from iaso.stale import current_session

            post = None
            if levels.stop("gate.live-proof", f"{args.sr}: shown only after the merge",
                           core.root, hint=(
                    f"{args.sr} is not put off: nobody is asked to agree, so it stays listed as "
                    "not shown working until you show it. Show it before the merge if you can, "
                    "else right after it")):
                proposal = propose_post_merge(core, args.sr, current_session(core.root),
                                              args.post_reason)
        if args.confirm_limit is not None:
            confirm_sandbox_limit(core, args.sr, args.confirm_limit)
            lines.append(f"iaso: {args.sr} sandbox limit confirmed")
        if args.ask_sandbox:
            from iaso.stale import current_session

            asked = ask_sandbox_exception(core, args.sr, current_session(core.root))
            if levels.level("gate.live-proof", core.root) == levels.BLOCK:
                emit(asked, True)
            else:
                print(f"iaso: the owner is not asked here: {args.sr} stays not shown working, and "
                      "the merge check says so; tell them in one line what was tried")
            return 0
        if args.plan is not None or args.kind is not None or post is not None \
                or args.evaluator is not None or args.owner:
            record, dropped = set_plan(core, args.sr, args.plan, args.kind, post,
                                       args.evaluator, args.owner)
            lines.append(f"iaso: {record.id} proof recorded")
            hint = kind_hint(record)
            if hint:
                lines.append(f"iaso: {hint}")
            if dropped:
                lines.append(f"iaso: {record.id}: the plan changed; its earlier evidence was "
                             "dropped (it showed another plan)")
        if args.evidence is not None:
            if cmd_intent.skips_proof(core, args.sr):
                raise CaptureError(f"{args.sr}: {cmd_intent.PROOF_SKIPPED}")
            if args.summary is None or args.passed is None:
                raise CaptureError("--evidence needs --summary and --passed or --failed")
            record = set_evidence(core, args.sr, args.evidence, args.summary, args.passed)
            lines.append(f"iaso: {record.id} evidence recorded ("
                         + ("shown working" if args.passed else "did NOT show it working")
                         + ")")
            if proof_of(record) is None:
                lines.append(f"iaso: {record.id} has no proof plan: iaso proof {record.id} "
                             "--plan ... --kind ...")
        elif args.summary is not None or args.passed is not None:
            raise CaptureError("--summary, --passed and --failed go with --evidence")
        if args.guided is not None:
            record = set_guided(core, args.sr, args.guided, args.expect or "",
                                args.failure or "", args.why)
            lines.append(f"iaso: {record.id} guided check recorded: ask the owner with "
                         f"iaso proof {record.id} --ask")
        if args.overrule:
            overrule(core, args.sr)
            lines.append(f"iaso: {args.sr} verdict overruled: the proof is open again")
        if proposal is not None:
            emit(proposal, True)
            return 0
        if args.ask:
            from iaso.stale import current_session

            request = ask(core, args.sr, current_session(core.root))
            if args.host == "codex":
                question, = request["questions"]
                question["id"] = record.id
                del question["multiSelect"]
            emit(request, True)
            return 0
    except CaptureError as exc:
        print(f"iaso: {exc}", file=sys.stderr)
        return EXIT_USAGE
    guided_seen = seen_by_owner(core, record)
    lines += [*proof_lines(record, guided_seen=guided_seen), *levels.hints(core.root)]
    if args.as_json:
        emit({"id": record.id, "proof": proof_of(record), "evidence": evidence_of(record),
              "shown_working": shown_working(record) or guided_seen, "lines": lines}, True)
    else:
        emit(lines, False)
    return 0
