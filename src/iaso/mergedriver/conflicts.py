"""Intent conflicts (sp6 8, SR-076): the ``conflict`` block the driver writes into a record.

- ``open_conflicts``: every open block, from the record index (no git, no log read);
- ``conflict_card``: one card in the intent-card format of R9, both versions in the owner's
  terms, what merged on its own, an optional advisory compatibility judgment (once per pair
  of hashes, logged, 5 s limit; "no judgment available" with none configured);
- ``propose``: the agent's combined version, shown in the card, never applied by itself;
- ``choose_owner``: only the owner chooses, at their own terminal
  (``approvals.require_owner``); a card press and the owner's chat reply (``understand.read``,
  DEC-057: ``shown_open`` are the cards that reply can answer) apply the same
  ``apply_choice``, which writes the chosen side's values for the conflicting fields, keeps
  everything that merged on its own, removes the block and appends a ``conflict-resolution``
  entry. The agent never carries the answer.
"""

from __future__ import annotations

import json
import re
import textwrap
import threading
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any

from iaso.contracts import IntentConflict
from iaso.model import record_hash
from iaso.normalize import canonical_json, sha256_bytes
from iaso.paths import state_dir
from iaso.present import owner_text

JUDGE_TIMEOUT_S = 5.0
JUDGMENT_ACTION = "conflict-compatibility"
_FIELD_NAMES = {
    "statement": "What it says", "title": "Its name", "body": "Its notes",
    "will": "What it will do", "wont": "What it won't do", "assumptions": "Assumed",
    "problem": "The problem it solves",
    "quote": "Your words", "readback": "The read-back", "question": "The question",
    "chosen": "The choice", "alternatives": "The other options", "rationale": "Why",
    "matters": "Whether it matters", "description": "What it covers", "domain": "Its area",
    "requirements": "Its requirements", "members": "Its members", "status": "Its state",
    "feature": "Its feature", "mode": "How it was captured", "done_when": "Done when",
}


class ConflictError(ValueError):
    """A conflict reference or a combined version that cannot be used (exit 1 or 2)."""


# --------------------------------------------------------------------------- reading


def _as_conflict(record: Any) -> IntentConflict | None:
    block = record.fields.get("conflict")
    if not isinstance(block, Mapping) or not isinstance(block.get("id"), str):
        return None
    ours = block.get("ours") if isinstance(block.get("ours"), Mapping) else {}
    theirs = block.get("theirs") if isinstance(block.get("theirs"), Mapping) else {}
    fields = block.get("fields") if isinstance(block.get("fields"), Mapping) else {}
    proposed = block.get("proposed") if isinstance(block.get("proposed"), Mapping) else None
    return IntentConflict(
        ic=str(block["id"]), record=record.id, title=record.title,
        fields={str(k): (dict(v) if isinstance(v, Mapping) else {}) for k, v in fields.items()},
        labels=(str(ours.get("label") or "ours"), str(theirs.get("label") or "theirs")),
        hashes={"base": str(block.get("base") or ""), "ours": str(ours.get("hash") or ""),
                "theirs": str(theirs.get("hash") or "")},
        merged=tuple(str(m) for m in block.get("merged") or ()),
        proposed=dict(proposed) if proposed else None, path=record.path,
        suggested=dict(block["suggested"]) if isinstance(block.get("suggested"), Mapping) else None)


def open_conflicts(core: Any) -> tuple[IntentConflict, ...]:
    """Every open intent conflict, by IC number (the record index only)."""
    found = [c for record in core.index().values() if (c := _as_conflict(record))]
    return tuple(sorted(found, key=lambda c: (c.ic, c.record)))


def find(core: Any, ref: str) -> IntentConflict:
    """The open conflict an ``IC-###``, a record ID or the owner's plain words name."""
    conflicts = open_conflicts(core)
    if not conflicts:
        raise ConflictError(owner_text.NO_CONFLICTS)
    wanted = ref.strip()
    for conflict in conflicts:
        if wanted.upper() in (conflict.ic, conflict.record):
            return conflict
    if not wanted and len(conflicts) == 1:
        return conflicts[0]
    from iaso.present.resolve import chosen, resolve

    try:
        ids = chosen(resolve(core, wanted))
    except Exception:  # noqa: BLE001 - plain words that resolve to nothing
        ids = []
    matches = [c for c in conflicts if c.record in ids]
    if len(matches) == 1:
        return matches[0]
    words = set(re.findall(r"\w+", wanted.lower()))
    matches = [c for c in conflicts if words & set(re.findall(r"\w+", c.title.lower()))]
    if len(matches) == 1:
        return matches[0]
    names = "; ".join(f'"{c.title}" ({c.ic})' for c in conflicts)
    raise ConflictError(f"iaso: which conflict do you mean? open: {names}")


