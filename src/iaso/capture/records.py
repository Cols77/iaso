"""Single-record helpers (sp2 5.2, SR-035): ``iaso new``, ``intent``, ``example`` and
``decide``.

Every record is written through ``CoreAPI.write_record`` (IDs only through ``Store.next_id``,
the one choke point sub-project 6 replaces) and every link through ``CoreAPI.add_link``, so
links are pinned at once. Nothing here confirms anything: every record is ``proposed``, and an
edit of a confirmed record is an unconfirmed edit (sp1 5.6).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any

from iaso.contracts import KIND_PREFIX, Record, Target
from iaso.model import link_to_dict

if TYPE_CHECKING:
    from iaso.api import Core

KINDS = tuple(KIND_PREFIX)
TITLE_WIDTH = 70


class CaptureError(ValueError):
    """A capture request that cannot be written (exit 2); nothing was written."""


def short_title(text: str, width: int = TITLE_WIDTH) -> str:
    """The title as one line; one over the limit is refused, never cut (SR-605)."""
    text = " ".join(str(text or "").split())
    if len(text) > width:
        from iaso import levels

        # the checkout the command runs in: a title is read before any core is at hand
        if said := levels.stop("gate.form", f"the title is {len(text)} characters, over the "
                               f"{width} limit: write a shorter complete title (not a cut one): "
                               f"{text}", Path.cwd(),
                               hint=f"a title of {len(text)} characters is kept whole; a shorter "
                                    f"one, {width} at most, is easier to read in a list"):
            raise CaptureError(said)
    return text


def title_or(title: Any, fallback: Any) -> str:
    """A written title is held to the limit (SR-605); with none, the whole fallback sentence
    (a question, a readback, a statement) is the title, on one line and never cut."""
    if str(title or "").strip():
        return short_title(str(title))
    return " ".join(str(fallback or "").split())


def _clean_list(values: Any) -> list[str]:
    if values is None:
        return []
    if isinstance(values, str):
        values = [values]
    return [" ".join(str(v).split()) for v in values if str(v).strip()]


def record_fields(record: Record) -> dict[str, Any]:
    """The writable frontmatter of ``record``: title, its fields and its links."""
    fields: dict[str, Any] = {"title": record.title, **dict(record.fields)}
    if record.links:
        fields["links"] = [link_to_dict(link) for link in record.links]
    return fields


def rewrite(core: Core, record: Record, changes: Mapping[str, Any]) -> Record:
    """Rewrite ``record`` with ``changes`` applied, keeping its links and body; the links
    whose only moved end is this record are repinned (``repin`` event, never a
    confirmation)."""
    fields = record_fields(record)
    fields.update(changes)
    updated = core.write_record(record.kind, fields, record.body, record_id=record.id)
    repin_own_source(core, updated.id)
    return core.index()[updated.id]


def repin_own_source(core: Core, record_id: str) -> list[dict[str, Any]]:
    """Repin the links of ``record_id`` that are stale only because the record itself
    changed (iaso wrote it); a moved target stays stale."""
    from iaso.links import repin

    states = core.link_states([record_id])
    moved = [s.link.index for s in states if s.state == "stale" and s.moved == "source"]
    changes: list[dict[str, Any]] = []
    for position in moved:
        changes += repin(core, f"{record_id}#{position}",
                         note="iaso capture: the record was edited by iaso")
    return changes


def new_record(core: Core, kind: str, fields: Mapping[str, Any], body: str = "", *,
               derives_from: Sequence[str] = ()) -> Record:
    """``iaso new <kind>``: one record with the next ID, proposed. Its title was held to the limit
    where it was written (``short_title``, ``title_or``): one taken from a question stands whole."""
    if kind not in KINDS:
        raise CaptureError(f"unknown kind {kind!r} (one of {', '.join(KINDS)})")
    title = " ".join(str(fields.get("title") or "").split())
    if not title:
        raise CaptureError("a record needs a title")
    index = core.index()
    for parent in derives_from:
        if parent not in index:
            raise CaptureError(f"no record {parent}")
    record = core.write_record(kind, {**fields, "title": title}, body)  # type: ignore[arg-type]
    for parent in derives_from:
        core.add_link(record.id, "derives_from", Target(record=parent))
    return core.index()[record.id]


SHORT_ANSWERS = frozenset({
    "yes", "no", "ok", "okay", "yep", "yeah", "nope", "sure", "fine", "agreed", "go",
    "do it", "go ahead", "sounds good", "looks good", "lgtm", "y", "n"})
OWNER_AGAIN = "{id} was confirmed; this edit needs the owner again"
OWNER_AGAIN_NEXT = ("iaso's judge reads it now: ask the question iaso clarify --wait prints, word "
                    "for word, with the question tool; if it prints none, ask them yourself, "
                    "naming {id} and its new wording, and run the command iaso then prints. No "
                    "terminal is needed")


def owner_next(root: Any, record_id: str) -> str:
    """The step the agent takes for an edit that waits for the owner; "" where the owner is
    asked nothing."""
    from iaso import levels

    return f": {OWNER_AGAIN_NEXT.format(id=record_id)}" \
        if levels.level("ask.judge", root) == levels.BLOCK else ""


ANSWER_NEEDS_QUESTION = ("this answer needs its question: the quote is a short answer; record "
                         "the question it answered (question) so the read-back is judged "
                         "against both")


def is_short_answer(quote: Any) -> bool:
    """Whether ``quote`` is a short answer (a letter, yes, ok and the like) that means
    nothing without the question it answered (SR-097)."""
    words = "".join(c if c.isalnum() else " " for c in str(quote or "").lower()).split()
    if not words:
        return False
    # "A", "A / B", "A+B": option letters alone
    return all(len(w) == 1 for w in words) or " ".join(words) in SHORT_ANSWERS


def only(takes: Sequence[str], item: Mapping[str, Any], name: str) -> None:
    """Refuse a key iaso would drop without a word."""
    if unknown := set(item) - set(takes):
        raise CaptureError(f"{name} takes {', '.join(takes)}; not "
                           + ", ".join(sorted(map(str, unknown))))


# SR-630: the problem answers an intent keeps; one left out is the coverage judge's to name
PROBLEM = ("who", "situation", "hurts", "success", "out_of_scope")


def problem_answers(value: Any) -> dict[str, str]:
    if not isinstance(value or {}, Mapping) or (unknown := set(value or {}) - set(PROBLEM)):
        raise CaptureError("problem holds only " + ", ".join(PROBLEM)
                           + (f"; not {', '.join(sorted(map(str, unknown)))}"
                              if isinstance(value, Mapping) else ""))
    said = {k: " ".join(str((value or {}).get(k) or "").split()) for k in PROBLEM}
    return {k: v for k, v in said.items() if v}


def intent_fields(quote: str, readback: str, *, will: Any = (), wont: Any = (),
                  assumptions: Any = (), mode: str = "incremental", title: str = "",
                  members: Sequence[str] = (), prompt: str | None = None,
                  question: str | None = None, problem: Any = None) -> dict[str, Any]:
    quote = str(quote or "").strip()
    if not quote:
        raise CaptureError("an intent needs the owner's verbatim words (quote)")
    if mode not in ("incremental", "escalated"):
        raise CaptureError("mode is incremental or escalated")
    fields: dict[str, Any] = {
        "title": title_or(title, readback or quote), "quote": quote,
        "readback": " ".join(str(readback or quote).split()),
        "will": _clean_list(will), "wont": _clean_list(wont),
        "assumptions": _clean_list(assumptions), "mode": mode}
    if members:
        fields["members"] = list(members)
    if prompt:
        fields["prompt"] = prompt.removeprefix("sha256:")[:16]
    if question and str(question).strip():
        fields["question"] = " ".join(str(question).split())
    if answers := problem_answers(problem):
        fields["problem"] = answers
    return fields


def write_intent(core: Core, quote: str, readback: str, **kwargs: Any) -> Record:
    """``iaso intent``: an INT holding the owner's words and their read-back."""
    return new_record(core, "intent", intent_fields(quote, readback, **kwargs))


