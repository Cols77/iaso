"""Premises (JUDGE, SR-102): the owner's words a record rests on.

``premise_of(core, record)`` gives what the judge is shown: the owner's whole logged message
or messages the record derives from, the stored question when the answer was short, and the
parent intent, and the owner's question-tool answers about the record, at whichever version
they were asked (``answers``, SR-212). It reads the session prompt log first (the main
checkout's too, through git's common directory); the owner's messages are not copied into the
tracked log (DEC-116). A record is judged once, where the words are (the machine that captured
it); another checkout without that log never judges it again for want of them (SR-239 EX-10),
and nothing marks the words as missing. ``premise`` entries committed before DEC-116 still
serve as a fallback. A record whose
premise is only a fragment of the owner's words (older records) says so: ``fragment`` holds the
fragment and ``messages`` is empty.

``problems(core)`` is what ``iaso validate`` reports: a premise whose digest is not the
digest of its text."""

from __future__ import annotations

from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

PREFIX_MIN = 12


@dataclass(frozen=True)
class Premise:
    """What a record rests on. ``messages``: ``({"digest", "text"}, ...)`` (the owner's whole
    logged messages, each with its ``date`` when known); ``question``: the stored question a
    short answer answered; ``parent``: the confirmed parent intent, if any; ``fragment``: the
    owner's words as the record quotes them when no whole message is on file; ``answers``:
    ``({"digest", "question", "options", "answer", "date"}, ...)``, the owner's question-tool
    answers (``digest``: their log entry) that name the record."""

    messages: tuple[Mapping[str, str], ...] = ()
    question: str = ""
    parent: str | None = None
    fragment: str = ""
    answers: tuple[Mapping[str, Any], ...] = ()

    @property
    def on_file(self) -> bool:
        return bool(self.messages)

    @property
    def digest(self) -> str:
        return digest_of(self)

    def as_input(self) -> dict[str, Any]:
        """The ``premise`` object of a judge job's record entry."""
        messages = [dict(m) for m in self.messages]
        if not messages and self.fragment:
            messages = [{"digest": _sha(self.fragment), "text": self.fragment,
                         "partial": True}]
        given = {"messages": messages, "question": self.question, "parent": self.parent}
        if self.answers:                # absent when none: older inputs keep their digest
            given["answers"] = [dict(a) for a in self.answers]
        return given


def _sha(text: str) -> str:
    from iaso.normalize import sha256_text

    return sha256_text(text)


def input_digest(premise: Mapping[str, Any]) -> str:
    """The digest a verdict and an approval carry for a job's ``premise`` object: the
    message's own digest when there is one message, else the digest of the sorted message
    digests; nothing on file is ''. The owner's answers count only when there are some, so a
    premise without them keeps its digest; their dates (SR-613) and the option read in a typed
    one never count, so a verdict given before they were shown keeps its own."""
    from iaso.understand import files

    digests = sorted(str(m.get("digest")) for m in premise.get("messages") or ()
                     if isinstance(m, Mapping) and m.get("digest"))
    base = digests[0] if len(digests) == 1 else files.digest_of(digests) if digests else ""
    answers = [{k: v for k, v in a.items() if k not in ("date", "picked")}
               for a in premise.get("answers") or ()]
    unclear = [a.get("digest") for a in premise.get("unclear") or ()]
    if unclear:
        return files.digest_of([base, answers, unclear])
    return files.digest_of([base, answers]) if answers else base


def digest_of(premise: Premise) -> str:
    return input_digest(premise.as_input())


# --------------------------------------------------------------------------- the logs


def _prefix(digest: Any) -> str:
    return str(digest or "").strip().lower().removeprefix("sha256:")


