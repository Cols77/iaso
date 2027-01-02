"""``iaso capture``: a whole read-back in one call (sp2 5.1, SR-034).

The document carries the owner's verbatim words, the restatement, what will and won't be
done, labelled assumptions, requirements with given/when/then examples, decisions with
alternatives, and updates of existing records. Everything is checked before anything is
written (a failure writes nothing); every record written is ``proposed``; IDs come only from
``Store.next_id`` and links only from ``CoreAPI.add_link`` (pinned at once). Capture only
queues the judge job; judge and the fast track run there (SR-242, SR-248).
"""

from __future__ import annotations

import contextlib
import json
import re
from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING, Any

from iaso.capture.autoapprove import CLAIM_KIND, never_on_line
from iaso.capture.records import (
    ANSWER_NEEDS_QUESTION,
    OWNER_AGAIN,
    CaptureError,
    example_entry,
    intent_fields,
    is_short_answer,
    new_record,
    only,
    owner_next,
    record_fields,
    rewrite,
    short_title,
    supersede_decision,
    title_or,
)
from iaso.contracts import KIND_PREFIX, CaptureResult, Target
from iaso.links import kind_allowed, live_examples

if TYPE_CHECKING:
    from iaso.api import Core

UPDATABLE = {"intent": ("readback", "will", "wont", "assumptions", "add_assumptions", "title",
                        "problem"),
             "requirement": ("statement", "title", "examples", "add_examples", "proof",
                             "guards"),
             "decision": ("chosen", "alternatives", "rationale", "title", "recommended")}

# what each part of a capture document takes; ``updates`` has its own list (``UPDATABLE``)
TAKES = {"intent": ("quote", "readback", "title", "question", "problem", "will", "wont",
                    "assumptions", "mode", "supersedes"),
         "requirement": ("title", "statement", "feature", "examples", "proof", "guards",
                         "implemented_by", "supersedes"),
         "decision": ("title", "question", "chosen", "alternatives", "recommended", "matters",
                      "rationale", "quote", "decides", "supersedes"),
         "example": ("id", "given", "when", "then", "quote", "prompt")}


DROPPED = ("iaso: {id} lost {n} of its {key}: `{key}` in an update replaces the whole list. "
           "Put back those that still hold, {how}: {items}")
PUT_BACK = {"assumptions": "under `add_assumptions`", "examples": "under `add_examples`",
            "will": "in the whole `will` list", "wont": "in the whole `wont` list"}


def _dropped(record_id: str, before: Mapping[str, Any], after: Mapping[str, Any]) -> list[str]:
    """What an update took out of a list it replaced, one line a list. numer-r, 2027-01-01: one new
    assumption sent alone took about 30 with it, and nothing said so. A reworded line is gone too,
    so the other lists count only when they got shorter."""
    def said(item: Any) -> Any:
        return {k: item.get(k) for k in ("given", "when", "then")} \
            if isinstance(item, Mapping) else str(item)

    out = []
    for key, how in PUT_BACK.items():
        old, new = ([said(i) for i in fields.get(key) or ()] for fields in (before, after))
        gone = [i for i in old if i not in new]
        if gone and (key == "assumptions" or len(new) < len(old)):
            out.append(DROPPED.format(id=record_id, n=len(gone), key=key, how=how,
                                      items=json.dumps(gone, ensure_ascii=False)))
    return out


def check_quote(core: Core, prompt: str, quote: str) -> Mapping[str, Any]:
    """The logged prompt ``prompt`` names, when ``quote`` is a verbatim part of it (after
    body normalization, whole words); else ``CaptureError`` (exit 2)."""
    from iaso.approvals import Refused, find_prompt, quote_in_prompt
    from iaso.normalize import normalize_text

    try:
        entry = find_prompt(core, prompt)
    except Refused as exc:
        raise CaptureError(str(exc)) from exc
    if not quote_in_prompt(normalize_text(quote), normalize_text(str(entry["text"]))):
        raise CaptureError("the quote is not a verbatim part of that prompt; the owner's "
                           "words are never paraphrased into a quote" + _said_in(core, quote))
    return entry


def _said_in(core: Core, quote: str) -> str:
    """Where the words do stand, when exactly one other message holds them (the lean round,
    2027-01-02: the agent had named an older request and then tried one wording after another)."""
    from iaso.approvals import prompt_entries, quote_in_prompt
    from iaso.normalize import normalize_text

    said = normalize_text(quote)
    found = {str(e.get("digest")): e for e in prompt_entries(core.paths)
             if quote_in_prompt(said, normalize_text(str(e.get("text") or "")))}
    if len(found) != 1:
        return ""
    (digest, entry), = found.items()
    return (f". These words stand in another message, of {entry.get('at')}: if that is the "
            f"request, give --prompt {digest}")


