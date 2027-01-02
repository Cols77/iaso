"""The landing job (SR-296): after a merge into the default branch, in the background, in
order: the tidy of what the landed records supersede (SR-286), the log compaction (SR-287),
the repository's configured build (``merge.after_landing``, SR-377: iaso's plugin) committed with
them, the finished worktrees removed (DEC-190), the folders of ended sessions removed, the judge
backlog queued (SR-298), then every count the status still shows written down as
debug cases (SR-300). Each step's failure is itself a case and the next step still runs.

It writes only main's tree and log (SR-301): never another worktree (but a finished, clean one it
removes), another session's loop,
gate or cards (but the folder of a session its SessionEnd hook marked ended), and it keeps a path
an in-flight branch changed. A marker under
``.iaso/cache/landed/`` makes a second run for the same landing change nothing; the marker
holds the line the next turn reads (``lines``), and the requirements the landing delivered
whose proof was agreed as post-merge (SR-341), which the next turn tells the agent to show
and ask the owner about until the owner confirmed them."""

from __future__ import annotations

import functools
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from datetime import UTC
from pathlib import Path
from typing import Any

from iaso.paths import state_dir

_ID = re.compile(r"^(?:INT|SR|DEC|FEAT|NC)-\d+$")
# kinds that state a setting or a gate: never compacted, whatever their age
# a revocation in the archive would no longer take its approval back in another clone (SR-539),
# so it goes there only together with it (``_undone``)
NEVER = frozenset({"config", "judge-setup", "calibration", "gate", "intent-gate", "revocation"})
# shortcut: only these record-less kinds are compacted by age (no hook reads them by age);
# widen once every hook reader of another kind is known not to need its old entries
BY_AGE = frozenset({"merge-evidence", "prompt", "job-note", "mod-hello", "judgment"})
RETIRED = frozenset({"offer"})   # SR-403: no reader; its loose files go to the segment


def _git(root: Path, *args: str) -> str:
    result = subprocess.run(["git", *args], cwd=root, capture_output=True, text=True,
                            encoding="utf-8", errors="replace", check=True)
    return result.stdout


def marker(root: Path, head: str) -> Path:
    return state_dir(Path(root)) / "cache" / "landed" / f"{head}.json"


def checked_note(root: Path, head: str) -> Path:
    """What says ``head`` passed its merge check until the job's own marker is there."""
    return marker(root, head).with_suffix(".checked")


def tidy_subject(head: str) -> str:
    return f"iaso: tidy after the landing of {head[:12]}"


# --------------------------------------------------------------------------- post-merge proofs


def restore_owner_words(root: Path, before: str, head: str) -> list[str]:
    """DEC-116: the owner's-words entries (``log.OWNER_WORDS_KINDS``) that main tracked at
    ``before`` and the merged branch stopped tracking: git removed their files from main's
    working tree with the merge. They are the owner's own words and live nowhere else, so each
    is written back from ``before`` as the untracked file it now is. Returns their paths."""
    from iaso.log import OWNER_WORDS_KINDS

    folders = [f"{state_dir(root).name}/log/{kind}/" for kind in sorted(OWNER_WORDS_KINDS)]
    gone = _git(root, "diff", "--name-only", "--diff-filter=D", "-z", before, head,
                "--", *folders).split("\0")
    restored: list[str] = []
    for name in (n for n in gone if n.endswith(".json")):
        target = Path(root) / name
        if target.exists():
            continue
        text = subprocess.run(["git", "show", f"{before}:{name}"], cwd=root,
                              capture_output=True, check=True).stdout
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(text)
        restored.append(name)
    return restored


def post_merge_proofs(core: Any, before: str, head: str) -> list[str]:
    """SR-341: the requirements the commits of ``before..head`` deliver (their SR trailers)
    whose proof was agreed as post-merge."""
    from iaso.capture.proof import post_merge
    from iaso.claims import claimed_ids, trailer_aliases

    aliases = trailer_aliases(core)
    index = core.index()
    ids: dict[str, None] = {}
    for entry in _git(Path(core.root), "log", "--format=%H%x1f%B%x00",
                      f"{before}..{head}").split("\0"):
        sha, _sep, message = entry.strip("\n").partition("\x1f")
        for i in claimed_ids(aliases, sha, message) if sha else ():
            record = index.get(i)
            if record is not None and record.kind == "requirement" and post_merge(record):
                ids[i] = None
    return list(ids)


def proof_lines(root: Path, ids: Iterable[str]) -> list[tuple[str, str]]:
    """SR-341 EX-2: for each landed post-merge proof the owner has not yet confirmed, the
    agent's line: show it now and ask the owner."""
    from iaso.api import open_core
    from iaso.capture.proof import confirmed, evaluator_picked, proof_of

    core = open_core(root)
    index = core.index()
    out: list[tuple[str, str]] = []
    for i in ids:
        record = index.get(i)
        if record is None or confirmed(core, i):
            continue
        plan = " ".join(str((proof_of(record) or {}).get("plan") or "").split())
        if evaluator_picked(record, core):    # SR-396 EX-4, SR-434
            out.append((f"post-merge-proof:{i}",
                        f"iaso: {i} has landed and its proof was agreed as post-merge; the "
                        f"owner picked the independent evaluator: run iaso evaluate proof "
                        f"{i}; ask the owner only if it could not check"))
            continue
        out.append((f"post-merge-proof:{i}",
                    f"iaso: {i} has landed and its proof was agreed as post-merge: show it "
                    f"now ({plan}), record it (iaso proof {i} --evidence ... --summary ... "
                    f"--passed) and ask the owner whether they saw it working "
                    f"(iaso proof {i} --ask)"))
    return out


# --------------------------------------------------------------------------- start


