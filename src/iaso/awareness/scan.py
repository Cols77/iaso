"""Reading what the other worktrees and branches are changing, read-only (sp6 9.3, SR-078,
SR-079).

``overlaps(core, mine)`` lists, for each record of ``mine``, the other places changing it:

- every other worktree, found from git's files (no git process): its
  ``.iaso/cache/changing.json``, ignored when older than ``awareness.max_age_days``; its
  paths are mapped with this reader's own index too, so a stale ``records`` map does not hide
  a changed end; once the default branch holds that worktree's HEAD (``publish.landed``:
  learned at the session start, one git call per pair of commits, cached) only its pending
  edits count; a worktree whose HEAD or branch moved since it published (a commit no
  session saw) counts for nothing once the default branch holds its HEAD
  (``publish.moved_since``, ``publish.contains``), however idle it stays, and otherwise
  only for the listed files that still differ from the merge base of its HEAD and the
  default branch (``publish.still_differs``);
- branches without a worktree, from ``.iaso/cache/awareness-branches.json``; with
  ``scan_branches`` (the session start only) the branches whose tip moved are rescanned first,
  newest first, one ``git diff`` each, at most ``awareness.branch_max`` and
  ``awareness.branch_scan_ms``; an unmoved tip runs no git;
- intent in flight other branches claimed in ``refs/iaso/claims`` (R17), read from git's
  files and this worktree's cache.

Nothing is written outside this worktree's ``.iaso/cache/``; no lock is taken anywhere; no
git command runs in another worktree's directory, but for ``status_scan``'s read. A
``deadline`` (``expired()``) that runs out stops the read: what was found is returned and
"iaso: awareness skipped (budget)" goes to the error log, never to the owner.
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import time
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

from iaso.awareness import gitfiles
from iaso.awareness.publish import (
    CHANGING,
    _git,
    contains,
    default_branch,
    landed,
    merged_tips,
    moved_since,
    read_changing,
    remember,
    still_differs,
    tip,
)
from iaso.contracts import Overlap
from iaso.paths import state_dir

BRANCH_CACHE = "awareness-branches.json"
SKIPPED = "iaso: awareness skipped (budget)"
GIT_TIMEOUT_S = 1.0
_RECORD_DIRS = {"intents": "INT", "requirements": "SR", "decisions": "DEC",
                "features": "FEAT", "ncs": "NC"}


def _expired(deadline: Any) -> bool:
    try:
        return bool(deadline is not None and deadline.expired())
    except Exception:  # noqa: BLE001 - a deadline that cannot answer never stops the read
        return False


def skipped(root: Path, where: str) -> None:
    """The budget ran out: one line in the error log, nothing for the owner."""
    try:
        from iaso.hosts.claude_code.hookio import log_error

        log_error(Path(root), "awareness", f"{SKIPPED}: {where}")
    except Exception:  # noqa: BLE001 - logging never fails a hook
        pass


def _config(core: Any) -> Any:
    from iaso.config import AwarenessConfig

    return getattr(core.config, "awareness", None) or AwarenessConfig()


def _raw_hash(path: Path) -> str | None:
    try:
        return "raw:" + hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return None


def _from_worktree(core: Any, wt: gitfiles.Worktree, mine: set[str], max_age_s: float,
                   now: float, default_tip: str | None = None, *,
                   allow_git: bool = False) -> list[Overlap]:
    path = state_dir(wt.path) / "cache" / CHANGING
    try:
        mtime = path.stat().st_mtime
    except OSError:
        return []
    if now - mtime > max_age_s:
        return []  # a worktree nobody has worked in for a week is not "changing" anything
    data = read_changing(path)
    if data is None:
        return []
    moved = moved_since(data, wt.branch, wt.head)
    if moved:
        # the worktree committed (or switched branches) since its last session published:
        # its list, pending edits included, is older than its HEAD. Once the default
        # branch holds that HEAD (or the worktree left the branch it described), nothing it
        # listed is in flight (R17: a merged branch claims nothing); otherwise the branch
        # is still unmerged and its list stays a fair signal
        if data.get("branch") != wt.branch or contains(Path(core.root), wt.head, default_tip,
                                                         allow_git=True):
            return []
    raw_records = data.get("records")
    records: Mapping[str, Any] = raw_records if isinstance(raw_records, Mapping) else {}
    paths = [str(p) for p in data.get("paths") or [] if isinstance(p, str)]
    kept = None
    if moved:
        # unmerged, but the default branch may have taken part of it since the list was
        # published (a merge, then one more commit): what it already holds is not in flight
        listed = sorted({str(p) for key in ("paths", "pending") for p in data.get(key) or []
                         if isinstance(p, str)})
        kept = still_differs(Path(core.root), wt.path, wt.head, default_tip, listed)
    if kept is not None:
        taken = [p for p in listed if p not in kept]
        gone = ({i for ids in core.records_for_paths(taken).values() for i in ids}
                if taken else set())
        if kept:
            gone -= {i for ids in core.records_for_paths(sorted(kept)).values() for i in ids}
        paths = [p for p in paths if p in kept]
        records = {k: v for k, v in records.items() if k not in gone}
    elif landed(Path(core.root), data, default_tip, allow_git=allow_git):
        # the default branch took this branch whole since it published: only its edits
        # since its last commit are still in flight (R17), never what it committed
        paths = [str(p) for p in data.get("pending") or [] if isinstance(p, str)]
        still = ({i for ids in core.records_for_paths(paths).values() for i in ids}
                 if paths else set())
        records = {k: v for k, v in records.items() if k in still}
    found: dict[str, dict[str, str]] = {}
    for record_id, item in records.items():
        if record_id in mine and isinstance(item, Mapping):
            found[record_id] = {k: str(item.get(k) or "") for k in ("title", "hash", "how")}
    index = core.index()
    if paths and not mine <= set(found):
        for rel, ids in core.records_for_paths(paths).items():
            for record_id in ids:
                if record_id in mine and record_id not in found and record_id in index:
                    record = index[record_id]
                    how = "edited" if record.path == rel else "ends"
                    found[record_id] = {"title": record.title, "hash": "", "how": how}
    out: list[Overlap] = []
    branch = wt.branch or (f"detached {wt.head[:7]}" if wt.head else wt.path.name)
    for record_id, item in sorted(found.items()):
        other = item["hash"]
        record = index.get(record_id)
        how = item["how"]
        if record is not None:  # the other side edited its file since it published
            file = wt.path / record.path
            try:
                newer = file.stat().st_mtime > mtime
            except OSError:
                newer = False
            if newer or not other:
                other = _raw_hash(file) or other or str(data.get("at") or "")
            if how == "ends" and (newer or record.path in paths):
                how = "edited"   # its list, not refreshed yet, still says only linked code
        out.append(Overlap(record=record_id, title=item["title"] or getattr(record, "title", ""),
                           branch=branch, worktree=wt.path.as_posix(), how=how,
                           other_hash=other, at=str(data.get("at") or "")))
    return out


def learn_landed(core: Any, *, deadline: Any = None) -> None:
    """The session start: learn (``publish.landed``, one git call per new pair of commits,
    cached) which other worktrees' published branches the default branch has taken whole
    since, so every later hook read drops what they committed."""
    root = Path(core.root)
    default_tip = tip(root, default_branch(core))
    if default_tip is None:
        return
    for wt in gitfiles.worktrees(root):
        if gitfiles.same_path(wt.path, root):
            continue
        if _expired(deadline):
            skipped(root, "merged worktrees")
            return
        data = read_changing(state_dir(wt.path) / "cache" / CHANGING)
        if data is not None:
            landed(root, data, default_tip, allow_git=True)
            if moved_since(data, wt.branch, wt.head):
                contains(root, wt.head, default_tip, allow_git=True)


# ------------------------------------------------------------------ branches without a worktree


def branch_cache_path(root: Path) -> Path:
    return state_dir(Path(root)) / "cache" / BRANCH_CACHE


def read_branch_cache(root: Path) -> dict[str, Any]:
    try:
        data = json.loads(branch_cache_path(root).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"branches": {}}
    if not isinstance(data, dict) or not isinstance(data.get("branches"), dict):
        return {"branches": {}}
    return data


def _write_branch_cache(root: Path, data: Mapping[str, Any]) -> None:
    path = branch_cache_path(root)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
        tmp.write_text(json.dumps(data, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
        os.replace(tmp, path)
    except OSError:
        pass


DROPPED = "iaso-dropped-branches.json"  # in the common git directory: every worktree's


def dropped_branches(root: Path) -> dict[str, str]:
    """``{branch: tip}`` of the branches the owner dropped (``iaso inflight drop``): settled,
    kept branches that the branch scan leaves out for as long as their tip stays there."""
    common = gitfiles.common_dir(Path(root))
    if common is None:
        return {}
    try:
        data = json.loads((common / DROPPED).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {str(b): str(t) for b, t in data.items()}


def drop_branch(root: Path, branch: str) -> bool:
    """Record that the owner dropped the local branch ``branch`` at its present tip. False
    when no such local branch exists. A branch that moves on is in flight again."""
    common = gitfiles.common_dir(Path(root))
    if common is None:
        return False
    tips = gitfiles.branch_tips(common)
    if branch not in tips:
        return False
    data = {b: t for b, t in dropped_branches(root).items() if tips.get(b) == t}
    data[branch] = tips[branch]
    path = common / DROPPED
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(data, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    os.replace(tmp, path)
    return True


COLD_SCAN_S = 0.15  # with no branch cache yet, one session start scans no longer than this


def _diff(root: Path, default: str, tip: str) -> list[str] | None:
    from iaso import gitrun

    try:
        result = gitrun.run(["git", "diff", "--name-only", "--no-renames", "-z",
                             f"{default}...{tip}"], cwd=root, capture_output=True,
                            text=True, encoding="utf-8", errors="replace",
                            timeout=GIT_TIMEOUT_S)
    except (OSError, subprocess.SubprocessError):
        return None
    if result.returncode != 0:
        return None
    return sorted(p for p in result.stdout.split("\0") if p)


def _uncommitted(wt: gitfiles.Worktree) -> list[str] | None:
    """What ``wt`` changed and has not committed, new files included; its index is not
    refreshed, so nothing is written there (SR-258 EX-3). None when it cannot be told: git
    failed, or a merge there holds the other line's work too."""
    from iaso.mergedriver.driver import operation_at

    out = None if operation_at(wt.gitdir) else _git(
        wt.path, "--no-optional-locks", "status", "--porcelain", "-z", "--no-renames",
        "--untracked-files=all")
    return None if out is None else [e[3:] for e in out.split("\0") if len(e) > 3]


