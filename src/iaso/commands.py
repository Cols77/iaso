"""CORE commands: init, show, link, repin, validate, status, brief, explain (alias why); approve,
revoke and relay are refused as gone (SR-210)."""

from __future__ import annotations

import argparse
import contextlib
import sys
from collections.abc import Callable
from datetime import UTC
from pathlib import Path
from typing import Any

from iaso.cliutil import EXIT_REFUSED, EXIT_USAGE, add_common, emit, resolve_root
from iaso.paths import is_checkout
from iaso.present.owner_text import capped_join

CONFIG_TEMPLATE = """\
# iaso configuration. Every key is optional; the defaults are shown commented out.
# A list given here replaces the default list.
# source_dirs: [src, tests]      # unset: also any code file outside tests, docs and dot dirs
# test_dirs: [tests]
# verify:
#   turn_budget_s: 60
#   hard_limit_factor: 1.5
#   fill_fraction: 0.65        # estimates (scaled by observed pace) fill 65 % of the budget
#   sample_size: 10
#   default_test_s: 1.0
#   workers: 0                 # 0 = no -n; at most 2
#   flaky_rerun: true
#   infra_globs: ["**/conftest.py", pyproject.toml, uv.lock, pytest.ini, tox.ini, setup.cfg]
# hooks:
#   hard_limit_s: 90           # the watchdog cuts a hook here; at most 119 (host timeouts 120 s)
#   budget_ms: {session_start: 60000, prompt: 60000, stop: 60000, post_edit: 15000}
#   brief_lines: 30
#   prompt_lines: 20
#   prompt_tokens: 500         # per-prompt injection budget; records once per session
#   summary_proposed_cap: 3    # records shown in full per summary
# approve:
#   affirmations: [ok, okay, yes, approve, approved, confirm, confirmed, agreed, lgtm,
#                  go ahead, sounds good]
# judgment:
#   backend: judge                 # judge | disabled; none set: judging raises an error
#   hook_timeout_ms: 800
# escalation: {max_requirements: 3, max_features: 1, diff_lines: 400, diff_files: 10}
# trace:
#   exempt: []                 # retired (SR-200): ignored, only owned source passes
"""

CLAIMS_TEMPLATE = """\
# SR: trailer policy (iaso trailers check-msg, iaso claims check).
require_trailer: false
# Extra exempt globs (the defaults .iaso/**, docs/**, .claude/**, uv.lock, .gitignore and
# .gitattributes always apply).
exempt: []
# NC-backed baseline of undeclared paths; it may only shrink: [{commit, path, nc}]
baseline: []
"""

def _gitignore_lines() -> tuple[str, ...]:
    """SR-376, SR-321: the local kinds (DEC-116's owner words among them), then telemetry."""
    from iaso.log import LOCAL_KINDS

    return ("cache/", "session/", "wt/", "test_map.txt", "view/", "judge.json",
            *(f"log/{kind}/" for kind in sorted(LOCAL_KINDS)), "log/judgment/*.json")


GITIGNORE_LINES = _gitignore_lines()
GITATTRIBUTES_LINES = ("log/*.jsonl merge=union",)
RECORD_DIRS = ("intents", "requirements", "decisions", "features", "ncs")


def _ensure_lines(path: Path, lines: tuple[str, ...]) -> bool:
    """Create ``path`` with ``lines`` or append the missing ones. True when it changed."""
    if path.exists():
        current = path.read_text(encoding="utf-8")
        present = {line.strip() for line in current.splitlines()}
        missing = [line for line in lines if line not in present]
        if not missing:
            return False
        prefix = "" if current.endswith("\n") or not current else "\n"
        with path.open("a", encoding="utf-8", newline="\n") as handle:
            handle.write(prefix + "\n".join(missing) + "\n")
        return True
    path.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    return True


def init_repo(root: Path) -> list[str]:
    """Create ``.iaso/`` in ``root``; idempotent. Returns the paths created or changed."""
    from iaso.paths import IasoPaths

    paths = IasoPaths(root)
    changed: list[str] = []
    for directory in (*(paths.iaso / d for d in RECORD_DIRS), paths.log_dir):
        if not directory.is_dir():
            directory.mkdir(parents=True, exist_ok=True)
            changed.append(directory.relative_to(root).as_posix() + "/")
    for path, content in ((paths.config, CONFIG_TEMPLATE), (paths.claims, CLAIMS_TEMPLATE)):
        if not path.exists():
            path.write_text(content, encoding="utf-8", newline="\n")
            changed.append(path.relative_to(root).as_posix())
    for path, lines in ((paths.iaso / ".gitignore", GITIGNORE_LINES),
                        (paths.iaso / ".gitattributes", GITATTRIBUTES_LINES)):
        if _ensure_lines(path, lines):
            changed.append(path.relative_to(root).as_posix())
    # one file per log entry under .iaso/log/<kind>/ (SP6 6.5): no JSONL file is created;
    # GITATTRIBUTES_LINES keeps merge=union for legacy files during the transition
    return changed


