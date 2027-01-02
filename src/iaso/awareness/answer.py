"""The owner's answer to an EARLY intent conflict: one choke point (ruling R17, SR-081).

R17: an early conflict card ("feat-x says A, this request says B: which one, or both?") is
asked at once, "the answer is recorded once (a DEC) and both lanes build on it". The card
tells the owner to say "keep feat-x's", "keep this one" or "both". This module turns those
words, and only those words, into the decision:

- ``choose_owner``: the owner's own terminal (``iaso conflict choose DEC-###``);
- ``answer_from_conflict``: a merge-time conflict card the owner answered on a record an
  unanswered early decision decides (``conflicts.apply_choice``), so one answer settles
  both questions.

Each one ends in ``record_answer``: the decision's ``chosen`` becomes the option the
owner's words name, and an approval pinned to that new content records the owner's words
(``choice`` in the payload: the re-check of ``confirm.entry_problem`` accepts a quote that
names the chosen option in place of an affirmation term). The answer then reaches every
other branch at once (``inflight.sync_decisions``).

``settling`` and ``apply_settled`` are the merge side: a merge-time intent conflict whose two
versions are the ones a confirmed early decision chose between is settled by that answer, and so
is one between the text a capture linked to a "both, combined" answer and a version it combines:
never asked again (``premerge.check``, ``iaso conflicts``, the conflict card).

``superseded`` is the losing lane's side (R17: "both lanes build on it"): a record of this
checkout that still holds the version the owner turned down in a confirmed early decision
(held here, or carried by another branch's claim) is named on every turn (the prompt delta,
the stop hook, status) until it moves off that version, and no "ok" confirms it meanwhile.
A record that moved past it (a later request and "ok", a branch made after the answer
merged) is never named: the answer is a signal, never a lock.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from iaso.present import owner_text as text

FIELD = "early"
BOTH = "both"
_VERSION = re.compile(r"(.+)'s version")
# words that name "this side" (the branch whose session shows the card); EARLY_RELATIVE's
# phrases, plus the card's own "keep this one"
_RELATIVE = ("this one", "this request", "this request's", "this request's version",
             "this work", "this work's", "this version", "mine", "ours", "my version",
             "my one", "the new one", "this lane", "this lane's")
_OTHER = ("theirs", "their version", "their one", "the other one", "the other version",
          "the other branch's", "that one", "that version", "that branch's")
# the merge-time card's own words for its two sides, used by the early-conflict reading below
_IC_OURS = ("mine", "ours", "my version", "my one", "my side")
_IC_THEIRS = ("theirs", "their version", "their one", "their side", "the incoming one")
_BOTH = ("both", "both of them", "combined", "combine them", "combine both", "both, combined",
         "the combined one", "keep both")


class AnswerRefused(PermissionError):
    """The words do not ground this answer (exit 3); nothing is written."""


class AnswerError(ValueError):
    """No early decision matches, or an option that does not exist (exit 1 or 2)."""


class NoEarly(AnswerError):
    """No early decision matches the words (none raised yet, or none for that record)."""


@dataclass(frozen=True)
class Early:
    """An early-conflict decision: the record it decides, the branch that raised it, the
    other branch and, by branch, the hash of the version each held when it was asked (or
    answered)."""

    dec: str
    record: str
    raised_on: str
    other: str
    chosen: str
    hashes: Mapping[str, str] = field(default_factory=dict)
    texts: Mapping[str, str] = field(default_factory=dict)  # each branch's words, as asked
    differ: Mapping[str, str] = field(default_factory=dict)  # what differs, when those agree

    @property
    def branches(self) -> tuple[str, str]:
        return self.raised_on, self.other

    def key_of(self, option: str) -> str | None:
        """The branch (or ``both``) an option's words name."""
        words = " ".join(str(option or "").split())
        if words.lower().startswith("both"):
            return BOTH
        match = _VERSION.fullmatch(words)
        if match and match.group(1) in self.branches:
            return match.group(1)
        return None

    @property
    def chosen_key(self) -> str | None:
        return self.key_of(self.chosen)


def option(key: str) -> str:
    return text.EARLY_BOTH if key == BOTH else text.EARLY_THEIRS.format(branch=key)


def early_of(record: Any) -> Early | None:
    """The early conflict a decision holds, or None for any other record. A decision
    written before the ``early`` field existed is recognised by its options (two
    "<branch>'s version" and "both, combined") and its one ``decides`` link."""
    if record is None or getattr(record, "kind", "") != "decision":
        return None
    fields = record.fields or {}
    chosen = " ".join(str(fields.get("chosen") or "").split())
    block = fields.get(FIELD)
    if isinstance(block, Mapping) and block.get("record") and block.get("raised_on"):
        hashes = block.get("hashes") if isinstance(block.get("hashes"), Mapping) else {}
        texts = block.get("texts") if isinstance(block.get("texts"), Mapping) else {}
        raised_on, other = str(block["raised_on"]), str(block.get("other") or "")
        return Early(dec=record.id, record=str(block["record"]), raised_on=raised_on,
                     other=other, chosen=chosen,
                     hashes={str(k): str(v) for k, v in hashes.items()},
                     differ=dict(block.get("differ") or {}),
                     texts={**_asked_texts(fields, raised_on, other),
                            **{str(k): str(v) for k, v in texts.items() if v}})
    alternatives = fields.get("alternatives") or []
    if isinstance(alternatives, str):
        alternatives = [alternatives]
    options = [chosen, *(" ".join(str(a).split()) for a in alternatives)]
    if text.EARLY_BOTH not in options:
        return None
    branches = [m.group(1) for o in options if (m := _VERSION.fullmatch(o))]
    decides = [link.target.record for link in record.links
               if link.kind == "decides" and link.target.record]
    if len(branches) != 2 or len(decides) != 1:
        return None
    return Early(dec=record.id, record=decides[0], raised_on=branches[0], other=branches[1],
                 chosen=chosen, texts=_asked_texts(fields, branches[0], branches[1]))


_QUESTION = re.compile(r'Branch (?P<branch>.+?) says "(?P<theirs>.*)"; this request says '
                       r'"(?P<ours>.*)": which one, or both\?$', re.DOTALL)


# the question of an edit that was refused because another branch holds the record
# (``edit_conflict._question``)
_EDIT_QUESTION = re.compile(r'Which version of ".+" should we keep\? (?P<here>\S+) proposes '
                            r'"(?P<ours>.*)"\. (?P<branch>\S+) proposes "(?P<theirs>.*)"\.',
                            re.DOTALL)
_HASH = re.compile(r"sha256:[0-9a-f]{64}")