def spawn(root: Path, head: str, before: str, checked: bool = False,
          unheld: Iterable[str] = ()) -> bool:
    """From the post-merge hook: run ``land`` in a detached process, so the hook returns at
    once. Never raises; nothing started for a landing already done.
    The session whose agent made the merge goes with it, when known (SR-649)."""
    if os.environ.get("PYTEST_CURRENT_TEST") and not os.environ.get("IASO_FAKE_DISPATCH"):
        return False
    if marker(root, head).exists():
        return False
    try:
        from iaso.background import launch
        from iaso.understand import files
        from iaso.understand.cmd_intent import own_session

        if checked or unheld:   # report-b83aebee: a killed job leaves no marker of its own
            files.write_json_atomic(checked_note(root, head), {
                "line": f"iaso: landing {head[:12]}: its merge check let it through",
                "head": head, "before": before, "checked": checked, "unheld": list(unheld)})
        merged_by = own_session()
        launch([sys.executable, "-P", "-m", "iaso.boundary.landing", "--head", head,
                "--before", before, *(["--checked"] if checked else []),
                *(["--unheld", ",".join(unheld)] if unheld else []),
                *(["--merged-by", merged_by] if merged_by else [])],
               root=root, kind="landing", job="landing")
    except Exception:  # noqa: BLE001 - a hook calls this
        return False
    return True


# --------------------------------------------------------------------------- tidy (SR-286)


def worktrees(root: Path) -> list[Path]:
    """The other worktrees of this repository (SR-301: the landing never writes them)."""
    here = Path(root).resolve()
    listed = [Path(line[len("worktree "):]).resolve() for line in
              _git(root, "worktree", "list", "--porcelain").splitlines()
              if line.startswith("worktree ")]
    return [w for w in listed if w != here]


def inflight_paths(root: Path) -> set[str]:
    """The paths the local branches not yet merged into HEAD changed since they forked, and
    the paths changed but not committed in another worktree (they land later)."""
    out: set[str] = set()
    for branch in _git(root, "for-each-ref", "--no-merged=HEAD", "--format=%(refname:short)",
                       "refs/heads").split():
        out |= set(_git(root, "diff", "--name-only", f"HEAD...{branch}").split("\n")) - {""}
    for tree in worktrees(root):
        try:
            listed = _git(tree, "status", "--porcelain", "-z", "--untracked-files=all")
        except (OSError, subprocess.CalledProcessError):
            continue  # a pruned or unreadable worktree changes nothing here
        items = iter(listed.split("\0"))
        for item in items:
            if len(item) > 3:
                out.add(item[3:])
                if item[0] in "RC":  # -z gives a rename's old path as the next bare item
                    out.add(next(items, ""))
        out.discard("")
    return out


def inflight_ids(paths: Iterable[str]) -> set[str]:
    """The record ids whose files ``paths`` (``inflight_paths``) name: records not landed."""
    return {Path(p).stem for p in paths
            if p.startswith(".iaso/") and _ID.match(Path(p).stem)}


def _landed_decisions(core: Any, before: str, head: str) -> list[Any]:
    changed = set(_git(core.root, "diff", "--name-only", before, head, "--",
                       core.paths.iaso.name).split("\n"))
    return [r for r in core.index().values()
            if r.kind == "decision" and r.path in changed and r.fields.get("tidy")]


def _command_lines() -> str | None:
    """The command lines of the running processes, with their environment where ``ps`` shows it
    (macOS ``ps -E``); None where this platform has no way to ask."""
    if sys.platform == "darwin":
        argv = ["ps", "-axEww", "-o", "command="]
    elif sys.platform == "win32":
        argv = ["powershell", "-NoProfile", "-Command",
                "Get-CimInstance Win32_Process | ForEach-Object { $_.CommandLine }"]
    else:
        return None
    try:
        return subprocess.run(argv, capture_output=True, text=True, errors="replace",
                              timeout=60).stdout
    except (OSError, subprocess.SubprocessError):
        return None


def works_in(path: Path) -> bool:
    """A running process has ``path``, or a folder in it, as its working folder; also when the
    system cannot tell. Linux reads /proc, macOS asks lsof; Windows refuses to rename a folder
    a process works in, even to its own name, so each folder is tried."""
    if sys.platform == "win32":
        for folder, _, _ in os.walk(path):
            try:
                os.rename(folder, folder)
            except FileNotFoundError:
                continue
            except OSError:
                return True
        return False
    if sys.platform == "darwin":
        try:
            listed = subprocess.run(["lsof", "-d", "cwd", "-Fn"], capture_output=True,
                                    text=True, errors="replace", timeout=60).stdout
        except (OSError, subprocess.SubprocessError):
            return True                             # cannot tell: the folder stays
        cwds = [Path(line[1:]) for line in listed.splitlines() if line.startswith("n")]
        if not cwds:
            return True
    else:
        cwds = Path("/proc").glob("[0-9]*/cwd")
    for cwd in cwds:
        try:
            if cwd.resolve().is_relative_to(path):
                return True
        except OSError:
            continue
    return False


def _in_use(path: Path) -> bool:
    """A running process works inside ``path`` (an evaluator's agent or its checks), or names
    it in its command line or environment (a pytest run's ``--basetemp``, a coverage run's
    ``IASO_COV_DATA``; report-52fb1885; report-46f59b26). Linux reads /proc; macOS asks ``ps``
    for command lines and environments; Windows asks for command lines (shortcut: it cannot
    read another process's environment)."""
    if works_in(path):
        return True
    needle = str(path).encode()
    for name in ("cmdline", "environ"):
        for said in Path("/proc").glob(f"[0-9]*/{name}"):
            try:
                if needle in said.read_bytes():
                    return True
            except OSError:
                continue
    text = _command_lines()
    if sys.platform == "darwin":                    # cannot tell: the folder stays
        return text is None or not text.strip() or str(path) in text
    return text is not None and str(path) in text


SCRATCH = ("iaso-eval-*", "iaso-proof-*", "iaso-cov-*", "iaso-pytest-*",
           "iaso-job-*", "pytest-of-*/pytest-[0-9]*")