def _known(index: Mapping[str, Any], kind: str, item: Mapping[str, Any], name: str) -> None:
    """Refuse a key iaso would drop without a word (the lean round, 2027-01-02: ``id`` in
    ``intent``, meant to add to that intent, was read as a new intent with no quote)."""
    rid = str(item.get("id") or "")
    if kind != "example" and rid:
        if rid not in index or index[rid].kind != kind:
            raise CaptureError(f"{name}: no {kind} {rid}. A new one takes no id: iaso gives it")
        add = (f'To add requirements or decisions to it, write "intent": "{rid}", with no quote '
               "and no readback. " if kind == "intent" else "")
        raise CaptureError(f'{name}: {rid} exists already. {add}To change {rid} itself, write '
                           f'"updates": [{{"id": "{rid}", ...}}]')
    only(TAKES[kind], item, name)


def _as_list(value: Any, name: str) -> list[Any]:
    if value is None:
        return []
    if not isinstance(value, list):
        raise CaptureError(f"{name} must be a list")
    return value


def _examples(raw: Any, name: str, start: int = 1) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for n, item in enumerate(_as_list(raw, name), start=start):
        if not isinstance(item, Mapping):
            raise CaptureError(f"{name}[{n - start}] must be a mapping")
        _known({}, "example", item, f"{name}[{n - start}]")
        out.append(example_entry(str(item.get("id") or f"EX-{n}"), str(item.get("given") or ""),
                                 str(item.get("when") or ""), str(item.get("then") or ""),
                                 item.get("quote")))
    return out


def _guards(raw: Any, name: str) -> dict[str, str]:
    """SR-496: the guard table of a path outside a normal session (``iaso.guards.entry``)."""
    from iaso import guards

    try:
        return guards.entry(raw, name)
    except ValueError as exc:
        raise CaptureError(str(exc)) from exc


def _inflight_check(core: Core, written: Sequence[str], updated: Sequence[str],
                    intent_id: str | None, backend: Any) -> dict[str, list[str]]:
    """``iaso.awareness.early.after_capture``; the DECs it raised join ``written``. An
    error never fails the capture: it is named in one line."""
    before = set(core.index())
    try:
        from iaso.awareness.early import after_capture

        lines = after_capture(core, written=written, updated=updated, intent=intent_id,
                              backend=backend)
    except Exception as exc:  # noqa: BLE001 - intent in flight is advisory
        return {"written": [], "lines": [f"iaso: intent in flight not checked ({exc})"]}
    raised = sorted(set(core.index()) - before)
    return {"written": raised, "lines": lines}


def _inflight_preview(core: Core, plan: _Plan, backend: Any) -> list[str]:
    try:
        from iaso.awareness.early import preview

        return preview(core, plan.requirements, plan.updates, backend=backend)
    except Exception as exc:  # noqa: BLE001 - advisory
        return [f"iaso: intent in flight not checked ({exc})"]


def _readable(kind: str, record_id: str, fields: Mapping[str, Any], name: str) -> None:
    """Refuse a record iaso could not read back, with the reader itself, before the first one of
    the document is written: numer-u, 2027-01-02, a capture that stopped half-way left the records
    it had written, unread by the judge, and the next try wrote them again."""
    from iaso.model import RecordError, record_from_parts
    from iaso.store import ordered_frontmatter

    try:
        record_from_parts(ordered_frontmatter(kind, record_id, fields), "", "")
    except RecordError as exc:
        why = str(exc).removeprefix(f"{record_id}: ")
        raise CaptureError(f"{name} ({fields.get('title') or 'no title'}): {why}; nothing was "
                           "written") from exc