SCAFFOLD_FILES = (".iaso/.gitignore", ".iaso/.gitattributes", ".iaso/config.yaml",
                  ".iaso/claims.yaml")


def _scaffold_edited(root: Path) -> set[str] | None:
    """The tracked scaffold files holding an uncommitted change of someone's own, which init
    leaves uncommitted; None when git cannot tell."""
    from iaso import log

    try:
        return {p for p, untracked in log._status(root, SCAFFOLD_FILES).items() if not untracked}
    except Exception:  # noqa: BLE001 - init itself goes on
        return None


# --------------------------------------------------------------------------- commands


def _parser(command: str, description: str) -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog=f"iaso {command}", description=description)
    add_common(parser)
    return parser


PONYTAIL_LINE = ("iaso: the ponytail plugin is not installed; install it for IASO's full "
                 "capabilities (it helps the agent push back on more than is needed)")


def _ponytail_line() -> list[str]:
    """SR-572: one line recommending ponytail while the host's plugin registry lacks it."""
    import json
    import os

    base = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
    try:
        plugins = json.loads((base / "plugins" / "installed_plugins.json")
                             .read_text(encoding="utf-8")).get("plugins", {})
    except (OSError, ValueError, AttributeError):
        plugins = {}
    return [] if any(str(k).split("@")[0] == "ponytail" for k in plugins) else [PONYTAIL_LINE]


def _git_refuses(root: Path) -> str:
    """Git's own words when it will not work in ``root`` (a folder another user owns: "dubious
    ownership", with the command that allows it), else ""."""
    import subprocess

    try:
        done = subprocess.run(["git", "rev-parse", "--git-dir"], cwd=root, capture_output=True,
                              text=True, encoding="utf-8", errors="replace", timeout=30)
    except (OSError, subprocess.SubprocessError) as exc:
        return str(exc)
    return done.stderr.strip() if done.returncode else ""


def _git_summary(root: Path) -> list[str]:
    """What init changed in git, in one line (report-ebbc0d63: it was not said)."""
    from iaso.boundary import premerge
    from iaso.present import owner_text

    names = [name for name in ("pre-commit", "commit-msg", "prepare-commit-msg", "post-commit",
                               "pre-merge-commit", "post-merge", "pre-push")
             if (path := premerge.hook_path(root, name)).is_file()
             and f"# iaso {name} hook" in path.read_text(encoding="utf-8", errors="replace")]
    no_ff = (owner_text.INIT_GIT_NO_FF.format(branch=premerge.default_branch_of(root))
             if premerge.ff_hold_state(root) else "")
    return [owner_text.INIT_GIT.format(hooks=", ".join(names), no_ff=no_ff)] if names else []


def cmd_init(command: str, argv: list[str]) -> int:
    parser = _parser(command, "Adopt this repository: create .iaso/ (idempotent).")
    args = parser.parse_args(argv)
    root = resolve_root(args.root)
    is_git = is_checkout(root)
    if is_git and (refused := _git_refuses(root)):
        from iaso.present import owner_text

        print(owner_text.INIT_GIT_REFUSED.format(said=refused), file=sys.stderr)
        return 1
    edited = _scaffold_edited(root) if is_git else None
    changed = init_repo(root)
    if edited is not None:
        # the ignore file and the rest of the scaffold ride this command's records commit, so
        # branches and worktrees ignore the local state too
        from iaso import log

        for rel in SCAFFOLD_FILES:
            if rel not in edited and (root / rel).is_file():
                log.note_write(root, root / rel, new=True)
    # sp6 7.1, 10 (R15, R17): adopting a repository also sets up the record merge driver
    # and the quick merge check (no test run) in git, when it is a git repository
    from iaso import launcher
    from iaso.hosts.claude_code.install import git_adoption

    git_lines: list[str] = []
    plugin = launcher.plugin_root() is not None
    if is_git:
        if plugin:
            # SP7 4.5 (SR-083): under the plugin init also writes the commit check, each hook
            # calling the user-level launcher; nothing under .claude/ is written
            from iaso.hosts.claude_code.install import commit_msg_adoption

            commit_msg_adoption(root, sys.executable, git_lines)
        git_adoption(root, sys.executable, git_lines, False)
        git_lines = [line for line in git_lines if not line.endswith("unchanged")]
    if plugin and not args.as_json:
        from iaso.present import owner_text

        kept = [line for line in git_lines if "was kept" in line or "not installed" in line]
        summary = [owner_text.INIT_DONE if is_git else owner_text.INIT_NO_GIT] + kept
        if len(git_lines) > len(kept):
            summary += _git_summary(root)
        if changed or git_lines:
            summary.append(owner_text.INIT_RESTART)
        from iaso.config import load_config

        try:
            config = load_config(root)
            backend = str(config.judgment.backend).strip().lower()
            guarded = bool(config.merge.guard_main)
        except Exception:  # an unreadable config is reported by the commands that need it
            backend, guarded = "", False
        if guarded:     # report-bc8932e2: the guard and the worktree flow are explained up front
            summary.append(owner_text.INIT_GUARD)
        if backend != "judge":
            summary.append(owner_text.INIT_JUDGE_UNSET)
        emit(summary + _ponytail_line(), False)
        return 0
    if args.as_json:
        emit({"root": str(root), "changed": changed, "git": git_lines}, True)
    elif changed or git_lines or not is_git:
        from iaso.present import owner_text

        emit([f"iaso: created {c}" for c in changed] + git_lines
             + ([] if is_git else [owner_text.INIT_NO_GIT]), False)
    else:
        print("iaso: already initialized")
    if not args.as_json:
        for line in _ponytail_line():
            print(line)
    return 0


