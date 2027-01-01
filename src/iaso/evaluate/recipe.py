"""An evaluation of recipes (INT-192, SR-713, SR-717): ``iaso evaluate <task> --recipe NAME``.

Each recipe runs the task in a real intent loop: the first request opens it and the stand-in owner
picks the recipe at the loop's opening question, as the owner does. So a loop and an evaluation
take the same file by the same way, and nothing else can set a run's checks. A run whose loop did
not take the recipe is no run of it: it is said and not counted. A run kept is
``<runs>/<recipe>/kept/<run>/run.json``, which ``iaso evaluate compare`` reads."""

from __future__ import annotations

import json
import re
import tomllib
from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any

from iaso import recipes
from iaso.evaluate import compare
from iaso.paths import state_dir

LEAD = "/iaso intent "
# dollars a request, before any run with a model says it: one small request measured on Haiku
# ($0.03 and $0.06, 2026-12-31), the others by their price a token beside Haiku's
GUESS = {"haiku": 0.05, "sonnet": 1.0, "opus": 2.0, "fable": 4.0}


def named(name: str) -> recipes.Recipe:
    """The recipe called ``name``; ``ValueError`` when there is none a loop can run."""
    if (got := recipes.find(name)) is None:
        ours = [r.name for r in (*recipes.owners()[0], *recipes.ready().values())]
        raise ValueError(f"there is no recipe {name!r} ({', '.join(ours)})")
    return got


def task(what: Any, recipe: recipes.Recipe) -> Any:
    """``what`` as a loop whose owner wants ``recipe``."""
    first, *rest = what.requests
    first = first if first.startswith(LEAD) else LEAD + first
    return replace(what, requests=[first, *rest], owner_brief=(
        f"{what.owner_brief}\n\nWhen you are asked how strictly iaso checks this loop, your answer "
        f"is exactly: {recipe.label}. Pick the option with that label, whatever is recommended; "
        "when no option has it, answer with those words alone.").strip())


def agent(chosen: Sequence[recipes.Recipe], said: str | None, default: str | None) -> str | None:
    """The one agent model all of ``chosen`` run with: the one named, else the one they are made
    for, else ``default``. ``ValueError`` when they are made for different ones."""
    made = sorted({r.agent.split()[0] for r in chosen if r.agent})
    if not said and len(made) > 1:
        raise ValueError(f"these recipes are made for different agent models ({', '.join(made)}), "
                         "and recipes are compared on one: name it with --model")
    return said or (made[0] if made else default)


def setup(run_dir: Path, recipe: recipes.Recipe) -> dict[str, Any] | None:
    """What the run's loop was set to, from the owner's logged answer (the loop's own state goes
    when it is done); None when it never took the recipe."""
    held = None
    for path in sorted((state_dir(run_dir) / "log").rglob("*.json")):
        try:
            said = _picked(json.loads(path.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            continue
        held = said or held
    if held is None or held.get("name") != recipe.name:
        return None
    return {"levels": {k: v for k, v in held["levels"].items() if k != "recipe"},
            "models": held.get("models") or {}, "skip": held.get("skip") or []}


def _picked(entry: Any) -> dict[str, Any] | None:
    """The pick a log entry holds, whether it is the entry's own field or its payload's."""
    if not isinstance(entry, dict):
        return None
    got = entry.get("profile") or _picked(entry.get("payload"))
    return got if isinstance(got, dict) and "levels" in got else None


def _content(recipe: recipes.Recipe) -> dict[str, Any]:
    here = recipes.folder()
    path = here / f"{recipe.name}.toml" if here else None
    if recipe.name in recipes.ready() or path is None:
        return {"levels": f"preset: {recipe.name}"}
    return tomllib.loads(path.read_text(encoding="utf-8"))


def keep(done: Any, name: str, recipe: recipes.Recipe, model: str) -> dict[str, Any] | None:
    """The run as the comparison reads it, saved outside the folders a later run replaces."""
    held = setup(done.run_dir, recipe)
    if held is None:
        print(f"not counted: the run's loop never took the recipe {recipe.name} "
              f"(its transcript is in {done.run_dir})")
        return None
    score = done.score
    row = {"case": name, "arm": recipe.name, "hash": recipe.mark(),
           "recipe": {**_content(recipe), "agent": model}, "setup": held,
           "right": 0 < score["checks_total"] == score["checks_passed"],
           "usd": score["usd"], "seconds": score["seconds"],
           "questions": score["questions_asked"]}
    into = done.run_dir.parent / "kept" / done.run_dir.name
    into.mkdir(parents=True)
    (into / "run.json").write_text(json.dumps(row, indent=1), encoding="utf-8")
    levels = ", ".join(f"{k} {v}" for k, v in held["levels"].items())
    models = ", ".join(f"{k} on {v}" for k, v in held["models"].items())
    print(f"{recipe.name} ran with: levels {levels or 'of this machine'}; models "
          f"{models or 'of this machine'}; skipped {', '.join(held['skip']) or 'nothing'}")
    return row


def price(model: str, runs: int, folder: Path, requests: int = 1) -> str:
    """What ``runs`` runs are expected to cost, in words; "" when the model is free."""
    if model.endswith(":free"):
        return ""
    seen = [float(r["usd"]) for r in compare.load(folder) if r["recipe"].get("agent") == model]
    if not seen:
        guess = next((usd for name, usd in GUESS.items() if name in model), None)
        return f"{runs} runs with {model}, " + (
            f"about ${guess * requests * runs:.2f} in all (a rough guess, no run with it is kept)"
            if guess else "a model iaso knows no price of and has kept no run with")
    each = sum(seen) / len(seen)
    return (f"{runs} runs with {model}, about ${each * runs:.2f} in all "
            f"(${each:.2f} each in {len(seen)} earlier)")


def runs_folder(root: Path) -> Path:
    return state_dir(root) / "eval" / "recipes"


def waits(model: str, runs: int, folder: Path, requests: int, agreed: bool) -> bool:
    """Say the expected price of a paid evaluation nobody agreed to yet: it does not run."""
    cost = "" if agreed else price(model, runs, folder, requests)
    if cost:
        print(f"nothing ran: {cost}. Ask the owner; on their yes, run it again with "
              "--price-agreed")
    return bool(cost)


def run(root: Path, what: Any, chosen: Sequence[recipes.Recipe], *, times: int = 1,
        agreed: bool = False, runs_dir: Path | None = None, model: str, **kw: Any) -> int:
    """Run ``what`` ``times`` times with each recipe, then say which is better. A paid model waits
    for the owner's yes to the price."""
    from iaso.evaluate import run as runmod

    folder = runs_dir or runs_folder(root)
    if waits(model, times * len(chosen), folder, len(what.requests), agreed):
        return 3
    kept = []
    for _ in range(times):
        for recipe in chosen:
            done = runmod.run_task(
                root, task(what, recipe), model=model, **kw,
                runs_dir=folder / re.sub(r"[^\w.-]", "-", recipe.name))
            kept.append(keep(done, what.name, recipe, model))
    print(compare.show(compare.report(
        r for r in compare.load(folder) if r["recipe"].get("agent") == model
        and r["hash"] in {c.mark() for c in chosen})) or "no finished runs there")
    return 0 if all(kept) else 1