class _Plan:
    """The checked document: what will be written, before anything is."""

    def __init__(self, core: Core, doc: Mapping[str, Any]) -> None:
        if not isinstance(doc, Mapping):
            raise CaptureError("the capture document must be a mapping")
        unknown = set(doc) - {"intent", "requirements", "decisions", "updates", "answer_links",
                              "later"}
        if unknown:
            raise CaptureError("unknown keys in the capture document: "
                               + ", ".join(sorted(unknown)))
        index = core.index()
        self.intent_ref: str | None = None
        self.intent: dict[str, Any] | None = None
        self.intent_supersedes: list[str] = []
        raw_intent = doc.get("intent")
        if isinstance(raw_intent, str):
            if index.get(raw_intent) is None or index[raw_intent].kind != "intent":
                raise CaptureError(f"no intent {raw_intent}")
            self.intent_ref = raw_intent
        elif isinstance(raw_intent, Mapping):
            _known(index, "intent", raw_intent, "intent")
            self.intent = intent_fields(
                str(raw_intent.get("quote") or ""), str(raw_intent.get("readback") or ""),
                will=raw_intent.get("will"), wont=raw_intent.get("wont"),
                assumptions=raw_intent.get("assumptions"),
                mode=str(raw_intent.get("mode") or "incremental"),
                title=str(raw_intent.get("title") or ""),
                question=raw_intent.get("question"), problem=raw_intent.get("problem"))
            # report-0ac085dc: a new intent replaces an earlier one by naming it
            self.intent_supersedes = [str(o) for o in _as_list(raw_intent.get("supersedes"),
                                                              "intent.supersedes")]
            for gone in self.intent_supersedes:
                if gone not in index or index[gone].kind != "intent":
                    raise CaptureError(f"intent: supersedes {gone} is not an existing intent")
        elif raw_intent is not None:
            raise CaptureError("intent must be a mapping or an INT ID")
        from iaso import ideas  # SR-647: the parts the owner agreed to put off

        self.later: list[dict[str, str]] = []
        if doc.get("later") is not None:
            if raw_intent is None:
                raise CaptureError("later needs the intent that puts the parts off")
            try:
                self.later = ideas.later_items(doc["later"])
                if any(i.get("same_as") for i in self.later):
                    ideas.check_same(core.root, self.later,
                                     [self.intent_ref, *self.intent_supersedes])
            except ValueError as exc:
                raise CaptureError(str(exc)) from exc
        self.requirements: list[dict[str, Any]] = []
        for n, item in enumerate(_as_list(doc.get("requirements"), "requirements")):
            if not isinstance(item, Mapping):
                raise CaptureError(f"requirements[{n}] must be a mapping")
            _known(index, "requirement", item, f"requirements[{n}]")
            title = title_or(item.get("title"), item.get("statement"))
            if not title:
                raise CaptureError(f"requirements[{n}] needs a title or a statement")
            feature = item.get("feature")
            if feature is not None and str(feature) not in index:
                raise CaptureError(f"requirements[{n}]: feature {feature} does not exist")
            paths = [str(p) for p in _as_list(item.get("implemented_by"), "implemented_by")]
            for path in paths:
                if core.hash_target(Target(path=path)) is None:
                    raise CaptureError(f"requirements[{n}]: implemented_by {path} does not "
                                       "exist yet: capture without implemented_by, then link "
                                       "it once the file exists (iaso link SR-### "
                                       "implemented_by <path>)")
            fields: dict[str, Any] = {"title": title,
                                      "statement": " ".join(str(item.get("statement")
                                                                or title).split())}
            if feature is not None:
                fields["feature"] = str(feature)
            fields["examples"] = _examples(item.get("examples"), f"requirements[{n}].examples")
            if item.get("proof") is not None:  # SR-127: how the owner will see it working
                from iaso.capture.proof import proof_entry

                fields["proof"] = proof_entry(item["proof"], f"requirements[{n}].proof")
            if item.get("guards") is not None:  # SR-496: a new path says what becomes of each
                fields["guards"] = _guards(item["guards"], f"requirements[{n}].guards")
            olds = [str(o) for o in _as_list(item.get("supersedes"), "supersedes")]
            for old in olds:
                if old not in index or index[old].kind != "requirement":
                    raise CaptureError(f"requirements[{n}]: supersedes {old} is not an "
                                       "existing requirement")
            self.requirements.append({"fields": fields, "paths": paths, "supersedes": olds})
        if (self.requirements or doc.get("decisions")) and not (self.intent or self.intent_ref):
            raise CaptureError("requirements and decisions derive from an intent: give "
                               "intent (the owner's words) or an existing INT ID")
        self.decisions: list[dict[str, Any]] = []
        for n, item in enumerate(_as_list(doc.get("decisions"), "decisions")):
            if not isinstance(item, Mapping):
                raise CaptureError(f"decisions[{n}] must be a mapping")
            _known(index, "decision", item, f"decisions[{n}]")
            question = " ".join(str(item.get("question") or "").split())
            chosen = " ".join(str(item.get("chosen") or "").split())
            if not question or not chosen:
                raise CaptureError(f"decisions[{n}] needs a question and the chosen option")
            alternatives = [" ".join(str(a).split()) for a in
                            _as_list(item.get("alternatives"), "alternatives")]
            recommended = item.get("recommended")
            if recommended is not None and recommended not in [chosen, *alternatives]:
                raise CaptureError(f"decisions[{n}]: recommended must be an option")
            decides = []
            for ref in _as_list(item.get("decides"), "decides"):
                ref = str(ref)
                if ref.startswith("#") and ref[1:].isdigit():
                    if not 1 <= int(ref[1:]) <= len(self.requirements):
                        raise CaptureError(f"decisions[{n}]: no requirement {ref}")
                elif ref not in index:
                    raise CaptureError(f"decisions[{n}]: no record {ref}")
                elif not kind_allowed("decides", "decision", index[ref].kind):
                    raise CaptureError(f"decisions[{n}]: decides {ref} ({index[ref].kind}) is "
                                       "not allowed: a decision decides an intent or a "
                                       "requirement")
                decides.append(ref)
            fields = {"title": title_or(item.get("title"), question),
                      "question": question, "chosen": chosen, "alternatives": alternatives,
                      "matters": bool(item.get("matters"))}
            if item.get("rationale"):
                fields["rationale"] = " ".join(str(item["rationale"]).split())
            if item.get("quote"):     # SR-335: the owner's words it rests on, verbatim
                fields["quote"] = " ".join(str(item["quote"]).split())
            if recommended is not None:
                fields["recommended"] = recommended
            olds = [str(o) for o in _as_list(item.get("supersedes"), "supersedes")]
            for old in olds:
                if old not in index or index[old].kind != "decision":
                    raise CaptureError(f"decisions[{n}]: supersedes {old} is not an "
                                       "existing decision")
            self.decisions.append({"fields": fields, "decides": decides, "supersedes": olds})
        self.updates: list[tuple[str, dict[str, Any]]] = []
        self.merged: list[str] = []
        self._cover(index)
        for n, item in enumerate(_as_list(doc.get("updates"), "updates")):
            if not isinstance(item, Mapping) or not isinstance(item.get("id"), str):
                raise CaptureError(f"updates[{n}] needs an id")
            record = index.get(item["id"])
            if record is None:
                raise CaptureError(f"updates[{n}]: no record {item['id']}")
            allowed = UPDATABLE.get(record.kind, ())
            changes = {k: v for k, v in item.items() if k != "id"}
            bad = set(changes) - set(allowed)
            if bad or not changes and not doc.get("answer_links"):   # an answer alone is news
                raise CaptureError(f"updates[{n}]: {record.id} ({record.kind}) takes "
                                   + ", ".join(allowed))
            self.updates.append((record.id, self._changes(record, changes)))
        for kind, items in (("intent", [self.intent] if self.intent else []),
                            ("requirement", [r["fields"] for r in self.requirements]),
                            ("decision", [d["fields"] for d in self.decisions])):
            for fields in items:
                _readable(kind, f"{KIND_PREFIX[kind]}-001", fields, f"the new {kind}")
        for rid, changes in self.updates:
            _readable(index[rid].kind, rid, {**record_fields(index[rid]), **changes}, rid)

    def _cover(self, index: Mapping[str, Any]) -> None:
        """SR-383: a requirement or decision an existing live record already covers supersedes
        it, or edits it, instead of standing beside it as a near-duplicate."""
        from iaso.query import superseded_ids
        from iaso.text import terms

        gone = superseded_ids(index)

        def closest(kind: str, text: str, taken: set[str]) -> str | None:
            mine, best, found = terms(text), COVER_MIN, None
            apart = []
            for rid, rec in index.items():
                if rec.kind != kind or rid in gone or rid in taken:
                    continue
                body = rec.fields.get("statement") or rec.fields.get("question") or ""
                other = terms(f"{rec.title} {body}")
                score = len(mine & other) / len(mine | other) if mine | other else 0.0
                if score < COVER_MIN:
                    continue
                if turning(text) != turning(f"{rec.title} {body}"):
                    apart.append(rid)       # the opposite, or another amount: never replaced
                elif score >= best:
                    best, found = score, rid
            if found is None and apart:
                self.merged.append(
                    f"{', '.join(apart)} says nearly the same with another negation, direction or "
                    "number: both are kept; if the new one replaces it, name it in supersedes")
            return found

        taken: set[str] = {o for r in [*self.requirements, *self.decisions]
                           for o in r["supersedes"]}
        for item in self.requirements:
            if not item["supersedes"]:
                f = item["fields"]
                old = closest("requirement", f"{f['title']} {f['statement']}", taken)
                if old:
                    item["supersedes"].append(old)
                    taken.add(old)
                    self.merged.append(f"{old} covers it: superseded, not duplicated")
        kept = []
        for item in self.decisions:
            f = item["fields"]
            old = None if item["supersedes"] else \
                closest("decision", f"{f['title']} {f['question']}", taken)
            if old:
                taken.add(old)
                keys = ("title", "chosen", "alternatives", "rationale")
                self.updates.append((old, {k: f[k] for k in keys if k in f}))
                self.merged.append(f"{old} covers it: edited, not duplicated")
            else:
                kept.append(item)
        self.decisions = kept

    @staticmethod
    def _changes(record: Any, changes: Mapping[str, Any]) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for key, value in sorted(changes.items(), key=lambda c: c[0].startswith("add_")):
            if key == "examples":
                out["examples"] = _examples(value, f"{record.id}.examples")
            elif key == "add_examples":
                raw = [dict(e) for e in record.fields.get("examples") or []
                       if isinstance(e, Mapping)]
                from iaso.capture.records import next_example_id

                start = int(next_example_id(raw)[3:])
                out["examples"] = raw + _examples(value, f"{record.id}.add_examples", start)
            elif key == "add_assumptions":
                held = out.get("assumptions", record.fields.get("assumptions") or [])
                out["assumptions"] = [*held, *(
                    v for v in (" ".join(str(v).split()) for v in _as_list(value, key))
                    if v not in held)]
            elif key in ("will", "wont", "assumptions", "alternatives"):
                out[key] = [" ".join(str(v).split()) for v in _as_list(value, key)]
            elif key == "problem":     # one answer corrected leaves the others as they are
                from iaso.capture.records import problem_answers

                out[key] = {**(record.fields.get("problem") or {}), **problem_answers(value)}
            elif key == "title":
                out[key] = short_title(str(value))
            elif key == "proof":
                from iaso.capture.proof import proof_entry

                out[key] = proof_entry(value, f"{record.id}.proof")
            elif key == "guards":
                out[key] = _guards(value, f"{record.id}.guards")
            else:
                out[key] = " ".join(str(value).split())
        if "chosen" in out and "alternatives" not in out:
            from iaso.awareness.answer import early_of

            if early_of(record):   # the versions not chosen stay the alternatives
                was = [record.fields.get("chosen"), *(record.fields.get("alternatives") or [])]
                out["alternatives"] = [o for o in dict.fromkeys(was) if o and o != out["chosen"]]
        now = {**record.fields, **out}
        if "recommended" in out and out["recommended"] not in [now.get("chosen"),
                                                               *(now.get("alternatives") or [])]:
            raise CaptureError(f"{record.id}: recommended must be an option")
        return out