def _core(args: argparse.Namespace):
    from iaso.api import open_core

    return open_core(resolve_root(args.root))


def cmd_link(command: str, argv: list[str]) -> int:
    from iaso.links import LinkError, LinkUsageError, live_examples, parse_cli_target

    parser = _parser(command, "Add a hash-pinned link from a record to a record or file.")
    parser.add_argument("source", help="source record ID")
    parser.add_argument("kind", help="derives_from, decides, upstream, relates_to, "
                        "implemented_by, verified_by, corrects, supersedes")
    parser.add_argument("target", help="record ID or repository-relative path")
    parser.add_argument("--example", default=None, help="EX-n or AC-n (verified_by)")
    args = parser.parse_args(argv)
    core = _core(args)
    try:
        target = parse_cli_target(args.target)
        live = live_examples(core, target.record, args.source) if (
            args.kind == "supersedes" and target.record) else []
        link = core.add_link(args.source, args.kind, target, args.example)
    except LinkUsageError as exc:
        print(f"iaso: {exc}", file=sys.stderr)
        return EXIT_USAGE
    except LinkError as exc:
        print(f"iaso: {exc}", file=sys.stderr)
        return 1
    for ex, test in live:  # SR-164: print only, never refuse
        print(f"iaso: {target.record}/{ex} is still verified by {test}: retire the test too "
              f"(iaso unlink; drop it when it covers nothing else)")
    pin = link.pin
    data = {"link": link.id, "kind": link.kind, "target": args.target,
            "pin": None if pin is None else {"from": pin.source, "to": pin.target}}
    emit(data if args.as_json else f"iaso: linked {link.id} {link.kind} {args.target}",
         args.as_json)
    return 0


def cmd_unlink(command: str, argv: list[str]) -> int:
    from iaso.links import LinkError, unlink

    parser = _parser(command, "Remove one link; the links after it move down by one.")
    parser.add_argument("link", help="link id (SR-003#2)")
    parser.add_argument("--note", required=True, help="why the link goes (logged)")
    args = parser.parse_args(argv)
    try:
        result = unlink(_core(args), args.link, args.note)
    except LinkError as exc:
        print(f"iaso: {exc}", file=sys.stderr)
        return 1
    lines = [f"iaso: unlinked {result['link']} {result['kind']} {result['target']}"]
    lines += [f"iaso: {r['from']} is now {r['to']}" for r in result["renumbered"]]
    if result["untested"]:
        lines.append(f"iaso: {args.link.partition('#')[0]} {result['untested']} "
                     f"now has no test")
    emit(result if args.as_json else lines, args.as_json)
    return 0


def cmd_relink(command: str, argv: list[str]) -> int:
    from iaso.links import LinkError, LinkUsageError, parse_cli_target, relink

    parser = _parser(command, "Point one link at a new target, keeping its number, kind and "
                              "example, with fresh pins.")
    parser.add_argument("link", help="link id (SR-003#2)")
    parser.add_argument("target", help="record ID or repository-relative path")
    parser.add_argument("--note", required=True, help="why the link moves (logged)")
    args = parser.parse_args(argv)
    try:
        result = relink(_core(args), args.link, parse_cli_target(args.target), args.note)
    except LinkUsageError as exc:
        print(f"iaso: {exc}", file=sys.stderr)
        return EXIT_USAGE
    except LinkError as exc:
        print(f"iaso: {exc}", file=sys.stderr)
        return 1
    emit(result if args.as_json else
         f"iaso: relinked {result['link']} {result['old']['target']} -> "
         f"{result['new']['target']}", args.as_json)
    return 0


UNJUDGED = ("iaso: the meaning of {n} stale link(s) was not judged ({links}): a plain repin "
            "only refreshes the pin; iaso repin --after-tests <link> reruns the tests and "
            "has a model judge the meaning")


