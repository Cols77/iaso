"""What changed in a plan after its last review, read in seconds (SR-725). The owner, 2027-01-01: "a
review is overkill when it's just a rewording", and the decision model should clear those cases.
Each changed line is asked on its own: does it go against an answer of the owner, and does it still
fit the requirement it is about, or all of them when it names none. Haiku answers where the
decision model does not."""

from __future__ import annotations

import difflib
import hashlib
import json
import re
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from iaso.study.brief_check import _FENCE

KIND = "quickcheck"
# From 32 real changes of benchmark numer-r and 12 made-up ones, on both decision models: what
# goes against an answer scored 0.47 and more but for two, what does not 0.35 and less but for one.
AGAINST, CLEAR = 0.45, 0.12
_ID = re.compile(r"\b[A-Z]+-\d+\b")
_NAMED = re.compile(r"\b([A-Z]+-\d+)/(EX-\d+)(?!\d)")

OWNER = ("Does the new sentence do something that one of the owner's answers rules out, or do it "
         "differently from what the owner chose?",
         "it goes against an answer of the owner",
         "it follows the answers, or they say nothing about it")
TEST = ("Does the test check something else than the example says, or with other inputs, so that "
        "the example could be broken while the test passes?",
        "the test misses what the example says", "the test checks the example")
PLAN = ("Is there something in this sentence that the plan does otherwise, or that no part of the "
        "plan does or checks?", "the plan misses it or does it otherwise", "the plan does it")

# 20 made-up changes, 2027-01-02: what misses a requirement scored 0.53 and more alone, what does
# not 0.13 and less but for one; among 11,000 characters of other requirements one of nine was lost,
# so a line that names its requirement is held against that one alone
NEEDS = ("Does the plan miss, or do otherwise than, something the requirements ask for because of "
         "this change?", "the change makes the plan miss or contradict a requirement",
         "the requirements are still met, or they say nothing about it")


def lines_of(record: Any) -> list[str]:
    """What a record asks for, one thing a line."""
    fields = record.fields
    said = [str(fields[k]) for k in ("statement", "readback") if fields.get(k)]
    if fields.get("chosen"):
        said.append(f"{fields.get('question') or record.title}: {fields['chosen']}")
    said += [f"{k}: {v}" for k in ("will", "wont", "assumptions") for v in fields.get(k) or ()]
    return [" ".join(s.split()) for s in said] + [
        f"{e.id}: given {e.given}, when {e.when}, then {e.then}" for e in record.examples]


def _lines(text: str) -> list[str]:
    return [" ".join(line.split()) for line in _FENCE.sub("", text).splitlines()
            if re.search(r"\w", line)]


def changed(old: Sequence[str], new: Sequence[str]) -> list[tuple[str, str]]:
    """Each line added, reworded or taken out, as (was, now); a line only moved is none."""
    gone = [line for line in old if line not in new]
    come = [line for line in new if line not in old]
    out = []
    for n, line in enumerate(come):     # as many gone as come: each stands for one
        near = difflib.get_close_matches(line, gone, 1, 0.5)
        out.append((near[0] if near else gone[n] if len(gone) == len(come) else "", line))
    return out + [(line, "") for line in gone if line not in {was for was, _ in out}]


def _items(index: Mapping[str, Any], held: Mapping[str, Any], data: Mapping[str, Any]
           ) -> list[dict[str, str]]:
    """Every changed line with the text it has to fit, if any: ``ask`` is how."""
    plan, out = _lines(data["plan"]), []
    asks = {r["id"]: "\n".join(lines_of(index[r["id"]])) for r in data["records"]
            if index[r["id"]].kind == "requirement"}
    for where, key in (("the plan", "plan"), ("the brief", "body")):
        for was, now in changed(_lines(held[key]), _lines(data[key])):
            named = _NAMED.search(now) if key == "plan" else None
            example = next((line for line in lines_of(index[named[1]])
                            if line.startswith(f"{named[2]}:")), "") \
                if named and named[1] in index else ""
            out.append({"where": where, "was": was, "now": now, "example": example,
                        "test": now if example else "", "needs": "" if example else "\n".join(
                            [asks[i] for i in dict.fromkeys(_ID.findall(f"{was} {now}"))
                             if i in asks] or asks.values())})
    for record in data["records"]:
        rid = record["id"]
        for was, now in changed(held["texts"].get(rid, []), lines_of(index[rid])):
            name = re.match(r"EX-\d+(?=:)", now)
            tests = [p for p in plan if name and re.search(rf"{rid}/{name[0]}(?!\d)", p)]
            out.append({"where": rid, "was": was, "now": now,
                        "example": now if tests else "", "test": "\n".join(tests),
                        "sentence": now if now and not name else ""})
    return out


def _entry(n: int, said: Mapping[str, str]) -> str:
    return (f"{n}. Asked: {said['asked']}\n   The owner answered: {said['words']}"
            if said.get("asked") else f"{n}. The owner wrote: {said['words']}")