def committed(core: Any) -> dict[str, dict[str, Any]]:
    """Digest -> ``{"text", "session", "used_by"}`` of the ``premise`` entries of the committed
    log (``used_by`` merged over the entries of one digest)."""
    out: dict[str, dict[str, Any]] = {}
    for entry in core.events():
        if entry.kind != "premise":
            continue
        digest, text = entry.payload.get("digest"), entry.payload.get("text")
        if not isinstance(digest, str) or not isinstance(text, str):
            continue
        held = out.setdefault(digest, {"text": text, "session": entry.payload.get("session"),
                                       "used_by": []})
        for who in entry.payload.get("used_by") or ():
            if str(who) not in held["used_by"]:
                held["used_by"].append(str(who))
    return out


def message_for(core: Any, prefix: Any, known: Mapping[str, Mapping[str, Any]] | None = None
                ) -> Mapping[str, str] | None:
    """The whole message a digest (or a prefix of it, 12+ hex digits) names: the
    session's prompt log first, then the ``premise`` entries committed before DEC-116. None when
    neither has it."""
    wanted = _prefix(prefix)
    if len(wanted) < PREFIX_MIN:
        return None
    from iaso.approvals import Refused, find_prompt

    try:
        found = find_prompt(core, wanted)
        return {"digest": str(found["digest"]), "text": str(found["text"]),
                **({"date": str(found["at"])} if found.get("at") else {}),
                # SR-650: the owner's yes that started an idea, with what it answered
                **({"question": str(found["question"])} if found.get("question") else {})}
    except Refused:
        pass
    held = committed(core) if known is None else known
    for digest, item in held.items():
        if _prefix(digest).startswith(wanted):
            return {"digest": digest, "text": str(item["text"])}
    return None


def _prompt_prefixes(record: Any) -> list[str]:
    out: list[str] = []
    if record.fields.get("prompt"):
        out.append(str(record.fields["prompt"]))
    for example in record.fields.get("examples") or ():
        if isinstance(example, Mapping) and example.get("prompt"):
            out.append(str(example["prompt"]))
    return out


def _parents(index: Mapping[str, Any], record: Any) -> list[Any]:
    return [index[link.target.record] for link in record.links
            if link.kind == "derives_from" and link.target.record in index
            and index[link.target.record].kind == "intent"]


def _quote(record: Any) -> str:
    quote = record.fields.get("quote")
    if isinstance(quote, (list, tuple)):
        return " ".join(" ".join(str(q).split()) for q in quote)
    return " ".join(str(quote or "").split())


ANSWER_VIA = {"question-answer": "question-tool", "pre-intent": "read"}


def answer_source(kind: str, payload: Mapping[str, Any]) -> bool:
    via = payload.get("via")
    return (kind in ANSWER_VIA and via == ANSWER_VIA[kind]) or (
        kind == "question-answer" and via == "read" and bool(payload.get("message_digest"))
    )


CONTEXT = "reply-context"


def unclear(entry: Any) -> bool:
    """A reply the owner typed to a question with options that iaso's reader could not take for
    an answer: nobody's answer (SR-468), yet their words on the point."""
    payload = entry.payload
    return entry.kind == "question-answer" and bool(payload.get("non_answer")) and not any(
        payload.get(k) is not None for k in ("confirms", "proof", "study", "left"))


def unclear_on(core: Any, record: Any, answers: Sequence[Mapping[str, Any]]
               ) -> list[dict[str, Any]]:
    """The unclear replies a capture tied to ``record``, as the judge is shown them: context that
    approves nothing. One the owner answered on since is left out: that answer stands."""
    from iaso.words import events_of

    ties = [e for e in events_of(core, (CONTEXT,)) if any(
        r.get("id") == record.id for r in e.payload.get("records") or ())]
    if not ties:
        return []
    _, _, _, history = _answer_data(core.events())
    tied = {str(e.payload.get("reply")) for e in ties for r in e.payload["records"]
            if r.get("id") == record.id and (      # a renumbered record left its id to another
                r.get("hash") == record.hash
                or (record.id, r.get("hash")) not in history.renumbers)}
    since = max((str(a.get("date") or "") for a in answers), default="")
    return [{"digest": e.digest, "question": str(e.payload.get("question") or ""),
             "options": list(e.payload.get("options") or ()),
             "typed": str(e.payload.get("answer") or ""), "date": str(e.at)}
            for e in events_of(core, ("question-answer",))
            if e.digest in tied and unclear(e) and str(e.at) > since]