def cmd_repin(command: str, argv: list[str]) -> int:
    from iaso.links import LinkError, renewed_uncommitted, repin, repin_after_tests

    parser = _parser(command, "Refresh link pins (and pin unpinned links). Never confirms.")
    parser.add_argument("selector", nargs="?", help="link id (SR-003#2) or record ID")
    parser.add_argument("--all-stale", action="store_true", help="every stale or unpinned link")
    parser.add_argument("--branch", action="store_true",
                        help="every link this branch made stale, each as with --after-tests")
    parser.add_argument("--after-tests", action="store_true",
                        help="rerun the linked tests and repin only when they pass and a model "
                             "judges the meaning unchanged; refuses otherwise")
    parser.add_argument("--dry-run", action="store_true",
                        help="change nothing (no record file, no log entry) and list what it "
                             "would repin; with --after-tests it asks the models only (judge, "
                             "Sonnet and the Opus diagnosis; no tests, no question)")
    parser.add_argument("--note", default="",
                        help="kept with a plain repin; refused with --after-tests")
    args = parser.parse_args(argv)
    if args.branch and (args.selector or args.all_stale):
        parser.error("--branch takes no link, record ID or --all-stale")
    if not args.selector and not args.all_stale and not args.branch:
        parser.error("name a link id, a record ID, --branch, or --all-stale")
    args.after_tests = args.after_tests or args.branch
    if args.after_tests and not args.branch and (not args.selector or args.all_stale):
        parser.error("--after-tests takes one link id or record ID")
    if args.after_tests and args.note:
        parser.error("--note is not used with --after-tests")
    core = _core(args)
    refused: list[tuple[str, str]] = []
    would: list[tuple[str, str]] = []
    diagnoses: list[dict[str, Any]] = []
    changes: list[dict[str, Any]] = []
    try:
        if args.after_tests:
            from iaso.heavy import heavy

            with heavy(core.root, "iaso repin --after-tests"):
                from iaso import stale
                from iaso.boundary.premerge import branch_stale

                own = stale.own_links(core, stale.current_session(core.root))   # DEC-668
                # one link at a time: a failing test refuses only the links it covers, and
                # tests that passed for one link are reused for the next
                for selector in ([r.link for r in branch_stale(core)] if args.branch
                                 else [args.selector]):
                    outcome = repin_after_tests(core, selector, dry_run=args.dry_run, own=own)
                    changes += outcome.changes
                    refused += outcome.refused
                    would += outcome.would
                    diagnoses += outcome.diagnoses
        else:
            changes = repin(core, args.selector, all_stale=args.all_stale, note=args.note,
                            dry_run=args.dry_run)
            if args.dry_run:   # nothing was written: what it would do is the answer
                would = [(c["link"], "its pin would be refreshed") for c in changes]
                changes = []
    except LinkError as exc:
        print(f"iaso: {exc}", file=sys.stderr)
        return 1
    # a plain repin refreshes pins and asks no model: say so for every link that was stale
    unjudged = ([] if args.after_tests or args.dry_run
                else [c["link"] for c in changes if c.get("old")])
    if unjudged:
        print(UNJUDGED.format(n=len(unjudged), links=", ".join(unjudged)), file=sys.stderr)
    if args.as_json:
        emit({"repinned": changes, "unjudged": unjudged,
              "refused": [{"link": link, "why": why} for link, why in refused],
              "would_repin": [{"link": link, "why": why} for link, why in would],
              "diagnoses": diagnoses}, True)
        return 1 if refused else 0
    for item in diagnoses:   # SR-114: what Opus found for a link Sonnet says changed
        print(_diagnosis_line(item, args.dry_run))
        consequences = item.get("consequences") or []
        for n, option in enumerate(item["options"], start=1):
            print(f"iaso:   {n}. {option}")
            if n <= len(consequences):
                print(f"iaso:      does and leaves undone: {consequences[n - 1]}")
        if item.get("why"):
            print(f"iaso:   why 1: {item['why']}")
    if would:
        emit([f"iaso: would repin {link}: {why}" for link, why in would], False)
    elif changes:
        emit([f"iaso: repinned {c['link']}" for c in changes], False)
    elif not refused:
        print("iaso: nothing to repin")
        if waiting := renewed_uncommitted(core.root):
            print(f"iaso: links were renewed in {', '.join(waiting)} and that is not committed "
                  "yet; the merge check reads what is committed, so commit it")
    for link, why in refused:
        print(f"iaso: refused to repin {link}: {why}", file=sys.stderr)
    return 1 if refused else 0


DIAGNOSIS_LINES = {
    "owner": "iaso: {link} needs the owner{card}: {topic}: {explanation}",
    "reword": "iaso: {link}: reword {record} to agree with its intent: {wording}",
    "back-to-development": "iaso: {link}: send the change back to development: {explanation}",
    "contradicts": "iaso: {link} now contradicts {other}{card}: {topic}: {explanation}",
}