def sweep_eval_scratch(root: Path, older_than_s: float = 86400,
                       names: Sequence[str] = SCRATCH, *,
                       now: float | None = None) -> list[str]:
    """Report report-0ab44aff, SR-301: the evaluator's leftover ``iaso-eval-*`` folders in the
    temp folder, untouched for a day, are removed unless one holds a worktree of this repository
    or a running process works in it; the paths removed. report-dadc31d7: the same for the
    proof evaluator's ``iaso-proof-*``, coverage ``iaso-cov-*`` and test-run
    ``iaso-pytest-*`` folders and the old numbered folders of pytest
    (``pytest-of-<user>/pytest-N``)."""
    import tempfile

    cutoff = (time.time() if now is None else now) - older_than_s
    held = worktrees(root)
    gone: list[str] = []
    tmp = Path(tempfile.gettempdir())
    for path in sorted(p for name in names for p in tmp.glob(name)):
        try:
            if not path.is_dir() or path.is_symlink() or path.stat().st_mtime >= cutoff:
                continue
            path = path.resolve()
            if any(w == path or path in w.parents or w in path.parents for w in held):
                continue
            if _in_use(path):
                continue
            shutil.rmtree(path)
            gone.append(str(path))
        except OSError:
            continue   # not ours to remove: left alone
    return gone


def _archive_questions(root: Path) -> None:
    """SR-542: a landing closes the questions waiting over 14 days into the archive."""
    from datetime import datetime

    from iaso import questions

    try:
        questions.archive_old(root, datetime.now(UTC))
    except RuntimeError:   # no git checkout: no question store
        pass


def tidy(core: Any, before: str, head: str) -> tuple[list[str], list[str], list[dict]]:
    """``(repository paths removed, folders outside removed, cases)``: the paths the landed
    decision records list under ``tidy:``. A path a current record cites stays and becomes
    a case; a path an in-flight branch changed stays until that branch lands."""
    root = Path(core.root)
    _archive_questions(root)
    decisions = _landed_decisions(core, before, head)
    if not decisions:
        return [], [], []
    statuses = core.status()
    citing = [(r.id, (root / r.path).read_text(encoding="utf-8", errors="replace"))
              for r in core.index().values()
              if r.kind != "decision" or r.id not in {d.id for d in decisions}
              if statuses[r.id].superseded_by is None]
    busy = inflight_paths(root)
    removed: list[str] = []
    outside: list[str] = []
    cases: list[dict] = []
    for decision in decisions:
        named = decision.fields["tidy"]
        for item in [named] if isinstance(named, str) else named:
            path = Path(str(item))
            if path.is_absolute() and root.resolve() not in path.resolve().parents:
                held = [w for w in worktrees(root)
                        if w == path.resolve() or path.resolve() in w.parents
                        or w in path.resolve().parents]
                if held:  # SR-301: never another worktree, nor a folder holding one
                    cases.append({"id": f"tidy-worktree:{item}", "kind": "tidy-worktree",
                                  "target": str(item), "detail": f"{held[0]} is a worktree"})
                elif path.exists():
                    shutil.rmtree(path) if path.is_dir() else path.unlink()
                    outside.append(str(item))
                continue
            rel = (path.resolve().relative_to(root.resolve()) if path.is_absolute()
                   else path).as_posix().rstrip("/")
            if not (root / rel).exists() or rel in busy or any(
                    p == rel or p.startswith(rel + "/") for p in busy):
                continue
            cited = [i for i, text in citing if rel in text]
            if cited:
                cases.append({"id": f"tidy-cited:{rel}", "kind": "tidy-cited", "target": rel,
                              "detail": f"{decision.id} names it superseded but "
                                        f"{', '.join(cited)} still cite it"})
                continue
            try:
                _git(root, "rm", "-r", "-q", "--", rel)
                removed.append(rel)
            except subprocess.CalledProcessError as exc:
                cases.append({"id": f"tidy-failed:{rel}", "kind": "tidy-failed",
                              "target": rel, "detail": (exc.stderr or "").strip()[:200]})
    return removed, outside, cases


# --------------------------------------------------------------------------- build (SR-377)

BUILD_NOTE = "rebuilt by the landing (merge.after_landing); its outputs only (SR-377, DEC-548)"


def _dirty(root: Path) -> set[str]:
    out = _git(root, "status", "--porcelain", "-z", "--untracked-files=all", "--no-renames")
    return {item[3:] for item in out.split("\0") if len(item) > 3}


def _landed_config(root: Path) -> Any:
    """The settings as the landing brought them: one only written in main's folder, which any
    agent there can do, names no program this job starts by itself."""
    import yaml

    from iaso.config import config_from_mapping

    done = subprocess.run(["git", "show", f"HEAD:{state_dir(root).name}/config.yaml"], cwd=root,
                          capture_output=True, text=True, encoding="utf-8", errors="replace")
    try:
        data = yaml.safe_load(done.stdout) if done.returncode == 0 else None
    except yaml.YAMLError:
        data = None
    return config_from_mapping(data if isinstance(data, dict) else {})


def build_after_landing(core: Any) -> list[str]:
    """SR-296, SR-377: run the repository's configured build (``merge.after_landing``) in main,
    once per landing; the paths it changed, and the records whose links to them it repinned,
    staged for the tidy commit. Only main builds: a branch commits none of these (DEC-548). A
    build that fails raises, and the step's failure is a case."""
    from iaso import links
    from iaso.api import open_core
    from iaso.background import child_env

    root = Path(core.root)
    argv = [sys.executable if a == "{python}" else a
            for a in _landed_config(root).merge.after_landing]
    if not argv:
        return []
    before = _dirty(root)
    done = subprocess.run(argv, cwd=root, env=child_env(), capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=1800)
    if done.returncode:
        raise RuntimeError(f"{' '.join(argv)}: exit {done.returncode}: "
                           f"{(done.stderr or done.stdout).strip()[-200:]}")
    # .merge_file_*: git's own temporary files, from a merge another process runs meanwhile
    built = sorted(p for p in _dirty(root) - before
                   if not p.startswith((f"{state_dir(root).name}/", ".merge_file_")))
    if not built:
        return []
    core = open_core(root)
    wanted = set(built)
    stale = [s.link for status in core.status().values() for s in status.links
             if s.state == "stale" and s.link.target.path in wanted]
    for link in stale:
        links.repin(open_core(root), link.id, note=BUILD_NOTE)
    index = core.index()
    # git refuses the whole list for one file that was another process's and is gone by now
    left = _dirty(root)
    staged = [p for p in [*built, *sorted({index[link.source].path for link in stale})]
              if p in left]
    if staged:
        _git(root, "add", "-A", "--", *staged)
    return staged


