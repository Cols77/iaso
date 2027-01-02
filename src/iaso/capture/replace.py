"""``iaso replace <ID>``: a new rule in the place of an earlier one, in one call.

The agent gives the new rule, its examples and what in the owner's words undoes the earlier
rule; iaso fills in the request, the answer and the earlier rule, captures the records as
proposed (``capture``) and ties the code and the tests to them. It approves nothing: the new
intent names the earlier rule it takes back, so the judge reads that rule beside the whole
message and the answer, and finds words that do not undo it.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from textwrap import shorten
from typing import Any

from iaso.capture.records import CaptureError
from iaso.contracts import Target

KEYS = ("rule", "title", "quote", "answer", "examples", "assumptions", "proof")
NO_WORDS = (
    'nothing the owner said on this request is on file as replacing {id}. Ask them with the '
    'question tool, before you build: "You decided earlier: {old} This request can\'t hold '
    'together with it. Which one counts?" Then run this again: iaso finds the answer. Only when '
    'their message itself says that the earlier rule goes, give that sentence, word for word, '
    'as "quote"')
WHICH = 'several answers of the owner\'s are on file for this request; name one as "answer":'
WAITS = ('iaso: {new} is written down and not approved: it waits for iaso\'s judge, who reads it '
         'with the earlier rule and the owner\'s words. Do not call {old} "{title}" replaced '
         'before {new} is approved.')
UNCLEAR = ("iaso: the owner's reply was not clear, so it approves nothing and {new} waits: ask "
           "them again")


def _said(record: Any) -> str:
    return " ".join(str(record.fields.get("statement") or record.fields.get("chosen")
                        or record.title).split())


def _requests(core: Any, prompt: str | None) -> tuple[str, list[str]]:
    """The message this session works on, and every request it belongs to: a typed reply's
    answer is filed under the request it was asked on."""
    from iaso.stale import current_session
    from iaso.understand.cmd_clarify import latest_prompt

    if prompt is None:
        logged = latest_prompt(core, current_session(core.root))
        if logged is None:
            raise CaptureError("no message of the owner's is on file for this session; name it "
                               "with --prompt <digest>")
        prompt = str(logged["digest"])
    else:
        from iaso.understand.cmd_intent import request_for

        request_for(core, prompt)   # refuses one from before the open loop
    asked = [str(e.payload["request"]) for e in core.events_of(("question-answer",))
             if e.payload.get("message_digest") == prompt and e.payload.get("request")]
    return prompt, list(dict.fromkeys([prompt, *asked]))


def _answer(core: Any, requests: Sequence[str], named: str | None) -> Any | None:
    """The owner's answer the change rests on: the one named, else the only one on file for
    the request that no record rests on yet."""
    from iaso.understand.lineage import request_evidence
    from iaso.understand.premise import reply_text, unclear

    entries = {e.digest: e for e in core.events_of(("question-answer",))}
    if named:
        found = [e for d, e in entries.items() if d.removeprefix("sha256:").startswith(
            str(named).removeprefix("sha256:"))]
        if len(found) != 1:
            raise CaptureError(f"no single answer of the owner's has the source {named}")
        return found[0]
    free = [entries[row["source"]] for request in requests
            for row in request_evidence(core, request) if row["source"] in entries
            and (row["status"] == "unresolved" or unclear(entries[row["source"]]))]
    if len(free) > 1:
        raise CaptureError("\n".join([WHICH, *(
            f'  {e.digest}: "{shorten(str(e.payload.get("question")), 100, placeholder="...")}" '
            f'-> "{shorten(reply_text(core, e.payload), 100, placeholder="...")}"'
            for e in free)]))
    return free[0] if free else None


def _tests(core: Any, old: Any, examples: list[dict[str, Any]]) -> list[tuple[str, Target]]:
    """``(EX-n, test)`` of the new rule: those the document names, and those of an earlier
    example that reads the same in the new rule."""
    from iaso.links import LinkUsageError, end_for, parse_cli_target

    def same(one: Mapping[str, Any]) -> tuple[str, ...]:
        return tuple(" ".join(str(one.get(k) or "").lower().split())
                     for k in ("given", "when", "then"))

    was = {e.id: same({"given": e.given, "when": e.when, "then": e.then}) for e in old.examples}
    out: list[tuple[str, Target]] = []
    for n, example in enumerate(examples, 1):
        named = example.pop("test", None) or []
        for text in [named] if isinstance(named, str) else named:
            try:
                target = end_for("verified_by", parse_cli_target(str(text)))
            except LinkUsageError as exc:
                raise CaptureError(str(exc)) from exc
            if core.hash_target(target) is None:
                raise CaptureError(f"example {n}: there is no test {text}; write the test first, "
                                   "or leave it out")
            out.append((f"EX-{n}", target))
        out += [(f"EX-{n}", link.target) for link in old.links
                if link.kind == "verified_by" and was.get(link.example or "") == same(example)
                and core.hash_target(link.target) is not None]
    return list(dict.fromkeys(out))


def replace(core: Any, old_id: str, doc: Mapping[str, Any], *,
            prompt: str | None = None) -> tuple[str, list[str]]:
    """Write the change as proposed records: the new rule's id and the lines to print."""
    from iaso.approvals import Refused, owner_prompt, quote_in_prompt
    from iaso.capture.capture import capture
    from iaso.links import live_examples
    from iaso.normalize import normalize_text
    from iaso.query import retired_ids
    from iaso.understand.premise import reply_text, unclear
    from iaso.understand.typed import without_pastes

    index, retired = core.index(), retired_ids(core.index())
    old = index.get(old_id)
    if old is None or old.kind not in ("requirement", "decision"):
        raise CaptureError(f"{old_id} is no rule: name the requirement or the decision to replace")
    if old_id in retired:
        raise CaptureError(f"{old_id} was replaced already; name the rule that counts now")
    if unknown := set(doc) - set(KEYS):
        raise CaptureError(f"unknown: {', '.join(sorted(unknown))}; it takes {', '.join(KEYS)}")
    rule = " ".join(str(doc.get("rule") or "").split())
    raw = doc.get("examples") or []
    if not rule or not isinstance(raw, list) or not all(isinstance(e, Mapping) for e in raw):
        raise CaptureError("give the new rule as \"rule\" and its \"examples\" as a list")
    if old.kind == "decision" and (raw or doc.get("proof")):
        raise CaptureError(f"{old_id} is a decision: it takes no examples and no proof")
    examples = [dict(e) for e in raw]
    tests = _tests(core, old, examples)

    latest, requests = _requests(core, prompt)
    quote = normalize_text(str(doc.get("quote") or "")).strip()
    answer = None if quote and not doc.get("answer") else _answer(
        core, requests, doc.get("answer"))
    if answer is None and not quote:
        raise Refused(NO_WORDS.format(id=old_id, old=_said(old)))
    request = str((answer.payload.get("request") if answer else None) or latest)
    message = without_pastes(str(owner_prompt(core, request)["text"])).strip()
    if quote and not answer and not quote_in_prompt(quote, normalize_text(message)):
        # words of their answer on file, given as the quote: it rests on that answer
        reply = _answer(core, requests, None)
        if reply and quote_in_prompt(quote, normalize_text(reply_text(core, reply.payload))):
            answer, quote = reply, ""
            request = str(reply.payload.get("request") or latest)
            message = without_pastes(str(owner_prompt(core, request)["text"])).strip()
    if quote and not quote_in_prompt(quote, normalize_text(message)):
        raise Refused("the quote is not a word-for-word part of what the owner typed in that "
                      "message; pasted text is not their own words")

    intents = [str(link.target.record) for link in old.links if link.kind == "derives_from"]
    alone = [i for i in intents if i in index and index[i].kind == "intent" and i not in retired
             and not any(r.id != old_id and r.id not in retired and any(
                 link.kind == "derives_from" and link.target.record == i for link in r.links)
                 for r in index.values())]
    title = str(doc.get("title") or rule)
    record: dict[str, Any] = {"title": title, "supersedes": [old_id]}
    if old.kind == "requirement":
        record |= {"statement": rule, "examples": examples}
        if doc.get("proof"):
            record["proof"] = doc["proof"]
    else:
        record |= {"question": old.fields.get("question"), "chosen": rule,
                   "alternatives": [_said(old)], **({"quote": quote} if quote else {})}
    target = "#1" if old.kind == "requirement" else "decision:1"
    done = capture(core, {
        "intent": {"title": title, "quote": quote or message, "readback": rule,
                   "will": [f"take back the earlier rule: \"{_said(old)}\""],
                   "assumptions": doc.get("assumptions") or [], "supersedes": alone},
        f"{old.kind}s": [record],
        "answer_links": [{"source": answer.digest, "target": t, "point": "the earlier rule"}
                         for t in ("intent", target)] if answer else []},
        prompt_digest=request)

    new = next(i for i in done.written if core.index()[i].kind == old.kind)
    for link in old.links:
        if link.kind == "implemented_by" and core.hash_target(link.target) is not None:
            core.add_link(new, "implemented_by", link.target)
    for example, test in tests:
        core.add_link(new, "verified_by", test, example)
    lines = [line for line in done.lines if not line.startswith(f"iaso: {old_id}/")]
    if answer:
        lines.append(f'iaso: it rests on the owner\'s answer to "{answer.payload.get("question")}"'
                     f': "{reply_text(core, answer.payload)}"')
    before = {link.target: link.example for link in old.links if link.kind == "verified_by"}
    lines += [f"iaso: {test.test or test.path} now checks {new} {example}"
              + (f" (before: {old_id} {before[test]})" if test in before else "")
              for example, test in tests]
    gone = {str(test.test or test.path) for test in before if core.hash_target(test) is None}
    lines += [f"iaso: {test} still checks {old_id} {example}: change or delete it, or name it "
              f"with iaso link {new} verified_by" for example, test in live_examples(
                  core, old_id, new) if str(test) not in gone]
    lines += [f"iaso: {test.test or test.path}, which checked {old_id} {example}, is no longer "
              "there under that name" for test, example in before.items()
              if str(test.test or test.path) in gone]
    if answer and unclear(answer):
        lines.append(UNCLEAR.format(new=new))
    lines.append(WAITS.format(new=new, old=old_id, title=old.title))
    return new, lines