def _decided(core: Any, items: list[dict[str, str]], said: Sequence[Mapping[str, str]],
             plan: str) -> list[tuple[int, bool]] | None:
    """Per line: the number of the owner's answer it goes against (0: none), and whether it is
    clear. None when the decision model gave no answer to one of them."""
    from iaso.judgment import JudgmentUnavailable, get_backend

    try:
        ask: Callable[..., float | None] = get_backend(core, hook=False).yes_probability
    except (JudgmentUnavailable, AttributeError):
        return None
    with ThreadPoolExecutor(6) as pool:
        def change(item: Mapping[str, str]) -> str:
            new = item["now"] or "(this sentence was taken out, and nothing took its place)"
            return (f"OLD sentence of the plan: {item['was'] or '(none)'}\n"
                    f"NEW sentence of the plan: {new}\n")

        def owner(item: Mapping[str, str], entries: str) -> Any:
            return pool.submit(ask, OWNER[0], f"The owner's answers:\n{entries}\n\n{change(item)}",
                               true=OWNER[1], false=OWNER[2])

        entries = {n: _entry(n, s) for n, s in enumerate(said, 1)}
        # a long request beside the short answers hid five of seven real contradictions
        answers = {n: e for n, e in entries.items() if said[n - 1].get("asked")}
        whole = [owner(i, "\n".join(answers.values())) if answers else None for i in items]
        wrote = [{n: owner(i, e) for n, e in entries.items() if n not in answers} for i in items]
        fits = [pool.submit(ask, TEST[0], f"EXAMPLE of the requirement: {i['example']}\n\nTEST in "
                            f"the plan: {i['test']}\n", true=TEST[1], false=TEST[2])
                if i["example"] else
                pool.submit(ask, PLAN[0], f"THE PLAN:\n{plan}\n\nSENTENCE of a requirement, "
                            f"reworded just now: {i['sentence']}\n", true=PLAN[1], false=PLAN[2])
                if i.get("sentence") else
                pool.submit(ask, NEEDS[0], f"REQUIREMENTS:\n{i['needs']}\n\n{change(i)}",
                            true=NEEDS[1], false=NEEDS[2])
                if i.get("needs") else None for i in items]
        out = []
        for item, first, own, fit in zip(items, whole, wrote, fits, strict=True):
            p, q = (f.result() if f else 0.0 for f in (first, fit))
            each = {n: f.result() for n, f in own.items()}
            if p is not None and p >= AGAINST:  # which answer: it has to say so alone too
                each |= {n: f.result() for n, f in [(n, owner(item, e))
                                                    for n, e in answers.items()]}
            if None in (p, q, *each.values()):
                return None
            best = max(each, key=lambda n: each[n], default=0)
            out.append((best if best and each[best] >= AGAINST else 0,
                        max(p, q, *each.values()) < CLEAR))
    return out


def _small_model(core: Any, items: list[dict[str, str]], said: Sequence[Mapping[str, str]],
                 plan: str) -> list[tuple[int, bool]] | None:
    """The same questions to the small model, in one call; None when it gives no answer."""
    from iaso.contracts import Job
    from iaso.understand import agents
    from iaso.understand import schema as schema_check
    from iaso.understand.dispatch import configured

    needs = dict.fromkeys(i["needs"] for i in items if i.get("needs"))
    inputs = {"owner": [_entry(n, s) for n, s in enumerate(said, 1)], "plan": plan,
              "requirements": "\n".join(dict.fromkeys("\n".join(needs).splitlines())),
              "changes": [{"n": n, **{k: v for k, v in item.items() if k != "needs"}}
                          for n, item in enumerate(items, 1)]}
    key = hashlib.sha256(json.dumps(inputs, sort_keys=True).encode("utf-8")).hexdigest()
    try:
        schema = json.loads((Path(agents.__file__).parent.parent / "schemas" / f"{KIND}.json")
                            .read_text(encoding="utf-8"))
        model = configured(core)
        if model.available() is not None:
            return None
        answer = dict(model.run(
            Job(id=f"{KIND}-{key[:16]}", kind=KIND, schema=schema["id"], inputs=inputs),
            system=agents.load(KIND), user=json.dumps(inputs, ensure_ascii=False, indent=1),
            schema=schema, on_step=lambda step: None))
        if schema_check.problems(answer, schema):
            return None
    except Exception:  # noqa: BLE001 - no answer is never a guess: the lines go to the builder
        return None
    got = {a["n"]: a for a in answer["answers"]}
    return [(a["against"] if 0 < a["against"] <= len(said) else 0,
             a["fits"] == "yes" and not a["against"]) if (a := got.get(n)) else (0, False)
            for n in range(1, len(items) + 1)]


def check(core: Any, held: Mapping[str, Any], data: Mapping[str, Any],
          said: Sequence[Mapping[str, str]]) -> dict[str, Any]:
    """``findings`` for the gate, and how many lines changed. Only a line against the owner's own
    words quotes them, so only that one holds; the rest that is not clear is the builder's."""
    items = _items(core.index(), held, data)
    read = (_decided(core, items, said, data["plan"])
            or _small_model(core, items, said, data["plan"])) if items else []
    out = []
    for item, (number, clear) in zip(items, read or [(0, False)] * len(items), strict=True):
        line = item["now"] or f"taken out: {item['was']}"
        if number:
            out.append({"level": "high", "owner": said[number - 1]["words"], "what":
                        f"{item['where']} was changed after the last review, against the owner's "
                        f"answer \"{said[number - 1]['words'][:160]}\": {line}"})
        elif not clear:
            out.append({"level": "medium", "what":
                        f"{item['where']} was changed after the last review, "
                        f"and {'a quick check is not sure of' if read else 'nobody read'} "
                        f"this line: {line}"})
    return {"findings": out, "changed": len(items)}
