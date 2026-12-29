"""Exactly one full-suite run per merge-check (sp3 4, SR-048; R5; KEEP failure policy).

The decision comes before anything runs:

- a passing full run whose tree identity (``head_tree`` plus the dirty digest) and
  environment (key and identity) equal the current ones is reused: nothing runs;
- otherwise a run is needed when ``full verification pending`` holds or a touched acceptance
  test is unverified, unless an owner waiver pins this exact change;
- when needed and allowed (``run_full``), the runner is called ONCE. Its own failure policy
  reruns a failed node once on the same tree (flaky); nothing else is rerun, and a red run is
  never repeated in this invocation.

On a green report, ``record_merge_evidence`` appends one ``merge-evidence`` entry pinning the
run, the tree and the environment (concept 7.5 evidence promotion).
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
from typing import Any

Runner = Callable[[Any], Any]

# SR-108: the steps a merge check says it is on
STEP_DECIDE = "checking the earlier full run"
STEP_RUN = "running the full suite"
STEP_DELTA = "running the tests the change since the last green full run affects"


def _say(core: Any, step: str) -> None:
    """Name the step on the merge check's progress line (nothing outside a progress scope
    changes: the reporter is the enclosing execution's, or a new quiet one)."""
    from iaso import progress

    reporter, owned = progress.acquire(core.root, "merge-check")
    reporter.update(step)
    if owned:
        reporter.done()


def default_runner(core: Any) -> Any:
    """``iaso tests run --full``, in this process (its pytest runs as one child)."""
    from iaso.verify import open_verify

    return open_verify(core).run(full=True)


def latest_full_run(core: Any) -> Mapping[str, Any] | None:
    """The latest full ``test-run`` payload that was not discarded, or None."""
    latest = None
    for entry in core.log_read("evidence", kinds=["test-run"]):
        payload = entry.payload
        if payload.get("full") and not payload.get("discarded"):
            latest = payload
    return latest


def live_failures(ids: Sequence[str], core: Any) -> list[str]:
    """``ids`` without those of a frozen part (SR-380, DEC-404): a test there counts in no hold."""
    from iaso.frozen import is_frozen

    return [i for i in ids if not is_frozen(core.config, i)]


def _live_nodes(payload: Mapping[str, Any], core: Any | None) -> list[Mapping[str, Any]]:
    nodes = payload.get("nodes") or []
    if core is None:
        return list(nodes)
    from iaso.frozen import is_frozen

    return [n for n in nodes
            if not is_frozen(core.config, str(n.get("id") or n.get("nodeid") or ""))]


def clean_pass(payload: Mapping[str, Any], core: Any | None = None) -> bool:
    """A full run that collected cleanly, ran tests, and passed every one of them (a test in a
    frozen part counts for nothing: DEC-404)."""
    from iaso.verify.evidence import GOOD_OUTCOMES

    if isinstance(payload.get("external"), Mapping):   # SR-627: GitHub CI or the cloud runner
        return payload["external"].get("passed") is True and not payload.get("discarded")
    nodes = _live_nodes(payload, core)
    return bool(nodes and payload.get("exit_status") in (0, 1)
                and not payload.get("collection_errors") and not payload.get("aborted")
                and not payload.get("timeout") and not payload.get("discarded")
                and all(n.get("outcome") in GOOD_OUTCOMES for n in nodes))


def completed_red(payload: Mapping[str, Any], core: Any | None = None) -> bool:
    """A full run that collected cleanly and finished, with at least one failing test outside
    the frozen parts (DEC-404)."""
    from iaso.verify.evidence import GOOD_OUTCOMES

    if isinstance(payload.get("external"), Mapping):   # SR-627
        return payload["external"].get("passed") is False and not payload.get("discarded")
    nodes = _live_nodes(payload, core)
    return bool(nodes and not payload.get("collection_errors") and not payload.get("aborted")
                and not payload.get("timeout") and not payload.get("discarded")
                and any(n.get("outcome") not in GOOD_OUTCOMES for n in nodes))