# --------------------------------------------------------------------------- compaction (SR-287)


def named_records(payload: Mapping[str, Any]) -> set[str]:
    """The record ids an entry names (``id``, ``subject``, ``record``, ``link``, ``records``)."""
    values: list[Any] = [payload.get(k) for k in ("id", "subject", "record", "link")]
    for item in payload.get("records") or ():
        values.append(item.get("id") if isinstance(item, Mapping) else item)
    return {str(v).split("#")[0] for v in values if v and _ID.match(str(v).split("#")[0])}


def _refs(value: Any) -> Iterable[str]:
    """Every ``sha256:`` string inside a payload: the entries it cites."""
    if isinstance(value, str):
        if value.startswith("sha256:"):
            yield value
    elif isinstance(value, Mapping):
        for item in value.values():
            yield from _refs(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from _refs(item)


def _evidence_kept(entries: list[Any], alive: Callable[[str], bool] = lambda n: True) -> set[str]:
    """The test-run entries verify still uses: per node its last run and last pass, every run
    of a node with an open regression, and the last full run. A node ``alive`` rejects (its
    test file is gone: SR-403) needs none of them."""
    from iaso.verify.evidence import _empty_index, apply_entry

    index = _empty_index()
    for entry in entries:
        apply_entry(index, entry.payload, entry.at)
    keep_runs = {str((index.get("full") or {}).get("run_id"))}
    regressed = set()
    for node_id, node in index["nodes"].items():
        if not alive(node_id):
            continue
        for key in ("last", "last_pass"):
            if node.get(key):
                keep_runs.add(str(node[key].get("run_id")))
        if node.get("regressed"):
            regressed.add(node_id)
    return {e.digest for e in entries if not e.payload.get("discarded") and (
        str(e.payload.get("run_id")) in keep_runs
        or any(str(n.get("id")) in regressed for n in e.payload.get("nodes") or ()))}


def _undone(core: Any) -> dict[str, set[str]]:
    """DEC-1196: each undo that counts, and each approval wholly taken back -> the entries it
    may only be archived with: the undo's approvals, the approval's undos."""
    from iaso.confirm import checked
    from iaso.ownerstore import versions

    given: dict[tuple[str, str], list[Any]] = {}
    left: dict[str, set[tuple[str, str]]] = {}      # approval -> the versions nothing took back
    out: dict[str, set[str]] = {}
    for entry, problem in checked(core):
        named = versions(entry)
        if entry.kind == "approval":
            left[entry.name] = named
            for version in named:
                given.setdefault(version, []).append(entry.name)
        elif problem is None and named and all(v in given for v in named):
            for version in named:
                for name in given[version]:
                    left[name] = left[name] - {version}
                    out.setdefault(entry.name, set()).add(name)
                    out.setdefault(name, set()).add(entry.name)
    return {name: others for name, others in out.items() if not left.get(name)}


def compaction(core: Any, since_at: str, tracked: set[str],
               pending: Collection[str] = ()) -> list[str]:
    """The committed entry files (``kind/file``) older than the records they served: every
    record they name superseded or retired; test-run evidence a newer run replaced; an entry
    of a ``BY_AGE`` kind naming no record, older than ``since_at``; an undo together with every
    approval it took back (``_undone``), their records in force or not. An entry a staying entry
    cites (its digest, or its payload's ``digest``) stays, and so on down the chain. A record
    of ``pending`` (an in-flight branch's, SR-301) is not retired for being absent here."""
    from iaso import log

    index = core.index()
    statuses = core.status()

    def gone(record_id: str) -> bool:
        if record_id not in index:
            return record_id not in pending
        return statuses[record_id].superseded_by is not None

    evidence = [e for e in core.log_read("evidence") if "/" in e.name]
    runs = [e for e in evidence if e.kind == "test-run"]
    kept_runs = _evidence_kept(runs, lambda n: (Path(core.root) / n.split("::")[0]).exists())
    live = [e for e in [*core.events(), *core.events_of(log.BULK_KINDS), *evidence]
            if ":" not in e.name]
    here = {e.name for e in live}
    moving: dict[str, Any] = {}
    undone = _undone(core)
    paired: dict[str, set[str]] = {}    # moves for no other reason -> what must move with it
    for entry in live:
        telemetry = entry.kind in log.TELEMETRY_KINDS   # local files: tracked or not
        if entry.name not in tracked and not telemetry:
            continue
        if entry.kind in NEVER and entry.name not in undone:
            continue
        named = named_records(entry.payload)
        if entry.kind in RETIRED:
            move = True
        elif entry.kind == "test-run":
            move = entry.digest not in kept_runs
        elif named:
            move = all(gone(i) for i in named)
        else:
            move = entry.kind in BY_AGE and entry.at < since_at
        if entry.name in undone and (not move or entry.kind in NEVER):
            move, paired[entry.name] = True, undone[entry.name] & here
        if move:
            moving[entry.name] = entry
    cited = {r for e in live if e.name not in moving for r in _refs(e.payload)}
    while True:
        back = [n for n, e in moving.items()
                if e.digest in cited or e.payload.get("digest") in cited
                or paired.get(n, set()) - moving.keys()]
        if not back:
            break
        for name in back:
            cited.update(_refs(moving.pop(name).payload))
    return sorted(moving)


def judge_notes(core: Any) -> dict[str, Any]:
    """SR-376: what the judge entries left live cost: how many there are and how long reading
    them takes. Each landing's result keeps it, so their growth can be read back."""
    from iaso import log

    start = time.perf_counter()
    with log.live_only():
        live = sum(1 for _ in core.log_read("events", sorted(log.TELEMETRY_KINDS)))
    return {"live": live, "read_s": round(time.perf_counter() - start, 3)}


def compact(core: Any, before: str) -> list[str]:
    """Move the compaction's entries into their segments; the paths changed."""
    from iaso import log

    root = Path(core.root)
    stamp = int(_git(root, "log", "-1", "--format=%ct", before).strip())
    since_at = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(stamp))
    tracked = log.tracked_names(root)
    pending = inflight_ids(inflight_paths(root))
    return log.archive(core.paths, compaction(core, since_at, tracked, pending))