# the words that turn a sentence round or change its amount. ``terms`` drops most of them and
# every number, so they are read from the text itself
TURNING = frozenset("""
no not never none nor neither without cannot except unless
above below over under before after until since off out inside outside
more less most least fewer min max minimum maximum first last higher lower earlier later
enable disable allow deny refuse block accept reject show hide open close start stop
include exclude add remove keep delete increase decrease newest oldest ascending descending
second minute hour day week month year
""".split())
_NUMBERS = {w: str(n) for w, n in zip(
    "two three four five six seven eight nine ten eleven twelve twenty thirty forty fifty sixty "
    "seventy eighty ninety hundred thousand".split(),
    [*range(2, 13), *range(20, 101, 10), 1000], strict=True)}


def turning(text: str) -> tuple[str, ...]:
    """The negations, directions, numbers and units of ``text``, each once, in its order: two
    texts that differ here do not say the same, however many words they share. The order
    counts, or "above 50 and below 30" would be "above 30 and below 50"."""
    found: dict[str, None] = {}
    for word in re.findall(r"\d+(?:[.,:]\d+)*|[a-z]+(?:['\u2019]t\b)?", text.lower()):
        if word[-2:] in ("'t", "\u2019t"):     # doesn't, can't
            word = "not"
        word = _NUMBERS.get(word, word)
        if word not in TURNING and len(word) > 3 and word[-1] in "sd":      # allows, closed
            word = word[:-2] if word.endswith("ed") and word[:-2] in TURNING and len(word) > 5 \
                else word[:-1]
        if word in TURNING or word[0].isdigit():
            found[word] = None
    return tuple(found)