def reply_text(core: Any, payload: Mapping[str, Any]) -> str:
    """Return the original typed reply from the prompt log when the answer names it."""
    if payload.get("via") == "read" and payload.get("message_digest"):
        found = message_for(core, payload["message_digest"])
        if found is not None:
            return found["text"]
    return str(payload.get("answer") or payload.get("text") or "")


def said_on(core: Any, entry: Any) -> dict[str, str]:
    """``{"date": ...}``: when the owner gave this answer (SR-613), never when it was tied to a
    record or read; left out when that is not known, never a guess. With it (SR-468), the
    ``note`` they wrote beside the option, and the ``reading`` of their words they confirmed.
    ``picked`` (SR-214): the option the reader found a typed answer to pick; "I accept all your
    recommendations" names none, and the judge took it for the one marked recommended."""
    payload = entry.payload
    if payload.get("via") == "read":
        date = (message_for(core, payload.get("message_digest")) or {}).get("date")
    else:
        date = entry.at
    more = {k: payload[k] for k in ("note", "reading") if isinstance(payload.get(k), str)}
    if entry.kind == "pre-intent" and payload.get("option"):
        more["picked"] = str(payload["option"])
    return {**({"date": str(date)} if date else {}), **more}


def answer_entries(core: Any, record: Any, *, verified_only: bool = False) -> list[Any]:
    """The owner's answers whose ``asked`` names ``record`` at its current version or at an
    earlier one never confirmed (SR-212 EX-6, SR-209 EX-4: the agent rewords the record to
    agree with the answer, and the reworded record goes back to the judge with that answer;
    SR-248 EX-9: an edit of a record confirmed on that answer is asked about again):
    question-tool answers, and the worker's ``pre-intent`` of a message answering what the
    last reply showed (``via: read``, SR-209 EX-2). Entries without that ``via`` or ``asked``
    (older ones) never count, except that without ``verified_only`` an unlinked answer given
    in the record's session, after its message, is returned too. No judging model is shown
    that one (SR-613 EX-2): ``judge.entry_for`` passes ``verified_only`` and
    ``evidence.Sources.linked`` keeps only linked answers."""
    from iaso.understand.short import is_short

    out: list[Any] = []
    approved, bound, answers, history = _answer_data(core.events())
    confirmed = approved.get(record.id, set())
    spoken = {} if verified_only else _message_sessions(core, record)

    from functools import cache

    @cache
    def branch() -> str:
        from iaso.understand.judge import _branch_of

        return _branch_of(core.root)

    for entry in answers:
        p = entry.payload
        if p.get("non_answer") or p.get("study") or p.get("purpose") == "workflow":
            continue
        asked = p.get("asked")
        if entry.digest in bound:
            asked = merge_asked(asked, bound[entry.digest])
        if is_short(asked):     # SR-614: it says what the owner's words are, not yes to a record
            continue
        # A proof receipt already names the demonstration it answers. Only an
        # explicit question binding below also makes it evidence of intent.
        if entry.kind == "question-answer" and p.get("via") == "question-tool" \
                and not asked and not p.get("lineage") and not p.get("free_text") \
                and not p.get("proof") \
                and not p.get("non_answer") \
                and p.get("session") in spoken and entry.at >= spoken[p.get("session")]:
            # the owner's answer to the agent's own question, in the session the record's
            # message was spoken in and after it (an earlier round's answer is not about this
            # record): it follows the loop into the worktree that captured the record, so
            # nothing already answered is asked again
            out.append(entry)
            continue
        if not answer_source(entry.kind, p) or not isinstance(asked, Mapping):
            continue
        if any(isinstance(item, Mapping) and history.applies(
                entry.digest, item, record.id, record.hash, confirmed,
                branch=branch() if item.get("branch") and item.get("hash") != record.hash else "",
        ) for item in asked.get("records") or ()):
            out.append(entry)
    return out


