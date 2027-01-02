"""The EARLY intent-conflict check, at capture and read-back time (ruling R17, SR-081).

Conflicts are caught when intent is captured, not at merge, so two branches never build two
incompatible versions of one requirement. ``iaso clarify`` (before anything is written)
and every write of this branch's claim (``claim``: ``iaso capture``, and the stop hook after
a direct edit or ``iaso new``) compare this work with the intent other branches have in
flight (``refs/iaso/claims``, and the default branch's changes since this branch started
from it: ``inflight.since_fork``, so a claim cleared by landing still reaches a branch that
holds the words it replaced):

- the SAME record claimed on another branch is a conflict, caught deterministically;
- new intent in a feature another branch claims is judged for compatibility by the judgment
  backend (``contradiction``: the configured judge); ``contradicts`` is a
  conflict, anything else a one-line awareness warning.

A conflict is the owner's "real intent change" trigger: an early conflict card ("feat-x says
A, this request says B: which one, or both?") is shown at once, and ``claim`` records it
ONCE as a proposed decision that matters (a DEC deciding the record), noted in this branch's
claim so every other branch sees the question and, through ``inflight.sync_decisions``, the
owner's answer. A conflict another branch already raised is never raised twice: the line
names it, and the owner's answer once given. Nothing here refuses or holds anything.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from iaso.awareness import inflight
from iaso.present import owner_text as text


@dataclass(frozen=True)
class EarlyConflict:
    record: str
    title: str
    branch: str                      # the other branch
    claim: str                       # the other branch's claim ID
    theirs: str                      # the other branch's version, in the owner's words
    ours: str                        # this request's version
    judgment: str = ""               # "" for the same record (deterministic)
    theirs_hash: str = ""            # the other branch's version of the record, when claimed
    ours_label: str = ""             # "" (this work) or, off both branches, the 2nd branch
    # (theirs, ours) as the question shows them when their words read the same: what differs
    differ: tuple[str, str] | None = None
    session: str = ""                # whose change raised it; "" when nobody is known


@dataclass
class EarlyCheck:
    conflicts: list[EarlyConflict] = field(default_factory=list)
    lines: list[str] = field(default_factory=list)     # warnings and known conflicts
    # claim entries of conflicts a decision here already asks, for a register that lacks them
    held: list[dict[str, Any]] = field(default_factory=list)


def _clip(value: str, width: int = 160) -> str:
    value = " ".join(str(value or "").split())
    return value if len(value) <= width else value[: width - 3].rstrip() + "..."


def _clip_pair(theirs: str, ours: str, width: int = 160) -> tuple[str, str]:
    """Both sides clipped; when the clips read the same, both start at their first difference."""
    a, b = (" ".join(str(v or "").split()) for v in (theirs, ours))
    ca, cb = _clip(a, width), _clip(b, width)
    if ca != cb or a == b:
        return ca, cb
    at = next((i for i, (x, y) in enumerate(zip(a, b, strict=False)) if x != y),
              min(len(a), len(b)))
    start = max(0, at - 20)
    pre = "..." if start else ""
    return pre + _clip(a[start:], width - len(pre)), pre + _clip(b[start:], width - len(pre))


def same_start(theirs: str, ours: str) -> bool:
    """Both read the same as far as an owner would compare them (a claim keeps 160 characters)."""
    return _clip(theirs, 120) == _clip(ours, 120)


def _sides(conflict: EarlyConflict) -> tuple[str, str]:
    return conflict.differ or _clip_pair(conflict.theirs, conflict.ours)


def _differing(theirs: Any, ours: Any) -> tuple[str, str] | None:
    """Of two versions of a record, only what each says that the other does not, clipped
    around where they part; None when nothing the owner reads differs."""
    from iaso.mergedriver.conflicts import field_name, show_value
    from iaso.model import BOOKKEEPING

    def said(record: Any) -> list[str]:
        out = []
        for name, value in [*record.fields.items(), ("body", record.body.strip() or None)]:
            if name not in BOOKKEEPING and name != "prompt" and value is not None:
                out += [f"{field_name(name)}: {show_value(name, item)}"
                        for item in (value if isinstance(value, list) else [value])]
        return out

    a, b = said(theirs), said(ours)
    only_a, only_b = [x for x in a if x not in b], [x for x in b if x not in a]
    if not only_a and not only_b:
        return None
    return _clip_pair("; ".join(only_a) or text.EARLY_NOTHING,
                      "; ".join(only_b) or text.EARLY_NOTHING)


def _synthetic(record_id: str, title: str, statement: str) -> Any:
    from iaso.contracts import Record

    return Record(id=record_id, kind="requirement", title=title, path="",
                  fields={"statement": statement}, body="", links=())


def _backend(core: Any, backend: Any) -> Any:
    if backend is not None:
        return backend
    try:
        from iaso.judgment import optional_backend

        return optional_backend(core, hook=False)
    except Exception:  # noqa: BLE001 - no backend: overlaps stay warnings
        return None


def _known(my_branch: str | None, claims: Sequence[Mapping[str, Any]],
           record_id: str, other: Mapping[str, Any]) -> Mapping[str, Any] | None:
    """A conflict on ``record_id`` between this branch and ``other``'s branch that either
    side already raised."""
    for claim in claims:
        for conflict in claim.get("conflicts") or []:
            if conflict.get("record") != record_id:
                continue
            pair = {claim.get("branch"), conflict.get("branch")}
            if pair == {my_branch, other.get("branch")}:
                return {**conflict, "raised_on": claim.get("branch")}
    return None


def known_line(record_id: str, title: str, known: Mapping[str, Any]) -> str:
    """The one line every surface (capture, the clarify read-back, the session brief, the
    prompt delta) shows for a conflict already raised: asked on that branch, or the owner's
    answer, always in branch-neutral words (``inflight.neutral_chosen``)."""
    branch = str(known.get("raised_on") or known.get("branch") or "")
    chosen = inflight.neutral_chosen(str(known.get("chosen") or ""), branch)
    if known.get("state") == "confirmed" and chosen:
        return text.EARLY_SETTLED.format(id=record_id, title=title, branch=branch,
                                         chosen=_clip(chosen, 120))
    return text.EARLY_KNOWN.format(id=record_id, title=title, branch=branch)


def _all_claims(core: Any) -> tuple[str | None, list[dict[str, Any]], list[dict[str, Any]]]:
    """``(this branch, other branches' active claims, every active claim)``."""
    from iaso.awareness.publish import default_branch

    my_branch, others = inflight.others(core, allow_git=True)
    _oid, data = inflight.read(core.root, allow_git=True)
    every = inflight.active(core.root, data, default=default_branch(core), allow_git=True,
                            paths=inflight.record_paths(core))
    return my_branch, others, every


UNJUDGED_FILE = "unjudged.json"
UNJUDGED_KEPT = 200


def could_not_judge(why: str) -> bool:
    """``_judge``'s text for a judge that did not answer (not an unsure verdict)."""
    return why.startswith(("judging unavailable", "no judgment"))


def _unjudged_path(root: Any) -> Any:
    """Beside git's own files, which every worktree shares: a pair noted on one branch is
    still known where the two branches meet (git merges two new record files cleanly, so
    no record carries it)."""
    from pathlib import Path

    from iaso.awareness import gitfiles
    from iaso.paths import state_dir

    common = gitfiles.common_dir(Path(root))
    if common is not None:
        return common / "iaso" / UNJUDGED_FILE
    return state_dir(Path(root)) / "cache" / UNJUDGED_FILE


def unjudged(root: Any) -> list[dict[str, Any]]:
    """The pairs noted as never judged (any branch of this repository). Never fails."""
    import json

    try:
        data = json.loads(_unjudged_path(root).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    items = data.get("pairs") if isinstance(data, Mapping) else None
    return [dict(i) for i in items or [] if isinstance(i, Mapping) and i.get("record")]


def _write_unjudged(root: Any, items: Sequence[Mapping[str, Any]]) -> None:
    import json
    import os

    path = _unjudged_path(root)
    try:
        if not items:
            path.unlink(missing_ok=True)
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
        tmp.write_text(json.dumps({"pairs": list(items)[-UNJUDGED_KEPT:]}, sort_keys=True)
                       + "\n", encoding="utf-8", newline="\n")
        os.replace(tmp, path)
    except OSError:
        pass


def _pair_key(item: Mapping[str, Any]) -> tuple[str, str, str, str]:
    return (str(item.get("record") or ""), str(item.get("on") or ""),
            str(item.get("branch") or ""), str(item.get("other") or ""))


def note_unjudged(core: Any, *, record: str, title: str, ours: str, theirs: str, why: str,
                  branch: str = "", other: str = "") -> None:
    """report-6b5d0287: the judge could not answer on this pair (``record`` against branch
    ``branch``'s intent in flight, or against the live requirement ``other``). The advisory
    line alone is gone with the turn; this keeps the pair until a judge has judged it
    (``open_unjudged``), so ``iaso conflicts`` never says no conflict waits over it."""
    try:
        from iaso.awareness import gitfiles
        from iaso.normalize import utc_now

        me = gitfiles.current(core.root)
        item = {"record": record, "title": title, "ours": _clip(ours, 240),
                "theirs": _clip(theirs, 240), "why": why, "branch": branch, "other": other,
                "on": (me.branch or "") if me is not None else "", "state": "unjudged",
                "at": utc_now()}
        kept = [i for i in unjudged(core.root) if _pair_key(i) != _pair_key(item)]
        _write_unjudged(core.root, [*kept, item])
    except Exception:  # noqa: BLE001 - noting never fails a capture
        pass


def open_unjudged(core: Any, *, backend: Any = None) -> list[dict[str, Any]]:
    """The noted pairs still open, each judged now when a judge answers: a pair judged not
    contradictory is dropped for good; one judged contradictory stays (``state``
    ``contradicts``) until either record is retired or a later judgment clears it; one the
    judge still cannot answer stays ``unjudged`` with today's cause. Each item carries its
    ``line`` for the agent."""
    items = unjudged(core.root)
    if not items:
        return []
    from iaso import query
    from iaso.awareness import gitfiles

    index = core.index()
    retired = query.retired_ids(index)
    me = gitfiles.current(core.root)
    my_branch = (me.branch or "") if me is not None else ""
    judge = _backend(core, backend)
    common = gitfiles.common_dir(core.root)
    branches = gitfiles.branch_tips(common) if common is not None else {}
    kept: list[dict[str, Any]] = []
    for item in items:
        record_id, other = str(item["record"]), str(item.get("other") or "")
        ours, theirs = str(item.get("ours") or ""), str(item.get("theirs") or "")
        record = index.get(record_id)
        # the very record that was noted (another branch may hold another one under its ID)
        same = record is not None and (
            str(item.get("on") or "") == my_branch
            or inflight.record_entry(record)["text"] == _clip(ours))
        if not same and branches and item.get("on") and item["on"] not in branches:
            continue        # report-49645087: its branch is gone and this one never took it in
        if same:
            if record_id in retired or (other and other in retired):
                continue
            ours = inflight.record_entry(record)["text"]
            if other and other in index:
                theirs = inflight.record_entry(index[other])["text"]
        subject = record if same else _synthetic(record_id, str(item.get("title") or ""), ours)
        verdict, why, _sure = _judge(judge, theirs, subject)
        if could_not_judge(why):
            if item.get("state") != "contradicts":
                item = {**item, "why": why}
        elif verdict == "contradicts":
            item = {**item, "state": "contradicts", "why": why}
        else:
            continue        # judged, and not contradictory: nothing is left to say
        kept.append({**item, "ours": ours, "theirs": theirs})
    if [_stored(i) for i in kept] != [_stored(i) for i in items]:
        _write_unjudged(core.root, [_stored(i) for i in kept])
    return [{**item, "line": unjudged_line(item)} for item in kept]


def _stored(item: Mapping[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in item.items() if k != "line"}


def unjudged_line(item: Mapping[str, Any]) -> str:
    record_id, title = str(item.get("record") or ""), str(item.get("title") or "")
    branch, other = str(item.get("branch") or ""), str(item.get("other") or "")
    why = str(item.get("why") or "")
    theirs = _clip(str(item.get("theirs") or ""), 120)
    ours = _clip(str(item.get("ours") or ""), 120)
    if item.get("state") == "contradicts":
        where = f"branch {branch}" if branch else other
        return text.UNJUDGED_CONTRADICTS.format(id=record_id, title=title, where=where,
                                                why=why, theirs=theirs, ours=ours)
    who = why or "no judgment available"
    if branch:
        return text.UNJUDGED_BRANCH.format(id=record_id, title=title, branch=branch, who=who,
                                           on=str(item.get("on") or "") or "this one",
                                           theirs=theirs, ours=ours)
    return text.UNJUDGED_LIVE.format(id=record_id, title=title, other=other, who=who,
                                     theirs=theirs, ours=ours)


def check_records(core: Any, mine: Sequence[Any], *, ours: Mapping[str, str] | None = None,
                  new: Iterable[str] = (), planned: Iterable[str] = (),
                  backend: Any = None, include_known: bool = False,
                  note: bool = False) -> EarlyCheck:
    """``mine``: this work's records (``Record``). ``ours``: each record's version in the
    owner's words (default: its statement); ``new``: the IDs this work created (only those
    are judged by feature: an existing record is matched by ID); ``planned``: the IDs whose
    new version is only planned (a preview), so ``mine`` holds their old version. ``note``
    (a real capture, never a preview): a pair the judge could not answer on is kept
    (``note_unjudged``)."""
    result = EarlyCheck()
    my_branch, claims, every = _all_claims(core)
    if not claims:
        return result
    new_set = set(new)
    planned = set(planned)
    ours = dict(ours or {})
    judge = None
    for record in mine:
        our_text = ours.get(record.id) or inflight.record_entry(record)["text"]
        feature = str((record.fields or {}).get("feature") or "")
        for claim in claims:
            entry = (claim.get("records") or {}).get(record.id)
            if entry is not None and record.id not in new_set:
                if _same_version(entry, record, planned=record.id in planned):
                    continue  # both branches hold the same version: nothing to choose
                if _not_changed_here(claim, entry, record, planned=record.id in planned):
                    continue  # this branch still holds the version the default replaced
                # a claim can lag its branch: what the branch holds now decides
                theirs_now, landed = _now(core, claim, entry, record)
                now = theirs_now and inflight.substance_of(theirs_now)
                if now and (landed and now == inflight.substance_of(landed)
                            or record.id not in planned
                            and now == inflight.substance_of(record)):
                    continue  # the default branch, or this one, already says it
                known = _known(my_branch, every, record.id, claim)
                if known is not None and not include_known:
                    result.lines.append(known_line(record.id, record.title, known))
                    continue
                theirs = str(entry.get("text") or claim.get("summary") or "")
                differ = (_differing(theirs_now, record)
                          if theirs_now and record.id not in planned
                          and same_start(theirs, our_text) else None)
                conflict = EarlyConflict(
                    record=record.id, title=record.title, branch=str(claim["branch"]),
                    claim=str(claim.get("id")), theirs=theirs, ours=our_text,
                    theirs_hash=str(entry.get("hash") or ""), differ=differ)
                if include_known or not _held(core, result, conflict, my_branch):
                    result.conflicts.append(conflict)
                continue
            if record.id in new_set and feature and feature in (claim.get("features") or []):
                judge = judge if judge is not None else _backend(core, backend)
                theirs = "; ".join(str(e.get("text") or "") for e in
                                   (claim.get("records") or {}).values()
                                   if isinstance(e, Mapping) and e.get("feature") == feature)
                theirs = theirs or str(claim.get("summary") or "")
                verdict, why, sure = _judge(judge, theirs, record)
                if verdict == "contradicts":
                    known = _known(my_branch, every, record.id, claim)
                    if known is not None:
                        result.lines.append(known_line(record.id, record.title, known))
                        continue
                    conflict = EarlyConflict(
                        record=record.id, title=record.title, branch=str(claim["branch"]),
                        claim=str(claim.get("id")), theirs=_clip(theirs, 240), ours=our_text,
                        judgment=why)
                    if not _held(core, result, conflict, my_branch):
                        result.conflicts.append(conflict)
                else:
                    if note and could_not_judge(why):
                        note_unjudged(core, record=record.id, title=record.title,
                                      ours=our_text, theirs=theirs, why=why,
                                      branch=str(claim["branch"]))
                    result.lines.append(overlap_line(
                        record.id, record.title, str(claim["branch"]),
                        str(claim.get("summary") or ""), theirs, our_text, why, sure))
    return result


def _held(core: Any, result: EarlyCheck, conflict: EarlyConflict, my_branch: str | None) -> bool:
    """Whether a decision in this checkout already asks ``conflict`` though no claim names it (a
    capture that could not write git's register): its line and claim entry go to ``result``. An
    answered one counts only while the other branch holds the version it was answered on."""
    from iaso.awareness.answer import early_decisions

    index = core.index()
    for early in early_decisions(index, conflict.record):
        status = core.status([early.dec])[early.dec]
        answered = status.confirmation == "confirmed"
        if {*early.branches} != {my_branch, conflict.branch} or status.superseded_by \
                or answered and early.hashes.get(conflict.branch, "") != conflict.theirs_hash:
            continue
        entry = _entry(conflict, index[early.dec])
        if answered:
            entry.update(state="confirmed",
                         chosen=inflight.neutral_chosen(early.chosen, early.raised_on))
        result.held.append(entry)
        result.lines.append(known_line(conflict.record, conflict.title,
                                       {**entry, "raised_on": early.raised_on}))
        return True
    return False


def _now(core: Any, claim: Mapping[str, Any], entry: Mapping[str, Any], record: Any
         ) -> tuple[Any, Any]:
    """``record`` as the claim's branch holds it now, and as the default branch's tip does
    (None there for the default branch's own claim, and for what cannot be read)."""
    from iaso.awareness.publish import default_branch

    branch, default = str(claim.get("branch") or ""), default_branch(core)
    path = str(entry.get("path") or getattr(record, "path", ""))
    theirs, tip = inflight.holds_now(core.root, branch, path)
    if claim.get("since_fork"):
        return tip, None        # what landed there, never that checkout's later edits
    return theirs, None if branch == default else inflight.holds_now(
        core.root, default, path)[1]


def overlap_line(record_id: str, title: str, branch: str, summary: str, theirs: str,
                 ours: str, why: str, sure: bool) -> str:
    """The one line for an overlap judged not contradictory (R17, R12), wherever it is
    checked (capture, the clarify read-back): "judged compatible, nothing to ask" only on a
    confident judge verdict; a word check, an unsure verdict or no judgment names both
    versions so the agent can still ask."""
    if sure:
        return text.EARLY_COMPATIBLE.format(id=record_id, title=title, branch=branch,
                                            summary=_clip(summary, 80))
    who = why[why.find("(") + 1:why.rfind(")")] if "(" in why else why
    return text.EARLY_UNJUDGED.format(id=record_id, title=title, branch=branch,
                                      who=who or "no judgment available",
                                      theirs=_clip(theirs, 120), ours=_clip(ours, 120))


def _not_changed_here(claim: Mapping[str, Any], entry: Mapping[str, Any], record: Any, *,
                      planned: bool) -> bool:
    """A change the default branch made after this branch started (``inflight.fork_claim``)
    is a conflict only when this work changes the record too: a record still at the version
    this branch started from is merely behind (its new version, only planned, always
    counts)."""
    if planned or not claim.get("since_fork"):
        return False
    return bool(entry.get("base")) and entry.get("base") == str(getattr(record, "hash", ""))


def _same_version(entry: Mapping[str, Any], record: Any, *, planned: bool) -> bool:
    """The other branch's claimed version IS this one (``inflight.same_version``). A version
    only planned (a preview: not written, so not hashed) is never the same."""
    return not planned and inflight.same_version(entry, record)


# a judge verdict at or above this confidence may say "compatible" on its own (R12, R17)
CONFIDENT = 0.8


def _judge(backend: Any, theirs: str, record: Any, earlier: Any = None) -> tuple[str, str, bool]:
    """The backend's compatibility verdict on ``record`` against the other branch's words, or
    against the live requirement ``earlier`` those words are (the decision model has its own
    question for two requirements):
    ``(verdict, the card's "Compatible?" text, whether the verdict is confident)``. Only
    judge, above ``CONFIDENT`` and not escalating, is confident; no rule-based judge stands in
    for an unreachable one (INT-029): the card says why it could not judge."""
    if backend is None:
        return "unsure", "no judgment available", False
    try:
        from iaso.judgment.decider import DeciderBackend

        two = earlier is not None and earlier.kind == record.kind == "requirement"
        judgment = (backend.rule_pair(earlier, record)
                    if two and isinstance(backend, DeciderBackend)
                    else backend.contradiction(theirs, record))
    except Exception as exc:  # noqa: BLE001 - advisory
        from iaso.judgment import JudgmentUnavailable

        if isinstance(exc, JudgmentUnavailable):
            return "unsure", f"judging unavailable: {exc}", False
        return "unsure", "no judgment available", False
    verdict = str(getattr(judgment, "verdict", "unsure"))
    name = str(getattr(judgment, "backend", "") or getattr(backend, "name", ""))
    confidence = float(getattr(judgment, "confidence", 0.0) or 0.0)
    label = {"contradicts": "likely not", "extends": "likely yes (it adds beside it)",
             "benign": "likely yes"}.get(verdict, "unsure")
    decider = name == "judge" or name.startswith("judge:")
    who = "decision" if decider else name
    tier = str(getattr(judgment, "tier", "") or "")
    sure = decider and confidence >= CONFIDENT and not tier.startswith("escalate")
    return verdict, f"{label} ({who}, {confidence:.2f})", sure


# the term overlap above which a live requirement is judged against a new one (SR-165)
# query.overlap is a weighted term count, not 0..1: related pairs score 1.9+, unrelated ~0.5
LIVE_OVERLAP = 1.5


LIVE_LIMIT = 8   # judged per new requirement: a related pair can rank 4th by words alone


def _example_of(index: Mapping[str, Any], record: Any) -> str:
    """One example of ``record``, or of the first requirement derived from it (SR-569)."""
    for rec in (record, *(r for r in index.values() if any(
            link.kind == "derives_from" and link.target.record == record.id
            for link in r.links))):
        for e in rec.examples:
            return f"given {e.given}, when {e.when}, then {e.then}"
    return "none written"


def settle_line(index: Mapping[str, Any], new_id: str, old: Any, kind: str, why: str) -> str:
    """SR-569: one clash or overlap with ``old`` as the agent asks it, the same words at capture
    and at the clarify gate: the earlier record's title, its example and the three answers."""
    replace = (f"capture \"supersedes\": [\"{old.id}\"] on the new {old.kind} "
               f"(or iaso link <new {old.kind}> supersedes {old.id})")
    if old.kind == index[new_id].kind == "intent" and _number(old.id) > _number(new_id):
        replace = (f"{old.id} is the later one: iaso link {old.id} supersedes {new_id}, and the "
                   f"loop goes on with {old.id}")
    return (f"{new_id} {kind} {old.id} ({old.title}; {why}); its example: "
            f"{_example_of(index, old)}. replace: {replace}; "
            f'keep both: a decision of the new intent with "decides": ["{old.id}"]; merge: '
            f"reword the new one to extend {old.id}, with that same decision")


def _number(record_id: str) -> int:
    digits = record_id.rpartition("-")[2]
    return int(digits) if digits.isdigit() else 0


ASK_NOW = ("iaso: ask the owner now with the question tool, quoting the earlier record's title "
           "and its example, with three options: replace, keep both and merge: ")
# where the judge's questions only warn (SR-706), the owner's request decides when it can
SETTLE = ("iaso: settle this from the owner's request: where it says which one counts, do that in "
          "the records and list it in one line of your reply; where both can't hold and it doesn't "
          "say, ask the owner one question; otherwise decide yourself: ")


def check_live(core: Any, ids: Sequence[str], *, exclude: Sequence[str] = (),
               backend: Any = None, limit: int = LIVE_LIMIT, note: bool = False) -> list[str]:
    """SR-165: the live requirements whose meaning the new requirements ``ids`` may change
    or contradict, named so they are superseded or reworded in the same capture. Advisory:
    never raises."""
    return [line for line, _sure in check_live_rows(core, ids, exclude=exclude,
                                                    backend=backend, limit=limit, note=note)]


def check_live_rows(core: Any, ids: Sequence[str], *, exclude: Sequence[str] = (),
                    backend: Any = None, limit: int = LIVE_LIMIT,
                    note: bool = False, keep: bool = False) -> list[tuple[str, bool]]:
    """``check_live`` with, per line, whether the verdict is confident (judge above its bar).
    ``keep`` (merge check): a pair the judge could not answer on is kept (``note_unjudged``).
    ``note`` (capture): the same, and a clash or an overlap is given as the question to ask
    (SR-569)."""
    try:
        from iaso import levels, query

        index = core.index()
        skip = query.retired_ids(index) | set(ids) | set(exclude)
        judge = None
        lead = ASK_NOW if levels.level("ask.judge", core.root) == levels.BLOCK else SETTLE
        out: list[tuple[str, bool]] = []
        for new_id in ids:
            new = index.get(new_id)
            if new is None or new.kind != "requirement":
                continue
            wanted = query.terms(query.record_text(new))
            scored = sorted(((query.overlap(wanted, query.terms(query.record_text(r))), r.id)
                             for r in index.values()
                             if r.kind == "requirement" and r.id not in skip), reverse=True)
            hits = [(score, i) for score, i in scored[:limit] if score > LIVE_OVERLAP]
            judge = judge if judge is not None else _backend(core, backend)
            if keep and hasattr(judge, "reuse"):
                judge.reuse = False     # the merge check may hold or pass on it
            for rank, (_, old_id) in enumerate(hits):
                verdict, why, sure = _judge(judge, query.record_text(index[old_id]), new,
                                            index[old_id])
                if note and verdict in ("contradicts", "overlaps"):
                    out.append((lead + settle_line(index, new_id, index[old_id], verdict,
                                                   why), sure))
                elif verdict == "contradicts":
                    out.append((f"{new_id} contradicts {old_id} ({why}): supersede {old_id} "
                                f"(supersedes: [{old_id}]) or reword it (updates), or bring "
                                "it to the owner", sure))
                elif could_not_judge(why):
                    # the judge could not run: say so, never claim a change it did not find
                    out.append((f"iaso: {why}: {new_id} not checked against {old_id}", False))
                    if note or keep:
                        note_unjudged(core, record=new_id, title=new.title,
                                      ours=inflight.record_entry(new)["text"],
                                      theirs=inflight.record_entry(index[old_id])["text"],
                                      why=why, other=old_id)
                elif (rank == 0 or verdict == "unsure") and verdict != "extends" and not (
                        verdict == "benign" and sure):
                    out.append((f"{new_id} may change what {old_id} says ({why}): supersede, "
                                "reword, or leave it", False))
        return out
    except Exception as exc:  # noqa: BLE001 - advisory
        return [(f"iaso: live requirements not checked ({exc})", False)]


def intent_conflicts(core: Any, intent_id: str, *, backend: Any = None,
                     limit: int = LIVE_LIMIT, verdicts: list[dict[str, Any]] | None = None,
                     earlier: Iterable[str] = (),
                     ) -> tuple[list[dict[str, str]], list[str]]:
    """report-0ac085dc: the live intents and requirements, confirmed or not, that ``intent_id``
    or a requirement deriving from it contradicts and that nothing settles yet, as
    ``{new, old, why, kind}`` (kind: contradicts or
    overlaps, SR-569), with the lines saying what could not be judged. Settled: the old
    record is superseded, or a decision of this intent decides it (the owner was asked). The
    clarify gate refuses while one is left, so a contradicting intent never passes on the
    agent's own findings alone. SR-608: each verdict given is appended to ``verdicts``
    with the judge's model and version, for the gate's check record. ``earlier``: the
    requirements there when the loop opened; a newer one added to the same intent is checked
    against those of the intent too, or the agent would extend a live intent unasked."""
    from iaso import query
    from iaso.judgment.decider import DeciderBackend

    index = core.index()
    if intent_id not in index:
        return [], []

    def to(record: Any, kind: str) -> set[str]:
        return {link.target.record for link in record.links
                if link.kind == kind and link.target.record}

    own = {intent_id} | {r.id for r in index.values() if intent_id in to(r, "derives_from")}
    news = [index[i] for i in sorted(own) if index[i].kind in ("intent", "requirement")]
    settled = query.superseded_ids(index)
    for record in index.values():
        if record.kind == "decision" and record.id in own:
            settled |= to(record, "decides")
        elif record.kind == "decision" and intent_id in to(record, "decides"):
            settled |= to(record, "derives_from")   # the same "keep both", said from that side
    # a requirement of a settled (superseded) intent is settled with it
    settled |= {r.id for r in index.values() if to(r, "derives_from") & settled}
    skip = query.retired_ids(index) | own
    olds = [r for r in index.values()
            if r.kind in ("intent", "requirement") and r.id not in skip]
    before = set(earlier)
    extended = [index[i] for i in sorted((own & before) - query.retired_ids(index))
                if index[i].kind == "requirement"]
    judge = None
    found: list[dict[str, str]] = []
    notes: list[str] = []
    for new in news:
        wanted = query.terms(query.record_text(new))
        # an intent is the owner's whole request, and a requirement of the same intent is about
        # the same thing: any shared word makes a record a candidate
        floor = 0.0 if new.kind == "intent" else LIVE_OVERLAP
        scored = sorted(((query.overlap(wanted, query.terms(query.record_text(r))), r.id)
                         for r in (olds + extended if before and new.kind == "requirement"
                                   and new.id not in before else olds)), reverse=True)
        unjudged: dict[str, list[str]] = {}
        for score, old_id in scored[:limit]:
            if score <= (0.0 if old_id in own else floor) or old_id in settled:
                continue
            if judge is None:
                judge = _backend(core, backend)
                if isinstance(judge, DeciderBackend):
                    judge.keep_contradictions()     # a rerun asks only what is not judged yet
                    judge.reuse = False     # the gate may refuse or pass on it
            verdict, why, _sure = _judge(judge, query.record_text(index[old_id]), new,
                                         index[old_id])
            if verdicts is not None and judge is not None:
                verdicts.append({"new": new.id, "old": old_id, "verdict": verdict,
                                 "model": str(getattr(judge, "name", "")),
                                 "version": str(getattr(judge, "version", "")
                                                or getattr(judge, "resolved_version", "")),
                                 "why": why})
            if verdict in ("contradicts", "overlaps"):   # SR-569: an overlap is asked like a clash
                found.append({"new": new.id, "old": old_id, "why": why, "kind": verdict})
            elif why.startswith(("judging unavailable", "no judgment")):
                unjudged.setdefault(why, []).append(old_id)
        # the judge could not run: say so in one line, never claim a check it did not make
        notes += [f"iaso: {why}: {new.id} not checked against {', '.join(sorted(ids))}"
                  for why, ids in unjudged.items()]
    return found, notes


def check_text(core: Any, request: str, *, backend: Any = None) -> EarlyCheck:
    """The read-back check of ``iaso clarify``: the records the request names or strongly
    matches, against other branches' claims, before anything is written."""
    from iaso.query import _ID_IN_TEXT

    result = EarlyCheck()
    my_branch, claims, every = _all_claims(core)
    if not claims or not request.strip():
        return result
    index = core.index()
    named = [i for i in _ID_IN_TEXT.findall(request) if i in index]
    ranked = [i for i, score in core.relevant(request, 5) if score >= 1.0]
    ids = list(dict.fromkeys([*named, *ranked]))
    features = {str(index[i].fields.get("feature")) for i in ids
                if index[i].fields.get("feature")}
    features |= {i for i in ids if index[i].kind == "feature"}
    ours = _clip(request, 240)
    judge = None
    for claim in claims:
        records = claim.get("records") or {}
        same = [i for i in ids if i in records]
        if claim.get("since_fork"):     # this checkout already took the default's version
            same = [i for i in same if index[i].hash != records[i].get("hash")]
        for record_id in same:
            known = _known(my_branch, every, record_id, claim)
            if known is not None:
                result.lines.append(known_line(record_id, index[record_id].title, known))
                continue
            result.conflicts.append(EarlyConflict(
                record=record_id, title=index[record_id].title, branch=str(claim["branch"]),
                claim=str(claim.get("id")), theirs=str(records[record_id].get("text") or ""),
                ours=ours))
        if same:
            continue
        shared = features & set(claim.get("features") or [])
        if not shared:
            continue
        judge = judge if judge is not None else _backend(core, backend)
        for record_id, entry in sorted(records.items()):
            if not isinstance(entry, Mapping) or entry.get("feature") not in shared:
                continue
            synthetic = _synthetic(record_id, str(entry.get("title") or ""),
                                   str(entry.get("text") or ""))
            verdict, why, sure = _judge(judge, request, synthetic)
            title = str(entry.get("title") or record_id)
            if verdict == "contradicts":
                result.conflicts.append(EarlyConflict(
                    record=record_id, title=title, branch=str(claim["branch"]),
                    claim=str(claim.get("id")), theirs=str(entry.get("text") or ""),
                    ours=ours, judgment=why))
            else:
                result.lines.append(overlap_line(
                    record_id, title, str(claim["branch"]), str(claim.get("summary") or ""),
                    str(entry.get("text") or ""), ours, why, sure))
    return result


def notes(core: Any, conflicts: Sequence[EarlyConflict]) -> list[str]:
    """What the agent is told of conflicts: ask the owner now, in this turn, with iaso's own
    question (SR-151, DEC-384, SR-259), or, where the owner is not asked, decide."""
    from iaso import levels
    from iaso.awareness.answer import ask_now, early_hint
    from iaso.capture.clarify import INFLIGHT_NOTE

    at = levels.level("ask.version", core.root)
    if at != levels.BLOCK:
        for c in conflicts:
            levels.count_once("ask.version", ask_now(c), core.root, f"{c.record} {c.branch}")
        return [f"iaso: {early_hint(c)}" for c in conflicts if at == levels.WARN]
    return [INFLIGHT_NOTE.format(title=c.title or c.record, branch=c.branch)
            for c in conflicts]


def card(conflict: EarlyConflict) -> list[str]:
    """The early intent conflict as the agent reads it in ``iaso conflict`` (the agent's
    input, SR-267: the owner is asked through the question tool, never shown this). On a
    branch that is neither side (``ours_label`` names the second branch) both versions are
    labelled by branch and the answer names a branch, never "this one"."""
    theirs, ours = _sides(conflict)
    say = (text.EARLY_CARD_SAY_NAMED.format(a=conflict.branch, b=conflict.ours_label)
           if conflict.ours_label else text.EARLY_CARD_SAY.format(branch=conflict.branch))
    return [text.EARLY_CARD_HEAD.format(id=conflict.record, title=conflict.title),
            text.EARLY_CARD_SIDE.format(label=conflict.branch, text=theirs),
            text.EARLY_CARD_SIDE.format(label=conflict.ours_label or "this work", text=ours),
            text.EARLY_CARD_JUDGED.format(judgment=conflict.judgment or text.EARLY_CARD_SAME),
            say]


REQUESTED_FILE = "early-requested.json"


def request_cards(core: Any, conflicts: Sequence[EarlyConflict], *,
                  session: str | None = None) -> None:
    """Hand these conflicts to the stop hook, which gives each to the agent to ask the owner
    through the question tool (``stop.early_asks``; nothing is shown to the owner as a card,
    DEC-384), and put them in the stated set (``turn_conflicts``), so the owner's answer
    ("keep feat-x's") is relayed against the question asked, even when nothing is written yet
    (the clarify read-back). ``session``: whose change raised them, by default the one that
    runs this command, when it names itself; "" from the stop hook's claim, which cannot tell."""
    if not conflicts:
        return
    import json
    import os

    from iaso.normalize import utc_now
    from iaso.stale import SESSION_ENV, current_session

    path = core.paths.session / REQUESTED_FILE
    now = utc_now()
    if session is None:
        named = any(os.environ.get(n) for n in SESSION_ENV)
        session = current_session(core.root) if named else ""
    before = {(c.get("record"), c.get("branch")): str(c.get("session") or "")
              for c in requested(core.paths.session)}
    cards = [{"record": c.record, "title": c.title, "branch": c.branch, "claim": c.claim,
              "theirs": c.theirs, "ours": c.ours, "judgment": c.judgment,
              "theirs_hash": c.theirs_hash, "ours_label": c.ours_label, "at": now,
              "session": session or before.get((c.record, c.branch), "")}
             for c in conflicts]
    # several steps of one turn may ask (the clarify read-back, capture, the stop hook's
    # claim): each card keeps its own time, and a newer one of the same pair replaces it
    fresh = {(c["record"], c["branch"]) for c in cards}
    kept = [c for c in requested(core.paths.session)
            if (c.get("record"), c.get("branch")) not in fresh][-20:]
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
        tmp.write_text(json.dumps({"at": now, "cards": [*kept, *cards]}), encoding="utf-8")
        os.replace(tmp, path)
    except OSError:
        pass


def turn_conflicts(session_dir: Any, turn_start: str = "") -> list[EarlyConflict]:
    """The early conflicts ``capture`` or ``clarify`` asked for this turn (the stop hook draws
    each as an ``early_conflict`` card). Reads one small session file; never fails."""
    import json
    from pathlib import Path

    try:
        data = json.loads((Path(session_dir) / REQUESTED_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if not isinstance(data, Mapping) or str(data.get("at") or "") < turn_start:
        return []
    out: list[EarlyConflict] = []
    for item in data.get("cards") or []:
        if not isinstance(item, Mapping) or not item.get("record"):
            continue
        if str(item.get("at") or data.get("at") or "") < turn_start:
            continue  # asked in an earlier turn
        out.append(EarlyConflict(
            record=str(item["record"]), title=str(item.get("title") or ""),
            branch=str(item.get("branch") or ""), claim=str(item.get("claim") or ""),
            theirs=str(item.get("theirs") or ""), ours=str(item.get("ours") or ""),
            judgment=str(item.get("judgment") or ""),
            theirs_hash=str(item.get("theirs_hash") or ""),
            ours_label=str(item.get("ours_label") or ""),
            session=str(item.get("session") or "")))
    return out


def stated_entry(conflict: EarlyConflict) -> dict[str, Any]:
    """What the stated set keeps of a card the owner was shown: its record and branch (the
    relay's check that the card was shown; with ``requested`` they rebuild the card, so an
    answer given before any decision was written is still recorded as one,
    ``answer.raise_shown``) and, off both branches, the second branch's label."""
    entry: dict[str, Any] = {"record": conflict.record, "branch": conflict.branch}
    if conflict.ours_label:
        entry["ours_label"] = conflict.ours_label
    return entry


def from_stated(item: Mapping[str, Any], cards: Sequence[Mapping[str, Any]] = ()
                ) -> EarlyConflict | None:
    """The card a stated entry names, rebuilt from the cards the session asked for."""
    for found in cards:
        if found.get("record") == item.get("record") and found.get("branch") == item.get(
                "branch"):
            return EarlyConflict(
                record=str(found["record"]), title=str(found.get("title") or ""),
                branch=str(found.get("branch") or ""), claim=str(found.get("claim") or ""),
                theirs=str(found.get("theirs") or ""), ours=str(found.get("ours") or ""),
                judgment=str(found.get("judgment") or ""),
                theirs_hash=str(found.get("theirs_hash") or ""),
                ours_label=str(found.get("ours_label") or ""))
    return None


def requested(session_dir: Any) -> list[Mapping[str, Any]]:
    """The early cards the session last asked the stop hook to show (any age)."""
    import json
    from pathlib import Path

    try:
        data = json.loads((Path(session_dir) / REQUESTED_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    cards = data.get("cards") if isinstance(data, Mapping) else None
    return [c for c in cards or [] if isinstance(c, Mapping) and c.get("record")]


def question(conflict: EarlyConflict) -> str:
    theirs, ours = _sides(conflict)
    return text.EARLY_QUESTION.format(branch=conflict.branch, theirs=theirs, ours=ours)


def _entry(conflict: EarlyConflict, decision: Any) -> dict[str, Any]:
    """The claim's entry of ``conflict``, asked by ``decision``."""
    entry = {"record": conflict.record, "branch": conflict.branch,
             "with": conflict.claim, "dec": decision.id,
             "question": decision.fields.get("question", ""), "state": "proposed",
             "chosen": ""}
    block = decision.fields.get("early")
    if block:
        # each side's version as asked, so the side the owner turns down can tell
        # whether it still holds that version (``answer.superseded``)
        entry["versions"] = {branch: {"hash": block["hashes"].get(branch, ""),
                                      "text": block["texts"].get(branch, "")}
                             for branch in (block["raised_on"], block["other"])}
    return entry


def raised_as(record: str, title: str, branch: str) -> dict[str, str]:
    """What iaso writes in an early decision beside its question and its two versions."""
    return {"title": f"{record} {title}: which version holds",
            "rationale": f"Raised at capture (R17): branch {branch} has this requirement in "
                         "flight; asked once for both."}


def raise_conflicts(core: Any, conflicts: Sequence[EarlyConflict], *,
                    intent: str | None) -> list[dict[str, Any]]:
    """Record each conflict once as a proposed decision that matters (it decides the
    record); returns the claim's conflict entries."""
    from iaso.awareness import gitfiles
    from iaso.capture.records import decide

    index = core.index()
    me = gitfiles.current(core.root)
    mine = (text.EARLY_THEIRS.format(branch=me.branch) if me is not None and me.branch
            else "the version captured with this decision")
    entries: list[dict[str, Any]] = []
    for conflict in conflicts:
        derives = [intent] if intent and intent in index else []
        decides = [conflict.record] if conflict.record in index else []
        if not decides and not derives:
            continue
        theirs = text.EARLY_THEIRS.format(branch=conflict.branch)
        extra: dict[str, Any] = {}
        if me is not None and me.branch and decides:
            # which question this is and, by branch, the two versions it chooses between
            # (their hashes and their words): the owner's answer then settles a merge of
            # exactly these versions, and the card reads the same on any branch (answer.py)
            hashes = {me.branch: index[conflict.record].hash}
            if conflict.theirs_hash:
                hashes[conflict.branch] = conflict.theirs_hash
            extra["early"] = {"record": conflict.record, "raised_on": me.branch,
                              "other": conflict.branch, "hashes": hashes,
                              "texts": {conflict.branch: _clip(conflict.theirs, 240),
                                        me.branch: _clip(conflict.ours, 240)}}
            if conflict.differ:     # beside the words, which tell what a branch still holds
                extra["early"]["differ"] = {conflict.branch: conflict.differ[0],
                                            me.branch: conflict.differ[1]}
        record = decide(core, question(conflict), mine,
                        [theirs, text.EARLY_BOTH], matters=True, decides=decides,
                        derives_from=derives, extra=extra,
                        **raised_as(conflict.record, conflict.title, conflict.branch))
        index = core.index()
        entries.append(_entry(conflict, record))
    return entries


CLAIMED_KINDS = inflight.CLAIMED_KINDS


@dataclass
class Claimed:
    """What ``claim`` did: the check and the decisions it raised (the claim's conflict
    entries); the owner is asked on the card, never in the agent's words."""

    check: EarlyCheck
    entries: list[dict[str, Any]] = field(default_factory=list)


def claim(core: Any, ids: Sequence[str], *, summary: str, intent: str | None,
          new: Iterable[str] = (), backend: Any = None,
          check: EarlyCheck | None = None, session: str | None = None) -> Claimed:
    """The ONE place a branch's claim on records is written (R17): ``iaso capture``
    (``after_capture``) and the stop hook (``turn.claim_changes``: a direct edit, ``iaso
    new``, an edit after the clarify read-back; ``iaso inflight sync`` too) both come here.
    Before the claim is recorded, the records are checked against the other branches'
    claims (``check_records``): the same record claimed elsewhere at another version is a
    conflict, caught deterministically; a new record in a feature another branch claims is
    judged (``backend``). Each conflict is raised ONCE as a proposed decision that matters
    and its card is drawn by the stop hook, so every card the owner sees has a decision the
    owner's words answer. ``check``: that check, when the caller made it. Raises
    ``inflight.InflightBusy`` when the register kept moving."""
    index = core.index()
    ids = [i for i in ids if i in index]
    mine = [index[i] for i in ids if index[i].kind != "decision"]
    result = check or check_records(core, mine, new=new, backend=backend, note=True)
    request_cards(core, result.conflicts, session=session)
    entries = [*raise_conflicts(core, result.conflicts, intent=intent), *result.held]
    claimed = {i: inflight.record_entry(index[i]) for i in ids
               if index[i].kind in CLAIMED_KINDS}
    done = Claimed(check=result, entries=entries)
    if claimed or entries:
        inflight.record_claim(core, records=claimed, summary=summary or "", intent=intent,
                              conflicts=entries)
    return done


def after_capture(core: Any, *, written: Sequence[str], updated: Sequence[str],
                  intent: str | None, summary: str = "", dry_run: bool = False,
                  backend: Any = None) -> list[str]:
    """``iaso capture``'s check (R17): compare this capture with other branches' intent in
    flight, show each conflict as an early card, record it once as a DEC and record this
    branch's claim (``claim``; nothing is recorded on a dry run). Returns the lines to
    print."""
    from iaso.awareness.answer import EARLY_UNRAISED
    from iaso.ids.ref import CannotWrite

    index = core.index()
    ids = [i for i in [*updated, *written] if i in index]
    if not ids:
        return []
    mine = [index[i] for i in ids if index[i].kind != "decision"]
    check = check_records(core, mine, new=written, backend=backend, note=not dry_run)
    lines = notes(core, check.conflicts) + check.lines
    if dry_run:
        return [*lines, text.EARLY_DRY_RUN] if lines else []
    if not summary and intent and intent in index:
        summary = index[intent].title
    try:
        claim(core, ids, summary=summary, intent=intent, check=check)
    except inflight.InflightBusy:
        lines.append(text.INFLIGHT_BUSY)
    except CannotWrite:
        lines.append(EARLY_UNRAISED.format(asks=", then ".join(
            f"`iaso conflict ask {c.record}`" for c in check.conflicts)))
    return lines


def foreseen(core: Any, updates: Iterable[tuple[str, Any]]) -> int:
    """How many conflicts a capture of ``updates`` will raise, so that it holds their decisions'
    IDs before it writes. A new requirement's conflict is judged only once it is written."""
    index = core.index()
    mine = [index[i] for i, _ in updates if i in index and index[i].kind != "decision"]
    return len(check_records(core, mine, planned=[r.id for r in mine]).conflicts)


def preview(core: Any, requirements: Sequence[Mapping[str, Any]],
            updates: Sequence[tuple[str, Mapping[str, Any]]], *, backend: Any = None
            ) -> list[str]:
    """A dry run's check, from the plan alone (nothing is written or recorded)."""
    index = core.index()
    mine: list[Any] = []
    ours: dict[str, str] = {}
    new: list[str] = []
    planned: list[str] = []
    for record_id, changes in updates:
        if record_id in index:
            mine.append(index[record_id])
            planned.append(record_id)
            words = changes.get("statement") or changes.get("readback") or changes.get("title")
            if words:
                ours[record_id] = _clip(str(words), 240)
    for n, item in enumerate(requirements, start=1):
        fields = dict(item.get("fields") or {})
        record_id = f"SR-new{n}"
        mine.append(_synthetic(record_id, str(fields.get("title") or ""),
                               str(fields.get("statement") or "")))
        if fields.get("feature"):
            mine[-1] = _with_feature(mine[-1], str(fields["feature"]))
        new.append(record_id)
    result = check_records(core, mine, ours=ours, new=new, planned=planned, backend=backend)
    lines = notes(core, result.conflicts) + result.lines
    return [*lines, text.EARLY_DRY_RUN] if lines else []


def _with_feature(record: Any, feature: str) -> Any:
    import dataclasses

    return dataclasses.replace(record, fields={**record.fields, "feature": feature})