def current_identity(core: Any, verify: Any) -> dict[str, Any]:
    from iaso.verify.evidence import tree_identity

    return {"tree": tree_identity(core.root),
            "env": {"env_key": verify.env_key(), "identity": verify.identity(compute=True)}}


def identical(payload: Mapping[str, Any], now: Mapping[str, Any]) -> bool:
    tree, env = payload.get("tree") or {}, payload.get("env") or {}
    return (bool(tree.get("head_tree")) and tree.get("head_tree") == now["tree"]["head_tree"]
            and tree.get("dirty") == now["tree"]["dirty"]
            and env.get("env_key") == now["env"]["env_key"]
            and env.get("identity") == now["env"]["identity"])


def verdict_of(result: Any, core: Any | None = None) -> str:
    if result is None:
        return "not-run"
    if getattr(result, "discarded", None):
        return "discarded"
    if getattr(result, "timed_out", False):
        return "timed out"
    if getattr(result, "aborted", None) or getattr(result, "collection_errors", None):
        return "aborted"
    failed = list(getattr(result, "failed", None) or ())
    return "failed" if (live_failures(failed, core) if core is not None else failed) else "passed"


def _off_index(root: Any, *, include_records: bool = False) -> list[str] | None:
    """The working files the tests can see that differ from the index (None: git cannot tell)."""
    from iaso.verify.evidence import _CACHE_PARTS, _git

    tracked = _git(root, "diff", "--name-only", "-z")
    untracked = _git(root, "ls-files", "--others", "--exclude-standard", "-z")
    if tracked is None or untracked is None:
        return None

    def paths(raw: str, records: bool) -> list[str]:
        return [path for path in raw.split("\0")
                if path and (records or not path.startswith(".iaso/"))
                and not _CACHE_PARTS & set(path.split("/"))]

    # git's own temporary files, left at the top when a merge is killed, are no part of the code
    return sorted({*paths(tracked, include_records),
                   *(p for p in paths(untracked, False) if not p.startswith(".merge_file_"))})


def _differs_from_index(root: Any, *, include_records: bool = False) -> bool:
    """Whether the working files the tests can see differ from the index."""
    return _off_index(root, include_records=include_records) != []


# report-bfc940e8: why the merge check counted no full run, one plain sentence each
NOT_COUNTED_OFF_INDEX = ("this checkout holds uncommitted files ({paths}), "
                         "so a full run recorded elsewhere is not taken as a run of it: commit "
                         "them, remove them or list them in .gitignore")
NOT_COUNTED_NO_TREE = "git could not write the merged tree (a conflict is still open)"
NOT_COUNTED_RED = "the latest full run of exactly this code failed (run {run})"
NOT_COUNTED_DIRTY = ("no checkout of this repository has a passing full run of exactly this "
                     "code; the latest full run was made while files were still uncommitted, "
                     "and such a run never counts: if it was this branch's, run it again with "
                     "everything committed")
NOT_COUNTED_ENV = ("the full run of this code was made in another Python environment than "
                   "this checkout uses")
NOT_COUNTED_NONE = "no checkout of this repository has a passing full run of exactly this code"


def _without_records(root: Any, tree: Any) -> str | None:
    """The top of ``tree`` without ``.iaso``, as ``tree_identity``'s ``dirty`` leaves it out:
    records repinned after the tests passed are the same code."""
    from iaso.verify.evidence import _git

    if not tree:
        return None
    listing = _git(root, "ls-tree", str(tree))
    if listing is None:
        return None
    return "\n".join(line for line in listing.splitlines()
                     if line.split("\t", 1)[-1] != ".iaso")


# --------------------------------------------------------------------------- after main moves