_ANSWERS: list[Any] = [None, -1, None]


def _answer_index(events: Sequence[Any]) -> tuple[dict[str, set[str]], dict[str, Any], list[Any]]:
    approved, bound, answers, _ = _answer_data(events)
    return approved, bound, answers


def _answer_data(events: Sequence[Any]
                 ) -> tuple[dict[str, set[str]], dict[str, Any], list[Any], EvidenceHistory]:
    """Once per event list (a judge job scanned the whole log for each of its records): the
    approved hashes by record id, SR-362's ``answer-bound`` asks by answer digest, and the
    answer entries, in log order."""
    # shortcut: one entry keyed by the list's identity and length, as _said_corpus
    if _ANSWERS[0] is not events or _ANSWERS[1] != len(events):
        approved: dict[str, set[str]] = {}
        bound: dict[str, Any] = {}
        answers: list[Any] = []
        history = EvidenceHistory()
        for e in events:
            history.observe(e)
            if e.kind == "approval":
                history.confirm(e.payload)
            if e.kind == "approval":
                for r in e.payload.get("records") or ():
                    if isinstance(r, Mapping):
                        approved.setdefault(str(r.get("id")), set()).add(str(r.get("hash")))
            elif e.kind == "answer-bound":
                target, asked = str(e.payload.get("answer")), e.payload.get("asked")
                if isinstance(asked, Mapping):
                    bound[target] = merge_asked(bound.get(target), asked)
            elif e.kind in ANSWER_VIA:
                answers.append(e)
        _ANSWERS[:] = [events, len(events), (approved, bound, answers, history)]
    return _ANSWERS[2]


class EvidenceHistory:
    """State as of a point in the log, shared by selection and replay."""

    def __init__(self) -> None:
        self.inactive: set[tuple[str, str]] = set()
        self.cutoffs: dict[tuple[str, str], str] = {}
        self.reopened: dict[tuple[str, str], set[str]] = {}    # wordings linked after the cutoff
        self.targets: dict[str, set[str]] = {}
        self.by_key: dict[str, set[tuple[str, str]]] = {}
        self.renumbers: set[tuple[str, str]] = set()
        self.aliases: dict[tuple[str, str], tuple[str, str]] = {}

    def observe(self, event: Any) -> None:
        payload = event.payload
        if event.kind == "answer-unbound":
            self.inactive.update(self.by_key.pop(str(payload.get("key")), ()))
        elif event.kind == "renumber":
            old_id, old_hash = payload.get("from"), payload.get("old_hash")
            new_id, new_hash = payload.get("to"), payload.get("new_hash")
            if all(isinstance(value, str) and value
                   for value in (old_id, old_hash, new_id, new_hash)):
                old = (old_id, old_hash)
                self.renumbers.add(old)
                self.aliases[(new_id, new_hash)] = self.aliases.get(old, old)
        elif event.kind in (*ANSWER_VIA, "answer-bound"):
            asked = payload.get("asked")
            if not isinstance(asked, Mapping):
                return
            digest = str(payload.get("answer")) if event.kind == "answer-bound" else event.digest
            for item in asked.get("records") or ():
                if not isinstance(item, Mapping):
                    continue
                rid = str(item.get("id"))
                self.targets.setdefault(digest, set()).add(rid)
                # a capture's own link (it names no question), after an approval used the answer
                if event.kind == "answer-bound" and not asked.get("key") \
                        and self.cutoffs.get((digest, rid), item.get("hash")) != item.get("hash"):
                    self.reopened.setdefault((digest, rid), set()).add(str(item.get("hash")))
                if item.get("supersedes"):
                    self.inactive.add((str(item["supersedes"]), rid))
                keys = [item["key"]] if item.get("key") else asked.get("keys") or [asked.get("key")]
                for key in keys:
                    if key:
                        self.by_key.setdefault(str(key), set()).add((digest, rid))

    def confirm(self, payload: Mapping[str, Any]) -> None:
        for item in payload.get("records") or ():
            if isinstance(item, Mapping):
                for digest in payload.get("answers") or ():
                    source, rid = str(digest), str(item.get("id"))
                    targets = self.targets.get(source)
                    if targets is None or rid in targets:
                        at = str(item.get("hash"))
                        if self.cutoffs.setdefault((source, rid), at) != at \
                                and self.reopened.pop((source, rid), None):
                            self.cutoffs[source, rid] = at      # used again: closed again

    def applies(self, source: str, item: Mapping[str, Any], rid: str, version: str,
                confirmed: Collection[str], *, branch: str = "") -> bool:
        origin = str(item.get("id")), str(item.get("hash"))
        alias = self.aliases.get((rid, version))
        if (source, rid) in self.inactive:
            return False
        if self.cutoffs.get((source, rid), version) != version \
                and origin[1] not in self.reopened.get((source, rid), ()):
            return False
        if alias == origin:
            before = source, origin[0]
            return before not in self.inactive and (
                self.cutoffs.get(before, origin[1]) == origin[1]
                or origin[1] in self.reopened.get(before, ()))
        if origin[0] != rid or origin in self.renumbers and origin[1] != version:
            return False
        if origin[1] != version and item.get("branch") and item["branch"] != branch:
            return False
        if origin[1] != version and any(new_id == rid for new_id, _ in self.aliases):
            # A colliding ID can also name a different record before it was renumbered.
            return False
        return carries(origin[1], version, confirmed)


