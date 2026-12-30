"""Which recipe is best for an agent model, from saved runs (INT-192, SR-717). It runs nothing,
spends nothing and changes nothing: the default it proposes changes only on the owner's yes.

    iaso evaluate compare <folder of runs> [--json]

A run is a ``run.json`` anywhere below the folder: ``case``, ``arm`` (the recipe's name),
``recipe`` (its content, with ``agent``), ``right``, ``usd``, ``seconds``, ``questions``.

Two recipes are compared on the tasks both ran, in the owner's order (DEC-1265): correct work,
then cost, then time and interruptions together. The three numbers below are choices, not
measurements."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from math import comb, sqrt
from pathlib import Path
from typing import Any

CHANCE = 0.10       # a difference chance gives this often or less is a real one
MARGIN = 0.15       # "as good": at most this share of the tasks lost, all but CHANCE sure
SURE = 1.2816       # the normal deviate that leaves CHANCE above it
SAME = 0.10         # costs or times closer than this count as the same
INTERRUPTION = 600  # seconds one question to the owner counts as, to add it to the time
MOST = 1000         # runs looked ahead for "how many more would tell"

Run = Mapping[str, Any]


@dataclass(frozen=True)
class Answer:
    better: str     # the recipe to prefer, "" when the runs can't tell
    why: str
    more: int = 0   # runs of each that would tell, were the rest like these


def _tail(k: int, n: int, p: float) -> float:
    """The chance of ``k`` or fewer out of ``n``."""
    return sum(comb(n, i) * p**i * (1 - p) ** (n - i) for i in range(k + 1))


def _real(won: int, lost: int) -> bool:
    """Tasks only one of them got right: whether chance alone explains the split."""
    n = won + lost
    return bool(n) and min(1.0, 2 * _tail(min(won, lost), n, 0.5)) <= CHANCE


def _as_good(won: int, lost: int, n: int) -> bool:
    """Whether neither gets more than ``MARGIN`` of the tasks right beyond the other: enough tasks
    that a loss would have shown, and the difference that the split still allows is small."""
    if not n or _tail(0, n, MARGIN) > CHANCE:
        return False
    apart = abs(won - lost)
    return (apart + SURE * sqrt(won + lost - apart**2 / n)) / n <= MARGIN


def _more(won: int, lost: int, n: int) -> int:
    """The runs still missing until either question above is settled; 0 when none in sight."""
    for m in range(n + 1, MOST):
        w, lo = round(won * m / n), round(lost * m / n)
        if _real(w, lo) or _as_good(w, lo, m):
            return m - n
    return 0


def pairs(a: Iterable[Run], b: Iterable[Run]) -> list[tuple[Run, Run]]:
    """The runs of the same task, the first with the first, the second with the second."""
    def by_case(runs: Iterable[Run]) -> dict[str, list[Run]]:
        out: dict[str, list[Run]] = {}
        for run in runs:
            out.setdefault(str(run["case"]), []).append(run)
        return out

    left, right = by_case(a), by_case(b)
    return [p for case in sorted(left.keys() & right.keys())
            for p in zip(left[case], right[case], strict=False)]


def _less(a: float, b: float) -> int:
    """-1 when ``a`` is clearly less, 1 when ``b`` is, 0 when they are about the same."""
    return 0 if abs(a - b) <= SAME * max(a, b) else -1 if a < b else 1


def compare(a: Sequence[Run], b: Sequence[Run]) -> Answer:
    """The better of two recipes, each given by its runs."""
    both, names = pairs(a, b), (str(a[0]["arm"]), str(b[0]["arm"]))
    n = len(both)
    if not n:
        return Answer("", "they ran no task in common")
    won = sum(bool(x["right"]) and not y["right"] for x, y in both)
    lost = sum(bool(y["right"]) and not x["right"] for x, y in both)
    usd = [sum(float(p[i]["usd"]) for p in both) / n for i in (0, 1)]
    effort = [sum(p[i]["seconds"] + INTERRUPTION * p[i].get("questions", 0) for p in both) / n
              for i in (0, 1)]
    if _real(won, lost):
        i = 0 if won > lost else 1
        extra = usd[i] - usd[1 - i]
        return Answer(names[i], f"{abs(won - lost)} more of {n} tasks right, for "
                      f"${abs(extra):.2f} {'more' if extra > 0 else 'less'} a task")
    if not _as_good(won, lost, n):
        return Answer("", f"{n} tasks can't tell which gets more right ({names[0]} alone {won}, "
                      f"{names[1]} alone {lost})", _more(won, lost, n))
    for (x, y), what in ((usd, "cheaper: ${:.2f} against ${:.2f} a task"),
                         ([e / 60 for e in effort],
                          "quicker, a question counted as "
                          f"{INTERRUPTION // 60} minutes: {{:.0f}} against {{:.0f}} minutes")):
        if side := _less(x, y):
            i = 0 if side < 0 else 1
            return Answer(names[i], f"as many of {n} tasks right, and " + what.format(
                *((x, y) if i == 0 else (y, x))))
    return Answer("", f"no difference that matters in {n} tasks")


def load(folder: Path) -> list[Run]:
    """The finished runs below ``folder``, oldest first by path."""
    return [json.loads(p.read_text(encoding="utf-8")) for p in sorted(folder.rglob("run.json"))]


def report(runs: Iterable[Run]) -> list[dict[str, Any]]:
    """One row per agent model: its recipes, what each pair says, and the one proposed, which has
    to be better than every other. Without one, no change is proposed."""
    groups: dict[str, dict[str, list[Run]]] = {}
    content: dict[tuple[str, str], str] = {}
    for run in runs:
        recipe = run.get("recipe") or {}
        model = " ".join(filter(None, (str(recipe.get("agent") or "?"), recipe.get("effort"))))
        arm = str(run["arm"])
        made = str(run.get("hash") or json.dumps(recipe, sort_keys=True))
        if content.setdefault((model, arm), made) != made:
            raise ValueError(f"the recipe {arm} was changed between its runs with {model}: they "
                             "can't be counted together")
        groups.setdefault(model, {}).setdefault(arm, []).append(run)
    rows = []
    for model, arms in sorted(groups.items()):
        names = sorted(arms)
        said = [(a, b, compare(arms[a], arms[b]))
                for i, a in enumerate(names) for b in names[i + 1:]]
        best = [n for n in names if len(names) > 1 and all(
            got.better == n for a, b, got in said if n in (a, b))]
        rows.append({
            "model": model, "proposed": best[0] if best else "",
            "recipes": {n: {
                "runs": len(rs), "right": sum(bool(r["right"]) for r in rs),
                "usd": round(sum(float(r["usd"]) for r in rs) / len(rs), 2),
                "minutes": round(sum(r["seconds"] for r in rs) / len(rs) / 60),
                "questions": round(sum(r.get("questions", 0) for r in rs) / len(rs), 1)}
                for n, rs in arms.items()},
            "pairs": [{"of": [a, b], "better": got.better, "why": got.why, "more": got.more}
                      for a, b, got in said]})
    return rows


def show(rows: Iterable[Mapping[str, Any]]) -> str:
    lines = []
    for row in rows:
        lines.append(row["model"])
        lines += [f"  {n}: {r['right']} of {r['runs']} right, ${r['usd']:.2f}, {r['minutes']} min "
                  f"and {r['questions']} questions a task" for n, r in row["recipes"].items()]
        for p in row["pairs"]:
            tell = f"; about {p['more']} more runs of each would tell" if p["more"] else (
                "" if p["better"] or not p["why"].endswith(")") else
                f"; no number of runs up to {MOST} would tell")
            lines.append(f"  {' or '.join(p['of'])}: {p['better'] or 'undecided'} ({p['why']}"
                         f"{tell})")
        lines.append(f"  proposed default: {row['proposed']}; nothing changes without the owner's "
                     "yes" if row["proposed"] else "  no change proposed")
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="iaso evaluate compare", description=__doc__.split("\n")[0])
    ap.add_argument("folder", type=Path)
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    try:
        rows = report(load(args.folder))
    except (OSError, ValueError, KeyError) as exc:
        print(f"these runs can't be compared: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(rows, indent=1) if args.json else show(rows) or "no finished runs there")
    return 0

