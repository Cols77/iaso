"""Evidence for a reviewed design, read from its owning checkout."""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
from pathlib import Path
from typing import Any

from iaso import study
from iaso.study import brief_check
from iaso.understand import files


def digest(value: Any) -> str:
    encoded = json.dumps(value, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def git(root: Path, *args: str) -> str:
    from iaso import gitrun

    try:
        run = gitrun.run(["git", *args], cwd=root, capture_output=True, text=True,
                         encoding="utf-8", errors="replace", timeout=5)
    except (OSError, subprocess.SubprocessError):
        return ""
    return run.stdout.strip() if run.returncode == 0 else ""


def commit(root: Path, ref: str) -> str:
    return git(root, "rev-parse", "--verify", "--end-of-options", f"{ref}^{{commit}}")


def text(path: Path) -> str:
    try:
        value = path.read_text(encoding="utf-8").strip()
    except (OSError, UnicodeError) as exc:
        raise ValueError(f"could not read {path}: {exc}") from exc
    if not value:
        raise ValueError(f"{path} is empty")
    return value


def blob(root: Path, ref: str, name: str) -> str:
    path = Path(name)
    if not name or path.is_absolute() or ".." in path.parts or path.as_posix() != name:
        return ""
    return git(root, "rev-parse", "--verify", "--end-of-options", f"{ref}:{name}")


def records(core: Any, intent: str) -> list[dict[str, str]]:
    from iaso.understand.cmd_intent import requirements_of

    index = core.index()
    required = [intent, *requirements_of(core, intent)]
    decisions = sorted(record.id for record in index.values() if record.kind == "decision"
                       and any(link.target.record in required for link in record.links))
    return [{"id": rid, "title": index[rid].title, "hash": index[rid].hash}
            for rid in [*required, *decisions]]


def identity(root: Path, path: Path, loop: dict[str, Any]) -> str:
    """The name of the loop's one design page, kept when another checkout takes the loop over."""
    return str(loop.get("preview_loop") or digest([
        root.resolve().as_posix(), path.parent.parent.name, loop["digest"],
        loop["opened_at"]])[:24])


def candidate(core: Any, path: Path, loop: dict[str, Any], args: Any) -> dict[str, Any]:
    from iaso.study import living

    root = Path(core.root).resolve()
    body = text(args.preview_file)
    brief_check.check(root, body)
    baseline = loop.get("baseline") or ""
    if args.baseline:
        historical = commit(root, args.baseline)
        if not historical or historical != args.baseline:
            raise ValueError("--baseline requires the full commit ID of the historical checkout")
        if baseline and baseline != historical:
            raise ValueError("the loop already has a different pinned baseline")
        baseline = historical
    if baseline and not commit(root, baseline):
        raise ValueError(f"the baseline commit {baseline} is unavailable")
    sources = []
    for name in dict.fromkeys(args.baseline_source):
        object_id = blob(root, baseline, name) if baseline else ""
        if not object_id:
            snapshot = baseline or "an unknown baseline"
            raise ValueError(f"no baseline evidence at {name} in {snapshot}")
        sources.append({"path": name, "object": object_id})
    ident = identity(root, path, loop)
    living.require_change(root, ident, "plan", body)
    data = {"loop": ident, "message": loop["digest"], "worktree": root.as_posix(),
            "intent": args.intent, "baseline": baseline, "sources": sources,
            "plan": text(args.plan_file), "records": records(core, args.intent), "body": body}
    inputs = digest(data)
    previous = loop.get("presentation") or {}
    predecessor = previous.get("slug", "")
    earlier = [*previous.get("earlier", ()), *filter(None, [previous.get("revision")])]
    if inputs == previous.get("inputs"):
        predecessor = previous.get("previous", "")
        earlier = previous.get("earlier", [])
    return {**data, "inputs": inputs, "previous": predecessor, "earlier": earlier,
            "revision": digest([inputs, predecessor])}


def publish(root: Path, data: dict[str, Any], title: str) -> dict[str, str]:
    # SR-632: the loop's one draft becomes the plan stage. The worktree stays in the loop state.
    from iaso.study import living

    keys = ("intent", "baseline", "sources", "plan", "previous", "revision", "earlier")
    fields = {key: data[key] for key in keys}
    # one page under two names, before and after delivery: it supersedes nothing
    if fields["previous"] in (living.draft(data["loop"]), living.final(data["loop"])):
        fields["previous"] = ""
    slug = living.publish(root, loop=data["loop"], stage="plan", title=title, body=data["body"],
                          records=data["records"], presentation=fields)
    binding = {key: data[key] for key in ("inputs", "previous", "revision", "earlier", "worktree")}
    return {**binding, "slug": slug}


def delivery_path(root: Path, slug: str) -> Path:
    return study.folder(root) / f"{slug}.delivery.json"


def committed(root: Path, paths: list[str]) -> tuple[str, dict[str, str]]:
    ref = commit(root, "HEAD")
    objects = {name: blob(root, ref, name) for name in paths}
    if not ref or not objects or not all(objects.values()):
        raise ValueError("commit the implementation before recording delivery and its evidence")
    return ref, objects


def save_delivery(core: Any, held: dict[str, Any], body: str, paths: list[str]) -> None:
    root = Path(core.root)
    ref, objects = committed(root, paths)
    data = {"revision": held["revision"], "commit": ref, "body": body, "paths": objects}
    files.write_json_atomic(delivery_path(root, held["slug"]), data)


def _evidence_exists(root: Path, ref: str, evidence: dict[str, Any]) -> bool:
    where = evidence.get("where")
    if not isinstance(where, str) or not where or Path(where).is_absolute():
        return False
    path = root / where
    return bool(blob(root, ref, where)) if ref else (
        path.resolve().is_relative_to(root.resolve()) and path.is_file())


def current(root: Path, found: dict[str, Any]) -> bool:
    """Superseded presentations remain readable, including their own media."""
    from iaso.awareness import gitfiles

    slug = found.get("preview_of") or found["slug"]
    if not study._SLUG.fullmatch(slug):
        return False
    if pinned := found.get("preview_revision"):     # a walkthrough of an earlier plan revision
        try:
            if (study.get(root, slug).get("presentation") or {}).get("revision") != pinned:
                return False
        except LookupError:
            return False
    family = slug.rsplit("-", 1)[0]
    revision = (found.get("presentation") or {}).get("revision")
    checkouts = dict.fromkeys([root, *(w.path for w in gitfiles.worktrees(root))])
    for checkout in checkouts:
        # SR-632: one name per loop; a draft left in the checkout the loop moved from is older
        # than one that lists its revision
        same = study.folder(checkout) / f"{slug}.md"
        shown = ((study._parse(same) or {}).get("presentation") or {}) if same.is_file() else {}
        if revision and revision in shown.get("earlier", ()):
            return False
        for source in study.folder(checkout).glob(f"{family}-*.md"):
            other = study._parse(source)
            fields = (other or {}).get("presentation")
            if isinstance(fields, dict) and fields.get("previous") == slug:
                return False
    return True


def view(core: Any, found: dict[str, Any]) -> str:
    """Reconcile on read so evidence-only changes and ordinary Git landings appear once."""
    root = Path(core.root)
    reviewed = found["presentation"]
    pinned = found.get("records") or []
    index = core.index()
    changed = [r["title"] for r in pinned if (record := index.get(r["id"])) is None
               or record.hash != r["hash"]]
    if not current(root, found):
        status = ["A newer review supersedes this presentation. The comparison is historical."]
    elif changed:
        status = ["Review evidence changed. Current delivery claims are withheld for "
                  + ", ".join(changed) + "."]
    else:
        status = _delivery(core, found, [index[r["id"]] for r in pinned])

    snapshot = reviewed["baseline"]
    provenance = [f"Plan revision `{reviewed['revision'][:12]}`.",
                  f"Baseline commit `{snapshot}`." if snapshot else
                  "The loop has no established baseline commit. "
                  "Old behaviour needs independent evidence."]
    provenance.extend(f"- Baseline source `{s['path']}` at that commit."
                      for s in reviewed["sources"])
    return "\n".join(["## Current status", "", *status, "", "## As reviewed", "",
                      found["body"].strip(), "", "### Review sources", "", *provenance])


def _delivery(core: Any, found: dict[str, Any], pinned: list[Any]) -> list[str]:
    from iaso.awareness.publish import default_branch

    root = Path(core.root)
    path = delivery_path(root, found["slug"])
    delivered = files.read_json(path)
    if not isinstance(delivered, dict) or (
            delivered.get("revision") != found["presentation"]["revision"]):
        return ["Reviewed proposal. Delivery for this revision has yet to be recorded."]

    ref = delivered.get("commit")
    paths = delivered.get("paths")
    if (not isinstance(ref, str) or not re.fullmatch(r"[0-9a-f]{40,64}", ref)
            or not isinstance(paths, dict) or not paths
            or not isinstance(delivered.get("body"), str)):
        return ["The delivery record is incomplete. Delivery is unverified."]

    base = commit(root, f"refs/heads/{default_branch(core)}")
    relative = path.relative_to(root).as_posix()
    # The matching delivery record also identifies a squash or rebase landing.
    matched = base and git_clean(root, relative, base)
    landed = bool(matched or (base and git(root, "merge-base", base, ref) == ref))
    current_ref = base if landed else commit(root, "HEAD")
    changed = [name for name, oid in paths.items()
               if blob(root, current_ref, name) != oid or not landed and not git_clean(root, name)]
    if changed:
        names = ", ".join(f"`{name}`" for name in changed)
        return [f"Delivery evidence changed. Verify {names} before relying on the comparison."]

    if landed:
        landing = git(root, "log", "-1", "--first-parent", "--format=%H", base, "--", relative)
        state = f"Landed at `{(landing or base)[:12]}`."
    else:
        state = f"Implementation recorded on the branch at `{ref[:12]}`."
    return [state, "", delivered["body"], "", *_proof_status(core, base if landed else "", pinned)]


def _proof_status(core: Any, ref: str, pinned: list[Any]) -> list[str]:
    from iaso.capture import proof

    root = Path(core.root)
    lines = []
    for record in pinned:
        if record.kind != "requirement":
            continue
        evidence = proof.evidence_of(record) or {}
        current_record = not ref or git_clean(root, record.path, ref)
        if evidence.get("guided"):
            if not current_record or proof.guided_question(record, root) is None:
                state = "The guided check changed or is unavailable."
            elif proof.seen_by_owner(core, record):
                state = f"The owner confirmed the guided check (`{evidence['where']}`)."
            else:
                state = f"Guided check waiting for the owner (`{evidence['where']}`)."
        elif evidence.get("passed") is True:
            if current_record and _evidence_exists(root, ref, evidence):
                summary = evidence.get("summary") or "Proof recorded"
                state = f"{summary} (`{evidence['where']}`)"
            else:
                state = "Proof evidence changed or is unavailable for this checkout."
        elif evidence:
            state = "The latest proof did not pass."
        elif proof.post_merge(record):
            state = "Post-merge proof pending."
        else:
            state = "Proof pending."
        lines.append(f"- **{record.title}** — {state}")
    return lines


def git_clean(root: Path, name: str, ref: str = "HEAD") -> bool:
    """The on-disk evidence still matches the pinned Git version."""
    expected = blob(root, ref, name)
    return bool(expected and git(root, "hash-object", "--", name) == expected)