DELTA_MARK = rb'"extends"\s*:'   # a covering run that brings a green full run up to date
DELTA_BUDGET_S = 86400.0         # every covering test: such a run is never cut to a turn budget
_ANCESTORS = 400                 # how far back in HEAD's history a full run's tree is looked for


def _paths_between(root: Any, tree: Any, other: Any) -> list[str] | None:
    """The paths that differ between two trees, outside ``.iaso/`` (records repinned after the
    tests passed are the same code), except a pyproject.toml whose only change is its version;
    None when git cannot tell."""
    from iaso.verify.evidence import _git
    from iaso.verify.select import is_pyproject, without_version

    out = _git(root, "diff", "--name-only", "--no-renames", "-z", str(tree), str(other))
    if out is None:
        return None

    def version_only(path: str) -> bool:   # the landing's version bump changes no test
        if not is_pyproject(path):
            return False
        old, new = _git(root, "show", f"{tree}:{path}"), _git(root, "show", f"{other}:{path}")
        return old is not None and new is not None and without_version(old) == without_version(new)

    return sorted(p for p in out.split("\0")
                  if p and not p.startswith(".iaso/") and not version_only(p))


def _delta_inputs(core: Any, paths: Sequence[str]) -> list[str]:
    return list(dict.fromkeys([*paths, *core.config.verify.delta_tests]))


def _evidence_tree(core: Any, tree: str | None) -> str | None:
    # Repository-wide tests may inspect tracked records and logs as well as source.
    if core.config.verify.delta_tests:
        return tree or None
    return _without_records(core.root, tree)


def _delta_selection(core: Any, verify: Any, paths: Sequence[str]) -> Any:
    """The covering tests of ``paths``, every one of them, or None when only a full run will do:
    shared test infrastructure changed, a source file has no covering test, or nothing is
    selected. shortcut: a change only to files no test covers (docs) needs a full run; let it
    count with no run once such a change is common after main moves."""
    selection = verify.select(_delta_inputs(core, paths), budget_s=DELTA_BUDGET_S)
    if selection.infra_changed or selection.unknown_coverage or selection.deferred \
            or not selection.nodes:
        return None
    if not set(core.config.verify.delta_tests).issubset(selection.nodes):
        return None
    return selection


def _same_env(verify: Any, payload: Mapping[str, Any], env_now: dict[str, Any] | None
              ) -> tuple[bool, dict[str, Any] | None]:
    if isinstance(payload.get("external"), Mapping):
        return True, env_now   # SR-627: an outside run counts on whatever machine it ran
    if env_now is None:
        env_now = {"env_key": verify.env_key(), "identity": verify.identity(compute=True)}
    env = payload.get("env") or {}
    return all(env.get(k) == v for k, v in env_now.items()), env_now


def delta_plan(core: Any, verify: Any, now: Mapping[str, Any]
               ) -> tuple[Mapping[str, Any], list[str]] | None:
    """SR-254 (owner, 2026-11-12, DEC-549): ``(base, paths)`` when a green full run of an earlier
    tree of this branch (any checkout, same environment, the newest such run) can count for the
    current clean tree once the covering tests of ``paths``, what differs since, pass; else None
    (a full run is needed)."""
    from iaso.log import full_runs_of_every_checkout
    from iaso.normalize import canonical_json, sha256_bytes
    from iaso.verify.evidence import _git

    root = core.root
    tree = now["tree"]
    if tree.get("dirty") != sha256_bytes(canonical_json([])) or not tree.get("head_tree"):
        return None
    trees = set((_git(root, "log", "--format=%T", f"-n{_ANCESTORS}", "HEAD") or "").split())
    env_now = None
    for entry in full_runs_of_every_checkout(core.paths):
        payload = entry.payload
        run_tree = payload.get("tree") or {}
        if run_tree.get("head_tree") not in trees or run_tree.get("head_tree") == \
                tree["head_tree"] or run_tree.get("dirty") != tree["dirty"]:
            continue
        same, env_now = _same_env(verify, payload, env_now)
        if not same:
            continue
        if not clean_pass(payload, core):
            return None                      # the newest full run of this branch decides
        paths = _paths_between(root, run_tree["head_tree"], tree["head_tree"])
        if paths is None or _delta_selection(core, verify, paths) is None:
            return None
        return payload, paths
    return None