def _asked_texts(fields: Mapping[str, Any], raised_on: str, other: str) -> dict[str, str]:
    """Each branch's words as the decision asked them (``owner_text.EARLY_QUESTION``: the
    other branch's version, then the raising request's), for a decision written before it
    kept them by branch."""
    match = _QUESTION.match(" ".join(str(fields.get("question") or "").split()))
    if match is None or match.group("branch") != other:
        return {}
    return {other: match.group("theirs"), raised_on: match.group("ours")}


def early_decisions(index: Mapping[str, Any], record_id: str | None = None) -> list[Early]:
    out = []
    for record in index.values():
        found = early_of(record)
        if found is not None and (record_id is None or found.record == record_id):
            out.append(found)
    return sorted(out, key=lambda e: e.dec)


# --------------------------------------------------------------------------- the words


def _pattern(words: Iterable[str]) -> re.Pattern[str]:
    alternatives = "|".join(re.escape(w) for w in sorted(set(words), key=len, reverse=True))
    return re.compile(rf"(?<![\w-])(?:{alternatives})(?![\w-])", re.IGNORECASE)


def _here(early: Early, current: str | None) -> str | None:
    """The branch "this one" names: the session's own branch when it is one of the two
    sides, else None. On any other branch (the default branch after one side merged) the
    words "this one", "mine" or "theirs" name no version: the card labels both sides by
    branch and only a branch's name (or "both") answers it."""
    return current if current and current in early.branches else None


def _there(early: Early, here: str | None) -> str | None:
    if here is None:
        return None
    return early.other if here == early.raised_on else early.raised_on


def relative_words(quote: str) -> bool:
    """The words name a side relative to the reader ("this one", "mine", "theirs")."""
    return bool(_pattern(_RELATIVE).search(quote) or _pattern(_OTHER).search(quote))


def chosen_key(named: set[str]) -> str | None:
    """The one choice the words make: ``both`` when they say both (the branches they name
    then describe the combination), else exactly one branch."""
    if BOTH in named:
        return BOTH
    return next(iter(named)) if len(named) == 1 else None


def choice_named(quote: str, choice: Mapping[str, Any]) -> bool:
    """The re-check of an approval recorded from the owner's pick (``choice`` in its
    payload): the quote names the chosen option itself (``confirm.entry_problem``)."""
    take = str(choice.get("take") or "")
    if not take or not quote:
        return False
    if take == BOTH:
        return _pattern(_BOTH).search(quote) is not None
    names = [take, *(str(n) for n in choice.get("names") or [] if str(n).strip())]
    if _pattern(names).search(quote):
        return True
    if choice.get("here") == take and _pattern(_RELATIVE).search(quote):
        return True
    return bool(choice.get("there") == take and _pattern(_OTHER).search(quote))


def normalize_take(early: Early, take: str, current: str | None = None) -> str:
    wanted = " ".join(take.strip().lower().split()).removeprefix("keep ").removesuffix(
        "'s version").removesuffix("'s")
    here = _here(early, current)
    for branch in early.branches:
        if wanted == branch.lower():
            return branch
    if wanted in ("both", "combined", "both, combined"):
        return BOTH
    mine = wanted in ("ours", "mine", "this", "this one", "here")
    other = wanted in ("theirs", "other", "the other one", "there")
    if (mine or other) and here is None:
        raise AnswerError(f"iaso: on {current or 'this checkout'}, which is neither side, "
                          f"--take names a branch: {early.raised_on}, {early.other} or both")
    if mine:
        return str(here)
    if other:
        return str(_there(early, here))
    raise AnswerError(f"iaso: --take is {early.raised_on}, {early.other} or both")


# --------------------------------------------------------------------------- finding it


def _current(core: Any) -> str | None:
    from pathlib import Path

    from iaso.awareness import gitfiles

    me = gitfiles.current(Path(core.root))
    return me.branch if me is not None else None


def find(core: Any, ref: str) -> Early:
    """The early decision a ``DEC-###``, the record it decides (``SR-###``) or the owner's
    plain words name; an unanswered one first."""
    index = core.index()
    wanted = " ".join(ref.split())
    if wanted.upper() in index:
        found = early_of(index[wanted.upper()])
        if found is not None:
            return found
        record_id = wanted.upper()
    else:
        record_id = ""
    candidates = early_decisions(index)
    if not candidates:
        raise NoEarly(text.NO_CONFLICTS)
    if record_id:
        matches = [e for e in candidates if e.record == record_id]
    else:
        words = set(re.findall(r"\w+", wanted.lower()))
        matches = [e for e in candidates if words & set(
            re.findall(r"\w+", str(index[e.record].title if e.record in index else "").lower()))]
    if not matches and wanted:
        raise NoEarly(f"iaso: which conflict do you mean? "
                      f"{', '.join(e.dec for e in candidates)}")
    if len(matches) > 1:
        statuses = core.status([e.dec for e in matches])
        open_ = [e for e in matches if statuses[e.dec].confirmation != "confirmed"]
        matches = open_ if len(open_) == 1 else matches
    if len(matches) == 1:
        return matches[0]
    if not wanted and len(candidates) == 1:
        return candidates[0]
    raise AnswerError(f"iaso: which conflict do you mean? {', '.join(e.dec for e in candidates)}")


def shown_cards(core: Any, ref: str) -> list[Any]:
    """The early conflict cards the owner was shown (the stated set of the last reply) that
    ``ref`` names (a record ID, its title's words, or nothing for the only one) and that no
    decision holds yet: a card the clarify read-back showed before anything was written."""
    from iaso.awareness import early as early_mod

    data = _stated(core, "")
    cards = early_mod.requested(core.paths.session)
    # SR-259: and the conflicts handed to the agent this turn (the write's own check,
    # capture, the read-back), asked before any reply states them
    items = [e for e in data.get("early") or [] if isinstance(e, Mapping)] + [
        {"record": c.record, "branch": c.branch}
        for c in early_mod.turn_conflicts(core.paths.session, _turn_start(core))]
    if not items:
        return []
    index = core.index()
    wanted = " ".join(ref.split())
    words = set(re.findall(r"\w+", wanted.lower()))
    decided = {(e.record, b) for e in early_decisions(index) for b in e.branches}
    out = []
    seen: set[tuple[str, str]] = set()
    for item in items:
        conflict = early_mod.from_stated(item, cards)
        if conflict is None or conflict.record not in index \
                or (conflict.record, conflict.branch) in decided \
                or (conflict.record, conflict.branch) in seen:
            continue
        seen.add((conflict.record, conflict.branch))
        title = set(re.findall(r"\w+", index[conflict.record].title.lower()))
        if not wanted or wanted.upper() == conflict.record or words & title:
            out.append(conflict)
    return out


