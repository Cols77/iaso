"""A recipe: one TOML file with a loop's whole setup (INT-192, SR-713). The keys, all optional:

    agent = "claude-opus-5-6"       # the model it is made for; a loop keeps its session's own
    effort = "medium"
    levels = \"\"\"                    # as in this machine's levels file (``iaso.levels``)
    preset: landing
    merge.links: warn
    \"\"\"
    skip = ["plan", "proof"]        # the plan review, the proof before the loop is done
    iaso = true                     # false, or notes = true: an evaluation's arm, never a loop
    [models]
    reader = "claude-code:haiku"    # a part of iaso (``iaso models menu``)

What it leaves out follows the machine. The ready-made ones are the profiles of
``understand.profile``; the owner's own are the files in ``folder()``, named after the file. A line
that makes no sense refuses the whole recipe, so it relaxes nothing."""

from __future__ import annotations

import hashlib
import json
import re
import tomllib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from iaso import levels

SKIPS = {"plan": "the plan review", "proof": "the proof"}
_KEYS: dict[str, type] = {"agent": str, "effort": str, "levels": str, "skip": list,
                          "models": dict, "iaso": bool, "notes": bool}
_SAYS = {"block": "stops", "warn": "only hints", "silent": "is only counted", "off": "is off"}
_SHOWN = 3      # single checks a description names


class Unreadable(ValueError):
    """A recipe iaso cannot run, with the line or name it stumbles on."""


@dataclass(frozen=True)
class Recipe:
    name: str
    label: str      # what the owner picks it by
    does: str       # what it does, in plain words
    levels: Mapping[str, str]
    models: Mapping[str, str] = field(default_factory=dict)
    skip: tuple[str, ...] = ()
    agent: str = ""
    loop: bool = True   # false: only an evaluation can run it

    def mark(self) -> str:
        """Its whole content in one word: a pick counts for what the owner was shown."""
        return hashlib.sha256(repr(self).encode()).hexdigest()[:16]


def folder() -> Path | None:
    file = levels.machine_file()
    return file.with_name("recipes") if file else None


def ready() -> dict[str, Recipe]:
    from iaso.understand.profile import PROFILES

    return {n: Recipe(n, label, does, {"preset": n}) for n, (label, does) in PROFILES.items()}


def read(path: Path) -> Recipe:
    """The recipe in ``path``; ``Unreadable`` when any of it makes no sense."""
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, ValueError) as exc:
        raise Unreadable(f"the recipe {path.stem} can't be read: {exc}") from exc
    return parse(path.stem, text)


def parse(name: str, text: str) -> Recipe:
    def no(why: str) -> Unreadable:
        return Unreadable(f"the recipe {name} can't be used, and relaxes nothing: {why}")

    try:
        said = tomllib.loads(text)
    except ValueError as exc:
        raise no(str(exc)) from exc
    for key, value in said.items():
        if key not in _KEYS:
            raise no(f"unknown setting {key!r} (known: {', '.join(_KEYS)})")
        if not isinstance(value, _KEYS[key]):
            raise no(f"{key} has the wrong kind of value: {value!r}")
    try:
        held = levels.parse(said.get("levels", ""))
    except levels.Unreadable as exc:
        raise no(str(exc)) from exc
    for check in levels.FIXED:
        if held.get(check, levels.BLOCK) != levels.BLOCK:
            raise no(f"{check}: only this machine's own levels lower the check on entries in the "
                     "owner's name")
    for step in said.get("skip", ()):
        if step not in SKIPS:
            raise no(f"no step {step!r} can be skipped (only {', '.join(SKIPS)})")
    models = said.get("models", {})
    for part, choice in models.items():
        _known_model(part, choice, no)
    skip = tuple(s for s in SKIPS if s in said.get("skip", ()))
    agent = " ".join(filter(None, (said.get("agent", ""), said.get("effort", ""))))
    return Recipe(name, name, _does(held, models, skip, agent), held, models, skip, agent,
                  said.get("iaso", True) and not said.get("notes", False))


def text(held: Mapping[str, str], models: Mapping[str, str], skip: Sequence[str],
         agent: str = "", effort: str = "") -> str:
    """A recipe's file. JSON's strings and lists are TOML's too."""
    rows = [f"{k} = {json.dumps(v)}" for k, v in (("agent", agent), ("effort", effort)) if v]
    if held:
        rows += ['levels = """', *(f"{k}: {v}" for k, v in held.items()), '"""']
    if skip:
        rows.append(f"skip = {json.dumps(list(skip))}")
    if models:
        rows += ["[models]", *(f"{part} = {json.dumps(m)}" for part, m in models.items())]
    return "\n".join(rows) + "\n"