def run_delta(core: Any, verify: Any, base: Mapping[str, Any], paths: Sequence[str]) -> Any:
    """Run the covering tests of ``paths`` once, every one, recorded as extending ``base``."""
    import sys

    print(f"iaso: running the tests that {len(paths)} changed path(s) since the green full run "
          f"{base.get('run_id')} affect (main moved; no new full run)", file=sys.stderr,
          flush=True)
    return verify.run(changed=_delta_inputs(core, paths), budget_s=DELTA_BUDGET_S, extends={
        "run_id": base.get("run_id"), "tree": (base.get("tree") or {}).get("head_tree"),
        "changed": list(paths)})


def _delta_of_merged_tree(core: Any, verify: Any, merged: str, clean: str,
                          env_now: dict[str, Any] | None) -> Mapping[str, Any] | None:
    """A green covering run of the merged tree that extends a green full run (``run_delta``),
    recorded in any checkout: it counts as that tree's full run when the paths it was given are
    still exactly what differs since the full run's tree and it ran every covering test of
    them. The newest such run decides."""
    from iaso.log import full_runs_of_every_checkout

    root = core.root
    for entry in full_runs_of_every_checkout(core.paths, DELTA_MARK):
        payload = entry.payload
        extends, tree = payload.get("extends") or {}, payload.get("tree") or {}
        if not extends or tree.get("dirty") != clean \
                or _evidence_tree(core, tree.get("head_tree")) != merged:
            continue
        same, env_now = _same_env(verify, payload, env_now)
        if not same:
            continue
        if not clean_pass(payload, core):
            return None
        paths = _paths_between(root, extends.get("tree"), tree.get("head_tree"))
        if paths is None or paths != sorted(extends.get("changed") or ()):
            continue
        base = next((e.payload for e in full_runs_of_every_checkout(core.paths)
                     if e.payload.get("run_id") == extends.get("run_id")), None)
        if base is None or not clean_pass(base, core) \
                or (base.get("tree") or {}).get("head_tree") != extends.get("tree"):
            continue
        selection = _delta_selection(core, verify, paths)
        ran = {str(n.get("id") or n.get("nodeid") or "").split("::", 1)[0]
               for n in payload.get("nodes") or ()}
        if selection is None or any(n.split("::", 1)[0] not in ran for n in selection.nodes):
            continue
        return payload
    return None


_WHY_NOT: dict[str, str] = {}   # per checkout: why the last look counted no full run


def why_not_counted(core: Any) -> str:
    """One plain sentence on why the last ``run_of_merged_tree`` of this checkout counted no
    run; empty when it counted one or was never asked."""
    return _WHY_NOT.get(str(core.root), "")


def run_of_merged_tree(core: Any, verify: Any) -> Mapping[str, Any] | None:
    """``_run_of_merged_tree``, keeping why it counted nothing for ``why_not_counted``."""
    why: list[str] = []
    found = _run_of_merged_tree(core, verify, why)
    _WHY_NOT[str(core.root)] = "" if found is not None else "; ".join(why)
    return found