COVER_MIN = 0.8  # shortcut: word overlap, not meaning; upgrade to the judge's verdict

READ_AS_UNCLEAR = ("iaso: the judge reads the reply the owner typed with these records, marked "
                   "as not clear: nothing is approved on it")
UNCHECKED_NOTE = ("quote not checked (no --prompt): it is kept as the agent's quote, not as "
                  "the owner's words, and triage never rates it faithful; give --prompt "
                  "<digest> of the owner's logged prompt")


def _answers(intent: Mapping[str, Any]) -> bool:
    """The intent quotes an answer, which is in no message."""
    return bool(intent.get("question")) or is_short_answer(intent["quote"])


def quoted_request(core: Core, prompt: str | None, quote: str | None,
                   question: str | None = None) -> str | None:
    """The request ``quote`` counts for, checked to hold it: ``prompt``, or the open loop's own
    when none is given. None: no quote, or nothing to check it against."""
    from iaso.understand.cmd_intent import request_for

    found = request_for(core, prompt) if quote else None
    if not found or not prompt and _answers({"quote": quote, "question": question}):
        return None
    return str(check_quote(core, found, str(quote))["digest"])


def _check_quotes(core: Core, plan: _Plan, prompt: str | None, named: bool = True) -> bool:
    """Check every quote the document stores as the owner's words against the logged
    prompt (before anything is written), and pin each example or decision quote to that
    prompt (``prompt`` on it; R8 A: triage counts only verified words). Returns whether
    a quote was left unchecked: no ``--prompt`` was given and no loop is open, or the quote is
    a short answer and the prompt is the loop's own, not ``named``."""
    examples = [e for item in plan.requirements for e in item["fields"]["examples"]
                if e.get("quote")]
    added = [e for _, changes in plan.updates for e in changes.get("examples") or []
             if e.get("quote") and not e.get("prompt")]
    decisions = [d["fields"] for d in plan.decisions if d["fields"].get("quote")]
    if not named and plan.intent is not None and _answers(plan.intent):
        prompt = None
    if not prompt:
        return plan.intent is not None or bool(examples) or bool(added)
    from iaso.approvals import quote_in_prompt
    from iaso.normalize import normalize_text

    entry = (check_quote(core, prompt, plan.intent["quote"]) if plan.intent is not None
             else _entry(core, prompt))
    text = normalize_text(str(entry["text"]))
    prefix = str(entry["digest"]).removeprefix("sha256:")[:16]
    for example in examples:
        if not quote_in_prompt(normalize_text(str(example["quote"])), text):
            raise CaptureError(f"the quote of example {example['id']} is not a verbatim part "
                               "of that prompt; the owner's words are never paraphrased "
                               "into a quote" + _said_in(core, str(example["quote"])))
        example["prompt"] = prefix
    for example in added:  # an update keeps earlier examples' quotes as they were
        if quote_in_prompt(normalize_text(str(example["quote"])), text):
            example["prompt"] = prefix
    for fields in decisions:  # report-a707e125: so the judge is shown the message; a quote of an
        if quote_in_prompt(normalize_text(fields["quote"]), text):  # answer stays unpinned
            fields["prompt"] = prefix
    return False