def _turn_start(core: Any) -> str:
    """When the turn in progress began (the CLI's session, ``stale.current_session``)."""
    import time

    from iaso.stale import current_session

    try:
        turn = json.loads((core.paths.session / current_session(core.root) / "turn.json")
                          .read_text(encoding="utf-8"))
        start = float(turn.get("turn_start") or 0)
    except (OSError, ValueError, TypeError, AttributeError):
        return "9999"   # no turn known: no card of "this turn"
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(start))


def raise_shown(core: Any, ref: str) -> Early | None:
    """The one card shown and not decided yet that ``ref`` names, raised now as its
    decision (``early.raise_conflicts``, noted in this branch's claim), so the owner's
    answer to the card is recorded once like any other (R17: every card the owner sees has
    a decision the answer records). None when no card, or several, match."""
    from iaso.awareness import early as early_mod
    from iaso.awareness import inflight

    found = shown_cards(core, ref)
    if len(found) != 1:
        return None
    entries = early_mod.raise_conflicts(core, found, intent=None)
    if not entries:
        return None
    try:
        inflight.record_claim(core, records={}, summary=found[0].title, intent=None,
                              conflicts=entries)
    except Exception:  # noqa: BLE001 - the stop hook's sync carries it later
        pass
    return early_of(core.index().get(str(entries[0]["dec"])))


def find_or_raise(core: Any, ref: str) -> Early:
    """``find``, else the card the owner was shown and no decision holds yet
    (``raise_shown``)."""
    try:
        return find(core, ref)
    except NoEarly:
        raised = raise_shown(core, ref)
        if raised is None:
            raise
        return raised


def is_early_ref(core: Any, ref: str) -> bool:
    """Whether ``ref`` names an early decision (a DEC, or a record with no open merge
    conflict that an early decision decides)."""
    index = core.index()
    wanted = ref.strip().upper()
    if wanted in index:
        if early_of(index[wanted]) is not None:
            return True
        if index[wanted].kind == "decision":
            return False
        block = index[wanted].fields.get("conflict")
        if isinstance(block, Mapping) and block.get("id"):
            return False
        return bool(early_decisions(index, wanted))
    return False


# --------------------------------------------------------------------------- recording it


def _hashes(core: Any, early: Early, current: str | None) -> dict[str, str]:
    """The version each branch holds now: this checkout's for its own branch, the other
    branch's claimed one (``refs/iaso/claims``), else what the decision kept."""
    hashes = dict(early.hashes)
    record = core.index().get(early.record)
    if record is not None and current in early.branches:
        hashes[current] = record.hash
    try:
        from iaso.awareness import inflight

        _me, claims = inflight.others(core, allow_git=True)
    except Exception:  # noqa: BLE001 - the register is advisory here
        claims = []
    for claim in claims:
        branch = claim.get("branch")
        entry = (claim.get("records") or {}).get(early.record)
        if branch in early.branches and branch != current and isinstance(entry, Mapping) \
                and entry.get("hash"):
            hashes[str(branch)] = str(entry["hash"])
    return hashes


