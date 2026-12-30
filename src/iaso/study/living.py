"""One design study per loop (SR-632): a draft that grows from the sketch to the plan's design,
then the one final design the project keeps.

The draft has one fixed name, so the browser opens on it once and every reader of the studies
folder shows it; git ignores it through the clone's own exclude file, so no draft is stored."""

from __future__ import annotations

import hashlib
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

from iaso import study
from iaso.paths import state_dir

STAGES = {"sketch": "Sketch", "plan": "Planned design", "delivery": "Delivered design"}
CHANGED = "What changed since the last stage"
_STEP = {"sketch": "clarify", "plan": "plan", "delivery": "build"}
_LOCAL = ("session", "worktree")     # where the loop runs: never in the tracked design


def draft(loop: str) -> str:
    return f"draft-{loop}"


def final(loop: str) -> str:
    return f"design-{loop}"


def now(root: Path, slug: str) -> str:
    """The name a page goes by today: a page open on a finished loop's draft follows it to the
    final design."""
    name = "design-" + slug.removeprefix("draft-")
    gone = slug.startswith("draft-") and not (study.folder(root) / f"{slug}.md").is_file()
    return name if gone and _held(root, name) else slug


def _held(root: Path, slug: str) -> dict[str, Any]:
    try:
        return study.get(root, slug)
    except LookupError:
        return {}


def _hide_drafts(root: Path) -> None:
    probe = f"{state_dir(root).name}/studies/draft-x.md"
    if subprocess.run(["git", "check-ignore", "-q", probe], cwd=root).returncode != 1:
        return      # ignored already, or no git repository here
    named = subprocess.run(["git", "rev-parse", "--git-path", "info/exclude"], cwd=root,
                           capture_output=True, text=True, check=True).stdout.strip()
    exclude = root / named      # an absolute path stays as it is
    exclude.parent.mkdir(parents=True, exist_ok=True)
    before = exclude.read_text(encoding="utf-8") if exclude.is_file() else ""
    with exclude.open("a", encoding="utf-8") as handle:
        handle.write(("" if before.endswith("\n") or not before else "\n")
                     + f"/{state_dir(root).name}/studies/draft-*\n")


def require_change(root: Path, loop: str, stage: str, body: str) -> None:
    """A later stage says what changed since the one the owner last saw (SR-632 EX-3)."""
    before = _held(root, draft(loop)).get("stage")
    if before and before != stage and not re.search(rf"^## {CHANGED}\s*$", body, re.M):
        from iaso import levels

        if said := levels.stop("gate.form", f"the design needs a section '## {CHANGED}': the owner "
                               f"last saw the {STAGES[before].lower()}", root):
            raise ValueError(said)


def parts(body: str) -> list[str]:
    """What the owner can comment on: each section, and each diagram in it (DEC-987)."""
    out: list[str] = []
    title, drawn = "", 0
    for m in re.finditer(r"^## (.+?)\s*$|^```(\w*).*?^```", body, re.M | re.S):
        if m.group(1):
            title, drawn = m.group(1), 0
            out.append(title)
        elif m.group(2) == "mermaid" and title:
            drawn += 1
            out.append(f"Diagram {drawn} in {title}")
    return out


def publish(root: Path, *, loop: str, stage: str, title: str, body: str,
            records: list[dict[str, str]], presentation: dict[str, Any] | None = None,
            **where: str) -> str:
    """Write the loop's draft at ``stage``. The same text at the same stage changes nothing;
    anything else is new to the owner again, which the room and the band show."""
    from iaso.study import video

    require_change(root, loop, stage, body)
    slug = draft(loop)
    held = _held(root, slug) or _held(root, final(loop))     # planned again after delivery
    version = hashlib.sha256(f"{stage}\n{body.strip()}\n{(presentation or {}).get('revision')}"
                             .encode()).hexdigest()[:16]
    if held.get("version") == version:
        return slug
    clips = video.clips_in(body)
    fields = {**study._fields(held), "slug": slug, "title": f"{STAGES[stage]}: {title}",
              "topic": title, "loop": loop, "step": _STEP[stage], "stage": stage,
              "version": version, "design_preview": "yes", **where,
              "depth": "video" if clips else "diagrams" if "```mermaid" in body else "md",
              "clips": {c: s for c, s in (held.get("clips") or {}).items() if c in clips}}
    fields.pop("presentation", None)
    if presentation:
        fields["presentation"] = presentation
    _hide_drafts(root)
    study._publish(root, fields, body, records)
    return slug


def keep_answer(root: Path, loop: str, answer: dict[str, Any]) -> None:
    """The owner's answer to one sketch, kept on the design page and in the final design
    (SR-631 EX-8); a later answer to the same sketch replaces it."""
    held = _held(root, draft(loop))
    kept = [a for a in held.get("answers") or [] if a["sketch"] != answer["sketch"]]
    if not held or [*kept, answer] == held.get("answers"):
        return
    fields = {**study._fields(held), "status": held["status"], "answers": [*kept, answer]}
    study._write(study.folder(root) / f"{held['slug']}.md", study._front(fields) + held["body"])


def carry(old: Path, new: Path, loop: str) -> None:
    """The draft goes on in the checkout that takes the loop over; a page open on the old copy
    stays readable."""
    source, target = study.folder(old), study.folder(new)
    found = list(source.glob(f"{draft(loop)}.*"))
    if found:
        _hide_drafts(new)
        target.mkdir(parents=True, exist_ok=True)
    for path in found:
        shutil.copy2(path, target / path.name)


def finish(root: Path, loop: str) -> str:
    """The final design, the only one the project keeps (SR-632 EX-5): the draft's text, answers
    and clips under a tracked name. Its walkthroughs follow, and the draft goes."""
    slug, name = draft(loop), final(loop)
    held = _held(root, slug)
    if not held:
        study.get(root, name)       # finished already, or LookupError: no design was drawn
        return name
    fields = {k: v for k, v in study._fields(held).items() if k not in _LOCAL}
    fields.update(stage="delivery", step=_STEP["delivery"], version=f"{held['version']}-final",
                  title=f"{STAGES['delivery']}: {held['topic']}")
    folder = study.folder(root)
    for path in folder.glob(f"{slug}.*"):
        if path.suffix != ".md":
            path.replace(folder / (name + path.name.removeprefix(slug)))
    for other in study.studies(root):
        if other.get("preview_of") == slug:
            study._write(folder / f"{other['slug']}.md", study._front(
                {**study._fields(other), "preview_of": name, "status": other["status"]})
                + other["body"])
    study._write(folder / f"{name}.md", study._front({**fields, "status": "new"}) + held["body"])
    (folder / f"{slug}.md").unlink()
    return name