def _run_of_merged_tree(core: Any, verify: Any, why: list[str]) -> Mapping[str, Any] | None:
    """The green full run of the tree being merged that any checkout of this machine recorded,
    or None (SR-254, report-d188e19d). Each checkout logs its own runs, so main cannot otherwise
    see the one a branch's worktree recorded before it lands.

    The merged tree is the index: the staged result during a merge, the commit after a
    fast-forward. Match all tracked paths when repository-wide tests are configured.
    Otherwise only paths outside ``.iaso/`` must match. Require a clean checkout and the
    same environment. The newest finished run of that tree decides: a later red one
    withdraws an earlier green one.

    ``why`` (a list) receives one plain sentence saying why no run counted (report-bfc940e8:
    a hold that says only "no full run recorded" leaves the owner no way on)."""
    from iaso.normalize import canonical_json, sha256_bytes
    from iaso.verify.evidence import _git

    root = core.root
    off = _off_index(root, include_records=bool(core.config.verify.delta_tests))
    if off != []:
        why.append(NOT_COUNTED_OFF_INDEX.format(
            paths=", ".join((off or ["git could not list them"])[:3])
            + (" ..." if off and len(off) > 3 else "")))
        return None
    merged = _evidence_tree(core, (_git(root, "write-tree") or "").strip())
    if merged is None:
        why.append(NOT_COUNTED_NO_TREE)
        return None
    dirty_run = other_env = False
    first = True
    clean = sha256_bytes(canonical_json([]))  # tree_identity's ``dirty`` with nothing changed
    env_now = None
    from iaso.log import full_runs_of_every_checkout

    for entry in full_runs_of_every_checkout(core.paths):
        payload = entry.payload
        tree = payload.get("tree") or {}
        if not payload.get("full"):
            continue
        if tree.get("dirty") != clean:   # SR-254 EX-20: a run on a dirty tree never counts
            # the newest full run anywhere: made before the commit, its tree is the parent's
            dirty_run = dirty_run or first
            first = False
            continue
        first = False
        if _evidence_tree(core, tree.get("head_tree")) != merged:
            continue
        same, env_now = _same_env(verify, payload, env_now)
        if not same:
            other_env = True
            continue
        if clean_pass(payload, core):
            return payload
        if completed_red(payload, core):
            why.append(NOT_COUNTED_RED.format(run=payload.get("run_id")))
            return None
    # SR-254, DEC-549: main moved since the branch's green full run; its covering run counts
    found = _delta_of_merged_tree(core, verify, merged, clean, env_now)
    if found is None:
        why.append(NOT_COUNTED_DIRTY if dirty_run else NOT_COUNTED_ENV if other_env
                   else NOT_COUNTED_NONE)
    return found


def full_run(core: Any, verify: Any, *, pending: bool, reasons: list[str], unverified: bool,
             waived: bool, run_full: bool, runner: Runner | None) -> dict[str, Any]:
    """Decide, reuse or run once. Returns ``{needed, ran, reused, run_id, verdict, reasons,
    identity}``; ``identity`` is the current tree and environment."""
    _say(core, STEP_DECIDE)
    now = current_identity(core, verify)
    out: dict[str, Any] = {"needed": False, "ran": False, "reused": False, "run_id": None,
                           "verdict": "not-run", "reasons": list(reasons),
                           "waived": waived, "identity": now}
    latest = latest_full_run(core)
    from iaso.verify.evidence import _git

    # The ordinary dirty digest ignores records. Repository-wide checks can read them.
    matching_records = not core.config.verify.delta_tests or _git(
        core.root, "diff", "--name-only", "HEAD", "--", core.paths.iaso.name) == ""
    if matching_records and latest is not None and clean_pass(latest, core) and identical(latest,
                                                                                          now):
        out.update({"reused": True, "run_id": latest.get("run_id"), "verdict": "passed"})
        return out
    if matching_records and latest is not None and completed_red(latest, core) \
            and identical(latest, now):
        # the same tree and environment already failed: repeating it only delays the same
        # answer (a push must not rerun a multi-minute suite to fail again)
        from iaso.verify.evidence import GOOD_OUTCOMES as GOOD

        out.update({"reused": True, "run_id": latest.get("run_id"), "verdict": "failed",
                    "needed": bool((pending or unverified) and not waived),
                    "failed": [n.get("id") or n.get("nodeid") or ""
                               for n in _live_nodes(latest, core)
                               if n.get("outcome") not in GOOD][:50]})
        return out
    out["needed"] = bool((pending or unverified) and not waived)
    if latest is not None and not out["needed"]:
        out["run_id"] = latest.get("run_id")  # the run that satisfied full verification
    if not out["needed"] or not run_full:
        return out
    plan = delta_plan(core, verify, now) if matching_records else None
    if plan is not None:     # SR-254, DEC-549: only what changed since a green full run
        _say(core, STEP_DELTA)
        result = run_delta(core, verify, *plan)
        out.update({"ran": True, "delta": plan[0].get("run_id"),
                    "run_id": getattr(result, "run_id", None),
                    "verdict": verdict_of(result, core),
                    "failed": live_failures(list(getattr(result, "failed", None) or []),
                                            core)[:50]})
        return out
    _say(core, STEP_RUN)
    import sys
    print(f"iaso: {STEP_RUN} (no earlier passing run matches this tree; this can take "
          "minutes)", file=sys.stderr, flush=True)
    result = (runner or default_runner)(core)  # the ONE run: never repeated below
    out.update({"ran": True, "run_id": getattr(result, "run_id", None),
                "verdict": verdict_of(result, core),
                "failed": live_failures(list(getattr(result, "failed", None) or []), core)[:50]})
    if out["verdict"] == "aborted":
        out["aborted"] = str(getattr(result, "aborted", None) or "collection errors")
    return out