def only_attached(core: Any, record: Any) -> bool:
    """Whether every answer ``record`` rests on was tied to it by a capture (``answer_links``),
    none given to a question about it."""
    if decided_by(core, record):
        return False
    attached: set[str] = set()      # by a capture: a wording registered later names a key
    asked: set[str] = set()
    events = core.events()
    history = _answer_data(events)[3]
    ids = {record.id, *(old for (new, _), (old, _) in history.aliases.items()
                        if new == record.id)}      # a merge may have renumbered the record
    for e in events:
        if e.kind not in ("answer-bound", *ANSWER_VIA) \
                or not isinstance(e.payload.get("asked"), Mapping):
            continue
        about = any(isinstance(r, Mapping) and r.get("id") in ids
                    for r in e.payload["asked"].get("records") or ())
        if about and e.kind == "answer-bound" and not e.payload["asked"].get("key"):
            attached.add(str(e.payload.get("answer")))
        elif about:
            digest = str(e.payload.get("answer")) if e.kind == "answer-bound" else e.digest
            # used by an approval of another wording: only a capture's later link carries it here
            if all(history.cutoffs.get((digest, i), record.hash) == record.hash for i in ids):
                asked.add(digest)
    cited = {e.digest for e in answer_entries(core, record, verified_only=True)}
    return bool(cited) and cited <= attached - asked


def merge_asked(earlier: Any, latest: Mapping[str, Any]) -> dict[str, Any]:
    earlier = earlier or {}
    records = [*(earlier.get("records") or ()), *(latest.get("records") or ())]
    return {**earlier, **latest, "records": list({
        (r.get("id"), r.get("hash"), r.get("key"), tuple(r.get("passage") or ())): r
        for r in records if isinstance(r, Mapping)
    }.values())}


def _message_sessions(core: Any, record: Any, lookup: Any = None) -> dict[str, str]:
    """The sessions the owner spoke the messages ``record`` cites in, each with the time of
    the earliest of them there ('' when the prompt log has none)."""
    from iaso.approvals import Refused, find_prompt

    index = core.index()
    sources = [record] if record.kind == "intent" else [*_parents(index, record), record]
    out: dict[str, str] = {}
    for source in sources:
        for prefix in _prompt_prefixes(source):
            wanted = _prefix(prefix)
            if len(wanted) < PREFIX_MIN:
                continue
            try:
                entry = lookup(wanted) if lookup is not None else find_prompt(core, wanted)
                session, at = entry.get("session"), str(entry.get("at") or "")
            except Refused:
                continue
            if session:
                out[str(session)] = min(out.get(str(session), at), at)
    return out