def refresh_branches(core: Any, *, deadline: Any = None, skip: Iterable[str] = (),
                     full: bool = False) -> dict[str, Any]:
    """Rescan the local branches whose tip moved (session start only), within
    ``awareness.branch_max`` and ``awareness.branch_scan_ms``; the rest keep their cached
    result for a later session start. ``full`` (``iaso status``, asked for by hand): every
    moved branch, with no cap, and no ``git diff`` for one the default branch holds. Returns
    the cache."""
    root = Path(core.root)
    common = gitfiles.common_dir(root)
    cache = read_branch_cache(root)
    if common is None:
        return cache
    config = _config(core)
    default = default_branch(core)
    dropped = dropped_branches(root)  # the owner dropped these at that tip (inflight drop)
    skipped_names = set(skip) | {default}
    tips = {b: t for b, t in gitfiles.branch_tips(common).items()
            if b not in skipped_names and dropped.get(b) != t}
    branches: dict[str, Any] = {b: e for b, e in cache["branches"].items()
                                if b in tips and isinstance(e, dict)}
    moved = sorted((b for b in tips if branches.get(b, {}).get("tip") != tips[b]),
                   key=lambda b: (-gitfiles.ref_mtime(common, b), b))
    start = time.monotonic()
    cap_s = max(int(config.branch_scan_ms), 0) / 1000.0
    if not cache["branches"]:  # cold: the cache fills over the next session starts
        cap_s = min(cap_s, COLD_SCAN_S)
    scanned = 0
    held = (merged_tips(root, tip(root, default)) if full and moved else None) or set()
    for branch in moved:
        if not full and scanned >= int(config.branch_max):
            break
        if (not full and time.monotonic() - start >= cap_s) or _expired(deadline):
            skipped(root, "branch scan")
            break
        paths = [] if tips[branch] in held else _diff(root, default, tips[branch])
        scanned += 1
        if paths is None:
            continue
        branches[branch] = {"tip": tips[branch], "paths": paths,
                            "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    data = {**cache, "branches": branches, "default": default}
    if data != cache:
        _write_branch_cache(root, data)
    return data


def _record_of_file(path: str) -> str | None:
    parts = path.split("/")
    if len(parts) == 3 and parts[0] == ".iaso" and parts[1] in _RECORD_DIRS \
            and parts[2].endswith(".md"):
        return parts[2][:-3]
    return None


def _from_branches(core: Any, cache: Mapping[str, Any], mine: set[str],
                   skip: set[str], held: set[str] | None = None) -> list[Overlap]:
    index = core.index()
    out: list[Overlap] = []
    dropped = dropped_branches(Path(core.root))  # the owner dropped these (inflight drop)
    for branch, entry in sorted((cache.get("branches") or {}).items()):
        if branch in skip or not isinstance(entry, Mapping):
            continue
        if held and str(entry.get("tip") or "") in held:
            # report-994b4d2d: the default branch holds this branch's tip (a merge moves the
            # default tip, never the branch's, so the cached list outlives it): not in flight
            continue
        if branch in dropped and dropped[branch] == str(entry.get("tip") or ""):
            continue
        paths = [str(p) for p in entry.get("paths") or []]
        found: dict[str, str] = {}
        for rel in paths:
            own = _record_of_file(rel)
            if own in mine:
                found[own] = "edited"
        for rel, ids in core.records_for_paths(paths).items():
            for record_id in ids:
                if record_id in mine and record_id not in found:
                    record = index.get(record_id)
                    found[record_id] = ("edited" if record is not None and record.path == rel
                                        else "ends")
        for record_id, how in sorted(found.items()):
            record = index.get(record_id)
            out.append(Overlap(record=record_id, title=getattr(record, "title", ""),
                               branch=branch, how=how, other_hash=str(entry.get("tip") or ""),
                               at=str(entry.get("at") or "")))
    return out


# ------------------------------------------------------------------ the one entry point


def _fresh_list(wt: gitfiles.Worktree, max_age_s: float, now: float) -> bool:
    """The worktree has a readable ``changing.json`` young enough to count
    (``_from_worktree`` reads exactly those)."""
    path = state_dir(wt.path) / "cache" / CHANGING
    try:
        mtime = path.stat().st_mtime
    except OSError:
        return False
    return now - mtime <= max_age_s and read_changing(path) is not None


def _linked(core: Any, index: Mapping[str, Any], paths: list[str]
            ) -> tuple[dict[str, str], list[str]]:
    """``paths`` split: the records of this index they belong to (``{id: how}``), and the
    paths linked to no record (iaso's own bookkeeping files left out)."""
    found: dict[str, str] = {}
    linked: set[str] = set()
    for rel in paths:
        own = _record_of_file(rel)
        if own is not None and own in index:
            found[own] = "edited"
            linked.add(rel)
    for rel, ids in core.records_for_paths(paths).items():
        for record_id in ids:
            if record_id not in index:
                continue
            linked.add(rel)
            found.setdefault(record_id, "edited" if index[record_id].path == rel else "ends")
    loose = [p for p in paths if p not in linked
             and (not p.startswith(".iaso/") or _record_of_file(p) is not None)]
    return found, loose


def ask_uncommitted(core: Any) -> dict[Path, Any]:
    """``{worktree: what _uncommitted will answer}`` for each other worktree with no fresh list
    of its own (``overlaps`` reads those), asked in the background: one git process each, a
    hundred took 5 s in turn, and ``iaso status`` has other things to work out meanwhile."""
    from concurrent.futures import ThreadPoolExecutor  # here: the hooks import this module

    config, root = _config(core), Path(core.root)
    if not config.enabled or gitfiles.current(root) is None:
        return {}
    max_age_s = float(config.max_age_days) * 86400.0
    with_none = [wt for wt in gitfiles.worktrees(root) if not gitfiles.same_path(wt.path, root)
                 and not _fresh_list(wt, max_age_s, time.time())]
    pool = ThreadPoolExecutor(8)
    asked = {wt.path: pool.submit(_uncommitted, wt) for wt in with_none}
    pool.shutdown(wait=False)
    return asked


def status_scan(core: Any, asked: dict[Path, Any] | None = None) -> dict[str, Any]:
    """``iaso status`` (report-6b5d0287): asked for by hand, so it reads what the hooks'
    budget leaves out and says what it could not read, never "nothing" over work it did not
    look at. ``overlaps``: ``overlaps`` with every moved branch rescanned, plus the records
    changed on a worktree's branch that published no list (no session ran there, or none
    for ``awareness.max_age_days``: its commits are compared with the default branch, one
    ``git diff`` here, and its uncommitted files listed, one ``git status`` there, nothing
    written). ``unlinked``: per branch, the changed files linked to no record (new tests, new
    code). ``unread``: the branches whose changes could not all be listed. ``asked``:
    ``ask_uncommitted``, when the caller asked ahead."""
    from concurrent.futures import ThreadPoolExecutor  # here: the hooks import this module

    index = core.index()
    found = list(overlaps(core, list(index), scan_branches=True, full=True,
                          allow_git=True))
    out: dict[str, Any] = {"overlaps": tuple(found), "unlinked": [], "unread": []}
    config = _config(core)
    root = Path(core.root)
    me = gitfiles.current(root)
    if not config.enabled or me is None:
        return out
    default = default_branch(core)
    seen = {(o.record, o.branch) for o in found}
    held = merged_tips(root, tip(root, default)) or set()
    trees = gitfiles.worktrees(root)
    with_worktree = {wt.branch for wt in trees if wt.branch}
    asked = ask_uncommitted(core) if asked is None else asked
    trees = [wt for wt in trees if wt.path in asked]
    # what a head committed is kept until it moves, as a branch's list is (``refresh_branches``)
    cache = read_branch_cache(root)
    kept = cache.get("heads") if cache.get("default") == default else None
    kept = kept if isinstance(kept, dict) else {}
    # merged: nothing it committed is missing from the default branch
    heads = {wt.head for wt in trees if wt.head and wt.head not in held and wt.branch != default}
    new = sorted(heads - set(kept))
    with ThreadPoolExecutor(8) as pool:
        found_new = dict(zip(new, pool.map(lambda h: _diff(root, default, h), new), strict=True))
    committed_at = {h: kept[h] if h in kept else found_new[h] for h in heads}
    known = {h: paths for h, paths in committed_at.items() if paths is not None}
    if known != (cache.get("heads") or {}):
        _write_branch_cache(root, {**cache, "default": default, "heads": known})
    for wt in trees:
        pending = asked[wt.path].result()
        branch = wt.branch or (f"detached {wt.head[:7]}" if wt.head else wt.path.name)
        where = wt.path.as_posix()
        committed = committed_at.get(wt.head, []) if wt.head else None
        if committed is None or pending is None:
            out["unread"].append({"branch": branch, "worktree": where})
        records, loose = _linked(core, index, sorted({*(committed or []), *(pending or [])}))
        for record_id, how in sorted(records.items()):
            if (record_id, branch) not in seen:
                seen.add((record_id, branch))
                found.append(Overlap(record=record_id, title=index[record_id].title,
                                     branch=branch, worktree=where, how=how,
                                     other_hash=wt.head or ""))
        if loose:
            out["unlinked"].append({"branch": branch, "worktree": where, "paths": loose})
    if config.branches:
        skip = with_worktree | {me.branch or "", default}
        # again here: ``overlaps`` rescans nothing when this checkout holds no record
        cached = refresh_branches(core, skip=with_worktree | {me.branch or ""},
                                  full=True)["branches"]
        for branch, entry in sorted(cached.items()):
            if branch in skip or not isinstance(entry, Mapping):
                continue
            _records, loose = _linked(core, index, [str(p) for p in entry.get("paths") or []])
            if loose:
                out["unlinked"].append({"branch": branch, "worktree": "", "paths": loose})
        common = gitfiles.common_dir(root)
        tips = gitfiles.branch_tips(common) if common is not None else {}
        for branch in sorted(tips):
            entry = cached.get(branch)
            if branch not in skip and (not isinstance(entry, Mapping)
                                       or entry.get("tip") != tips[branch]):
                out["unread"].append({"branch": branch, "worktree": ""})
    out["overlaps"] = tuple(sorted(found, key=lambda o: (o.record, o.branch, o.how)))
    return out


def overlaps(core: Any, mine: Iterable[str], *, deadline: Any = None,
             scan_branches: bool = False, full: bool = False,
             allow_git: bool = False) -> tuple[Overlap, ...]:
    """Every other place changing a record of ``mine`` (see the module docstring). With
    ``allow_git`` (``iaso status``, never a hook) git is asked which branch tips the
    default branch holds, one call for all of them: a branch merged since the last session
    start is not in flight."""
    config = _config(core)
    mine_set = {str(i) for i in mine}
    if not config.enabled or not mine_set:
        return ()
    root = Path(core.root)
    me = gitfiles.current(root)
    if me is None:
        return ()
    out: list[Overlap] = []
    with_worktree: set[str] = set()
    now = time.time()
    max_age_s = float(config.max_age_days) * 86400.0
    default_tip = tip(root, default_branch(core))
    trees = list(gitfiles.worktrees(root))
    held = merged_tips(root, default_tip) if allow_git else None
    if held is not None and default_tip:
        # answered here for every worktree on a branch, so ``contains`` asks git for none
        remember(root, {wt.head: wt.head in held for wt in trees if wt.branch and wt.head},
                 default_tip)
    for wt in trees:
        if wt.branch:
            with_worktree.add(wt.branch)
        if gitfiles.same_path(wt.path, root):
            continue
        if _expired(deadline):
            skipped(root, "worktrees")
            break
        out.extend(_from_worktree(core, wt, mine_set, max_age_s, now, default_tip,
                                  allow_git=allow_git))
    skip = with_worktree | {me.branch or ""}
    if config.branches and not _expired(deadline):
        cache = (refresh_branches(core, deadline=deadline, skip=skip, full=full)
                 if scan_branches else read_branch_cache(root))
        out.extend(_from_branches(core, cache, mine_set, skip | {default_branch(core)},
                                  held))
    if not _expired(deadline):
        try:
            from iaso.awareness import inflight

            out.extend(inflight.claim_overlaps(core, mine_set, me.branch))
        except Exception:  # noqa: BLE001 - intent in flight is advisory
            pass
    # report-d040de30: "ends" is told as "the record itself is not changed there", so any
    # other sign that the branch changes the record wins over it
    changed = {(o.record, o.branch) for o in out if o.how != "ends"}
    seen: set[tuple[str, str, bool]] = set()
    unique: list[Overlap] = []
    for item in out:
        if item.how == "ends" and (item.record, item.branch) in changed:
            continue
        # a change already landed on the default branch is its own line
        key = (item.record, item.branch, item.how == "since-fork")
        if key in seen:
            continue
        seen.add(key)
        unique.append(item)
    return tuple(sorted(unique, key=lambda o: (o.record, o.branch, o.how)))