def _diagnosis_line(item: dict[str, Any], dry_run: bool) -> str:
    card = " (question filed)" if item.get("asked") else (
        " (dry run: no question filed)" if dry_run else "")
    return DIAGNOSIS_LINES[item["outcome"]].format(
        link=item["link"], card=card, topic=item["topic"], explanation=item["explanation"],
        record=item["record"], wording=item["proposed_wording"], other=item.get("other", ""))


def _guarded(action: Callable[[], object]) -> int:
    from iaso.approvals import ApprovalError, Declined, Refused

    try:
        action()
    except Refused as exc:
        print(f"iaso: refused: {exc}", file=sys.stderr)
        return 3
    except ApprovalError as exc:
        print(f"iaso: {exc}", file=sys.stderr)
        return 1
    except Declined as exc:
        print(f"{exc}")
        return 0
    return 0


def cmd_gone(command: str, argv: list[str]) -> int:
    """``approve``, ``revoke`` and ``relay``: refused, always, whoever runs them and whatever
    stdin holds (SR-210). The judge approves on the owner's behalf; no approval command exists."""
    del argv
    print(f"iaso: {command} no longer exists; nothing was recorded", file=sys.stderr)
    return EXIT_REFUSED


def cmd_validate(command: str, argv: list[str]) -> int:
    from iaso.merge import merge_check
    from iaso.validate import report

    parser = _parser(command, "Check records, links, logs and approvals. --merge BASE also "
                     "runs the merge-boundary checks (exit 4: waits on a judge or your answer).")
    parser.add_argument("--merge", metavar="BASE", default=None)
    args = parser.parse_args(argv)
    core = _core(args)
    if args.merge is not None and args.as_json:  # one JSON document for both parts
        import contextlib
        import io
        import json

        parts = []
        for step in (lambda: report(core, True)[0],
                     lambda: merge_check(core, args.merge, as_json=True)):
            buffer = io.StringIO()
            with contextlib.redirect_stdout(buffer):
                parts.append((step(), buffer.getvalue()))
        (code, validate_out), (merge_code, merge_out) = parts
        try:
            merge_data = json.loads(merge_out)
        except ValueError:
            merge_data = {"error": merge_out.strip()}
        emit({"validate": json.loads(validate_out), "merge": merge_data}, True)
    else:
        code, _ = report(core, args.as_json)
        if args.merge is None:
            return code
        merge_code = merge_check(core, args.merge, as_json=args.as_json)
    if merge_code == EXIT_USAGE:
        return EXIT_USAGE
    return code or merge_code


def verification_state(core) -> dict | str:
    """VERIFY's state when that lane is built, else ``unavailable`` (spec 12.2)."""
    try:
        from iaso.verify import open_verify
    except ImportError:
        return "unavailable"
    try:
        pending = open_verify(core).full_pending()
    except Exception as exc:  # a missing or failing lane degrades, never fails status
        return {"available": False, "error": str(exc)}
    return {"available": True, "full_pending": pending.pending,
            "full_pending_reasons": list(pending.reasons)}


def acceptance_failures(core, *, statuses=None) -> dict:
    """Requirements whose acceptance tests fail (VERIFY), ``{}`` without that lane."""
    try:
        from iaso.verify import open_verify
    except ImportError:
        return {}
    try:
        return open_verify(core).requirement_failures(statuses=statuses)
    except Exception:  # a missing or failing lane degrades, never fails the command
        return {}


def _failing_text(record_id: str, item: dict) -> str:
    from iaso.merge import failing_line

    return failing_line(record_id, item)


NO_RECORDS = ("no records in this checkout: nothing was checked, so nothing here says the work "
              "is aligned")


def status_data(core) -> dict:
    from iaso.contracts import KIND_PREFIX
    from iaso.present.cards import awaiting_lines, judge_lines
    from iaso.query import retired_ids
    from iaso.store import unreadable

    index = core.index()
    retired = retired_ids(index)   # SR-233: a retired record counts nowhere
    index = {i: r for i, r in index.items() if i not in retired}
    current_statuses = core.status()
    statuses = {i: s for i, s in current_statuses.items() if i not in retired}
    records = dict.fromkeys(KIND_PREFIX, 0)
    for record in index.values():
        records[record.kind] += 1
    requirements = [s for i, s in statuses.items() if index[i].kind == "requirement"]
    confirmation = {"proposed": 0, "confirmed": 0, "unconfirmed-edit": 0}
    for status in statuses.values():
        confirmation[status.confirmation] += 1
    links = {"current": 0, "stale": 0, "dangling": 0, "unpinned": 0, "retired": 0}
    for status in statuses.values():
        for state in status.links:
            links[state.state] += 1
    failing = {i: v for i, v in acceptance_failures(core, statuses=current_statuses).items()
               if i not in retired}
    return {
        "records": records,
        "requirements": {"total": len(requirements),
                         "confirmed": sum(s.confirmation == "confirmed" for s in requirements),
                         "covered": sum(s.covered for s in requirements),
                         "failing": len(failing)},
        "failing": failing,
        "unreadable": unreadable(core),
        "confirmation": confirmation,
        "links": links,
        "stale": [s.link.id for st in statuses.values() for s in st.links if s.state == "stale"],
        "uncovered_examples": {i: list(s.uncovered_examples) for i, s in statuses.items()
                               if s.uncovered_examples and s.confirmation == "confirmed"},
        "awaiting": sorted(i for i, s in statuses.items() if s.confirmation != "confirmed"),
        "awaits_you": awaiting_lines(core, statuses),
        "judge_approved": judge_lines(core, statuses),
        "changed_tests": {i: list(s.changed_tests) for i, s in sorted(statuses.items())
                          if s.changed_tests},
        "verification": verification_state(core),
        "auto_approve": auto_approve_line(core),
    }