def save(name: str, content: str, replace: bool = False) -> Recipe:
    """Keep ``content`` as the owner's recipe ``name``, once it reads as one. ``FileExistsError``
    when there is one of that name and they did not say to replace it."""
    name, here = " ".join(name.split()), folder()
    if not re.fullmatch(r"\w[\w -]{0,39}", name):
        raise ValueError("a recipe's name is 1 to 40 letters, digits, spaces, - or _")
    if name.casefold() in {t.casefold() for r in ready().values() for t in (r.name, r.label)}:
        raise ValueError(f"{name} is the name of a ready-made recipe: choose another")
    if here is None:
        raise ValueError("no home folder to keep recipes in")
    recipe = parse(name, content)
    here.mkdir(parents=True, exist_ok=True)
    held = next((p for p in here.glob("*.toml") if p.stem.casefold() == name.casefold()), None)
    if held and not replace:
        raise FileExistsError(f"there is already a recipe {held.stem}")
    path = held or here / f"{name}.toml"
    tmp = path.with_suffix(".tmp")
    tmp.write_text(content, encoding="utf-8", newline="\n")
    tmp.replace(path)
    return recipe


def _known_model(part: str, choice: Any, no: Any) -> None:
    from iaso.understand.dispatch import catalogue

    if part not in catalogue.PARTS:
        raise no(f"iaso has no part {part!r} ({', '.join(catalogue.PARTS)})")
    what = catalogue.PARTS[part]
    names = [f"{provider}:{m['model']}" for provider, it in catalogue.CATALOGUE.items()
             if provider in what.get("only", (provider,))
             for m in it["models"] if what["job"] in m.get("jobs", it["jobs"])]
    if choice not in names:
        raise no(f"{choice!r} cannot run {part} ({', '.join(names)})")


def _does(held: Mapping[str, str], models: Mapping[str, str], skip: tuple[str, ...],
          agent: str) -> str:
    """What the owner reads before they pick it: worked out from the file, never its own claim."""
    from iaso.understand.profile import PROFILES

    preset = held.get("preset", "")
    base = PROFILES[preset][0] if preset in PROFILES else (
        "Every check is off" if preset else "This machine's own levels")
    own = [f"{'every check' if name == '*' else name} {_SAYS[at]}" for name, at in held.items()
           if name not in levels.SETTINGS]
    more = [f"and {len(own) - _SHOWN} more"] if len(own) > _SHOWN else []
    rows = ["Your recipe. " + base + (
        ", but " + ", ".join([*own[:_SHOWN], *more]) if own else "")]
    if skip:
        rows.append("Skips " + " and ".join(SKIPS[s] for s in skip))
    if models:
        rows.append("Models: " + ", ".join(f"{p} on {m}" for p, m in models.items()))
    if agent:
        rows.append(f"Made for {agent}")
    return ". ".join(rows) + "."


def owners() -> tuple[list[Recipe], list[str]]:
    """The owner's own recipes a loop can run, the last saved first, and what is wrong with the
    ones it can't."""
    here, good, bad = folder(), [], []
    try:
        paths = sorted(here.glob("*.toml"), key=lambda p: -p.stat().st_mtime) if here else []
    except OSError:
        paths = []
    taken = {t.casefold() for r in ready().values() for t in (r.name, r.label)}
    for path in paths:
        if path.stem.casefold() in taken:
            bad.append(f"the recipe {path.stem} has the name of a ready-made one: rename it")
            continue
        try:
            recipe = read(path)
        except Unreadable as exc:
            bad.append(str(exc))
            continue
        if recipe.loop:
            good.append(recipe)
    return good, bad


def find(said: str) -> Recipe | None:
    """The recipe the owner or the agent names, by its name or label; None when there is none.
    ``Unreadable`` when it is there and can't be used."""
    key = " ".join(said.split()).casefold()
    good, _bad = owners()
    for recipe in (*ready().values(), *good):
        if key in (recipe.name.casefold(), recipe.label.casefold()):
            return recipe
    here = folder()
    path = next((p for p in here.glob("*.toml") if p.stem.casefold() == key), None) \
        if here and key else None
    if path is None:
        return None
    read(path)      # says why, when it is the file's fault
    raise Unreadable(f"the recipe {path.stem} runs without iaso or with a notes file: only the "
                     "benchmark's own runner can use it")