def record_merge_evidence(core: Any, payload: Mapping[str, Any]) -> str | None:
    """Append one ``merge-evidence`` entry unless the latest one pins the same merge.
    Returns the entry digest (the existing one when it is a repeat)."""
    keys = ("base", "fork", "head", "head_tree", "dirty", "full_run", "touched", "confirmed")
    from iaso.normalize import scrub_paths

    payload = scrub_paths(dict(payload), core.root)   # what is stored is what is compared
    last = None
    for entry in core.log_read("evidence", kinds=["merge-evidence"]):
        last = entry
    if last is not None and all(last.payload.get(k) == payload.get(k) for k in keys):
        return last.digest
    entry = core.log_append("evidence", "merge-evidence", dict(payload))
    return getattr(entry, "digest", None)


def record_external(core: Any, commit: str, *, source: str, run: str, passed: bool,
                    failed: Sequence[str] = ()) -> dict[str, Any]:
    """SR-627, DEC-931, DEC-933: record a full run made outside this machine (``source``:
    github or runner) of ``commit`` as a full run of its tree, for the merge check. No test
    rows: the outside run's tests count only as this one verdict."""
    from iaso.normalize import canonical_json, sha256_bytes
    from iaso.verify.evidence import _git

    sha = (_git(core.root, "rev-parse", "--verify", "--quiet", f"{commit}^{{commit}}") or "")
    tree = (_git(core.root, "rev-parse", "--verify", "--quiet", f"{commit}^{{tree}}") or "")
    if not sha.strip() or not tree.strip():
        raise ValueError(f"no commit {commit} in this repository")
    payload = {"run_id": f"{source}-{run}", "full": True,
               "tree": {"head": sha.strip(), "head_tree": tree.strip(),
                        "dirty": sha256_bytes(canonical_json([]))},
               "env": {"external": source},
               "external": {"source": source, "run": str(run), "commit": sha.strip(),
                            "passed": bool(passed), "failed": list(failed)[:50]},
               "nodes": [], "exit_status": 0 if passed else 1, "collection_errors": []}
    core.log_append("evidence", "test-run", payload)
    return payload