def carries(asked: str, current: str, confirmed: Collection[str]) -> bool:
    """Whether an answer asked about a record at hash ``asked`` counts for it at ``current``:
    the same version, or an earlier one never confirmed (the answer is still the open
    conversation about the record)."""
    return asked == current or asked not in confirmed


def answers_of(core: Any, record: Any, *, verified_only: bool = False
               ) -> tuple[dict[str, Any], ...]:
    """The owner's question-tool answers about ``record`` at its current hash
    (``answer_entries``), as the judge is shown them. A decision also gets the answers to its
    own question (``decided_by``) however they name their records: a decision written from an
    answer is not in that answer's ``asked``, and judged without it the owner is asked again."""
    entries = answer_entries(core, record, verified_only=verified_only)
    if not verified_only:
        have = {e.digest for e in entries}
        entries.extend(e for e in decided_by(core, record) if e.digest not in have)
    approved, bound, _, history = _answer_data(core.events())
    confirmed = approved.get(record.id, set())
    branch = ""
    if bound and hasattr(core, "root"):
        from iaso.understand.judge import _branch_of

        branch = _branch_of(core.root)
    rows = []
    for entry in entries:
        payload = entry.payload
        text = reply_text(core, payload)
        asked = merge_asked(payload.get("asked"), bound.get(entry.digest) or {})
        targets = [target for target in asked["records"] if history.applies(
            entry.digest, target, record.id, record.hash, confirmed, branch=branch
        )]
        passages = [r.get("passage") for r in targets]
        if passages and all(p is not None for p in passages):
            text = "\n".join(text[start:end] for start, end in sorted(set(map(tuple, passages))))
        rows.append({"digest": entry.digest, "question": str(payload.get("question") or ""),
                     "options": list(payload.get("options") or ()), "answer": text,
                     **said_on(core, entry)})
    return tuple(rows)


def _norm(text: Any) -> str:
    return " ".join(str(text or "").split()).lower()


def decided_by(core: Any, record: Any) -> list[Any]:
    """The owner's question-tool answers that a decision records: it asks the question they
    answered and what it chose is the option they picked (or starts with its label)."""
    if record.kind != "decision":
        return []
    question, chosen = _norm(record.fields.get("question")), _norm(record.fields.get("chosen"))
    if not question or not chosen:
        return []
    out = []
    for e in _answer_index(core.events())[2]:    # SR-450: the job's one scan of the log
        p = e.payload
        if e.kind != "question-answer" or p.get("via") != "question-tool" \
                or p.get("non_answer") or p.get("lineage") or p.get("proof") \
                or _norm(p.get("question")) != question:
            continue
        picked = _norm(p.get("answer"))
        if picked and (chosen == picked or chosen.startswith(picked)):
            out.append(e)
    return out


def owner_words(core: Any) -> list[tuple[str, str]]:
    """SR-335: ``(text, at)`` of the owner's own logged words: their question-tool answers
    and the prompts they typed."""
    from iaso.understand import read
    from iaso.words import events_of

    said = [(str(e.payload.get("answer") or ""), e.at)
            for e in events_of(core, ("question-answer",))
            if e.payload.get("via") == "question-tool"]
    return said + [(str(p.get("text") or ""), str(p.get("at") or ""))
                   for p in read._prompt_entries(core)]