def _entry(core: Core, prompt: str) -> Mapping[str, Any]:
    from iaso.approvals import Refused, find_prompt

    try:
        return find_prompt(core, prompt)
    except Refused as exc:
        raise CaptureError(str(exc)) from exc


def _lacks_question(core: Core, plan: _Plan) -> bool:
    """A new intent quoting a short answer with no stored question and no question-tool
    answer saying it (SR-097, SR-212 EX-9): it still records, with one warning."""
    if plan.intent is None or not is_short_answer(plan.intent["quote"]) \
            or plan.intent.get("question"):
        return False
    said = " ".join(str(plan.intent["quote"]).lower().split())
    return not any(e.kind == "question-answer" and e.payload.get("via") == "question-tool"
                   and " ".join(str(e.payload.get("answer") or "").lower().split()) == said
                   for e in core.events())


def capture(core: Core, doc: Mapping[str, Any], *, prompt_digest: str | None = None,
            dry_run: bool = False, backend: Any = None) -> CaptureResult:
    """Write the read-back ``doc`` as proposed records; see the module docstring."""
    plan = _Plan(core, doc)
    from iaso import access, levels, stages
    from iaso.understand.cmd_intent import request_for

    named = prompt_digest is not None
    if plan.intent is not None or not doc.get("answer_links"):  # those name the request answered
        prompt_digest = request_for(core, prompt_digest)

    got = stages.active(core.root)   # SR-593/DEC-876: capture writes records at clarify and plan
    allowed = next(r for r in access.ROWS if r.name == "records").stages
    if got and got[1] not in allowed:
        frozen = levels.stop("guard.stage", (
            f"{got[0] or 'the loop'} is at {got[1]}, which freezes the intent records; run iaso "
            "intent reopen --to plan --reason <why> first."), core.root, about=got[1])
        if frozen:
            raise CaptureError(frozen)
        if not dry_run:
            stages.let_through(core.root)
    from iaso.approvals import Refused
    from iaso.awareness.answer import unbacked_choice

    for refusal in [*(unbacked_choice(core, [], str(c["chosen"]), rid)
                      for rid, c in plan.updates if "chosen" in c),
                    *(unbacked_choice(core, [r for r in d["decides"] if not r.startswith("#")],
                                      d["fields"]["chosen"], old, supersede=bool(old))
                      for d in plan.decisions for old in d["supersedes"] or [None])]:
        if refusal:
            raise Refused(refusal)   # SR-259: only the owner's answer settles an early conflict
    index = core.index()
    new = any((item["fields"].get("proof") or {}).get("evaluator") for item in plan.requirements)
    updated = [rid for rid, changes in plan.updates
               if (changes.get("proof") or {}).get("evaluator")
               and not (index[rid].fields.get("proof") or {}).get("evaluator")]
    if new or updated:
        from iaso.capture.proof import intents_of, require_pick

        targets = [t for rid in updated for t in intents_of(core, rid) or [(None, "")]]
        if new:   # of the intent captured here, from this request, or of the one it names
            held = index.get(plan.intent_ref or "")
            targets.append((plan.intent_ref, str(held.fields.get("prompt") or "") if held
                            else str(prompt_digest or "")))
        require_pick(core, targets)   # SR-396 EX-3: the pick is the owner's, in this loop
    unchecked = _check_quotes(core, plan, prompt_digest, named)
    if prompt_digest:
        from iaso.approvals import find_prompt

        prompt_digest = str(find_prompt(core, prompt_digest)["digest"])
    from iaso.understand.lineage import checked_links

    evidence = checked_links(core, doc.get("answer_links"), plan, prompt_digest)
    if dry_run:
        lines = ["dry run: nothing written"]
        if plan.intent is not None:
            lines.append("INT (new) would be proposed")
            lines += [f"{gone} would be superseded" for gone in plan.intent_supersedes]
        lines += [f"SR (new) would be proposed: {r['fields']['title']}"
                  for r in plan.requirements]
        lines += [f"DEC (new) would be proposed: {d['fields']['title']}" for d in plan.decisions]
        lines += [f"{old} would be superseded" for d in plan.decisions for old in d["supersedes"]]
        lines += [f"{rid} would be updated" for rid, _ in plan.updates]
        lines += [f"iaso: {m}" for m in plan.merged]
        lines += [f"idea (new) would be added: {i['idea']}" for i in plan.later]
        if _lacks_question(core, plan):
            lines.append(ANSWER_NEEDS_QUESTION)
        lines += _inflight_preview(core, plan, backend)
        return CaptureResult(lines=tuple(lines), dry_run=True)

    # one reservation for the whole read-back (sp6 4.2), the early conflicts' decisions included
    foreseen = 0
    if plan.updates:
        with contextlib.suppress(Exception):   # advisory: after the write the check says it
            from iaso.awareness.early import foreseen as conflicts_of

            foreseen = conflicts_of(core, plan.updates)
    core.store.prereserve({"intent": int(plan.intent is not None),
                           "requirement": len(plan.requirements),
                           "decision": len(plan.decisions) + foreseen})
    statuses_before = core.status([rid for rid, _ in plan.updates]) if plan.updates else {}
    written: list[str] = []
    links: list[str] = []
    intent_id = plan.intent_ref
    if plan.intent is not None:
        fields = dict(plan.intent)
        if prompt_digest:
            fields["prompt"] = prompt_digest.removeprefix("sha256:")[:16]
        from iaso import ideas  # SR-651: the intent keeps the idea its loop was started on

        idea = ideas.trail(core.root, prompt_digest)
        if idea:
            fields["idea"] = {k: v for k, v in idea.items() if k != "id" and v}
        intent_id = new_record(core, "intent", fields).id
        if idea:
            with contextlib.suppress(OSError, ValueError):   # the record holds the trail itself
                ideas.recorded(core.root, idea["id"], intent_id)
        written.append(intent_id)
        for gone in plan.intent_supersedes:
            links.append(core.add_link(intent_id, "supersedes", Target(record=gone)).id)
    sr_ids: list[str] = []
    superseded_lines: list[str] = []
    for item in plan.requirements:
        record = new_record(core, "requirement", item["fields"])
        sr_ids.append(record.id)
        written.append(record.id)
        links.append(core.add_link(record.id, "derives_from", Target(record=intent_id)).id)
        for path in item["paths"]:
            links.append(core.add_link(record.id, "implemented_by", Target(path=path)).id)
        for old in item["supersedes"]:
            links.append(core.add_link(record.id, "supersedes", Target(record=old)).id)
            superseded_lines.append(f"{record.id} replaces {old} ({index[old].title})")
            for ex, test in live_examples(core, old, record.id):  # SR-164
                superseded_lines.append(
                    f"iaso: {old}/{ex} is still verified by {test}: retire the test too "
                    f"(iaso unlink; drop it when it covers nothing else)")
    decision_ids = []
    for item in plan.decisions:
        record = new_record(core, "decision", item["fields"])
        decision_ids.append(record.id)
        written.append(record.id)
        links.append(core.add_link(record.id, "derives_from", Target(record=intent_id)).id)
        decides = [sr_ids[int(r[1:]) - 1] if r.startswith("#") else r for r in item["decides"]]
        for target in decides or [intent_id]:
            links.append(core.add_link(record.id, "decides", Target(record=target)).id)
        for old in item["supersedes"]:
            links += supersede_decision(core, record.id, core.index()[old])
    if plan.intent is not None and plan.intent["mode"] == "escalated":
        anchor = core.index()[intent_id]
        members = [i for i in written if i != intent_id]
        rewrite(core, anchor, {"members": members})
        for member in members:  # the links just written pin the anchor before members
            repin_own_target(core, member, intent_id)
    updated: list[str] = []
    again: list[str] = []
    gone_lines: list[str] = []
    for record_id, changes in plan.updates:
        record = core.index()[record_id]
        merged = {**record_fields(record), **changes}
        if merged == record_fields(record):
            continue
        rewritten = rewrite(core, record, changes)
        updated.append(record_id)
        gone_lines += _dropped(record_id, record.fields, merged)
        if record.kind == "requirement" and rewritten.hash != record.hash:   # SR-237 EX-1
            superseded_lines.append(f"{record_id} reworded ({record.title})")
        before = statuses_before.get(record_id)
        # a proof alone leaves the hash, so the confirmation, as it was (SR-127)
        if before is not None and before.confirmation == "confirmed" and \
                rewritten.hash != record.hash:
            again.append(record_id)
    if plan.intent_ref in updated:  # written from the text this same capture gave the intent
        for rid in sr_ids:
            repin_own_target(core, rid, plan.intent_ref)
    # one cascade (SR-242): the judge job queued below asks judge and takes the fast track
    from iaso.understand import premise
    from iaso.understand.lineage import bind_links

    answered = bind_links(core, evidence, intent_id, sr_ids, decision_ids)
    statuses = core.status(written + updated)
    lines = [*gone_lines,
             *(f"{rid} {statuses[rid].confirmation}" for rid in written + updated)]
    lines += [f"iaso: {m}" for m in plan.merged]
    if any(premise.unclear(entry) for entry, *_ in evidence):
        lines.append(READ_AS_UNCLEAR)
    lines += [OWNER_AGAIN.format(id=rid) + owner_next(core.root, rid) for rid in again]
    if updated:  # SR-111 EX-2: the records that derive from a reworded one may disagree now
        from iaso.stale import derived_lines

        lines += derived_lines(core, updated)
    lines += superseded_lines
    lines += _unplanned_lines(core, written)
    lines += _kind_lines(core, written + updated)
    if unchecked:
        lines.append(UNCHECKED_NOTE)
    if _lacks_question(core, plan):
        lines.append(ANSWER_NEEDS_QUESTION)
    # R17: other branches' intent in flight, checked at capture before any implementation;
    # a contradiction is shown as an early card and asked once (a DEC)
    early = _inflight_check(core, written, updated, intent_id, backend)
    written += [i for i in early["written"] if i not in written]
    lines += early["lines"]
    from iaso.awareness.early import check_live

    lines += check_live(core, [i for i in written + updated if i in core.index()
                               and core.index()[i].kind == "requirement"],
                        exclude=[o for item in plan.requirements for o in item["supersedes"]],
                        backend=backend, note=True)
    if plan.intent_ref is not None and written:
        from iaso.capture.spec import set_of

        owners = set_of(core)
        joined = [i for i in written if owners.get(i) == plan.intent_ref]
        if joined:
            lines.append(f"{plan.intent_ref} is an escalated spec: {', '.join(joined)} joined "
                         "its set, which waits for the owner's set approval (iaso spec show "
                         f"{plan.intent_ref})")
    if plan.later:
        from iaso import ideas

        try:
            lines += ideas.put_off(core.root, plan.later, str(intent_id), plan.intent_supersedes)
        except (OSError, ValueError) as exc:   # the records are written: say it, undo nothing
            lines.append(f"iaso: the parts put off are not in the ideas: {exc}")
    if written or updated:
        from iaso.understand.lineage import unlinked_lines

        lines += unlinked_lines(core, prompt_digest)
    if any(core.index()[i].kind in CLAIM_KIND for i in written + updated if i in core.index()):
        lines += never_on_line(core)
    lines += levels.hints(core.root)
    result = CaptureResult(written=tuple(written), updated=tuple(updated),
                           needs_owner_again=tuple(again), links=tuple(links),
                           answered=tuple(answered), lines=tuple(lines))
    _understand_after(core, doc, result, prompt_digest)
    return result