def github_verdict(root: Any, commit: str) -> tuple[str, bool, list[str]]:
    """``(run, passed, failed jobs)`` of GitHub's checks of ``commit``, read with ``gh``;
    ValueError when there are none or one has not finished (DEC-931: every job must pass)."""
    import json
    import subprocess

    out = subprocess.run(["gh", "api", f"repos/{{owner}}/{{repo}}/commits/{commit}/check-runs",
                          "--paginate", "--jq", ".check_runs[]"], cwd=root, capture_output=True,
                         text=True, timeout=60)
    if out.returncode != 0:
        raise ValueError(f"gh could not read the checks of {commit}: {out.stderr.strip()[:200]}")
    runs = [json.loads(line) for line in out.stdout.splitlines() if line.strip()]
    if not runs:
        raise ValueError(f"GitHub has no checks of {commit}")
    waiting = [r.get("name") for r in runs if r.get("status") != "completed"]
    if waiting:
        raise ValueError(f"GitHub's run of {commit} has not finished: {', '.join(waiting)}")
    failed = [str(r.get("name")) for r in runs if r.get("conclusion") != "success"]
    run = str(max(r.get("id") or 0 for r in runs))
    return run, not failed, failed


RUNNER_RUN = re.compile(r"vm-run\.[A-Za-z0-9]+")
_RUNNER_HEAD = re.compile(r'test "\$\(git rev-parse HEAD\)" = "([0-9a-f]{40})"')
_RUNNER_SPLIT = "==iaso-runner-output=="


def runner_fetch(root: Any, run: str) -> tuple[str, str]:
    """``(commit, the run's log and pytest output)`` of the cloud runner's run ``run``, read by
    iaso itself from the runner (DEC-933, owner: "iaso fetches it itself"): the commit from the
    run's own script, which checks it out, and the log and output beside it. The command that
    reaches the runner is this machine's ``git config iaso.runner`` (a prefix taking the remote
    command last), never a file a session hands over."""
    import shlex
    import subprocess

    if not RUNNER_RUN.fullmatch(run):
        raise ValueError(f"not a runner run id: {run!r} (vm-run.<letters and digits>)")
    prefix = subprocess.run(["git", "config", "--get", "iaso.runner"], cwd=root,
                            capture_output=True, text=True).stdout.strip()
    if not prefix:
        raise ValueError("no runner set: the owner sets git config iaso.runner '<command that "
                         "runs its last argument on the runner>'")
    try:
        out = subprocess.run([*shlex.split(prefix),
                              f"cat {run}.sh && echo {_RUNNER_SPLIT} && cat {run}.log {run}.out"],
                             cwd=root, capture_output=True, text=True, timeout=300)
    except subprocess.TimeoutExpired:
        raise ValueError(f"the runner gave no answer in 5 minutes, so {run} was not read; is it "
                         "switched on?") from None
    script, sep, text = out.stdout.partition(_RUNNER_SPLIT)
    if out.returncode != 0 or not sep:
        # report-7173351b: a machine that is off answers with ssh's own words
        raise ValueError(f"could not read {run} from the runner. If the machine is switched off, "
                         "start it and run this again. It said: "
                         + (" ".join(out.stderr.split())[-200:] or "nothing"))
    head = _RUNNER_HEAD.search(script)
    if head is None:
        raise ValueError(f"{run}'s script names no commit it checked out")
    return head.group(1), text


def runner_verdict(text: str) -> tuple[bool, list[str]]:
    """``(passed, failed tests)`` of a runner run's log and output: the run's own line
    ``took N min, exit N`` decides (a quiet green pytest run prints no summary line), the
    FAILED and ERROR lines name the failures; ValueError when that line is missing (the run
    did not finish)."""
    ended = re.search(r"took \d+ min, exit (\d+)", text)
    if ended is None:
        raise ValueError("the run has no 'took N min, exit N' line: it did not finish")
    failed = list(dict.fromkeys(line.split(" ", 1)[1].split(" - ")[0]
                                for line in text.splitlines()
                                if line.startswith(("FAILED ", "ERROR "))))
    return ended.group(1) == "0" and not failed, failed