def example_entry(example_id: str, given: str, when: str, then: str,
                  quote: str | None = None, prompt: str | None = None) -> dict[str, Any]:
    if not (given or when or then):
        raise CaptureError("an example needs given, when and then")
    # as written: the output an example names may hold two spaces or a line break
    entry: dict[str, Any] = {"id": example_id, "given": str(given).strip(),
                             "when": str(when).strip(), "then": str(then).strip()}
    if quote:
        entry["quote"] = " ".join(str(quote).split())
        if prompt:  # checked against that logged prompt (R8 A: triage verifies it again)
            entry["prompt"] = prompt.removeprefix("sha256:")[:16]
    return entry


def next_example_id(raw: Sequence[Mapping[str, Any]]) -> str:
    numbers = [int(str(e.get("id", ""))[3:]) for e in raw
               if str(e.get("id", "")).startswith("EX-") and str(e.get("id", ""))[3:].isdigit()]
    return f"EX-{(max(numbers) + 1) if numbers else 1}"


def add_example(core: Core, sr_id: str, given: str, when: str, then: str,
                quote: str | None = None, prompt: str | None = None) -> tuple[Record, str]:
    """``iaso example SR-###``: append ``EX-n``; returns the record and the example ID."""
    record = core.index().get(sr_id)
    if record is None or record.kind != "requirement":
        raise CaptureError(f"no requirement {sr_id}")
    raw = [dict(e) for e in record.fields.get("examples") or [] if isinstance(e, Mapping)]
    example_id = next_example_id(raw)
    raw.append(example_entry(example_id, given, when, then, quote, prompt))
    return rewrite(core, record, {"examples": raw}), example_id