def combined_hash(conflict: IntentConflict) -> str | None:
    proposed = conflict.proposed or {}
    values = proposed.get("fields")
    return _values_hash(values) if isinstance(values, Mapping) else None


def _values_hash(values: Mapping[str, Any]) -> str:
    return sha256_bytes(canonical_json(dict(values)))


def stated_key(conflict: IntentConflict) -> dict[str, Any]:
    return {"ic": conflict.ic, "record": conflict.record, "ours_hash": conflict.hashes["ours"],
            "theirs_hash": conflict.hashes["theirs"],
            "combined_hash": combined_hash(conflict)}


def stated_entries(core: Any, shown: Iterable[str]) -> list[dict[str, Any]]:
    """``[{ic, record, ours_hash, theirs_hash, combined_hash}]`` for the shown ICs."""
    wanted = set(shown)
    return [stated_key(c) for c in open_conflicts(core) if c.ic in wanted]


def is_conflict_id(word: str) -> bool:
    return re.fullmatch(r"IC-\d{3,}", word.strip().upper()) is not None


def conflict_cards(core: Any, refs: Iterable[str], *,
                   by_record: bool = False) -> tuple[list[str], list[str]]:
    """``(lines, missing)``: the cards of the open conflicts ``refs`` name (IC IDs, or with
    ``by_record`` the records carrying one; a record without a conflict is skipped)."""
    wanted = [r.strip().upper() for r in refs]
    if not wanted:
        return [], []
    conflicts = open_conflicts(core)
    lines: list[str] = []
    missing: list[str] = []
    for ref in wanted:
        found = [c for c in conflicts if (c.record if by_record else c.ic) == ref]
        if not found and not by_record:
            missing.append(ref)
        for conflict in found:
            lines.extend(conflict_card(core, conflict))
    return lines, missing


# --------------------------------------------------------------------------- the card


def field_name(name: str) -> str:
    if name.startswith("examples/"):
        return "Example " + name.split("/", 1)[1].replace("EX-", "")
    return _FIELD_NAMES.get(name, name.replace("_", " ").capitalize())