# --------------------------------------------------------------------------- counts


def status_cases(core: Any, session: str, queued_line: str) -> list[dict]:
    """What the status still counts, one case each: stale and dangling links, failing or
    unrun acceptance tests, validate errors, records waiting on a judge that cannot be
    queued (``queued_line`` says no judge can be reached)."""
    from iaso.validate import validate

    cases: list[dict] = []
    statuses = core.status()
    for status in statuses.values():
        for state in status.links:
            if state.state in ("stale", "dangling"):
                cases.append({"id": f"{state.state}:{state.link.id}", "kind": f"{state.state}-link",
                              "target": state.link.id, "detail": f"{state.link.kind} link"})
    for finding in validate(core):
        if finding.severity == "error":
            cases.append({"id": f"validate:{finding.code}:{finding.subject}", "kind": "validate",
                          "target": finding.subject, "detail": finding.message})
    try:
        from iaso.verify import open_verify

        verify = open_verify(core)
        mapped = verify.tests_for([i for i, r in core.index().items()
                                   if r.kind == "requirement"])
        from iaso.merge import pytest_file

        nodes = sorted({n for found in mapped.values() for n in found if pytest_file(n)})
        for node, ev in (verify.evidence(nodes) if nodes else {}).items():
            if ev.state in ("fresh-fail", "none"):
                kind = "failing-test" if ev.state == "fresh-fail" else "unrun-test"
                cases.append({"id": f"{kind}:{node}", "kind": kind, "target": node,
                              "detail": "acceptance test"})
    except Exception:  # noqa: BLE001 - VERIFY is optional for the counts
        pass
    if queued_line:
        from iaso.understand import backlog

        for record_id in backlog.waiting(core, session):
            cases.append({"id": f"judge:{record_id}", "kind": "judge-waiting",
                          "target": record_id, "detail": queued_line})
    return cases


# --------------------------------------------------------------------------- the job


MERGE_WAIT_S = 900.0


def _merge_over(root: Path) -> bool:
    """Wait for a merge, rebase or cherry-pick under way in main to end: until then git makes
    no commit of some paths only, and what is staged here goes into that merge. False when it
    is still there after ``MERGE_WAIT_S``."""
    from iaso.log import _IN_PROGRESS

    until = time.monotonic() + MERGE_WAIT_S
    while any((root / ".git" / n).exists() for n in _IN_PROGRESS if n != "index.lock"):
        if time.monotonic() >= until:
            return False
        time.sleep(min(2, MERGE_WAIT_S))
    return True


def _commit(root: Path, removed: list[str], archived: list[str], head: str,
            subject: str = "") -> None:
    """One tidy commit of exactly these paths (``removed`` already staged by ``git rm``); the
    owner's other staged work stays staged. None when a merge that began meanwhile took them."""
    from iaso import log

    spec = state_dir(root) / "cache" / f"landing-{head[:12]}.paths"
    spec.parent.mkdir(parents=True, exist_ok=True)
    paths = log.committable(root, [*removed, *archived])  # the log code picks its own paths
    # report-32da0a3d: the trailer names SR-296 only where that record exists (iaso's own
    # repository); in an adopting project it would name a requirement it does not hold
    own = (state_dir(root) / "requirements" / "SR-296.md").is_file()
    message = subject or tidy_subject(head) + (chr(10) * 2 + "SR: SR-296" if own else "")
    try:
        for attempt in range(5):  # a git process just after the merge may still hold index.lock
            try:
                log.stage(root, archived)
                spec.write_bytes(chr(0).join(paths).encode("utf-8"))
                done = subprocess.run(["git", "commit", "-q", "--no-verify", "-m", message,
                                       f"--pathspec-from-file={spec}", "--pathspec-file-nul"],
                                      cwd=root, env={**os.environ, "GIT_LITERAL_PATHSPECS": "1"},
                                      capture_output=True, text=True, encoding="utf-8",
                                      errors="replace")
                if done.returncode:
                    raise RuntimeError(f"git commit: {done.stderr.strip()[:200]}")
                return
            except RuntimeError as exc:
                if attempt == 4:
                    raise
                if "partial commit" in str(exc):    # a merge began since the steps before
                    if not _merge_over(root):
                        raise
                    if not log._status(root, paths):
                        return
                elif "index.lock" in str(exc):
                    time.sleep(2)
                else:
                    raise
    finally:
        spec.unlink(missing_ok=True)


# --------------------------------------------------------------------------- worktrees (DEC-190)


def _loop_reason(root: Path, tree: Path, branch: str) -> str:
    """Why an open loop (not handed on, build stage not passed) keeps the worktree: one lives in
    the worktree's own session (an adopted loop's JSON names no path), or one in ``root``
    names it. shortcut: a text match on the loop file, as loops hold no worktree field;
    upgrade when they do."""
    from iaso.understand.cmd_intent import _passed, loops

    def opened(r: Path) -> list[Any]:
        return [d for _, d in loops(r) if not d.get("handed_to") and not _passed(d, "build")]

    if opened(tree):
        return "an open intent loop lives there"
    needles = {branch, str(tree), tree.as_posix()}
    named = any(n in json.dumps(d) for d in opened(root) for n in needles)
    return "an open intent loop names it" if named else ""