def _unplanned_lines(core: Core, written: Sequence[str]) -> list[str]:
    """SR-127: the new requirements captured without a proof plan, named (never refused)."""
    from iaso.capture.proof import proof_of

    index = core.index()
    bare = [i for i in written if i in index and index[i].kind == "requirement"
            and proof_of(index[i]) is None]
    if not bare:
        return []
    return [f"no proof planned for {', '.join(bare)}: say how the owner will see it working "
            f"(iaso proof {bare[0]} --plan ... --kind live-session|hook|command|other)"]


def _kind_lines(core: Core, ids: Sequence[str]) -> list[str]:
    """SR-127 EX-1: the requirements implemented by code that changes what Claude Code draws
    whose proof is not a live session capture, named (never refused)."""
    from iaso.capture.proof import kind_hint

    index = core.index()
    return [hint for hint in (kind_hint(index[i]) for i in ids if i in index) if hint]


def _understand_after(core: Core, doc: Mapping[str, Any], result: CaptureResult,
                      prompt_digest: str | None) -> None:
    """SP8: queue the judge job after the records are written (the owner's message is not
    copied into the tracked log, DEC-116); a failing understanding layer never fails a
    capture."""
    try:
        from iaso.understand import clash, judge

        judge.queue_for_capture(core, result, prompt_digest=prompt_digest)
        clash.queue_for_capture(core, [*result.written, *result.updated])
    except Exception:  # noqa: BLE001
        pass


def repin_own_target(core: Core, source: str, target: str) -> None:
    """Repin ``source``'s links to ``target`` whose only moved end is the target (both were
    written by this capture)."""
    from iaso.links import repin

    for state in core.link_states([source]):
        if state.link.target.record == target and state.state == "stale" \
                and state.moved == "target":
            repin(core, state.link.id, note="iaso capture: both were written by it")


def load_document(text: str) -> Mapping[str, Any]:
    """A capture document from JSON or YAML text."""
    import json

    try:
        data = json.loads(text)
    except ValueError:
        import yaml

        try:
            data = yaml.safe_load(text)
        except yaml.YAMLError as exc:
            raise CaptureError(f"the document is neither JSON nor YAML: {exc}") from exc
    if not isinstance(data, Mapping):
        raise CaptureError("the capture document must be a mapping")
    return data


def result_lines(result: CaptureResult) -> list[str]:
    return list(result.lines)