def owner_quoted(record: Any, said: Sequence[tuple[str, str]]) -> bool:
    """SR-335 EX-1, EX-3: a decision the owner's words settle before it is approved: its
    ``quote`` (else what it chose) is verbatim in words of theirs (``owner_words``). One only
    the agent wrote, or one that misquotes them, is not."""
    from iaso.approvals import quote_in_prompt
    from iaso.understand import recover

    if record.kind != "decision":
        return False
    quoted = recover.quote_parts(record) or [str(record.fields.get("chosen") or "")]
    corpus = _said_corpus(said)
    # recover.holds over each text: a flattened text holds no line break, so no match spans two
    # texts, and "\n" is a word boundary like a text's own start or end
    return all(q and q in corpus and quote_in_prompt(q, corpus)
               for q in (recover._flat(p) for p in quoted))


_CORPUS: list[Any] = [None, -1, ""]


def _said_corpus(said: Sequence[tuple[str, str]]) -> str:
    """The owner's words flattened once and joined by line breaks (report-e8bbe3f7: flattening
    each text again for every quote of every decision took about a minute per tidy job)."""
    # shortcut: one entry keyed by the list's identity and length; callers pass a list built
    # once per pass and never edit it in place, key on content if one ever does
    if _CORPUS[0] is not said or _CORPUS[1] != len(said):
        from iaso.understand import recover

        _CORPUS[:] = [said, len(said), "\n".join(recover._flat(text) for text, _ in said)]
    return _CORPUS[2]


def premise_of(core: Any, record: Any, *, statuses: Mapping[str, Any] | None = None,
               known: Mapping[str, Mapping[str, Any]] | None = None,
               verified_only: bool = False) -> Premise:
    """The premise of ``record`` (see the module docstring)."""
    index = core.index()
    sources = [record] if record.kind == "intent" else _parents(index, record)
    prefixes: list[str] = []
    for source in sources:
        prefixes += _prompt_prefixes(source)
    if record.kind != "intent":
        prefixes += _prompt_prefixes(record)
    held = committed(core) if known is None else known
    messages: list[Mapping[str, str]] = []
    for prefix in prefixes:
        message = message_for(core, prefix, held)
        if message is not None and all(message["digest"] != m["digest"] for m in messages):
            messages.append(message)
    question = " ".join(" ".join(str(s.fields.get("question") or "").split())
                        for s in sources).strip() or " ".join(
        " ".join(m["question"].split()) for m in messages if m.get("question"))
    parent = None
    if record.kind != "intent":
        states = statuses if statuses is not None else core.status(
            [p.id for p in sources])
        for source in sources:
            state = states.get(source.id)
            if state is not None and state.confirmation == "confirmed":
                parent = source.id
                break
    fragment = ""
    if not messages:
        fragment = " ".join(q for q in (_quote(s) for s in sources) if q)
    return Premise(messages=tuple(messages), question=question, parent=parent,
                   fragment=fragment, answers=answers_of(core, record, verified_only=verified_only))


def _digest_matches(digest: str, text: str) -> bool:
    from iaso.approvals import prompt_digest

    return digest in (prompt_digest(text), _sha(text))


def problems(core: Any) -> list[str]:
    """What ``iaso validate`` reports about the ``premise`` entries committed before DEC-116:
    a digest that is not the digest of its text. None are written any more."""
    if core is None:
        return []
    out: list[str] = []
    held: dict[str, str] = {}
    for entry in core.events():
        if entry.kind != "premise":
            continue
        digest, text = entry.payload.get("digest"), entry.payload.get("text")
        if not isinstance(digest, str) or not isinstance(text, str):
            out.append(f"premise entry {entry.name or entry.digest[:19]} lacks its digest "
                       "or its text")
            continue
        if not _digest_matches(digest, text):
            out.append(f"premise {digest[:19]}: the digest is not the digest of its text")
            continue
        held[digest] = text
    return out


def used_by(core: Any, digest: str) -> Sequence[str]:
    item = committed(core).get(digest)
    return tuple(item["used_by"]) if item else ()


def digests(items: Iterable[Mapping[str, str]]) -> list[str]:
    return sorted(m["digest"] for m in items)