def _held(root: Path, tree: Path) -> str:
    """report-8ffde2d0, SR-320: why removing ``tree`` would lose a fixer's work, and what
    resolves it (the owner: nested worktrees should not exist; resolve first, then remove):
    another worktree sits inside it (move it out), or a debug case recorded in it is still
    open (let its fixer finish). A later landing removes it once resolved."""
    from iaso import debug

    tree = Path(tree).resolve()
    for line in _git(root, "worktree", "list", "--porcelain").splitlines():
        if not line.startswith("worktree "):
            continue
        other = Path(line[len("worktree "):]).resolve()
        if other != tree and other.is_relative_to(tree) and other.exists():
            return (f"another worktree sits inside it ({other.name}): move it out "
                    f"(git worktree move); a later landing removes this one")
    ids = [str(c["id"]) for c in debug.cases_in(tree) if c.get("state") == "open"]
    return (f"it holds open debug cases ({', '.join(ids[:3])}): let their fixer finish; "
            "a later landing copies their records into main and removes it") if ids else ""


def _carry_cases(main: Path, tree: Path) -> None:
    """report-8ffde2d0: the debug case records of ``tree`` that the main checkout lacks are
    copied there; one it already has under that name is left as it is."""
    from iaso import debug

    target = state_dir(main).joinpath(*debug.STORE)
    for path in sorted(state_dir(tree).joinpath(*debug.STORE).glob("*.json")):
        if not (target / path.name).exists():
            target.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, target / path.name)


def carry_local_entries(root: Path, tree: Path) -> list[str]:
    """DEC-116 (report-48c5faa0): before a worktree is removed, the log code copies its local
    entries into the main checkout's log (``log.carry_local_entries``). ``OSError`` or a git
    failure means the caller keeps the worktree."""
    from iaso import log

    main = Path(_git(root, "worktree", "list", "--porcelain"
                     ).splitlines()[0][len("worktree "):])
    carried = log.carry_local_entries(main, tree)
    _carry_cases(main, tree)
    return carried


def carry_failed(exc: OSError) -> str:
    """SR-320: why a worktree's log entries could not be copied into main, and the way out."""
    import errno

    from iaso import log

    after = "; a later landing removes the worktree"
    if isinstance(exc, log.LogEntryDiffers):
        return f"{exc}: compare the two copies and move main's aside{after}"
    if exc.errno in (errno.ENOSPC, getattr(errno, "EDQUOT", errno.ENOSPC)):
        return f"copying its log entries into main failed, the disk is full: free some space{after}"
    if isinstance(exc, PermissionError):
        return (f"copying its log entries into main failed, no permission for "
                f"{exc.filename or 'a log file'}: correct the permission{after}")
    return f"copying its log entries into main failed ({exc}): resolve the cause{after}"


# report (iaso-ple, 2026-11-27): a status listing leaves out ignored files, so a worktree whose
# only work was ignored output (a runs/ folder of trial evidence) was removed with it
REGENERATED = frozenset({"__pycache__", ".pytest_cache", ".ruff_cache", ".mypy_cache", ".venv",
                         "venv", "node_modules"})                       # caches, at any depth
BUILD_OUTPUT = frozenset({"build", "dist"})   # only as top-level folders: docs/build may be work


def ignored_work(tree: Path) -> list[str]:
    """The ignored files and folders of ``tree`` that are work, not regenerated caches or
    iaso's own records folder: a reason to keep the worktree."""
    from iaso.paths import state_dir

    own = state_dir(tree).name
    out = _git(tree, "ls-files", "-o", "-i", "--exclude-standard", "--directory", "-z")
    return [p for p in out.split(chr(0)) if p and p.split("/")[0] not in BUILD_OUTPUT | {own}
            and not REGENERATED & set(p.rstrip("/").split("/"))]


def ended_sessions(root: Path, session: str) -> list[str]:
    """Remove each ``.iaso/session/<id>/`` the SessionEnd hook marked (``ended.json``), never
    ``session``'s own and never an unmarked one (owner, 2026-10-20: no age-based deletion).
    A folder that will not go (a file still open) stays for the next landing, and so does one
    still holding a waiting question (SR-340: its questions are kept) or an intent loop neither
    built nor handed on: the folder is the only place that holds it."""
    from iaso.api import open_core
    from iaso.understand import cmd_intent, files, judge

    core = open_core(root)
    own = files.session_dir(root, session).name
    gone: list[str] = []
    for folder in sorted((state_dir(Path(root)) / "session").glob("*/ended.json")):
        folder = folder.parent
        if folder.name == own or judge.unanswered(core, folder.name) or any(
                not loop.get("handed_to") and not cmd_intent._passed(loop, "build")
                for _, loop in cmd_intent.loops(root, folder.name)):
            continue
        shutil.rmtree(folder, ignore_errors=True)
        if not folder.exists():
            gone.append(folder.name)
    return gone