def auto_approve_line(core, *, quiet: bool = False) -> str | None:
    """Whether automatic confirmation is on and where that setting comes from: the owner's
    terminal or their typed /iaso auto-approve (SR-115, DEC-016). ``quiet``: None while it
    is off as it always was (never switched, no config.yaml on). Advisory: None on failure."""
    try:
        from iaso.capture.autoapprove import auto_approve_state, state_line

        state = auto_approve_state(core)
        if quiet and state.source is None and not state.mirror_mismatch:
            return None
        return state_line(state)
    except Exception:  # noqa: BLE001 - a status line never fails the command
        return None


def _awareness_section(core: Any, asked: Any = None) -> list[str]:
    """sp6 9.4 (SR-078): every record other worktrees and branches are changing, with the
    worktree paths, and other branches' intent in flight."""
    try:
        from iaso.awareness.lines import status_section

        return status_section(core, asked)
    except Exception:  # noqa: BLE001 - awareness is advisory
        return []


def _oldest_question_line(root: Path) -> list[str]:
    """SR-542: archive what is over due, then say how long the oldest waiting question waited."""
    from datetime import datetime

    from iaso import questions

    now = datetime.now(UTC)
    try:
        questions.archive_old(root, now)
        days = questions.oldest_wait_days(root, now)
    except RuntimeError:   # no git checkout: no question store
        return []
    return [] if days is None else [f"the oldest question has waited {days} days"]


def cmd_status(command: str, argv: list[str]) -> int:
    parser = _parser(command, "Counts, drift, what awaits you and the judge's approvals.")
    args = parser.parse_args(argv)
    core = _core(args)
    try:
        from iaso.awareness.scan import ask_uncommitted

        asked = None if args.as_json else ask_uncommitted(core)
    except Exception:  # noqa: BLE001 - awareness is advisory
        asked = None
    data = status_data(core)
    if args.as_json:
        try:
            from iaso.awareness.lines import status_data as elsewhere

            rows = elsewhere(core)
            data.update(elsewhere=rows["overlaps"], elsewhere_unlinked=rows["unlinked"],
                        elsewhere_unread=rows["unread"],
                        elsewhere_inflight=rows.get("inflight", []))
        except Exception:  # noqa: BLE001 - awareness is advisory
            pass
        emit(data, True)
        return 0
    from iaso.boundary.premerge import disabled_line

    kinds = ", ".join(f"{k} {v}" for k, v in data["records"].items())
    req = data["requirements"]
    conf = data["confirmation"]
    links = data["links"]
    lines = [
        "IASO status",
        f"records: {kinds}",
        f"requirements: {req['total']} total, {req['confirmed']} confirmed, "
        f"{req['covered']} covered"
        + (f", {req['failing']} failing ({', '.join(data['failing'])})"
           if req["failing"] else ""),
        f"confirmation: proposed {conf['proposed']}, confirmed {conf['confirmed']}, "
        f"unconfirmed edit {conf['unconfirmed-edit']}",
        f"links: current {links['current']}, stale {links['stale']}, dangling "
        f"{links['dangling']}, unpinned {links['unpinned']}",
        *data["awaits_you"],
        *disabled_line(core.root),
    ]
    # report-64e2cb0f: counts of nothing, or counts that leave a file out, are said as that
    lines += [f"unreadable record file, counted nowhere above: {problem}"
              for problem in data["unreadable"]]
    if not any(data["records"].values()) and not data["unreadable"]:
        lines.append(NO_RECORDS)
    if data["judge_approved"]:
        lines += ["judge-approved:", *data["judge_approved"]]
    for record_id, ends in data["changed_tests"].items():
        lines.append(f"acceptance test changed since you confirmed it: {record_id} "
                     + ", ".join(ends))
    if data["stale"]:
        lines.append("stale links: " + ", ".join(data["stale"]))
    for record_id, items in data["failing"].items():
        lines.extend("failing acceptance tests: " + _failing_text(record_id, item)
                     for item in items)
    verification = data["verification"]
    if verification == "unavailable" or not verification.get("available"):
        lines.append("verification: unavailable")
    elif verification.get("full_pending"):
        lines.append("verification: full verification pending ("
                     + capped_join(verification["full_pending_reasons"]) + ")")
    else:
        lines.append("verification: no full verification pending")
    if data["auto_approve"]:
        lines.append(data["auto_approve"])
    lines += _oldest_question_line(Path(core.root))
    lines += _awareness_section(core, asked)
    from iaso.landing import board_lines

    lines += board_lines(Path(core.root))
    emit(lines + _ponytail_line(), False)
    return 0