def record_answer(core: Any, early: Early, key: str, *, by: str, quote: str | None = None,
                  prompt: Mapping[str, Any] | None = None, names: Sequence[str] = (),
                  note: str = "", answer: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Write the owner's choice into the decision and pin it with one approval. ``answer``
    (``by="owner-answer"``): the logged question-tool answer it cites (``confirm``)."""
    from iaso.capture.records import rewrite
    from iaso.normalize import sha256_text

    current = _current(core)
    index = core.index()
    record = index[early.dec]
    keys = [early.raised_on, early.other, BOTH]
    chosen = option(key)
    alternatives = [option(k) for k in keys if k != key]
    block: dict[str, Any] = {"record": early.record, "raised_on": early.raised_on,
                             "other": early.other, "hashes": _hashes(core, early, current)}
    if early.texts:
        block["texts"] = dict(early.texts)
    if early.differ:
        block["differ"] = dict(early.differ)
    rewrite(core, record, {"chosen": chosen, "alternatives": alternatives, FIELD: block})
    from iaso.approvals import approval_items

    payload: dict[str, Any] = {
        "records": approval_items(core, [early.dec]), "by": by,
        "prompt_digest": None, "quote": None, "quote_digest": None, "affirmation": None,
        "stated_set": None, "note": note or "the owner's answer to the early conflict question",
        "choice": {"take": key, "option": chosen, "names": list(names),
                   "here": _here(early, current),
                   "there": _there(early, _here(early, current))}}
    if answer is not None:
        payload["answer"] = dict(answer)
    if by == "agent-relayed":
        assert prompt is not None and quote is not None
        digest = str(prompt["digest"])
        known = {e.payload.get("digest") for e in core.log_read("events", ["prompt"])}
        if digest not in known:
            core.log_append("events", "prompt", {"digest": digest,
                                                 "session": prompt.get("session"),
                                                 "at": prompt.get("at")})
        payload.update({"prompt_digest": digest, "quote": quote,
                        "quote_digest": sha256_text(quote),
                        "self_recorded": prompt.get("via") != "hook"})
    core.log_append("events", "approval", payload)
    try:  # both lanes build on it: the other branches hear the answer now (R17)
        from iaso.awareness import inflight

        inflight.sync_decisions(core)
    except Exception:  # noqa: BLE001 - the register catches up at the next stop
        pass
    return payload


def _stated(core: Any, prompt_at: str) -> Mapping[str, Any]:
    try:
        data = json.loads(core.paths.stated.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, Mapping):
        return {}
    stated_at = str(data.get("at") or "")
    if stated_at and prompt_at and stated_at > prompt_at:
        return {}
    return data


# the agent's lines (they name a command, so they are not owner text)
EARLY_NOT_APPLIED = ('iaso: {dec}: the owner\'s answer "{answer}" is not one of the question\'s '
                     "options, what was shown is not iaso's own question, or the conflict changed "
                     "since: nothing was recorded and the question stays open; ask it again as "
                     "`iaso conflict ask {dec}` prints it")
EARLY_HOLDS_MORE = ("iaso: {dec} says more than its question shows the owner ({more}): a pick "
                    "would approve it unread, so nothing was recorded. Put {dec} back to what iaso "
                    "wrote, then ask again with `iaso conflict ask {dec}`")
EARLY_UNBACKED = ("iaso: refused: {dec} asks the owner which version of {id} holds; only their "
                  "answer settles it: ask it as `iaso conflict ask {dec}` prints it, through the "
                  "question tool; choose nothing yourself")
EARLY_COMBINE = ("iaso: write the combined text of {id} with `iaso capture` and name this answer "
                 'in its `answer_links` ("source": "{answer}"); without that link the merge '
                 "asks again")


def ask_now(conflict: Any) -> str:
    """SR-259, DEC-742: what the agent is told the moment a write raises a conflict: ask the
    owner now, in this turn, with iaso's own question (``ask``)."""
    from iaso.awareness.early import question

    return f"{EARLY_ASK.format(id=conflict.record)} {question(conflict)}"


def early_hint(conflict: Any) -> str:
    """What the agent is told of ``conflict`` where the owner is not asked."""
    theirs = conflict.theirs if len(conflict.theirs) <= 90 else conflict.theirs[:87] + "..."
    return (f"{conflict.record} says something else on {conflict.branch}. Decide it yourself, "
            "keeping what both ask for where you can, note your choice in one line of your reply "
            f"and go on; the merge settles the two. There it says: \"{theirs}\"")


MERGE_HINT = ("a merge left two versions of {titles}. Write one version that keeps what both ask "
              "for (iaso conflict propose), and say in your reply what you chose")


def version_asks(root: Any, asks: Sequence[str], hint: str) -> list[str]:
    """``asks``, the lines that have the agent ask the owner which version to keep, where they
    are asked at all (``levels``); else none, and the agent gets ``hint``."""
    from iaso import levels

    return [a for a in asks if levels.stop("ask.version", a, root, hint=hint)]


EARLY_ASK = ("iaso: only the owner can settle this; run `iaso conflict ask {id}` and pass the "
             "question it prints to the question tool word for word (their pick is bound to "
             "that question); choose nothing yourself:")
EARLY_UNRAISED = ("iaso: the records are written: do not run this capture again. git cannot write "
                  "in this shell, so the decision that asks the owner which version holds is not "
                  "written yet: run {asks}, which writes it and prints its question; what is "
                  "left at the end of the turn iaso writes then")
ASKED_FILE = "early_questions.json"   # per session: the early questions handed to the agent


def _asked(path: Any) -> list[dict[str, Any]]:
    from iaso.understand import files

    raw = files.read_json(Path(path))
    return [q for q in raw if isinstance(q, dict)] if isinstance(raw, list) else []


def _shown(options: Any) -> list[list[str]]:
    return [[" ".join(str(o.get("label") or "").split()),
             " ".join(str(o.get("description") or "").split())]
            for o in options or [] if isinstance(o, Mapping)]


def _shown_as(options: Any, filed: Any) -> bool:
    """``options``, as a host's question tool showed them, are the ``filed`` ones. Hermes's
    ``clarify`` shows labels alone: they must match in order, and the versions the owner chose
    between are then in the question's own words, which its key binds."""
    shown = _shown(options)
    if any(description for _label, description in shown):
        return shown == filed
    return [label for label, _ in shown] == [label for label, _ in filed or ()]


def filed_options(early: Early, *, short: bool = False) -> list[dict[str, str]]:
    """The options ``ask`` files for ``early``: each side's label and all the words the decision
    keeps of its version, so a pick approves none unseen (what differs first, when they begin
    alike). ``short``: as they were shown until 2027-01-02, cut at 200 characters."""
    def said(k: str) -> str:
        if k == BOTH:
            return "both versions, combined"
        whole, differ = early.texts.get(k, ""), early.differ.get(k)
        if short:
            return _short(differ or whole, 200)
        return f"{differ}. The version begins: {whole}" if differ and whole else differ or whole

    return [{"label": option(k), "description": said(k)}
            for k in (early.other, early.raised_on, BOTH)]


def answer_problem(core: Any, payload: Mapping[str, Any],
                   logged: Mapping[str, Any]) -> str | None:
    """SR-259: why the logged question-tool answer ``logged`` does not carry the approval
    ``payload`` of an early decision, or None. Bound from the data, never from the approval's
    own claims: the approval covers one early decision (checked while the decision is at the
    version it pins; otherwise it confirms nothing current anyway); the answer is
    to the question ``ask`` files for that decision (its words, and its options with the
    words of the versions it chose between, so an answer to older versions does not count);
    and the label picked is the side the approval takes."""
    from iaso.understand.judge import question_key

    items = [r for r in payload.get("records") or () if isinstance(r, Mapping)]
    if len(items) != 1:
        return "owner-answer approval covers more than the one decision asked about"
    record = core.index().get(str(items[0].get("id"))) if core is not None else None
    if record is None or record.hash != items[0].get("hash"):
        # no records to read, the decision gone, or edited since: the approval pins a version
        # that is not the current one, so it confirms nothing current, like any superseded
        # approval; it is re-checked whenever the decision is at that version again
        return None
    early = early_of(record)
    if early is None:
        return "owner-answer approval is of no early decision"
    question = " ".join(str(record.fields.get("question") or "").split())
    if question_key(str(logged.get("question") or "")) != question_key(question) \
            or not any(_shown_as(logged.get("options"), _shown(filed_options(early, short=short)))
                       for short in (False, True)):
        return "owner-answer approval cites an answer to another question"
    take = (payload.get("choice") or {}).get("take")
    if take not in (early.raised_on, early.other, BOTH) or logged.get("answer") != option(take):
        return "owner-answer approval takes a side the owner did not pick"
    return None


def _settled(core: Any, dec: str) -> bool:
    return core.status([dec])[dec].confirmation == "confirmed"


def ask(core: Any, ref: str, session: str) -> dict[str, Any]:
    """SR-259: the early conflict's question as question-tool JSON, filed in this session
    with what it shows (labels and descriptions), the side each label takes and the versions
    it chooses between. The agent passes it word for word; the question-answer hook binds the
    owner's pick to it (``apply_asked``), never by reading the words."""
    from iaso.understand import files
    from iaso.understand.judge import question_key

    early = find_or_raise(core, ref)
    if _settled(core, early.dec):
        # an older conflict on the record, settled: a new one this turn is raised and asked
        early = raise_shown(core, ref) or early
        if _settled(core, early.dec):
            raise AnswerError(answer_line(core, early, early.chosen_key or BOTH))
    record = core.index()[early.dec]
    if more := _unshown(core, record, early):
        raise AnswerError(EARLY_HOLDS_MORE.format(dec=early.dec, more=more))
    question = " ".join(str(record.fields.get("question") or "").split())
    sides = [early.other, early.raised_on, BOTH]
    options = filed_options(early)
    path = files.session_dir(Path(core.root), session) / ASKED_FILE
    filed = _asked(path)
    kept = [q for q in filed if q.get("dec") != early.dec]
    before = next((q for q in filed if q.get("dec") == early.dec and not q.get("answered")
                   and q.get("shown") == _shown(options)), None)
    if before is not None and (picked := _picks(core, [before])):
        files.write_json_atomic(path, [
            {**q, "picked": True} if q is before else q for q in filed])
        raise AnswerError(PICK_WAITS.format(
            dec=early.dec, answer=next(iter(picked.values())).payload["answer"]))
    at = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ") if before is None \
        else str(before.get("at") or "")
    files.write_json_atomic(path, [*kept, {
        "key": question_key(question), "dec": early.dec, "hash": record.hash, "at": at,
        "versions": _hashes(core, early, _current(core)), "shown": _shown(options),
        "takes": {option(k): k for k in sides},
        **({"refused": before["refused"]} if before and before.get("refused") else {})}])
    return {"questions": [{"question": question, "header": "Which version",
                           "multiSelect": False, "options": options}]}


PICK_WAITS = ('the owner already answered {dec} "{answer}": iaso applies it at their next '
              "message; do not ask it again")


def apply_asked(core: Any, filed_at: Sequence[tuple[Any, Any]],
                entries: Sequence[Mapping[str, Any]], digests: Sequence[str] = ()) -> list[str]:
    """The owner's pick to a question ``ask`` filed (``filed_at``: ``(checkout root, file)``,
    this session's first): bound to it by its key, applied in the checkout that filed it
    only while what was shown, the decision and both versions are as filed; the picked label
    takes its side (``record_answer``, by the owner) and the question is marked answered.
    Anything else records nothing, is said and leaves the question open (SR-744).
    Safe to repeat after a cut: a decision already rewritten to the pick only gets its missing
    approval, and each question is marked as soon as it is applied.
    ``digests``: the log digest of each entry (same order); the approval cites it, since the
    hook runs under the agent session marker and an approval ``by="owner"`` there confirms
    nothing (SR-259 EX-5)."""
    from iaso.api import open_core
    from iaso.understand.judge import question_key

    lines: list[str] = []
    for root, path in filed_at:
        filed = _asked(path)
        done: set[str] = set()
        refused: dict[str, str] = {}
        where = None
        for n, entry in enumerate(entries):
            key = question_key(str(entry.get("question") or ""))
            hit = next((q for q in filed if q.get("key") == key and not q.get("answered")
                        and str(q.get("dec")) not in done), None)
            if hit is None:
                continue
            dec, answer = str(hit.get("dec")), str(entry.get("answer") or "")
            take = (hit.get("takes") or {}).get(answer)
            if not take:   # typed words, not one of its options: it stays open
                lines.append(EARLY_NOT_APPLIED.format(dec=dec, answer=_short(answer, 60)))
                continue
            digest = digests[n] if n < len(digests) else ""
            refused[dec] = digest       # until it is applied below
            where = where or (core if Path(root) == Path(core.root) else open_core(root))
            record = where.index().get(dec)
            early = early_of(record)
            more = _unshown(where, record, early) if early is not None else ""
            if more:
                lines.append(EARLY_HOLDS_MORE.format(dec=dec, more=more))
                continue
            if early is None or not _asks(record, early, entry, str(take)) \
                    or _used(where, dec, digest) \
                    or (record.hash != hit.get("hash")
                        and not _rewritten(record, early, str(take))) \
                    or not _shown_as(entry.get("options"), hit.get("shown")) \
                    or _hashes(where, early, _current(where)) != hit.get("versions"):
                lines.append(EARLY_NOT_APPLIED.format(dec=dec, answer=_short(answer, 60)))
                continue
            if early.chosen != option(str(take)) or not _settled(where, dec):
                record_answer(where, early, str(take), by="owner-answer",
                              note="the owner's answer through the question tool",
                              answer={"digest": digest})
            lines.append(answer_line(where, early, str(take)))
            if take == BOTH and n < len(digests):
                lines.append(EARLY_COMBINE.format(id=early.record, answer=digests[n]))
            done.add(dec)
            _mark_answered(path, filed, done, refused)     # at once: a cut keeps what was applied
        if refused:
            _mark_answered(path, filed, done, refused)
    return lines


def _asks(record: Any, early: Early, entry: Mapping[str, Any], take: str) -> bool:
    """The owner was shown this decision's own question, in iaso's words, and picked ``take``.
    The filed question says what to ask; an agent can write it, so it settles none of this."""
    from iaso.understand.judge import question_key

    question = str(record.fields.get("question") or "")
    return bool(not entry.get("preview")
                and question_key(str(entry.get("question") or "")) == question_key(question)
                and _shown_as(entry.get("options"), _shown(filed_options(early)))
                and take in (*early.branches, BOTH) and option(take) == entry.get("answer"))


def _unshown(core: Any, record: Any, early: Early) -> str:
    """What the decision holds that is not iaso's: a question in other words, or a part its
    question does not show and a pick would approve unread. The parts' names, or ""."""
    from iaso.awareness.early import raised_as
    from iaso.capture.records import title_or

    target = core.index().get(early.record)
    own = raised_as(early.record, target.title if target is not None else "", early.other)
    # a decision raised by a refused edit holds the pick as its quote, and its question as title
    edit = {"title": record.fields.get("question"), "rationale": None,
            "quote": record.fields.get("chosen")}
    own = {**own, "title": title_or(own["title"], "")}
    said = {k: " ".join(str(v).split()) for k, v in record.fields.items() if v}
    known = {"id", "question", "chosen", "alternatives", "matters", FIELD}
    parts = {k: v for k, v in said.items() if k not in known}
    for shape in (own, edit):
        odd = [k for k, v in parts.items() if v != " ".join(str(shape.get(k) or "").split())]
        if not odd:
            break
    if sorted([early.chosen, *(" ".join(str(a).split()) for a in _listed(
            record.fields.get("alternatives")))]) != sorted(map(option, (*early.branches, BOTH))):
        odd.append("options")
    block = record.fields.get(FIELD) or {}
    if set(block) - {"record", "raised_on", "other", "hashes", "texts", "differ"} \
            or any(set(block.get(part) or {}) - set(early.branches)
                   for part in ("hashes", "texts", "differ")) \
            or any(not _HASH.fullmatch(str(h)) for h in early.hashes.values()):
        odd.append("the two versions it keeps")
    question = " ".join(str(record.fields.get("question") or "").split())
    if question not in _own_questions(early, question):
        odd.append("question")
    if any(link.target.record and (link.kind == "supersedes" or link.kind == "decides"
                                   and link.target.record != early.record)
           for link in record.links):      # SR-747: a pick would cover it too
        odd.append("what it replaces or settles")
    return ", ".join([*odd, *(["the text below"] if record.body.strip() else [])])


def _listed(value: Any) -> list[Any]:
    return [value] if isinstance(value, str) else list(value or ())


def _own_questions(early: Early, question: str) -> list[str]:
    """The question in iaso's words, made from the versions the decision keeps."""
    from iaso.awareness.early import _clip_pair

    theirs, ours = (early.differ.get(k) or early.texts.get(k, "")
                    for k in (early.other, early.raised_on))
    if not early.differ:
        theirs, ours = _clip_pair(theirs, ours)
    made = [text.EARLY_QUESTION.format(branch=early.other, theirs=theirs, ours=ours)]
    edit = _EDIT_QUESTION.fullmatch(question)
    if edit and (edit["here"], edit["branch"], edit["ours"], edit["theirs"]) == (
            early.raised_on, early.other, early.texts.get(early.raised_on),
            early.texts.get(early.other)):
        made.append(question)
    return [" ".join(q.split()) for q in made]


def _used(core: Any, dec: str, digest: str) -> bool:
    """This answer approved once already, and the decision waits again: it was changed since, or
    the owner took the approval back. Neither is for an old answer to settle."""
    return bool(digest) and not _settled(core, dec) and any(
        (e.payload.get("answer") or {}).get("digest") == digest
        for e in core.events_of(("approval",)) if e.kind == "approval")


def _mark_answered(path: Any, filed: Sequence[Mapping[str, Any]], done: set[str],
                   refused: Mapping[str, str]) -> None:
    """Kept, marked: the stop's fallback reads that it was asked and answered. A question whose
    pick was refused stays open, and that pick is not found again in the log (``_picks``)."""
    from iaso.understand import files

    files.write_json_atomic(Path(path), [
        {**q, "answered": True} if str(q.get("dec")) in done
        else {**q, "refused": [*q.get("refused", ()), refused[str(q.get("dec"))]]}
        if str(q.get("dec")) in refused else q for q in filed])


def mark_picked(filed_at: Sequence[tuple[Any, Any]], entries: Sequence[Mapping[str, Any]]
                ) -> None:
    """report-303ba497: note on each filed question that the owner picked, before the answer is
    logged: a cut from here on is finished from the log (``apply_logged``), which is read for
    a noted question only (it takes a second on a long log)."""
    from iaso.understand import files
    from iaso.understand.judge import question_key

    said = {(question_key(str(e.get("question") or "")), e.get("answer")) for e in entries}
    for _root, path in filed_at:
        filed = _asked(path)
        now = [{**q, "picked": True} if not q.get("answered") and any(
            (q.get("key"), label) in said for label in q.get("takes") or {}) else q
            for q in filed]
        if now != filed:
            files.write_json_atomic(Path(path), now)


def _picks(core: Any, waiting: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """The owner's latest logged pick of each ``waiting`` question, by its key: a label it
    offers, shown as it was filed, answered since it was filed."""
    from iaso.understand.judge import question_key

    picks: dict[str, Any] = {}
    for e in core.events_of(("question-answer",)) if waiting else ():
        said = e.payload
        key = question_key(str(said.get("question") or ""))
        if not said.get("non_answer") and not said.get("unassigned") and any(
                q.get("key") == key and said.get("answer") in (q.get("takes") or {})
                and _shown_as(said.get("options"), q.get("shown"))
                and e.at >= str(q.get("at") or "") and e.digest not in q.get("refused", ())
                for q in waiting):
            picks[key] = e
    return picks


def apply_logged(core: Any, filed_at: Sequence[tuple[Any, Any]]) -> list[str]:
    """Apply the owner's logged picks that a cut hook never applied (``mark_picked``), so they
    are not asked again. A question noted with no such pick in the log is left open."""
    from iaso.understand import files

    picks = _picks(core, [q for _root, path in filed_at for q in _asked(path)
                          if q.get("picked") and not q.get("answered")])
    lines = apply_asked(core, filed_at, [e.payload for e in picks.values()],
                        [e.digest for e in picks.values()]) if picks else []
    for _root, path in filed_at:
        filed = _asked(path)
        if any("picked" in q for q in filed):
            files.write_json_atomic(Path(path), [
                {k: v for k, v in q.items() if k != "picked"} for q in filed])
    return lines


def _rewritten(record: Any, early: Early, take: str) -> bool:
    """``record_answer`` already wrote ``take`` into the decision (it was cut after that)."""
    others = [option(k) for k in (early.raised_on, early.other, BOTH) if k != take]
    return early.chosen == option(take) and record.fields.get("alternatives") == others


def unbacked_choice(core: Any, decides: Sequence[str], chosen: str,
                    dec: str | None = None, *, supersede: bool = False) -> str | None:
    """SR-259: an agent's write that would pick a side of an OPEN early conflict, on decision
    ``dec`` itself (any choice but the one on file) or on a record in ``decides`` (a choice
    naming a side, "theirs" or "both"): the refusal, else None. Only the owner's answer
    settles it (``apply_asked``, ``choose_owner``). Where the owner is not asked
    (``levels``, ask.version) the agent decides and nothing is refused: None."""
    index = core.index()
    own = [e for e in ([early_of(index.get(dec))] if dec else []) if e is not None]
    found = own + [e for r in decides for e in early_decisions(index, r)]
    if not found:
        return None
    statuses = core.status([e.dec for e in found])
    chosen = " ".join(str(chosen or "").split())
    for early in found:
        if statuses[early.dec].confirmation == "confirmed":
            continue
        if early in own:   # the decision itself: no other choice, nor a superseding one
            if dec and (supersede or chosen != early.chosen):
                return _unbacked(core, early)
            continue
        # another decision on the record: refused only when it picks a side of this one
        key = early.key_of(chosen)
        if key == BOTH and chosen.lower() not in _BOTH:
            key = None   # "both the name and the id": not this conflict's "both"
        if key is not None or (relative_words(chosen) and len(chosen.split()) <= 3):
            return _unbacked(core, early)
    return None


def _unbacked(core: Any, early: Early) -> str | None:
    from iaso import levels

    return levels.stop("ask.version", EARLY_UNBACKED.format(dec=early.dec, id=early.record),
                       core.root, about=early.dec,
                       hint=f"{early.dec}: your choice is written as a proposal, not as the "
                            "owner's answer; say it in your reply and go on") or None


def choose_owner(core: Any, ref: str, take: str) -> tuple[Early, dict[str, Any]]:
    """The owner's own terminal (``approvals.require_owner``: refused under the session
    marker and without an interactive terminal, exit 3, nothing written)."""
    from iaso.approvals import require_owner

    early = find_or_raise(core, ref)
    key = normalize_take(early, take, _current(core))
    require_owner("conflict choose", f"Keep {option(key)} of {early.record}?")
    return early, record_answer(core, early, key, by="owner")


def answer_line(core: Any, early: Early, key: str) -> str:
    title = core.index()[early.record].title if early.record in core.index() else ""
    return text.EARLY_ANSWERED.format(id=early.record, title=title, chosen=option(key))


@dataclass(frozen=True)
class Superseded:
    """A record of this checkout that still holds another version than the one the owner
    chose in a confirmed early decision (``dec``)."""

    record: str
    title: str
    dec: str
    chosen: str          # the owner's answer, branch-neutral ("feat-x's version")
    theirs: str          # the chosen version's words
    ours: str            # this checkout's words
    hash: str            # this checkout's version of the record


def _holds(record: Any, lost_hash: str, lost_text: str) -> bool:
    """The record still holds the version the owner turned down: the same hash, or the
    same words (as a claim keeps them). An unknown version is held by nothing."""
    from iaso.awareness.early import _clip
    from iaso.awareness.inflight import record_entry

    if lost_hash and record.hash == lost_hash:
        return True
    if lost_text:
        return record_entry(record)["text"] == _clip(lost_text)
    return False


def superseded(core: Any) -> dict[str, Superseded]:
    """``{record: Superseded}``: every record of this checkout that still holds the version
    the owner TURNED DOWN in a confirmed early decision, the ONE place the losing lane is
    found (R17: the answer is recorded once and both lanes build on it). Two sources: the
    early decisions this checkout holds (it raised the question, or merged it), and the
    answers other branches carry in their claims for this branch's work
    (``inflight.sync_decisions``). An answer naming this branch's own version, "both", or
    words naming no branch supersedes nothing.

    The answer is compared with the LOSING version (its hash or its words as asked), never
    with "anything but the winner": a record that matches the chosen version, or that moved
    on past the turned-down one (a later request, a later "ok", a branch made after the
    answer merged), is no longer named. The answer is a signal, never a lock (R17). No git
    process (hook path)."""
    from iaso.awareness import inflight

    index = core.index()
    current = _current(core)
    try:
        my_branch, claims = inflight.others(core)
    except Exception:  # noqa: BLE001 - the register is advisory here
        my_branch, claims = current, []

    def claimed(branch: str, record_id: str) -> Mapping[str, Any]:
        for claim in claims:
            entry = (claim.get("records") or {}).get(record_id)
            if claim.get("branch") == branch and isinstance(entry, Mapping):
                return entry
        return {}

    out: dict[str, Superseded] = {}
    held = []       # first what the records say: the approvals take seconds to work out
    for early in early_decisions(index):
        key = early.chosen_key
        record = index.get(early.record)
        if key in (None, BOTH) or key == current or record is None:
            continue
        loser = early.other if key == early.raised_on else early.raised_on
        if _holds(record, early.hashes.get(loser, ""), early.texts.get(loser, "")):
            held.append((early, key, record))
    statuses = core.status([early.dec for early, _, _ in held]) if held else {}
    for early, key, record in held:
        status = statuses.get(early.dec)
        if status is None or status.confirmation != "confirmed":
            continue
        entry = claimed(key, early.record)
        winner_text = str(entry.get("text") or early.texts.get(key) or "")
        out[record.id] = Superseded(
            record=record.id, title=record.title, dec=early.dec, chosen=option(key),
            theirs=winner_text, ours=inflight.record_entry(record)["text"], hash=record.hash)
    for claim in claims:
        for conflict in claim.get("conflicts") or []:
            record = index.get(str(conflict.get("record") or ""))
            if (record is None or record.id in out or conflict.get("state") != "confirmed"
                    or conflict.get("branch") != my_branch):
                continue
            chosen = inflight.neutral_chosen(str(conflict.get("chosen") or ""),
                                             str(claim.get("branch") or ""))
            match = _VERSION.fullmatch(chosen)
            winner = match.group(1) if match else None
            if not winner or winner == my_branch:
                continue
            versions = conflict.get("versions")
            versions = versions if isinstance(versions, Mapping) else {}
            lost = versions.get(my_branch)
            lost = lost if isinstance(lost, Mapping) else {}
            if not _holds(record, str(lost.get("hash") or ""), str(lost.get("text") or "")):
                continue
            won = versions.get(winner)
            won = won if isinstance(won, Mapping) else {}
            theirs = str(claimed(winner, record.id).get("text") or won.get("text") or "")
            out[record.id] = Superseded(
                record=record.id, title=record.title, dec=str(conflict.get("dec") or ""),
                chosen=chosen, theirs=theirs, ours=inflight.record_entry(record)["text"],
                hash=record.hash)
    return out


def superseded_line(item: Superseded) -> str:
    return text.EARLY_SUPERSEDED.format(id=item.record, title=item.title,
                                        ours=_short(item.ours), chosen=item.chosen,
                                        theirs=_short(item.theirs) or "its words")


def _short(words: str, width: int = 120) -> str:
    words = " ".join(str(words or "").split())
    return words if len(words) <= width else words[: width - 3].rstrip() + "..."


# --------------------------------------------------------------------------- the merge side


@dataclass(frozen=True)
class Settled:
    dec: str
    take: str            # ours | theirs (the merge conflict's side)
    chosen: str          # the decision's words


def _combined(core: Any, early: Early) -> set[str]:
    """The versions of the record a capture linked (``answer_links``) to the owner's
    "both, combined" answer of ``early``: any other edit made since carries no such link.
    A version the answer was about is never its combined text, linked or not."""
    from iaso.confirm import checked
    from iaso.understand.premise import _answer_data

    pin = (early.dec, core.index()[early.dec].hash)
    answers = {str(entry.payload["answer"].get("digest")) for entry, problem in checked(core)
               if entry.kind == "approval" and problem is None and entry.payload.get("answer")
               and pin in {(r.get("id"), r.get("hash")) for r in entry.payload["records"]}}
    events = core.events()
    withdrawn = _answer_data(events)[3].inactive
    found: set[str] = set()
    for entry in events:
        if entry.kind != "answer-bound" or entry.payload.get("answer") not in answers \
                or (entry.payload["answer"], early.record) in withdrawn:
            continue
        asked = entry.payload.get("asked") or {}
        if not asked.get("key"):    # a key: tied to a question, not by a capture
            found |= {str(r.get("hash")) for r in asked.get("records") or ()
                      if r.get("id") == early.record}
    return found - set(early.hashes.values())


def settling(core: Any, conflict: Any, *, statuses: Mapping[str, Any] | None = None
             ) -> Settled | None:
    """The confirmed early decision that already chose between exactly these two versions
    (by hash) of the conflicting record, or whose "both, combined" text (``_combined``) meets
    a version it combines, as the merge-time side it picks; None when no decision, or
    decisions that disagree."""
    index = core.index()
    candidates = early_decisions(index, conflict.record)
    if not candidates:
        return None
    statuses = statuses if statuses is not None else core.status([e.dec for e in candidates])
    sides = {"ours": conflict.hashes.get("ours"), "theirs": conflict.hashes.get("theirs")}
    found: list[Settled] = []
    for early in candidates:
        status = statuses.get(early.dec)
        if status is None or status.confirmation != "confirmed":
            continue
        key = early.chosen_key
        if key is None:
            continue
        loser = early.other if key == early.raised_on else early.raised_on
        wins, loses = (_combined(core, early), set(early.hashes.values())) if key == BOTH \
            else ({early.hashes.get(key)}, {early.hashes.get(loser)})
        for side, other in (("ours", "theirs"), ("theirs", "ours")):
            if sides[side] and sides[other] and sides[side] in wins and sides[other] in loses:
                found.append(Settled(dec=early.dec, take=side, chosen=early.chosen))
    takes = {s.take for s in found}
    return found[0] if len(takes) == 1 else None


def apply_settled(core: Any) -> list[str]:
    """Settle every open merge-time conflict the owner already answered before work began
    (``settling``); returns one line per record settled."""
    from iaso.mergedriver.conflicts import apply_choice, open_conflicts

    lines: list[str] = []
    for conflict in open_conflicts(core):
        settled = settling(core, conflict)
        if settled is None:
            continue
        apply_choice(core, conflict, settled.take, by="owner-decision",
                     decision=settled.dec)
        lines.append(text.EARLY_APPLIED.format(
            id=conflict.record, title=conflict.title, chosen=settled.chosen))
    return lines


# the fields that hold what an early question asks about: a pick between two proofs or two
# titles chooses no words
_ASKED_FIELDS = {"statement", "examples", "readback", "will", "wont", "done_when"}


def _answered_before(core: Any) -> set[str]:
    """The early decisions the owner's pick was ever recorded on, edited since or not."""
    from iaso.confirm import checked

    return {str(r.get("id")) for entry, problem in checked(core)
            if entry.kind == "approval" and problem is None and entry.payload.get("choice")
            for r in entry.payload.get("records") or () if isinstance(r, Mapping)}


def answer_from_conflict(core: Any, conflict: Any, take: str, *, by: str,
                         quote: str | None, prompt: str | None,
                         self_recorded: bool = False) -> list[str]:
    """The owner chose a side of a merge-time conflict on a record that unanswered early
    decisions decide: the same pick answers them (by hash, else by branch name), so the
    owner is never asked the same question twice. A decision the owner ever answered, or one
    about words this conflict does not touch, is left as it is. Returns the decisions
    answered."""
    from iaso.understand.lineage import evidence_for

    if take not in ("ours", "theirs") or by not in ("owner", "agent-relayed"):
        return []
    index = core.index()
    candidates = early_decisions(index, conflict.record)
    if not candidates:
        return []
    statuses = core.status([e.dec for e in candidates])
    label = conflict.labels[0 if take == "ours" else 1]
    side_hash = conflict.hashes.get(take)
    same_words = not any(str(f).split("/")[0] in _ASKED_FIELDS for f in conflict.fields)
    sides = {conflict.hashes.get("ours"), conflict.hashes.get("theirs")}
    settled = _answered_before(core)
    answered: list[str] = []
    for early in candidates:
        if statuses[early.dec].confirmation == "confirmed" or early.dec in settled \
                or any(e["status"] != "withdrawn"
                       for e in evidence_for(core, index[early.dec])):
            continue
        if same_words and sides != set(early.hashes.values()):
            continue    # not the two versions it asked about, and their words agree
        key = next((b for b in early.branches if side_hash and early.hashes.get(b) == side_hash),
                   None) or (label if label in early.branches else None)
        if key is None:
            continue
        prompt_entry = None
        if by == "agent-relayed":
            if not quote or not prompt:
                continue
            prompt_entry = {"digest": prompt, "via": "turn" if self_recorded else "hook"}
        words = [label, *(_IC_OURS if take == "ours" else _IC_THEIRS)]
        record_answer(core, early, key, by=by, quote=quote, prompt=prompt_entry,
                      names=words, note=f"the owner's answer to the merge conflict question "
                                         f"{conflict.ic}")
        answered.append(early.dec)
    return answered


def waiting_on_conflict(index: Mapping[str, Any], dec: str) -> bool:
    """An early decision whose record carries an open merge-time conflict: the conflict card
    asks that one question (and its answer answers the decision)."""
    early = early_of(index.get(dec))
    if early is None or early.record not in index:
        return False
    block = index[early.record].fields.get("conflict")
    return isinstance(block, Mapping) and bool(block.get("id"))


def card_conflict(core: Any, early: Early) -> Any:
    """The early conflict card of an unanswered decision, the one place every surface
    builds it (/iaso conflicts, the stop hook's card): each branch's version from its live
    claim, else the words the decision pinned when it asked. On one of the two branches the
    session's own side is "this work" (this checkout's version); on any other branch (the
    default branch after one side merged, which is neither) both sides are labelled by
    branch and never by this checkout's content, so "this one" can never point at the
    opposite version."""
    from iaso.awareness.early import EarlyConflict, same_start

    index = core.index()
    current = _current(core)
    here = _here(early, current)
    live: dict[str, str] = {}
    try:
        from iaso.awareness import inflight

        _me, claims = inflight.others(core, allow_git=True)
        for claim in claims:
            entry = (claim.get("records") or {}).get(early.record)
            branch = str(claim.get("branch") or "")
            if branch in early.branches and isinstance(entry, Mapping) and entry.get("text"):
                live[branch] = str(entry["text"])
    except Exception:  # noqa: BLE001 - the decision's own words still name both versions
        live = {}
    question = str(index[early.dec].fields.get("question") or "") if early.dec in index else ""

    def words(branch: str) -> str:
        return live.get(branch) or early.texts.get(branch) or question

    record = index.get(early.record)
    title = record.title if record is not None else ""
    there, mine = (early.raised_on, early.other) if here is None else \
        (str(_there(early, here)), here)
    theirs = words(there)
    ours = (str(record.fields.get("statement") or record.title)
            if here is not None and record is not None else words(mine))
    differ = ((early.differ[there], early.differ[mine])
              if {there, mine} <= set(early.differ) and same_start(theirs, ours) else None)
    return EarlyConflict(record=early.record, title=title, branch=there, claim="",
                         theirs=theirs, ours=ours, differ=differ,
                         ours_label=early.other if here is None else "")


def merge_conflict_of(core: Any, ref: str) -> str | None:
    """The open merge-time conflict (``IC-###``) that asks the question of the early
    decision ``ref`` names (the decision or its record): when a merge left one on the same
    record, its card is the one question shown, and its answer answers the decision
    (``answer_from_conflict``)."""
    index = core.index()
    wanted = " ".join(ref.split()).upper()
    early = early_of(index.get(wanted))
    record_id = early.record if early is not None else wanted
    if record_id not in index or (early is None and not early_decisions(index, record_id)):
        return None
    block = index[record_id].fields.get("conflict")
    if isinstance(block, Mapping) and block.get("id"):
        return str(block["id"])
    return None