def land(root: Path, head: str, before: str, session: str | None = None,
         checked: bool = False, merged_by: str | None = None,
         unheld: Iterable[str] = ()) -> dict[str, Any]:
    """Run the landing's steps once; the result is also the marker's content. ``checked``: the
    merge check let this landing through; without it the next push judges the landing.
    ``unheld``: it was let through, but these checks only warned or were off (``landed``).
    ``merged_by``: the session given the notes about the ideas (SR-649)."""
    from iaso import debug, ownerstore
    from iaso.api import open_core
    from iaso.understand import backlog, files, summary

    root = Path(root)
    done = marker(root, head)
    if done.exists():
        return {"line": "", "again": True}
    session = session or files.CLI_SESSION
    cases: list[dict] = []
    removed: list[str] = []
    built: list[str] = []
    outside: list[str] = []
    archived: list[str] = []
    queued = 0
    queued_line = ""
    gone: list[str] = []
    kept: list[str] = []
    ended: list[str] = []
    proofs: list[str] = []
    words_back: list[str] = []
    approvals_back: list[str] = []
    closed: list[str] = []
    notes: list[str] = []
    measured: dict[str, Any] = {}

    def step(name: str, run: Any) -> None:
        try:
            run()
        except Exception as exc:  # noqa: BLE001 - SR-296 EX-6: the failure is a case
            said = " ".join(str(getattr(exc, "stderr", None) or "").split())   # git's own words
            cases.append({"id": f"landing:{name}", "kind": "landing-step", "target": name,
                          "detail": f"{type(exc).__name__}: {said or exc}"[:300]})

    def do_tidy() -> None:
        found = tidy(open_core(root), before, head)
        removed.extend(found[0])
        outside.extend(found[1])
        cases.extend(found[2])

    def do_compact() -> None:
        archived.extend(compact(open_core(root), before))

    def do_judge_notes() -> None:
        measured.update(judge_notes(open_core(root)))

    def do_build() -> None:
        built.extend(build_after_landing(open_core(root)))     # staged, as the tidy's removals

    def do_queue() -> None:
        nonlocal queued, queued_line
        started = backlog.queue_waiting(open_core(root), session, mark=False)
        queued, queued_line = started.records, started.line

    def do_commit() -> None:
        from iaso import log

        # SR-329: the shared entries the landing job wrote ride the tidy commit, never another
        # session's; judgment entries are ignored by git, the compaction archives them (SR-376)
        shared = log.shared_written(root)
        if removed or built or archived or shared or approvals_back:
            _commit(root, [*removed, *built], [*archived, *shared, *approvals_back], head)

    def do_ideas() -> None:
        from iaso import ideas

        closed.extend(ideas.clean(root))
        notes.extend(filter(None, [ideas.landing_note(root, landed_intents(root, before, head))]))

    def do_overview() -> None:
        from iaso import overview

        notes.append("iaso: " + overview.text(overview.read(root, last=head)))

    swept: list[str] = []

    def do_worktrees() -> None:
        from iaso import workcopy

        found = workcopy.sweep(root)   # SR-535: the one removal of unused work copies
        gone.extend(found["removed"])
        kept.extend(found["kept"])

    step("owner-words", lambda: words_back.extend(restore_owner_words(root, before, head)))
    step("proofs", lambda: proofs.extend(post_merge_proofs(open_core(root), before, head)))
    step("fixes", lambda: debug.landed(root, head))  # before the worktrees step drops branches
    step("duplicates", lambda: debug.merge_duplicates(root))   # SR-518
    step("eval-scratch", lambda: swept.extend(sweep_eval_scratch(root)))

    if not _merge_over(root):   # these steps would stage their files into that merge
        cases.append({"id": "landing:open-merge", "kind": "landing-step", "target": "open-merge",
                      "detail": "another merge stayed open in main, so nothing was tidied, "
                                "compacted or built; the next landing compacts and builds"})
    else:
        step("tidy", do_tidy)
        step("compaction", do_compact)
        step("judge-notes", do_judge_notes)
        # DEC-1168: only approvals with no proof that they are the owner's, which decide nothing;
        # every other approval stays one tracked file each (SR-376)
        step("old-approvals", lambda: archived.extend(ownerstore.archive_old(open_core(root))))
        step("approvals-back",
             lambda: approvals_back.extend(ownerstore.bring_back(open_core(root))))
        step("build", do_build)
        step("commit", do_commit)
    step("worktrees", do_worktrees)
    step("sessions", lambda: ended.extend(ended_sessions(root, session)))
    step("ideas", do_ideas)
    step("backlog", do_queue)
    step("counts", lambda: cases.extend(status_cases(open_core(root), session, queued_line)))
    step("overview", do_overview)
    from iaso import log as iaso_log

    # a path under a kind's folder that is no part of its segment is a moved entry
    moved = sum(1 for p in archived if not iaso_log.is_segment(p.rsplit("/", 1)[-1]))
    parts = [f"tidied {', '.join([*removed, *outside])}" if removed or outside
             else "nothing to tidy",
             f"compacted {moved} log entries" if moved else "",
             f"{measured['live']} judge entries stay live, read in {measured['read_s']} s"
             if measured.get("live") else "",
             f"the configured build changed {len(built)} file(s), in the tidy commit" if built
             else "",
             f"removed unused work copies {', '.join(gone)} ({len(gone)} in all)" if gone else "",
             *kept,
             f"removed {len(ended)} ended session folders" if ended else "",
             f"removed {len(swept)} old evaluator scratch folders" if swept else "",
             f"post-merge proofs to show: {', '.join(proofs)}" if proofs else "",
             f"closed ideas {', '.join(closed)}" if closed else "",
             f"queued {queued} records for the judge",
             f"{len(cases)} cases went to debugging"]
    line = f"iaso: landing {head[:12]}: " + "; ".join(p for p in parts if p)
    result = {"line": line, "head": head, "before": before, "checked": checked,
              "unheld": list(unheld),
              "removed": removed, "built": built, "outside": outside, "archived": moved,
              "queued": queued, "worktrees": gone, "kept": kept, "sessions": ended,
              "cases": len(cases),
              "post_merge": proofs, "owner_words": len(words_back),
              "judge_notes": measured, "notes": notes, "merged_by": merged_by}
    summary.write_cases(open_core(root), head,
                        [{**c, "state": "open"} for c in debug.from_landing(root, cases)])
    files.write_json_atomic(done, result)
    return result


def _level_models(root: Path) -> dict[str, str]:
    """SR-389: the levels whose model is not their own name, to pass to the workflow."""
    from iaso.config import load_config
    from iaso.understand import modelmenu

    out = {k: v for k, v in load_config(root).understand.levels.items() if k != v}
    if (owned := modelmenu.pick("workflow", root)):     # SR-481: the menu's pick runs the stages
        out["sonnet"] = owned[1]
    return out