def cmd_brief(command: str, argv: list[str]) -> int:
    from iaso.query import HARD_CAP, brief_lines

    parser = _parser(command, "The short intent brief (about 30 lines, cap 40).")
    parser.add_argument("--max-lines", type=int, default=None)
    parser.add_argument("--all", action="store_true", dest="show_all")
    args = parser.parse_args(argv)
    core = _core(args)
    max_lines = args.max_lines or core.config.hooks.brief_lines
    if args.show_all:
        max_lines = 10**6
    lines = brief_lines(core, max_lines, show_all=args.show_all)
    verification = verification_state(core)
    if verification == "unavailable":
        tests = "tests: verification unavailable in this build"
    elif verification.get("full_pending"):
        tests = "tests: full verification pending (" + capped_join(
            verification.get("full_pending_reasons")) + ")"
    else:
        tests = None
    if tests and (args.show_all or len(lines) < min(max_lines, HARD_CAP)):
        lines.insert(len(lines) - 1 if lines[-1].startswith("open NCs") else len(lines), tests)
    emit({"lines": lines} if args.as_json else lines, args.as_json)
    return 0


def _target_label(target) -> str:
    return target.record or target.test or target.path or target.symbol or "?"


def drift_data(core) -> dict:
    """The drift signals (spec 5.10): stale and dangling links with the moved end,
    unconfirmed edits, uncovered examples, failing acceptance tests (a requirement's tests
    whose last run failed, regressions included), and fidelity that a judgment no longer
    covers.

    A requirement never judged is advisory only (R4: fidelity is on demand or listed at the
    merge boundary); it is returned under ``never_judged`` and is not a drift signal.
    """
    index = core.index()
    statuses = core.status()
    stale: list[dict] = []
    dangling: list[dict] = []
    for record_id in sorted(statuses):
        for state in statuses[record_id].links:
            label = _target_label(state.link.target)
            if state.state == "stale":
                stale.append({"link": state.link.id, "moved": state.moved, "target": label})
            elif state.state == "dangling":
                dangling.append({"link": state.link.id, "target": label})
    unconfirmed = sorted(i for i, s in statuses.items() if s.confirmation == "unconfirmed-edit")
    changed_tests = {i: list(s.changed_tests) for i, s in sorted(statuses.items())
                     if s.changed_tests}
    uncovered = {i: list(s.uncovered_examples) for i, s in sorted(statuses.items())
                 if index[i].kind == "requirement" and s.uncovered_examples}
    fidelity: list[dict] | str
    never_judged: list[str] = []
    try:
        from iaso.judgment.fidelity import fidelity_state, latest_judgments
    except ImportError:
        fidelity = "unavailable"
    else:
        fidelity = []
        latest = latest_judgments(core)
        for record_id in sorted(index):
            record = index[record_id]
            if record.kind != "requirement":
                continue
            state = fidelity_state(core, record, latest)
            if state is None or state == "fits":
                continue
            if record_id not in latest:
                never_judged.append(record_id)
            else:
                fidelity.append({"requirement": record_id, "state": state})
    fidelity_signals = fidelity if isinstance(fidelity, list) else []
    failing = acceptance_failures(core)
    from iaso.store import unreadable as unreadable_files

    # report-64e2cb0f: a record file the index cannot read is drift (what it says is checked
    # nowhere); ``records`` lets a reader tell "no drift" from "no record to check"
    unreadable = unreadable_files(core)
    clean = not (stale or dangling or unconfirmed or uncovered or fidelity_signals or failing
                 or unreadable)
    return {"clean": clean, "stale": stale, "dangling": dangling, "failing": failing,
            "unreadable": unreadable, "records": len(index),
            "unconfirmed_edits": unconfirmed, "changed_tests": changed_tests,
            "uncovered_examples": uncovered,
            "fidelity": fidelity, "never_judged": never_judged, "hints": drift_hint_lines(core)}


def drift_hint_lines(core) -> list[str]:
    """Hints only (sp2 10): hidden dependencies and proposed test nodes. Never drift
    signals: they change neither ``clean`` nor the exit code."""
    try:
        from iaso.capture.hints import changed_paths, drift_hints

        return drift_hints(core, changed_paths(core), all_nodes=True)
    except Exception:  # noqa: BLE001 - advisory; a missing lane never fails drift
        return []