def assumptions_of(core: Core, intent: str) -> list[Record]:
    """SR-621: the live decisions deriving from ``intent`` that carry a check."""
    from iaso.query import superseded_ids

    index = core.index()
    gone = superseded_ids(index)
    return [r for r in index.values() if r.kind == "decision" and r.id not in gone
            and r.fields.get("check") and any(
                link.kind == "derives_from" and link.target.record == intent
                for link in r.links)]


def record_result(core: Core, dec: str, saw: str) -> Record:
    """SR-621: what the check of assumption ``dec`` showed."""
    record = core.index().get(dec)
    if record is None or record.kind != "decision" or not record.fields.get("check"):
        raise CaptureError(f"{dec} is not an assumption with a check")
    if not " ".join(saw.split()):
        raise CaptureError("--saw says what the check showed")
    return rewrite(core, record, {"result": " ".join(saw.split())})


def decide(core: Core, question: str, chosen: str, alternatives: Sequence[str], *,
           matters: bool = False, recommended: str | None = None,
           decides: Sequence[str] = (), derives_from: Sequence[str] = (),
           supersede: str | None = None, rationale: str = "", title: str = "",
           check: str = "", extra: Mapping[str, Any] | None = None) -> Record:
    """``iaso decide``: "I assumed A; B also fits" as a DEC. With ``supersede``, a new DEC
    with a ``supersedes`` link; the superseded decision is never edited in place."""
    index = core.index()
    old = None
    if supersede is not None:
        old = index.get(supersede)
        if old is None or old.kind != "decision":
            raise CaptureError(f"no decision {supersede}")
        question = question or str(old.fields.get("question") or old.title)
        if not alternatives:
            previous = str(old.fields.get("chosen") or "")
            alternatives = [previous] if previous and previous != chosen else []
    question = " ".join(str(question or "").split())
    chosen = " ".join(str(chosen or "").split())
    if not question or not chosen:
        raise CaptureError("a decision needs a question and the chosen option")
    alts = _clean_list(alternatives)
    if recommended is not None and recommended not in [chosen, *alts]:
        raise CaptureError("the recommended option must be the chosen one or an alternative")
    for target in [*decides, *derives_from]:
        if target not in index:
            raise CaptureError(f"no record {target}")
    fields: dict[str, Any] = {"title": title_or(title, question), "question": question,
                              "chosen": chosen, "alternatives": alts, "matters": bool(matters)}
    if rationale:
        fields["rationale"] = " ".join(rationale.split())
    if recommended is not None:
        fields["recommended"] = recommended
    if check.strip():   # SR-621: an assumption carries the check that settles it
        fields["check"] = " ".join(check.split())
    for key, value in (extra or {}).items():  # e.g. ``early``: the early conflict it asks
        fields.setdefault(key, value)
    record = core.write_record("decision", fields)
    for target in derives_from:
        core.add_link(record.id, "derives_from", Target(record=target))
    for target in decides:
        core.add_link(record.id, "decides", Target(record=target))
    if old is not None:
        supersede_decision(core, record.id, old)
    return core.index()[record.id]


def supersede_decision(core: Core, new: str, old: Record) -> list[str]:
    """Link ``new`` as superseding the decision ``old``; it also decides, and derives from,
    what ``old`` did. The IDs of the links written."""
    held = {(link.kind, link.target.record) for link in core.index()[new].links}
    out = [core.add_link(new, "supersedes", Target(record=old.id)).id]
    out += [core.add_link(new, link.kind, Target(record=link.target.record)).id
            for link in old.links
            if link.kind in ("decides", "derives_from") and link.target.record
            and (link.kind, link.target.record) not in held]
    return out