def _picked(root: Path) -> Callable[[dict[str, Any]], bool]:
    """Whether the owner answered a case's question; their answers are read once for all the
    cases, and only when one is asked about."""
    from iaso import selfdebug
    from iaso.api import open_core

    @functools.cache
    def answers() -> tuple[Any, list[Any]]:
        core = open_core(Path(root))
        return core, selfdebug.owner_answers(core)

    def said(case: dict[str, Any]) -> bool:
        try:
            core, read = answers()
            return bool(selfdebug.picked(core, case, read)[0])
        except Exception:  # noqa: BLE001 - a line about a question is never worth a failed turn
            return False

    return said


def landed_intents(root: Path, before: str, head: str) -> list[str]:
    """The intents ``before..head`` brought in, by title."""
    from iaso.api import open_core

    new = _git(root, "diff", "--name-only", "--diff-filter=A", before, head, "--",
               f"{state_dir(root).name}/intents/").split()
    index = open_core(root).index()
    return [f"{i} {index[i].title}" for i in (Path(n).stem for n in new) if i in index]


NOTED = 5   # the latest landings whose notes a turn looks for


def note_lines(root: Path, session: str) -> list[tuple[str, str]]:
    """SR-649, SR-664: the notes of the latest landings, for one session only: the one that
    made the merge, or, when it is not known, the first in the main checkout to take a turn,
    which claims them. The turn shows each once (its subject was seen)."""
    from iaso.understand.cmd_intent import _checkouts

    main = _checkouts(Path(root))[-1]
    folder = state_dir(main) / "cache" / "landed"
    found = sorted(folder.glob("*.json"), key=lambda p: p.stat().st_mtime)[-NOTED:]
    out: list[tuple[str, str]] = []
    for file in found:
        data = json.loads(file.read_text(encoding="utf-8"))
        if not data.get("notes"):
            continue
        to = data.get("merged_by")
        if not to:
            claim = file.with_suffix(".told")
            if not claim.exists() and main.resolve() == Path(root).resolve():
                try:
                    with claim.open("x", encoding="utf-8") as made:
                        made.write(session)
                except FileExistsError:
                    pass
            to = claim.read_text("utf-8") if claim.exists() else ""
        if to == session:
            out += [(f"notes:{file.stem}:{n}", text) for n, text in enumerate(data["notes"])]
    return out


def lines(root: Path, workflow: str = "", session: str = "",
          rows: list[dict[str, Any]] | None = None) -> list[tuple[str, str]]:
    """``(key, text)`` for the next turn: the latest landing's line, the notes for the session
    that landed, then the open debug cases (SR-300) with how many were resolved; ``workflow``
    names the shipped workflow (SR-385)."""
    from iaso import levels
    from iaso.understand import summary

    folder = state_dir(Path(root)) / "cache" / "landed"
    out: list[tuple[str, str]] = []
    try:
        latest = max(folder.glob("*.json"), key=lambda p: p.stat().st_mtime)
        data = json.loads(latest.read_text(encoding="utf-8"))
        if data.get("line"):
            out.append((latest.stem, str(data["line"])))
        out.extend(proof_lines(Path(root), data.get("post_merge") or ()))
    except (OSError, ValueError, AttributeError):
        pass
    if session:
        try:
            out.extend(note_lines(Path(root), session))
        except (OSError, ValueError, AttributeError):
            pass
    from iaso import caseflow
    from iaso.understand import issues

    # SR-656, SR-657: the cases iaso stopped on, then the landed fixes only the owner's screen
    # shows, each kind in one question at the owner's next turn; SR-654: a case's own question
    picked = _picked(Path(root))
    for ask_of, kind, words in (
            (caseflow.ask_stopped, "model-pick", "the defects iaso stopped on wait for the "
                                                 "owner's pick"),
            (caseflow.ask_screen, "seen", "landed fixes only the owner can see wait for their "
                                          "look"),
            (caseflow.ask_behaviour, "behaviour", "a defect cannot be fixed without the owner's "
                                                  "word"),
            (caseflow.ask_issues, "issues", "defects reported on GitHub wait for the owner's "
                                            "yes"),
            (issues.ask_look, "look", "issues on iaso's GitHub page wait for somebody to look")):
        # building the question marks the case as asked: where nobody is asked it is not built
        check = "ask.model" if kind == "model-pick" else "ask.defects"
        if levels.level(check, root) != levels.BLOCK:
            continue
        ask = ask_of(Path(root), session, picked, rows)
        if ask:
            labels = "; ".join(f"{o['label']} ({o['description']})" for o in ask["options"])
            key = hashlib.sha256(ask["question"].encode()).hexdigest()[:12]
            out.append((f"{kind}:{key}",
                        f"iaso: {words}. Ask once with the question tool, the question text "
                        f"exactly as: {ask['question']} Options (label exactly, with its "
                        f"description): {labels}. Nothing else to do: iaso goes on by itself on "
                        "the answer."))
    out.extend(caseflow.listed(Path(root), session, rows))
    open_rows, resolved = summary.open_cases(root)
    if open_rows:
        out.append((f"cases:{len(open_rows)}:{resolved}",
                    summary.cases_text(open_rows, resolved, workflow,
                                       _level_models(root) if workflow else None)))
    return out


def main(argv: list[str]) -> int:
    import argparse

    parser = argparse.ArgumentParser(prog="python -m iaso.boundary.landing")
    parser.add_argument("--head", required=True)
    parser.add_argument("--before", required=True)
    parser.add_argument("--checked", action="store_true")
    parser.add_argument("--unheld", default="")
    parser.add_argument("--merged-by")
    args = parser.parse_args(argv)
    root = Path(_git(Path.cwd(), "rev-parse", "--show-toplevel").strip())
    from iaso.background import landing_job

    with landing_job(root):
        land(root, args.head, args.before, checked=args.checked, merged_by=args.merged_by,
             unheld=[c for c in args.unheld.split(",") if c])
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