def cmd_drift(command: str, argv: list[str]) -> int:
    parser = _parser(command, "Drift signals only: stale and dangling links, unconfirmed "
                     "edits, uncovered examples, fidelity a judgment no longer covers.")
    args = parser.parse_args(argv)
    data = drift_data(_core(args))
    code = 0 if data["clean"] else 1
    if args.as_json:
        emit(data, True)
        return code
    lines: list[str] = []
    for item in data["stale"]:
        lines.append(f"{item['link']} stale ({item['moved']} moved: {item['target']})")
    for item in data["dangling"]:
        lines.append(f"{item['link']} dangling (missing: {item['target']})")
    for record_id in data["unconfirmed_edits"]:
        ends = data["changed_tests"].get(record_id)
        if ends:
            lines.append(f"{record_id} acceptance test changed since you confirmed it: "
                         f"{', '.join(ends)} (iaso validate --merge shows the diff)")
        else:
            lines.append(f"{record_id} unconfirmed edit (approved content changed)")
    for record_id, examples in data["uncovered_examples"].items():
        lines.append(f"{record_id} uncovered examples: {', '.join(examples)}")
    for record_id, items in data["failing"].items():
        for item in items:
            text = _failing_text(record_id, item).removeprefix(record_id + " ")
            lines.append(f"{record_id} failing acceptance test: {text}")
    if data["fidelity"] == "unavailable":
        lines.append("fidelity: unavailable")
    else:
        for item in data["fidelity"]:
            lines.append(f"{item['requirement']} fidelity {item['state']} "
                         f"(iaso fidelity {item['requirement']})")
    lines += [f"unreadable record file: {problem}" for problem in data["unreadable"]]
    if not lines:
        lines.append("drift: none" if data["records"] else f"drift: {NO_RECORDS}")
    lines.extend(data.get("hints") or [])
    if data["never_judged"]:
        lines.append(f"advisory: fidelity never judged for {len(data['never_judged'])} "
                     "requirements (listed at the merge boundary; iaso fidelity <SR>)")
    if code:    # the result last: agents read the tail
        counts = [f"{len(data[key])} {what}" for key, what in (
            ("stale", "stale links"), ("dangling", "dangling links"),
            ("unconfirmed_edits", "unconfirmed edits"),
            ("uncovered_examples", "records with uncovered examples"),
            ("failing", "records with failing tests"), ("unreadable", "unreadable files"))
            if data[key]]
        lines.append(f"drift: {', '.join(counts) or 'see above'}")
    emit(lines, False)
    return code


def cmd_show(command: str, argv: list[str]) -> int:
    from iaso.readback import show_lines

    parser = _parser(command, "Print records in full: the read-back, will/won't, labelled "
                     "assumptions, every example, the alternatives and the body.")
    parser.add_argument("ids", nargs="+", metavar="ID")
    args = parser.parse_args(argv)
    lines, missing = show_lines(_core(args), args.ids)
    for record_id in missing:
        print(f"iaso: no record {record_id}", file=sys.stderr)
    emit({"lines": lines, "missing": missing} if args.as_json else lines, args.as_json)
    return 1 if missing else 0


def cmd_explain(command: str, argv: list[str]) -> int:
    from iaso.explain import explain_lines

    parser = _parser(command, "Why a behaviour, a file or a record exists, in plain terms: "
                     "the requirement, the owner's words it comes from, decisions, examples, "
                     "test state and code. Takes plain words, a path or a record ID.")
    parser.add_argument("query", nargs="+", help="plain words, a file path or a record ID")
    args = parser.parse_args(argv)
    lines, data = explain_lines(_core(args), " ".join(args.query))
    emit({**data, "lines": lines} if args.as_json else lines, args.as_json)
    return 0 if data["records"] else 1


def _not_built(command: str, argv: list[str]) -> int:
    print(f"iaso: '{command}' is not available in this build", file=sys.stderr)
    return EXIT_USAGE


HANDLERS: dict[str, Callable[[str, list[str]], int]] = {
    "init": cmd_init,
    "show": cmd_show,
    "link": cmd_link,
    "unlink": cmd_unlink,
    "relink": cmd_relink,
    "repin": cmd_repin,
    "approve": cmd_gone,
    "confirm": cmd_gone,
    "relay": cmd_gone,
    "revoke": cmd_gone,
    "validate": cmd_validate,
    "check": cmd_validate,
    "status": cmd_status,
    "brief": cmd_brief,
    "drift": cmd_drift,
    "explain": cmd_explain,
    "why": cmd_explain,  # the earlier name; explain takes plain words too
}


def run(command: str, argv: list[str]) -> int:
    handler = HANDLERS.get(command, _not_built)
    from iaso import log

    try:
        # SR-376: no archive segment; status, which logs nothing, reads the other checkouts once
        with log.live_only(command in log.LIVE_COMMANDS), \
                log.still_reads() if command == "status" else contextlib.nullcontext():
            return handler(command, argv)
    except SystemExit as exc:  # argparse usage errors and --help
        code = exc.code
        return code if isinstance(code, int) else EXIT_USAGE