def _one_line(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def show_value(name: str, value: Any) -> str:
    """A field's value in the owner's terms: an example as its given/when/then."""
    if value is None:
        return "(removed)" if name.startswith("examples/") or name == "body" else "(none)"
    if isinstance(value, Mapping) and ("given" in value or "then" in value):
        parts = [f"{key} {_one_line(str(value[key]))}" for key in ("given", "when", "then")
                 if value.get(key)]
        return ", ".join(parts) or _one_line(str(value.get("criterion") or ""))
    if isinstance(value, Mapping):   # report-10c942cb: a proof plan, never a Python dict
        return "; ".join(f"{key}: {show_value(str(key), v)}" for key, v in value.items()) \
            or "(none)"
    if isinstance(value, list):
        return "; ".join(_one_line(str(v.get("text") if isinstance(v, Mapping) else v))
                         for v in value) or "(none)"
    if isinstance(value, bool):
        return "yes" if value else "no"
    return _one_line(str(value)) or "(empty)"


def _side_rows(conflict: IntentConflict, name: str, values: Mapping[str, Any],
               indent: str) -> list[str]:
    ours, theirs = conflict.labels
    width = max(len(ours), len(theirs), 8)
    rows = [f"{indent}{ours:<{width}} {show_value(name, values.get('ours'))}",
            f"{indent}{theirs:<{width}} {show_value(name, values.get('theirs'))}"]
    proposed = (conflict.proposed or {}).get("fields")
    if isinstance(proposed, Mapping) and name in proposed:
        label = "combined"
        rows.append(f"{indent}{label:<{width}} {show_value(name, proposed[name])} (proposed)")
    return rows


def _merged_text(merged: Sequence[str]) -> str:
    return ", ".join(merged)


def conflict_card(core: Any, conflict: IntentConflict, *, backend: Any = None) -> list[str]:
    """The conflict card (sp6 8.3); the judgment line is advisory and resolves nothing."""
    lines = [owner_text.CARD_HEAD.format(ic=conflict.ic, record=conflict.record,
                                         title=conflict.title)]
    names = list(conflict.fields)
    if len(names) == 1:
        lines.extend(_side_rows(conflict, names[0], conflict.fields[names[0]], "  "))
    else:
        for name in names:
            lines.append(owner_text.CARD_FIELD.format(name=field_name(name)))
            lines.extend(_side_rows(conflict, name, conflict.fields[name], "    "))
    if conflict.merged:
        lines.append(owner_text.CARD_MERGED.format(what=_merged_text(conflict.merged)))
    ours, theirs = conflict.labels
    settled = _settled(core, conflict)
    if settled is not None:  # R17: answered before work began; nothing to ask again
        side = ours if settled.take == "ours" else theirs
        lines.append(owner_text.CARD_SETTLED.format(chosen=settled.chosen, side=side))
        return lines
    sug = conflict.suggested or {}
    side = {"ours": f"keep {ours}'s version", "theirs": f"keep {theirs}'s version",
            "combined": "keep the combined version"}.get(str(sug.get("take")))
    if side:  # SR-158: the agent's suggestion and its reason
        lines.append(owner_text.CONFLICT_SUGGESTED.format(said=side, why=sug.get("why", "")))
    lines.append(judgment_line(core, conflict, backend))
    say = owner_text.CARD_SAY_COMBINED if conflict.proposed else owner_text.CARD_SAY
    from iaso.mergedriver.samemeaning import combinable

    if not conflict.proposed and combinable(core, conflict):
        say = "  " + owner_text.COMBINE_FIRST
    lines.append(say.format(ours=ours, theirs=theirs, ic=conflict.ic))
    return lines


def _settled(core: Any, conflict: IntentConflict) -> Any:
    try:
        from iaso.awareness.answer import settling

        return settling(core, conflict)
    except Exception:  # noqa: BLE001 - the card still asks
        return None


def _side_text(conflict: IntentConflict, side: str) -> str:
    return " | ".join(f"{field_name(n)}: {show_value(n, v.get(side))}"
                      for n, v in conflict.fields.items())


def _differing(conflict: IntentConflict,
               short: bool = False) -> tuple[str, dict[str, list[str]]]:
    """SR-470 EX-1 (DEC-648): both versions in one text, the shared words once and the differing
    words side by side, marked ``[main: x | feat: y]``; and what each side alone says. ``short``
    leaves out the middle of a long shared stretch and says how much; never a differing word."""
    import difflib

    ours, theirs = conflict.labels
    own: dict[str, list[str]] = {"ours": [], "theirs": []}
    shown = []

    def shared(words: list[str]) -> list[str]:
        cut = len(words) - 24
        return words if not short or cut < 6 else [
            *words[:12], f"(… {cut} words both versions share …)", *words[-12:]]

    for name, v in conflict.fields.items():
        a, b = (show_value(name, v.get(s)).split() for s in ("ours", "theirs"))
        spans: list[list[int]] = []  # changed word ranges; spans 2 or fewer shared words apart join
        for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
            if op == "equal":
                continue
            if spans and i1 - spans[-1][1] <= 2:
                spans[-1][1], spans[-1][3] = i2, j2
            else:
                spans.append([i1, i2, j1, j2])
        out, at = [], 0
        for i1, i2, j1, j2 in spans:
            out.extend(shared(a[at:i1]))
            at = i2
            x, y = " ".join(a[i1:i2]), " ".join(b[j1:j2])
            own["ours"] += [x] * bool(x)
            own["theirs"] += [y] * bool(y)
            out.append(f"[{ours}: {x or '(nothing)'} | {theirs}: {y or '(nothing)'}]")
        text = " ".join(out + shared(a[at:]))
        shown.append(text if len(conflict.fields) == 1 else f"{field_name(name)}: {text}")
    return "\n".join(shown), own


def _cached_judgment(core: Any, conflict: IntentConflict) -> Mapping[str, Any] | None:
    pair = [conflict.hashes["ours"], conflict.hashes["theirs"]]
    found = None
    for entry in core.log_read("events", ["judgment"], having=[conflict.ic]):
        payload = entry.payload
        if payload.get("action") == JUDGMENT_ACTION and payload.get("subject") == conflict.ic \
                and list(payload.get("pair") or []) == pair:
            found = payload
    return found


def _judge(core: Any, conflict: IntentConflict, backend: Any) -> Mapping[str, Any] | None:
    record = core.index().get(conflict.record)
    if record is None:
        return None
    theirs_fields = dict(record.fields)
    theirs_fields.pop("conflict", None)
    for name, values in conflict.fields.items():
        if "/" not in name and name != "body":
            theirs_fields[name] = values.get("theirs")
    theirs_record = replace(record, fields=theirs_fields)
    prompt = f"{conflict.labels[0]} says: {_side_text(conflict, 'ours')}"
    box: dict[str, Any] = {}

    def call() -> None:
        try:
            box["judgment"] = backend.contradiction(prompt, theirs_record)
        except Exception as exc:  # noqa: BLE001 - advisory: a failure means no judgment
            box["error"] = exc

    worker = threading.Thread(target=call, daemon=True)
    worker.start()
    worker.join(JUDGE_TIMEOUT_S)
    judgment = box.get("judgment")
    if judgment is None:
        from iaso.judgment import JudgmentUnavailable

        if isinstance(box.get("error"), JudgmentUnavailable):
            raise box["error"]
        return None
    verdict = "likely incompatible" if judgment.verdict == "contradicts" else \
        "likely compatible"
    probability = judgment.probability if judgment.probability is not None else \
        judgment.confidence
    payload = {"action": JUDGMENT_ACTION, "subject": conflict.ic, "record": conflict.record,
               "pair": [conflict.hashes["ours"], conflict.hashes["theirs"]],
               "verdict": verdict, "raw": judgment.verdict,
               "probability": float(probability), "backend": judgment.backend,
               "reasons": list(judgment.reasons[:1]), "advisory": True}
    core.log_append("events", "judgment", payload)
    return payload


def judgment_line(core: Any, conflict: IntentConflict, backend: Any = None) -> str:
    """"Compatible? judge: ..." when a real backend judged this pair (once per pair of
    hashes, logged); otherwise "Compatible? no judgment available"."""
    from iaso.judgment import JudgmentUnavailable

    try:
        cached = _cached_judgment(core, conflict)
        if cached is None:
            if backend is None:
                from iaso.judgment import get_backend

                backend = get_backend(core, hook=False)
            name = str(getattr(backend, "name", "") or "")
            if name in ("", "cached-only", "disabled"):
                return owner_text.CARD_NO_JUDGMENT
            cached = _judge(core, conflict, backend)
    except JudgmentUnavailable as exc:  # the cause is shown, never a rule-based answer
        return owner_text.CARD_UNAVAILABLE.format(cause=exc)
    except Exception:  # noqa: BLE001 - advisory only
        cached = None
    if not cached:
        return owner_text.CARD_NO_JUDGMENT
    reasons = [str(r) for r in cached.get("reasons") or [] if str(r).strip()]
    return owner_text.CARD_JUDGED.format(
        verdict=cached.get("verdict"), probability=float(cached.get("probability") or 0.0),
        reason=f": {_one_line(reasons[0])}" if reasons else "")


# --------------------------------------------------------------------------- writing


def _read_record(core: Any, conflict: IntentConflict) -> tuple[Any, dict[str, Any], str]:
    from iaso.model import load_yaml, split_frontmatter

    record = core.index().get(conflict.record)
    if record is None:
        raise ConflictError(f"iaso: the record of {conflict.ic} is gone")
    text = (core.root / record.path).read_bytes().decode("utf-8")
    head, body = split_frontmatter(text)
    data = load_yaml(head)
    if not isinstance(data, dict):
        raise ConflictError(f"iaso: the record file of {conflict.record} is not readable")
    return record, data, body


def _write(core: Any, record: Any, data: Mapping[str, Any], body: str) -> Any:
    fields = {k: v for k, v in data.items() if k != "id"}
    return core.write_record(record.kind, fields, body, record_id=record.id)


def _set_field(data: dict[str, Any], body: str, name: str, value: Any) -> str:
    """Put ``value`` in field ``name`` (``body`` and ``examples/EX-n`` included); returns
    the body."""
    if name == "body":
        return "" if value is None else str(value)
    if name.startswith("examples/"):
        ex_id = name.split("/", 1)[1]
        examples = [e for e in data.get("examples") or [] if isinstance(e, Mapping)]
        at = next((i for i, e in enumerate(examples) if str(e.get("id")) == ex_id), None)
        if value is None:
            if at is not None:
                examples.pop(at)
        elif at is None:
            examples.append(dict(value))
        else:
            examples[at] = dict(value)
        data["examples"] = examples
        return body
    if value is None:
        data.pop(name, None)
    else:
        data[name] = value
    return body


def _check_values(conflict: IntentConflict, values: Any) -> dict[str, Any]:
    if not isinstance(values, Mapping):
        raise ConflictError("iaso: a combined version is a mapping of the conflicting fields")
    unknown = [k for k in values if k not in conflict.fields]
    missing = [k for k in conflict.fields if k not in values]
    if unknown or missing:
        raise ConflictError("iaso: a combined version gives exactly the conflicting fields ("
                            + ", ".join(conflict.fields) + ")")
    return dict(values)


def propose(core: Any, ref: str, values: Any, *, take: str | None = None,
            why: str = "") -> IntentConflict:
    """Store the agent's combined version and/or its suggestion (SR-158: ``take`` is ours,
    theirs or combined, with ``why``) in the conflict block; it changes nothing else."""
    conflict = find(core, ref)
    record, data, body = _read_record(core, conflict)
    block = dict(data["conflict"])
    if values is not None:
        values = _check_values(conflict, values)
        block["proposed"] = {"fields": values, "hash": _values_hash(values)}
    if values is None and not take:
        raise ConflictError("iaso: propose needs a combined version (--file) or a suggestion "
                            "(--take with --why)")
    if take:
        take = normalize_take(conflict, take)
        if take == "combined" and not isinstance(block.get("proposed"), Mapping):
            raise ConflictError("iaso: propose a combined version (--file) before suggesting it")
        block["suggested"] = {"take": take, "why": " ".join(why.split())}
    data["conflict"] = block
    _write(core, record, data, body)
    return find(core, conflict.ic)


def _side_values(conflict: IntentConflict, take: str,
                 values: Mapping[str, Any] | None) -> dict[str, Any]:
    if take == "combined":
        if values is None:
            proposed = (conflict.proposed or {}).get("fields")
            if not isinstance(proposed, Mapping):
                raise ConflictError("iaso: no combined version is proposed for "
                                    f"{conflict.record} \"{conflict.title}\"")
            values = proposed
        return _check_values(conflict, values)
    return {name: v.get(take) for name, v in conflict.fields.items()}


def apply_choice(core: Any, conflict: IntentConflict, take: str, *, by: str,
                 quote: str | None = None, prompt: str | None = None,
                 self_recorded: bool = False,
                 values: Mapping[str, Any] | None = None,
                 decision: str | None = None) -> dict[str, Any]:
    """Write the choice and log it. The chosen side's values for the conflicting fields,
    the merged values for every other field, links kept, the block removed. ``decision``:
    the confirmed early decision whose answer this applies (``by: owner-decision``). The
    owner's own pick also answers an unanswered early decision on the same record
    (``answer.answer_from_conflict``): one question, one answer (R17)."""
    chosen = _side_values(conflict, take, values)
    record, data, body = _read_record(core, conflict)
    data.pop("conflict", None)
    for name, value in chosen.items():
        body = _set_field(data, body, name, value)
    written = _write(core, record, data, body)
    result_hash = record_hash({k: v for k, v in data.items()}, body)
    side_hash = conflict.hashes.get(take) if take in ("ours", "theirs") else None
    payload: dict[str, Any] = {
        "ic": conflict.ic, "record": conflict.record, "take": take, "by": by,
        "quote": quote, "prompt": prompt, "base": conflict.hashes.get("base"),
        "ours_hash": conflict.hashes.get("ours"), "theirs_hash": conflict.hashes.get("theirs"),
        "labels": list(conflict.labels), "fields": list(conflict.fields),
        "result_hash": written.hash if written is not None else result_hash,
        "same_as_side": bool(side_hash) and side_hash == (written.hash if written is not None
                                                          else result_hash)}
    if take == "combined":
        payload["combined_hash"] = _values_hash(chosen)
    if self_recorded:
        payload["self_recorded"] = True
    if decision:
        payload["decision"] = decision
    core.log_append("events", "conflict-resolution", payload)
    if by in ("owner", "agent-relayed"):
        from iaso.awareness.answer import answer_from_conflict

        answered = answer_from_conflict(core, conflict, take, by=by, quote=quote,
                                        prompt=prompt, self_recorded=self_recorded)
        if answered:
            payload["answered"] = answered
    stage_choice(core, record.path)
    return payload


def stage_choice(core: Any, *record_paths: str) -> None:
    """While a merge, rebase, cherry-pick or revert is in progress, stage the chosen record
    (if any: the question-answer hook stages only the log) and the log entries this process
    wrote (``log.stage_written``), so the commit that finishes it carries them (and an
    unmerged record is resolved). An untracked entry another session left in the checkout is
    never staged. Outside one, nothing is staged. The quick check (``premerge``) still holds a
    commit whose ``.iaso/`` files differ from the index."""
    import subprocess

    from iaso import gitrun, timebox
    from iaso.mergedriver.driver import git_operation

    root = core.root
    if git_operation(root) is None:
        return
    from iaso import log as _log

    try:
        if record_paths:
            gitrun.run(["git", "add", "-A", "--", *record_paths], cwd=root,
                       capture_output=True, timeout=timebox.cap(30))
        # only the entries this step wrote, never the whole log directory: an untracked entry
        # another session left in the checkout is not this commit's (report-5f3a5de0)
        _log.stage_written(root, timeout=timebox.cap(30))
    except (OSError, subprocess.SubprocessError):
        pass


def chosen_line(core: Any, conflict: IntentConflict, take: str,
                payload: Mapping[str, Any]) -> str:
    side = {"ours": f"{conflict.labels[0]}'s", "theirs": f"{conflict.labels[1]}'s",
            "combined": "the combined"}[take]
    line = owner_text.CHOSEN.format(record=conflict.record, title=conflict.title, side=side)
    status = core.status([conflict.record]).get(conflict.record)
    if status is not None and getattr(status, "confirmation", "") == "confirmed":
        return line + owner_text.CHOSEN_RECONFIRMED
    return line + owner_text.CHOSEN_PROPOSED


def normalize_take(conflict: IntentConflict, take: str) -> str:
    """``ours``, ``theirs`` or ``combined`` from a side's name, mine/ours or theirs."""
    wanted = take.strip().lower().removesuffix("'s")
    ours, theirs = (label.lower() for label in conflict.labels)
    if wanted in ("ours", "mine", ours):
        return "ours"
    if wanted in ("theirs", theirs):
        return "theirs"
    if wanted in ("combined", "combine", "both"):
        return "combined"
    raise ConflictError(f"iaso: --take is ours, theirs, combined, {conflict.labels[0]} or "
                        f"{conflict.labels[1]}")


# --------------------------------------------------------------------------- the owner's words


def _stated_conflicts(core: Any, prompt_at: str) -> list[Mapping[str, Any]]:
    try:
        data = json.loads(core.paths.stated.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if not isinstance(data, Mapping):
        return []
    stated_at = str(data.get("at") or "")
    if stated_at and prompt_at and stated_at > prompt_at:
        return []
    return [c for c in data.get("conflicts") or [] if isinstance(c, Mapping)]


def shown_open(core: Any, prompt_at: str = "") -> list[IntentConflict]:
    """The open conflicts whose card, at its present versions, the reply before ``prompt_at``
    showed the owner: only those a chat reply can answer (DEC-057)."""
    shown = _stated_conflicts(core, prompt_at)
    return [c for c in open_conflicts(core)
            if any({k: s.get(k) for k in stated_key(c)} == stated_key(c) for s in shown)]


# --------------------------------------------------------------------------- the owner's choice


def choose_owner(core: Any, ref: str, take: str,
                 values: Mapping[str, Any] | None = None) -> tuple[IntentConflict, dict]:
    """The owner's own terminal (``approvals.require_owner``): refused under the session
    marker and without an interactive terminal (exit 3, nothing written)."""
    from iaso.approvals import require_owner

    conflict = find(core, ref)
    take = normalize_take(conflict, take)
    side = {"ours": f"{conflict.labels[0]}'s version", "theirs":
            f"{conflict.labels[1]}'s version", "combined": "the combined version"}[take]
    require_owner("conflict choose",
                  f"Keep {side} of {conflict.record} \"{conflict.title}\"?")
    return conflict, apply_choice(core, conflict, take, by="owner", values=values)


# --------------------------------------------------------------------------- the question tool

QUESTIONS_FILE = "conflict_questions.json"


def _asked(conflict: IntentConflict) -> tuple[dict[str, Any], dict[str, str | None]]:
    """SR-211 EX-7, EX-10: the conflict as one question-tool question (both versions; keep one
    side, the other, or both; the agent's suggestion first, marked recommended with its
    reason), and the side each option label keeps (None: nothing is applied)."""
    from iaso.understand import conflict_items

    ours, theirs = conflict.labels

    def words(said: str) -> str:
        # SR-267: a question names the requirement by its title, never its id
        return (f'"{conflict.title}": '
                f"{owner_text.CONFLICT_ISSUE.format(ours=ours, theirs=theirs)}. "
                f"Which version holds? Words in [brackets] differ; the rest is shared."
                f"\n\n{said}")

    said, own = _differing(conflict)
    if len(words(said)) > owner_text.ASKABLE - 500:    # room for the agent's own words
        said, own = _differing(conflict, short=True)
    suggested = conflict.suggested or {}
    options, takes = [], {}
    for choice in conflict_items.item(conflict)["choices"]:
        take = conflict_items.take_of(choice)
        # with no reason given, nothing is recommended: a filler would tell the owner nothing
        reason = str(suggested.get("why") or "").strip()
        first = bool(take and reason) and take == suggested.get("take")
        label = str(choice.get("change") or choice.get("label")) + (
            " (Recommended)" if first else "")
        why = f" Recommended: {reason}" if first else ""   # as the question hook reads a reason
        what = str(choice.get("consequence"))
        if take in own:  # DEC-649: what it does and what it gives up
            gone = "; ".join(own["theirs" if take == "ours" else "ours"]) or "nothing of its own"
            gone = textwrap.shorten(gone, 300, placeholder=" … (the rest stands in the question)")
            what = f"{what}. Gives up: {gone}"
        else:
            what = f"{what}. Gives up the quick answer: you must word it yourself"
        options.append({"label": label, "description": what + why})
        takes[label] = take
    return {"question": words(said), "header": "Conflict", "multiSelect": False,
            "options": options}, takes


def question_of(conflict: IntentConflict) -> dict[str, Any]:
    return _asked(conflict)[0]


def version_of(conflict: IntentConflict) -> str:
    """report-d719918c: the conflict's question as it reads now, its options and the proposed
    combined text included: a pending question filed on another version matches nothing."""
    from iaso.understand.judge import question_key

    return question_key(json.dumps([question_of(conflict), combined_hash(conflict)],
                                   ensure_ascii=False, sort_keys=True))


def pending(root: Any, session: str) -> list[dict[str, Any]]:
    from iaso.understand import files

    raw = files.read_json(files.session_dir(Path(root), session) / QUESTIONS_FILE)
    return [dict(q) for q in raw if isinstance(q, Mapping)] if isinstance(raw, list) else []


def shown_as(question: Mapping[str, Any]) -> list[Any]:
    """Everything of a question-tool question the owner reads or that shapes the answer:
    words, header, whether several may be picked, labels, descriptions, previews."""
    return [str(question.get("question")), str(question.get("header") or ""),
            bool(question.get("multiSelect")),
            [[str(o.get("label")), str(o.get("description") or ""), str(o.get("preview") or "")]
             for o in question.get("options") or ()]]


def _facts(conflict: IntentConflict) -> str:
    """What iaso itself says under the agent's words (SR-267, SR-470): the title and both
    versions with the differing words side by side, and the proposed combined version."""
    said = question_of(conflict)["question"]
    combined = (conflict.proposed or {}).get("fields") or {}
    return said + "".join(f"\nCombined, {field_name(name)}: {show_value(name, value)}"
                          for name, value in combined.items())


def read_by_owner(conflict: IntentConflict, shown: list[Any]) -> bool:
    """What was shown holds iaso's own account of both versions, its labels, what each option
    does in iaso's words, and no preview: the filed question says what to ask, and an agent can
    write it, so it proves none of this."""
    own = question_of(conflict)
    return (shown[0] == own["question"] or shown[0].endswith("\n\n" + _facts(conflict))) \
        and [o[0] for o in shown[3]] == [str(o["label"]) for o in own["options"]] \
        and all(o[1] == mine["description"] or o[1].endswith(". " + mine["description"])
                for o, mine in zip(shown[3], own["options"], strict=True)) \
        and not any(o[2] for o in shown[3])


def _worded(conflict: IntentConflict, question: str | None, header: str | None,
            options: str | None) -> dict[str, Any]:
    """DEC-685, SR-267: the conflict's question in the agent's plain words. The labels stay
    the conflict's own, so a pick keeps meaning what iaso says it does; no record id."""
    from iaso.understand import judge

    own = question_of(conflict)
    labels = [str(o["label"]) for o in own["options"]]
    given = own["options"]
    if options is not None:
        try:
            given = json.loads(options)
            if [str(o["label"]) for o in given] != labels:
                raise ValueError
            given = [{"label": str(o["label"]), "description": str(o.get("description") or "")}
                     for o in given]
        except (ValueError, KeyError, TypeError, AttributeError):
            raise ConflictError("iaso: --options is a JSON list of {label, description} with "
                                "exactly these labels, in this order: "
                                + "; ".join(labels)) from None
    if (question or header or options) and judge._LEFT_IN.search(" ".join(
            [question or "", header or "",
             *(str(o.get("description") or "") for o in (given if options else ()))])):
        raise ConflictError("iaso: put the question in the owner's terms, with no record id")
    asked = own["question"] if not (question or header or options) else "\n\n".join(
        filter(None, [question, _facts(conflict)]))
    return {**own, "question": asked, "header": header or own["header"],
            # SR-744: what each option does stands under the agent's words, in iaso's own
            "options": [mine if o["description"] in ("", mine["description"]) else
                        {**mine, "description": f"{o['description'].rstrip('. ')}. "
                                                f"{mine['description']}"}
                        for o, mine in zip(given, own["options"], strict=True)]}


def ask(core: Any, ref: str, session: str, *, question: str | None = None,
        header: str | None = None, options: str | None = None) -> dict[str, Any]:
    """report-cee7804c, DEC-685: file the conflict's question, in the agent's plain words when
    given, as pending in THIS checkout, exactly as it will be shown, and return the
    question-tool JSON; the question-answer hook applies the owner's pick here, whichever
    checkout the session runs in, while the question shown and the conflict match the file."""
    from iaso.understand import files
    from iaso.understand.judge import question_key

    conflict = find(core, ref)
    worded = _worded(conflict, question, header, options)
    size = len(worded["question"])
    if size > owner_text.ASKABLE:       # a host refuses it, or the owner sees a part
        raise ConflictError(
            f"iaso: that question is too long to be shown whole ({size:,} characters; "
            f"{owner_text.ASKABLE:,} fit) and was not filed. " + (
                "Say it in fewer words of your own, or leave --question out" if question else
                "Undo what the branch changed without need, or tell the owner that they can "
                f"choose in their own terminal: iaso conflict choose {conflict.ic}"))
    key = question_key(worded["question"])
    for path in (state_dir(Path(core.root)) / "session").glob(f"*/{QUESTIONS_FILE}"):
        for q in pending(core.root, path.parent.name):
            if q.get("key") == key and q.get("ic") != conflict.ic:
                raise ConflictError(f"iaso: that question is already filed for {q.get('ic')}; "
                                    "word this one so the owner can tell them apart")
    kept = [q for q in pending(core.root, session) if q.get("ic") != conflict.ic]
    files.write_json_atomic(files.session_dir(Path(core.root), session) / QUESTIONS_FILE,
                            [*kept, {"key": key, "ic": conflict.ic, "title": conflict.title,
                                     "version": version_of(conflict),
                                     "shown": shown_as(worded),
                                     # report-10c942cb: the agent's words alone, to say so
                                     # when they are asked without iaso's versions under them
                                     **({"words": question_key(question)} if question else {})}])
    return {"questions": [worded]}


def answer_asked(core: Any, ic: Any, answer: str, version: Any) -> dict[str, Any] | None:
    """The owner's pick applied (``by: owner``): only while the conflict reads as it did when
    its question was filed, and only for one of its option labels."""
    try:
        conflict = find(core, str(ic))
    except ConflictError:
        return None
    _built, takes = _asked(conflict)
    if not takes.get(answer) or version != version_of(conflict):
        return None
    return apply_choice(core, conflict, str(takes[answer]), by="owner", quote=answer)


# --------------------------------------------------------------------------- the stop hook


class _CachedOnly:
    """A backend that never calls out: inside a hook the card shows a judgment only when
    one is already logged for this pair (the 5 s call belongs to /iaso conflicts)."""

    name = "cached-only"
    version = "none"


CACHED_ONLY = _CachedOnly()


def conflict_rows(core: Any, *, hook: bool, settle: bool = False) -> list[dict[str, Any]]:
    """``[{ic, record, title, card}]`` of every open conflict, for the merge boundary. The one
    place the merge-time checks build cards: inside a git hook (``hook``: pre-merge-commit,
    pre-push) the card never calls a judgment backend and never writes the log; it shows a
    judgment only when one is already logged. ``/iaso merge-check`` and ``/iaso conflicts``
    judge live. ``settle`` (the merge check): same-meaning conflicts are settled first, which
    writes the merged records. ``/iaso conflicts`` settles them in its own command before it
    lists (mergedriver/cli.py, DEC-663); only the status and review listings leave it off."""
    backend = CACHED_ONLY if hook else None
    if settle and not hook:  # SR-469: same meaning in other words is settled by iaso, never asked
        from iaso.mergedriver.samemeaning import settle_all

        settle_all(core)
    return [{"ic": c.ic, "record": c.record, "title": c.title,
             "card": conflict_card(core, c, backend=backend)} for c in open_conflicts(core)]
REQUESTED_FILE = "conflicts-requested.json"


def _key(conflict: IntentConflict) -> str:
    entry = stated_key(conflict)
    return "|".join(str(entry[k]) for k in ("ic", "ours_hash", "theirs_hash", "combined_hash"))
