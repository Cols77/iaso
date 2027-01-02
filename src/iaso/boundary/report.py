"""``merge_report``, ``render`` and ``exit_code`` (sp3 3 to 7, 9; SR-047 to SR-050, SR-052).

One process in the working tree over ``BASE..HEAD`` plus uncommitted changes. It reads the
committed records and logs, runs the full suite at most once (``fullrun``), and writes nothing
but one ``merge-evidence`` entry on a green report. No candidate checkouts, transactions,
admission or coordination locks, manifests or guarded publish: it reports and exits.

Exit precedence: 1 (log integrity, validation errors, stale or dangling links of a touched
requirement, links the range leaves stale or adds to untested
files) before 5 (verification, and for work landing on the default branch a new or reworded
requirement whose proof is not shown working or not confirmed by the owner) before 4 (an open
intent conflict, a sure contradiction, a question waiting for the owner on a required record);
0 is green. Records waiting on a judge, extensions, exemptions added in the range and
undeclared paths are listed and never hold (SR-260, DEC-252, DEC-255 to DEC-257); untraced
source holds a merge into the default branch from a branch no loop closed (SR-200, DEC-756).
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Any

from iaso import ownerstore
from iaso.boundary.fullrun import Runner
from iaso.boundary.landed import Coverage
from iaso.present.owner_text import capped_join

CAP = 10
MORE = "+{n} more (iaso merge-check --json)"
SET_UNCONFIRMED = "set unconfirmed"


@dataclass(frozen=True)
class MergeReport:
    """Every section of the merge boundary as data (sp3 9). ``exit`` is ``exit_code``."""

    base: str = ""
    fork: str = ""
    head: str = ""
    changed: tuple[str, ...] = ()
    touched: tuple[str, ...] = ()
    required: tuple[str, ...] = ()
    awaiting: tuple[Mapping[str, Any], ...] = ()   # {id, state, new_ends, changed_tests, set}
    untraced: tuple[str, ...] = ()
    exempt_ignored: tuple[str, ...] = ()   # retired trace.exempt globs still in config
    glance: tuple[Mapping[str, Any], ...] = ()
    repinned_unjudged: tuple[str, ...] = ()
    full_run: Mapping[str, Any] = field(default_factory=dict)
    claims: Mapping[str, Any] = field(default_factory=dict)
    links: tuple[Mapping[str, Any], ...] = ()
    failing: Mapping[str, Any] = field(default_factory=dict)
    unverified: Mapping[str, Any] = field(default_factory=dict)
    regressions: tuple[str, ...] = ()
    fidelity: tuple[Mapping[str, Any], ...] | None = ()   # None: the judgment lane is absent
    integrity: tuple[str, ...] = ()
    # sp6 10: two records holding one ID ({id, paths, sides, how}); exit 1
    id_collisions: tuple[Mapping[str, Any], ...] = ()
    verification: Mapping[str, Any] = field(default_factory=dict)
    run_full: bool = False
    evidence: str | None = None      # digest of the merge-evidence entry (green, run_full)
    error: str | None = None         # the range could not be read (exit 2)
    # sp6 10: record paths git left unmerged (exit 1) and open intent conflicts as their
    # cards (exit 4), on the merge result, so the report can run in the middle of a merge
    unmerged: tuple[Mapping[str, Any], ...] = ()          # {path, record, title, how, line}
    intent_conflicts: tuple[Mapping[str, Any], ...] = ()  # {ic, record, title, card}
    exit: int = 0
    legacy_log_lines: int = 0        # SP6 6.5: legacy JSONL lines not migrated (a warning)
    # SR-127, DEC-037: touched requirements whose proof was not shown working ({id, title,
    # why}: no proof, not run, failed); information for the owner, never a hold
    not_shown: tuple[Mapping[str, Any], ...] = ()
    uncommitted: tuple[str, ...] = ()  # .iaso/ edits git will not record: listed, never a hold
    # SR-165, SR-166: the sections the pre-merge hook prints (``premerge.drift_problems``):
    # new stale links and links to untested files hold (exit 1), contradictions wait (exit 4)
    stale_links: tuple[str, ...] = ()
    untested_links: tuple[str, ...] = ()
    contradictions: tuple[str, ...] = ()
    contradiction_notes: tuple[str, ...] = ()
    judge_note: str = ""
    # SR-260 EX-30: the judge's questions waiting for the owner on a required record (exit 4)
    questions: tuple[Mapping[str, Any], ...] = ()     # {key, question, records, titles}
    # SR-260 EX-28, EX-33, DEC-618: a requirement the work landing on the default branch adds
    # or rewords, whose proof is not shown working or not confirmed (exit 5)
    proofs: tuple[Mapping[str, Any], ...] = ()        # {id, title, why}
    # DEC-271: tests, questions and proofs hold only a merge into the default branch
    into_default: bool = True
    # SR-260 EX-36: a branch checked against the default branch; what only its landing holds on
    # is foretold (tests, questions, sets, proofs, ``landing_untraced``) and never holds here
    preview: bool = False
    landing_untraced: tuple[str, ...] = ()
    # SR-516: an escalated set the range touches whose whole current membership the judge has
    # not approved, on a merge into the default branch (exit 4), or on its ``preview``
    unapproved_sets: tuple[Mapping[str, Any], ...] = ()   # {set, title, waiting}
    # report-ba903806 (the pre-push hook): the first-parent commits of the range a landing's
    # own merge check already covered; left out of every section above
    landed: tuple[str, ...] = ()
    owner_holds: tuple[str, ...] = ()    # SR-539: not the owner's word (exit 1)
    let_through: tuple[str, ...] = ()    # what the checks that only warn here let pass: listed
    soft: tuple[str, ...] = ()           # ... and those checks: it passes, but is not green


def as_dict(report: MergeReport) -> dict[str, Any]:
    """The report as plain JSON-ready data (``--json``)."""
    return {f.name: getattr(report, f.name) for f in fields(report)}


def exit_code(report: MergeReport) -> int:
    """1 (integrity, links) before 5 (verification, proofs) before 4 (conflicts, questions).

    Fails closed: green needs verification evidence, so a verification that could not be
    read (``available`` false or absent: the lane is missing, or reading the evidence, the
    tree identity or the test map raised) holds the merge with 5, like a pending full run.
    This is the one choke point for every entry (``merge-check``, ``validate --merge``, the
    pre-push hook): each takes its exit from here, and the quick check takes its test hold
    from ``verification_holds`` too (SR-260 EX-10). ``not_shown`` never counts (DEC-037);
    ``awaiting``, ``untraced``, ``exempt_ignored`` and the claims are listed and never count
    (SR-260)."""
    if report.error:
        return 2
    if report.integrity or report.links or report.id_collisions or report.unmerged or \
            report.stale_links or report.untested_links or report.owner_holds:
        return 1
    main = report.into_default   # DEC-271: a work branch catching up holds on 1 and conflicts
    untested = "merge.tests" not in report.soft and (
        verification_holds(report.verification) or report.regressions or report.failing
        or report.unverified)
    if main and (untested or report.proofs):
        return 5
    if report.intent_conflicts or report.contradictions or (main and (
            report.questions or report.unapproved_sets)):
        return 4
    return 0


def landing_holds(report: MergeReport) -> bool:
    """SR-260 EX-36: whether the landing this branch's check foretells would be held: the same
    report under the rule of a merge into the default branch, which reads only the questions
    filed in the main checkout."""
    return report.preview and bool(report.landing_untraced or exit_code(_replace(
        report, into_default=True, questions=tuple(q for q in report.questions if q["in_main"]))))


def verification_holds(verification: Mapping[str, Any]) -> bool:
    """SR-254, SR-260 (c): ``merge._verification`` holds the merge (exit 5) on a failing or
    regressed acceptance test, one with no passing run on the current code, a full
    verification pending and not waived, or a verification that could not be read (fails
    closed). The one rule of both forms of the check (EX-10)."""
    full_held = bool(verification.get("full_pending") and not verification.get("full_waived"))
    return not verification.get("available") or full_held or bool(
        verification.get("failing") or verification.get("unverified")
        or verification.get("regressions"))


# --------------------------------------------------------------------------- gathering


def _escalated_sets(index: Mapping[str, Any]) -> dict[str, list[str]]:
    """``{member: [anchor INT, ...]}`` of the escalated sets (sp2 6.2)."""
    out: dict[str, list[str]] = {}
    for record in index.values():
        members = record.fields.get("members")
        if record.kind == "intent" and record.fields.get("mode") == "escalated" \
                and isinstance(members, list):
            for member in members:
                out.setdefault(str(member), []).append(record.id)
    return out


def _unapproved_sets(core: Any, base: str, paths: Sequence[str]) -> list[dict[str, Any]]:
    """SR-516: a set holds a landing on the members it adds or rewords since ``base``, each
    until an approval pins it as it reads now; on all its members when its own intent is
    reworded. Refreshed links, and edits to the code a member covers, hold nothing here. Nor
    does a member another record replaced, once every record replacing it is approved: the
    judge reads no replaced record, so nothing could ever approve it (report-5bc0be98)."""
    from iaso.capture.spec import escalated_sets, members
    from iaso.ids.collision import same_record
    from iaso.merge import GitError, _git

    index = core.index()
    changed = set(paths)

    def reworded(record_id: str) -> bool:
        path = index[record_id].path if record_id in index else ""
        if path not in changed:
            return False
        try:
            before = _git(core, "show", f"{base}:{path}")
        except (GitError, OSError):
            return True     # not there before: added
        return not same_record(before, (Path(core.root) / path).read_text(encoding="utf-8"))

    replacers: dict[str, list[str]] = {}
    for record in index.values():
        for link in record.links:
            if link.kind == "supersedes" and link.target.record:
                replacers.setdefault(link.target.record, []).append(record.id)

    def unsaid(record_id: str) -> list[str]:
        """The approved records whose approval is from before they said they replace this one:
        else an agent could add that to an approved record, and free this one."""
        return [r for r in replacers.get(record_id, ()) if _set_confirmed(core, [r])
                and not _approved_with(core, index[r], f"supersedes {record_id}")]

    def approved(record_id: str, seen: tuple[str, ...] = ()) -> bool:
        if _set_confirmed(core, [record_id]):
            return True
        later = [r for r in replacers.get(record_id, ()) if r not in unsaid(record_id)]
        return bool(later) and record_id not in seen and all(
            approved(r, (*seen, record_id)) for r in later)

    out = []
    for anchor, linked_members in escalated_sets(core)[0].items():
        current = list(dict.fromkeys([*members(core, anchor), *linked_members]))
        # each member on its own approval: the judge approves them one by one (SR-248 EX-10)
        whole = reworded(anchor)
        # what the landing waits for is a new reading of the record that now says it replaces m
        waiting = list(dict.fromkeys(
            i for m in current if (whole or reworded(m)) and not approved(m)
            for i in unsaid(m) or [m]))
        if waiting:
            out.append({"set": anchor, "title": index[anchor].title, "waiting": waiting})
    return out


def _approved_with(core: Any, record: Any, link: str) -> bool:
    """Whether a valid approval of ``record`` as it is covers ``link``: it notes it, or, for one
    from before approvals noted links, the record had it in the commit that saved the approval."""
    from iaso.confirm import added_links, checked, pinned_through_renumbers

    return any(
        link not in added_links(core, record, item) if isinstance(item.get("links"), list)
        else link in _links_when_saved(core, entry, record.id)
        for entry, problem, items in pinned_through_renumbers(core, checked(core, ()))
        if problem is None and entry.kind == "approval"
        for item in items if (item.get("id"), item.get("hash")) == (record.id, record.hash))


def _links_when_saved(core: Any, entry: Any, record_id: str) -> list[str]:
    """shortcut: a record that got another number since has none here: it is read once more."""
    from iaso.merge import GitError, _git
    from iaso.model import RecordError, parse_record
    from iaso.paths import state_dir
    from iaso.trace import record_links

    folder = state_dir(Path(core.root)).name
    try:
        # by its time, since an archive drops its name; the first commit that had it, since taking
        # it out and adding it again proves nothing
        saved = _git(core, "log", "--ignore-missing", "HEAD", "MERGE_HEAD",
                     "--diff-filter=A", "--format=%H", "--",
                     f"{folder}/log/approval/{re.sub('[-:]', '', entry.at)[:15]}*").split()[-1:]
        found = _git(core, "grep", "-l", f"^id: {record_id}$", *saved, "--",
                     f"{folder}/*.md").split() if saved else []
        return [link for path in found
                for link in record_links(parse_record(_git(core, "show", path), path))]
    except (GitError, OSError, RecordError):
        return []


def _set_confirmed(core: Any, members: Sequence[str]) -> bool:
    """Whether a valid approval, not revoked since, pins every member's current hash (an
    approval a renumber carried pins the renumbered member: R17) and notes each link to another
    record it has now."""
    from iaso.confirm import added_links, checked, pinned_through_renumbers

    index = core.index()
    want = {m: index[m].hash for m in members if m in index}
    if len(want) != len(set(members)):
        return False
    confirmed = False
    pairs = checked(core, ())
    for entry, problem, items in pinned_through_renumbers(core, pairs):
        if problem is not None:
            continue
        pinned = {str(r.get("id")): str(r.get("hash")) for r in items
                  if entry.kind != "approval" or not (r.get("id") in want and added_links(
                      core, index[str(r["id"])], r))}
        if entry.kind == "approval" and all(pinned.get(m) == h for m, h in want.items()):
            confirmed = True
        elif entry.kind == "revocation" and any(pinned.get(m) == h for m, h in want.items()):
            confirmed = False
    return confirmed


def _not_copies_of_owned(core: Any, untraced: Sequence[str]) -> list[str]:
    """SR-353: drop paths whose bytes equal those of a file a requirement links to; and files
    the change deletes: no source is left there to own (SR-200 EX-13, report-7e28571f)."""
    if not untraced:
        return list(untraced)
    from iaso.merge import GitError, _git
    from iaso.trace import owned_paths

    root = Path(core.root)

    def read(rel: str) -> bytes | None:
        try:
            return (root / rel).read_bytes()
        except OSError:
            return None

    owned: set[bytes] = set()
    for rel in owned_paths(core):
        data = read(rel)
        if data is not None:
            owned.add(data)
    deleted = {p for p in untraced if read(p) is None}
    if deleted:     # not on disk is not yet deleted: a sparse checkout leaves files out
        try:
            deleted -= set(_git(core, "--literal-pathspecs", "ls-files", "-z", "--",
                                *sorted(deleted)).split("\0"))
        except (GitError, OSError):
            deleted = set()
    return [p for p in untraced if p not in deleted and read(p) not in owned]


def _awaiting(core: Any, fork: str, paths: Sequence[str],
              required: Sequence[str]) -> list[dict[str, Any]]:
    from iaso.merge import CHANGED_TEST, _describe, changed_test_lines, extended_requirements

    statuses = core.status(required)
    extended = extended_requirements(core, fork, paths)
    index = core.index()
    sets = _escalated_sets(index)
    rows: list[dict[str, Any]] = []
    for record_id in required:
        status = statuses[record_id]
        row: dict[str, Any] = {"id": record_id, "new_ends": extended.get(record_id, [])}
        if status.confirmation != "confirmed":
            row["state"] = CHANGED_TEST if status.changed_tests else status.confirmation
            if status.changed_tests:
                row["changed_tests"] = list(status.changed_tests)
        elif record_id in extended:
            row["state"] = "extended"
        else:
            anchors = [a for a in sets.get(record_id, ())
                       if not _set_confirmed(core, index[a].fields.get("members") or [])]
            if not anchors:
                continue
            row["state"] = SET_UNCONFIRMED
            row["set"] = anchors[0]
        lines = _describe(core, record_id, row["state"], row["new_ends"])
        if status.changed_tests and row["state"] == CHANGED_TEST:
            lines += changed_test_lines(core, fork, record_id, status.changed_tests)
        if row["state"] == SET_UNCONFIRMED:
            lines.append(f"    member of the escalated set {row['set']}: confirm the whole set "
                         f"(iaso spec show {row['set']})")
        row["lines"] = lines
        rows.append(row)
    return rows


def _waived(core: Any, fork: str) -> bool:
    from iaso.verify.policy import range_digest, waived

    try:
        return bool(waived(core, range_digest(core.root, fork)))
    except Exception:
        return False


def _id_collisions(core: Any, fork: str) -> list[dict[str, Any]]:
    """Two records holding one ID in the merge result (sp6 5.1, 10; SR-072)."""
    from dataclasses import asdict

    from iaso import ids

    return [asdict(c) for c in ids.collisions(core, fork)]


def _validation_errors(core: Any) -> list[str]:
    from iaso.validate import validate

    return [f"{VALIDATE_HOLD}{f.line()}" for f in validate(core) if f.severity == "error"]


def _legacy_log_lines(core: Any) -> int:
    from iaso.log import legacy_count

    return legacy_count(core.paths)


def _not_shown(core: Any, touched: Sequence[str]) -> list[dict[str, Any]]:
    """SR-127: the touched requirements not shown working; advisory, so an error reading
    them names nothing rather than failing the report."""
    try:
        from iaso.capture.proof import not_shown

        return not_shown(core, touched)
    except Exception:  # noqa: BLE001 - information only, never a hold
        return []


def _merge_state(core: Any, hook: bool, settle: bool = False
                 ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """``(unmerged, intent_conflicts)`` of the working tree (sp6 10); inside a git hook the
    cards use logged judgments only (``conflict_rows``)."""
    from iaso.mergedriver.conflicts import conflict_rows
    from iaso.mergedriver.unmerged import unmerged_rows

    return unmerged_rows(core), conflict_rows(core, hook=hook, settle=settle)


def merge_report(core: Any, base: str, *, run_full: bool = True,
                 runner: Runner | None = None, hook: bool = False,
                 coverage: Coverage | None = None, settle: bool = False) -> MergeReport:
    """Every section of the merge boundary against ``base``; runs the full suite at most once
    (only with ``run_full``) and records the merge evidence on green (only with
    ``run_full``). ``hook`` (the pre-push hook): intent-conflict cards use logged judgments
    only, never a live backend call. ``coverage`` (the pre-push hook, ``landed.Coverage``,
    report-ba903806): what a landing's own merge check already covered is left out: its
    changes and trailers, the commits it brought (their proofs) and the log entries it
    changed; when every commit of the range landed that way, full verification is not
    pending: nothing pushed awaits the suite."""
    from iaso import unread
    from iaso.boundary.fidelity import decider_scores, fidelity_rows, repinned_unjudged
    from iaso.boundary.fullrun import full_run, record_merge_evidence
    from iaso.boundary.gates import claims_gate, link_rows, stale_fix
    from iaso.boundary.glance import glance_rows
    from iaso.boundary.premerge import (
        default_branch_of,
        delivered_proofs,
        held_work,
        merged_messages,
        new_stale,
        open_questions_on,
        unstaged_iaso,
    )
    from iaso.let_through import last_failures
    from iaso.merge import (
        GitError,
        _git,
        _verification,
        base_config,
        changed_paths,
        log_integrity,
        required_records,
        touched_requirements,
    )
    from iaso.trace import untraced_paths

    try:
        _git(core, "rev-parse", "--verify", "--quiet", f"{base}^{{commit}}")
        if coverage is None:
            paths, messages = changed_paths(core, base)
        else:
            from iaso.boundary.landed import changes

            paths, messages = changes(Path(core.root), coverage)
        fork = _git(core, "merge-base", base, "HEAD").strip()
        head = _git(core, "rev-parse", "HEAD").strip()
    except (GitError, OSError) as exc:
        return MergeReport(base=base, error=f"cannot read the range {base}..HEAD: {exc}",
                           exit=2, run_full=run_full)

    touched = touched_requirements(core, paths, messages)
    required = required_records(core, touched)
    awaiting = _awaiting(core, fork, paths, required)
    # the base config's layout still counts; trace.exempt is retired (SR-200) and ignored
    before = base_config(core, fork)
    untraced = untraced_paths(core, paths, configs=[core.config, before])
    untraced = _not_copies_of_owned(core, untraced)

    # DEC-256: a proof holds only what a merge brings into the default branch (EX-29)
    try:
        here = _git(core, "symbolic-ref", "--short", "-q", "HEAD").strip()
    except (GitError, OSError):
        here = ""
    default = default_branch_of(core.root)
    into_default = here == default
    # report-683650f8: a branch checked against the default branch previews what its landing
    # will hold on (listed, never held here: DEC-271), so nothing appears first at landing
    preview = not into_default and base.removeprefix("origin/") == default

    problems, base_digests = log_integrity(
        core, base, only=None if coverage is None else set(paths))
    integrity = list(problems) + _validation_errors(core) + [
        f"{VALIDATE_HOLD}{line}" for line in unread.added(core, fork, paths)]
    loose = [f"{UNTRACED_HOLD}{p}: no requirement owns it and no intent loop closed "
             "this branch; record a requirement linked implemented_by it"
             for p in untraced] if (into_default or preview) and _untraced_holds(
                 core, base, untraced) else []
    if into_default:
        integrity += loose
    id_collisions = _id_collisions(core, fork)
    glance = glance_rows(core, base_digests.get("events", set()))
    claims = claims_gate(core, fork)
    links = link_rows(core, touched)
    if hook and coverage is not None:
        # a link its landing only listed is the push's to judge, though that landing is covered
        index = core.index()
        known = {r["link"] for r in links}
        links += [{"link": r.link, "kind": "to", "target": r.what, "state": "stale",
                   "moved": " and ".join(end for end, pin, now in zip(
                       ("source", "target"), r.pin, r.now, strict=True) if pin != now),
                   "fix": stale_fix(r.link)}
                  for r in new_stale(core, fork, set(changed_paths(core, base)[0]), index)
                  if r.link not in known]
    if hook and links:
        failed = last_failures(core, {r["link"] for r in links})
        links = [{**r, "why": failed.get(r["link"], "")} for r in links]

    verification = _verification(core, touched, paths, fork)
    if (coverage is not None and not coverage.unchecked and not paths
            and verification.get("available")):
        verification = {**verification, "full_pending": False, "full_pending_reasons": []}
    run: dict[str, Any] = {"needed": None, "ran": False, "reused": False, "run_id": None,
                           "verdict": "unavailable", "reasons": []}
    if verification.get("available"):
        from iaso.verify import open_verify

        pending = bool(verification.get("full_pending"))
        unverified = bool(verification.get("unverified"))
        waived = bool(verification.get("full_waived")) or (
            (pending or unverified) and _waived(core, fork))
        run = full_run(core, open_verify(core), pending=pending,
                       reasons=list(verification.get("full_pending_reasons") or []),
                       unverified=unverified, waived=waived, run_full=run_full,
                       runner=runner)
        if run["ran"]:  # the state after the one run, from a fresh view of the evidence
            verification = _verification(core, touched, paths, fork)
    identity = run.pop("identity", None)

    fidelity = fidelity_rows(core, touched)
    if fidelity:
        decider_scores(core, fidelity)
    repinned = repinned_unjudged(core, touched, paths)
    proofs = []
    if into_default or preview:
        delivered = merged_messages(core.root, base, own_too=preview,
                                    only=None if coverage is None else coverage.judged)
        # report-f610d3e3: a range already in the default branch owes only what its landings
        # brought (DEC-256)
        proofs = delivered_proofs(core, delivered, base=fork, paths=paths,
                                  brought_only=into_default)
    # DEC-519: on the default branch the report also carries the questions of the merge the
    # quick check holds, whose commits are not in base..HEAD, so the landing session asks them
    asked_on = list(required)
    if into_default:
        held = touched_requirements(core, *held_work(Path(core.root)))
        asked_on += required_records(core, held)
    questions = open_questions_on(core, asked_on, landing=preview)
    sets = _unapproved_sets(core, fork, paths) if into_default or preview else []
    # report-4901add3: a hidden-regression flag is never a question to the owner; it holds
    # as a failing test, naming the work the judge cascade left (``merge.failing_line``)

    report = MergeReport(
        base=base, fork=fork, head=head, changed=tuple(paths), touched=tuple(touched),
        required=tuple(required), awaiting=tuple(awaiting), untraced=tuple(untraced),
        exempt_ignored=tuple(str(g) for g in core.config.trace.exempt), glance=tuple(glance),
        repinned_unjudged=tuple(repinned), full_run=run, claims=claims, links=tuple(links),
        failing=verification.get("failing") or {},
        unverified=verification.get("unverified") or {},
        regressions=tuple(verification.get("regressions") or ()),
        fidelity=None if fidelity is None else tuple(fidelity),
        integrity=tuple(integrity), id_collisions=tuple(id_collisions),
        verification=verification, run_full=run_full,
        legacy_log_lines=_legacy_log_lines(core),
        not_shown=tuple(_not_shown(core, touched)),
        questions=tuple(questions), proofs=tuple(proofs),
        into_default=into_default, unapproved_sets=tuple(sets), preview=preview,
        landing_untraced=tuple(loose) if preview else (),
        landed=() if coverage is None else tuple(coverage.covered))
    unmerged, conflicts = _merge_state(core, hook, settle)
    report = _replace(report, unmerged=tuple(unmerged), intent_conflicts=tuple(conflicts),
                      uncommitted=tuple(unstaged_iaso(Path(core.root))))
    if not hook:   # the pre-push hook makes no live judge call; the pre-merge hook did these
        from iaso.boundary.premerge import drift_problems, owner_holds

        report = _replace(report, **drift_problems(core, fork, paths))
        # SR-539 EX-1, EX-2: the staged tree, as at the merge hook; pre-push checks each ref itself
        try:
            tip = _git(core, "write-tree").strip()
        except (GitError, OSError):   # unmerged paths, which hold already
            tip = "HEAD"
        report = _replace(
            report, owner_holds=tuple(owner_holds(Path(core.root), fork, tip)))
    report = _soften(report, Path(core.root), head if hook and settle else "")   # a push
    code = exit_code(report)
    evidence = None
    # a green entry says the full run passed: not where a missing one only warns
    if code == 0 and "merge.tests" not in report.soft and run_full and identity is not None:
        index = core.index()
        evidence = record_merge_evidence(core, {
            "base": base, "fork": fork, "head": head,
            "head_tree": identity["tree"].get("head_tree"),
            "dirty": identity["tree"].get("dirty"), "full_run": run.get("run_id"),
            "reused": bool(run.get("reused")), "env": identity["env"],
            "touched": list(touched),
            "confirmed": [{"id": i, "hash": index[i].hash} for i in required],
            "verdict": "green"})
    return _replace(report, evidence=evidence, exit=code)


UNTRACED_HOLD = "untraced source "
VALIDATE_HOLD = "validate: "


def _soften(report: MergeReport, root: Path, pushed: str = "") -> MergeReport:
    """``let_through.soften`` for this report, whose ``integrity`` mixes three checks: untraced
    source, record errors, and a damaged log, which always holds."""
    from iaso.let_through import soften

    untraced, wrong, log = [], [], []
    for line in report.integrity:
        (untraced if line.startswith(UNTRACED_HOLD) else
         wrong if line.startswith(VALIDATE_HOLD) else log).append(line)
    v = report.verification
    untested = [*report.regressions, *report.failing, *report.unverified] or (
        [str(v.get("error") or "no evidence of a full run")] if verification_holds(v) else [])
    out = soften(report, root, {
        "owner_holds": report.owner_holds, "links": report.links,
        "stale_links": report.stale_links, "untested_links": report.untested_links,
        "validate_errors": wrong, "untraced": untraced or report.landing_untraced,
        "intent_conflicts": report.intent_conflicts, "contradictions": report.contradictions,
        # DEC-271: these hold only a merge into the default branch, which a preview foretells
        **({"regressions": untested, "failing": report.failing, "unverified": report.unverified,
            "proofs": report.proofs, "questions": report.questions,
            "unapproved_sets": report.unapproved_sets}
           if report.into_default or report.preview else {})}, pushed)
    if "merge.untraced" in out.soft:
        out = _replace(out, landing_untraced=())
    return _replace(out, integrity=tuple([
        *log, *(wrong if "merge.records" not in out.soft else ()),
        *(untraced if "merge.untraced" not in out.soft else ())]))


def _untraced_holds(core: Any, base: str, untraced: Sequence[str],
                    tips: Sequence[str] = ("HEAD",)) -> bool:
    """SR-200 EX-13 to EX-15, DEC-756: a merge into the default branch holds on untraced
    source unless a loop closed the branch (an ``intent-closed`` event whose head is in the
    range, with iaso's receipt or from the shared default branch). shortcut: commits after the
    recorded head are not re-checked; upgrade if they escape."""
    from iaso.merge import GitError, _git

    def ancestor(a: str, b: str) -> bool:
        try:
            _git(core, "merge-base", "--is-ancestor", a, b)
            return True
        except (GitError, OSError):
            return False

    if not untraced:
        return False
    closed = []
    for event in core.events_of(["intent-closed"]):
        head = str(event.payload.get("head") or "")
        if head and any(ancestor(head, t) for t in tips) and not ancestor(head, base):
            closed.append(event)
    return not any(True for _ in ownerstore.counted(core.root, closed))


def _replace(report: MergeReport, **changes: Any) -> MergeReport:
    from dataclasses import replace

    return replace(report, **changes)


# --------------------------------------------------------------------------- rendering


def _capped(rows: Sequence[str]) -> list[str]:
    out = list(rows[:CAP])
    if len(rows) > CAP:
        out.append("  " + MORE.format(n=len(rows) - CAP))
    return out


def _names(items: Sequence[str]) -> str:
    shown = ", ".join(items[:CAP])
    return shown + (" " + MORE.format(n=len(items) - CAP) if len(items) > CAP else "")


def _full_run_line(run: Mapping[str, Any], verification: Mapping[str, Any]) -> str:
    reasons = (capped_join(run.get("reasons"), more=MORE)
               or "touched acceptance tests unverified")
    if run.get("verdict") == "unavailable":
        return "full run: unavailable"
    if run.get("reused") and run.get("verdict") == "failed":
        return (f"full run reused (run {run.get('run_id')}): failed on this tree and "
                "environment; not run again (change the tree to rerun)")
    if run.get("reused"):
        return (f"full run reused (run {run.get('run_id')}): passed on this tree and "
                "environment")
    if run.get("ran"):
        line = f"full run: ran once (run {run.get('run_id')}): {run.get('verdict')}"
        failed = run.get("failed") or []
        if failed:
            line += f" ({len(failed)} failed: {', '.join(failed[:3])}" + (
                " ...)" if len(failed) > 3 else ")")
        if run.get("aborted"):
            line += f" - {run['aborted']}"
        return line + "; never repeated in this check"
    if run.get("waived"):
        return f"full run: waived by the owner for this exact change ({reasons})"
    if run.get("needed"):
        return (f"full run: needed ({reasons}); not run (--no-run or validate --merge): "
                "iaso merge-check --run runs it once")
    latest = run.get("run_id")
    return "full run: not needed" + (f" (latest full run {latest} holds)" if latest else "")


def render(report: MergeReport) -> list[str]:
    """The one-screen report: at most about 12 lines outside the lists, each list capped at
    10 rows with the rest in ``--json``. Each ``iaso <command>`` it names is spelled so it
    runs from a terminal (report-bfc940e8: under the plugin ``iaso`` is not on PATH)."""
    from iaso.launcher import runnable

    return [runnable(line) for line in _render(report)]


def exempt_lines(report: MergeReport) -> list[str]:
    """SR-200: the retired trace.exempt key, still in config.yaml, is named once."""
    if not report.exempt_ignored:
        return []
    return ["iaso: trace.exempt is retired (SR-200) and ignored; only owned source passes "
            f"(ignored: {', '.join(report.exempt_ignored)})"]


def _render(report: MergeReport) -> list[str]:
    from iaso.boundary.gates import claims_lines, link_line
    from iaso.boundary.glance import glance_line
    from iaso.merge import failing_line

    if report.error:
        return [f"iaso: {report.error}"]
    out = [f"iaso merge-check: {report.base}..HEAD plus uncommitted changes"]
    out.append("touched requirements: " + (_names(report.touched) if report.touched
                                           else "none"))
    if report.untraced:
        out.append("untraced changes (no requirement owns them): " + _names(report.untraced))
    from iaso.boundary.premerge import hold_lines

    out.extend(hold_lines(report, "the default branch"))
    held = [p for p in report.integrity if p.startswith(UNTRACED_HOLD)]
    # SR-200 EX-13: held ones, here or at the landing, are not "listed"
    listed = () if held or report.landing_untraced else report.untraced
    if report.awaiting or listed:
        out.append("listed for you (none of this holds the merge):")
        out.extend(_awaiting_lines(report))
        out.extend(_capped([f"  untraced {p}: no read-back or example covers this change"
                            for p in listed]))
        if report.awaiting:     # counted, no id and no command (SR-260 EX-8, EX-31, SR-267)
            n = len(report.awaiting)
            out.append(f"iaso: waiting on a judge: {n} record{'s' if n > 1 else ''}; the "
                       "judge approves them on your behalf or asks you a question with the "
                       "question tool")
        if listed:
            out.append("iaso: for the untraced changes, ask the agent to read them back and "
                       "record a requirement linked implemented_by them")
    elif not held:
        out.append("confirmation: every touched requirement is confirmed")
    out.extend(exempt_lines(report))
    if report.glance:
        out.append("approvals in range (for a glance; to undo one you did not mean, say so "
                   "in conversation):")
        out.extend(_capped([glance_line(row) for row in report.glance]))
    else:
        out.append("approvals in range: none")
    if report.repinned_unjudged:
        out.append("repinned without a judgment: " + ", ".join(
            f"{i} (iaso fidelity {i})" for i in report.repinned_unjudged[:CAP]))
    out.extend(_fidelity_lines(report))
    out.extend(_not_shown_lines(report))
    out.extend(_verification_lines(report, failing_line))
    out.extend(collision_lines(report.id_collisions))
    claims = claims_lines(dict(report.claims))
    if claims:
        out.append("claims (listed; they do not hold the merge):")
        out.extend(_capped([f"  {row}: {fix}" for row, fix in claims]))
    if report.links:
        out.append("links of touched requirements hold the merge:")
        out.extend(_capped([link_line(dict(row)) for row in report.links]))
    from iaso.boundary.premerge import drift_lines, owner_lines

    out.extend(drift_lines(report))
    out.extend(owner_lines(report))
    if report.uncommitted:
        out.append("uncommitted record files in the checkout (listed, not held):")
        out.extend(_capped([f"  {path}" for path in report.uncommitted]))
    if report.unmerged:
        from iaso.mergedriver.unmerged import unmerged_lines

        out.extend(unmerged_lines([dict(r) for r in report.unmerged]))
    if report.intent_conflicts:
        from iaso.present.owner_text import CONFLICTS_HEADER

        out.append(CONFLICTS_HEADER)
        for conflict in report.intent_conflicts:
            out.extend(str(line) for line in conflict.get("card") or [])
    if held:
        out.append("untraced source holds the merge:")
        out.extend(_capped([f"  {problem}" for problem in held]))
    rest = [p for p in report.integrity if not p.startswith(UNTRACED_HOLD)]
    if rest:
        out.append("log integrity: FAILED")
        out.extend(_capped([f"  {problem}" for problem in rest]))
    else:
        out.append("log integrity: ok")
    if report.legacy_log_lines:
        from iaso.present.owner_text import LEGACY_LOG

        out.append(LEGACY_LOG.format(n=report.legacy_log_lines))
    if report.evidence:
        out.append(f"merge evidence: recorded ({report.evidence[:19]})")
    return out


def collision_lines(rows: Sequence[Mapping[str, Any]]) -> list[str]:
    """The ``id_collisions`` section in the owner's terms (titles, and the fix to say)."""
    if not rows:
        return []
    from iaso.present.owner_text import COLLISION, COLLISIONS_HEADER

    lines = []
    for row in rows:
        sides = list(row.get("sides") or ()) + ["", ""]
        where = ", ".join(row.get("paths") or ())
        if row.get("how") == "add/add":
            where += " (both branches added it)"
        elif row.get("how") == "kept-one":
            where += " (both branches added it; the merge kept only one)"
        lines.append(COLLISION.format(id=row.get("id"), ours=sides[0], theirs=sides[1],
                                      where=where))
    return [COLLISIONS_HEADER, *_capped(lines)]


def _awaiting_lines(report: MergeReport) -> list[str]:
    lines: list[str] = []
    for row in report.awaiting[:CAP]:
        lines.extend(row.get("lines") or [f"  {row['id']} ({row['state']})"])
    if len(report.awaiting) > CAP:
        lines.append("  " + MORE.format(n=len(report.awaiting) - CAP))
    return lines


NOT_SHOWN_WHY = {"no proof": "no proof planned", "not run": "proof planned, not run",
                 "failed": "its evidence did not show it working",
                 "waiting for the owner's check":
                     "its guided check waits for the owner's answer (nothing failed)"}


def _not_shown_lines(report: MergeReport) -> list[str]:
    """SR-127: named for the owner, who decides (DEC-037); the hold is ``proofs`` (DEC-256)."""
    if not report.not_shown:
        return (["shown working: every touched requirement"] if report.touched else [])
    rows = [f"  {row['id']} {row.get('title', '')}: "
            f"{NOT_SHOWN_WHY.get(str(row.get('why')), str(row.get('why')))} "
            f"(iaso show {row['id']})" for row in report.not_shown]
    return ["not shown working yet (information; a proof holds only work landing on the default "
            "branch that delivers it):", *_capped(rows)]


def _fidelity_lines(report: MergeReport) -> list[str]:
    if report.fidelity is None:
        return ["fidelity: unavailable"]
    if not report.fidelity:
        return ["fidelity: every touched requirement judged"]
    rows = []
    for row in report.fidelity:
        line = f"  {row['id']} {row['state']}: {row['command']}"
        decider = row.get("decider")
        if decider:
            line += f" | decider: {decider['verdict']} ({decider['confidence']}), advisory"
        rows.append(line)
    return ["fidelity (advisory, never holds the merge):", *_capped(rows)]


def _verification_lines(report: MergeReport, failing_line: Any) -> list[str]:
    from iaso.present.owner_text import PREMERGE_TESTS_PREVIEW_HEADER

    verification = report.verification
    if "merge.tests" in report.soft:
        return []       # one line under ``let_through`` says it
    preview = getattr(report, "preview", False)
    out = [PREMERGE_TESTS_PREVIEW_HEADER] if preview and verification_holds(verification) else []
    merge = "landing" if preview else "merge"
    out.append(_full_run_line(report.full_run, verification))
    if not verification.get("available"):
        error = verification.get("error")
        out.append("verification: unavailable" + (f" ({error})" if error else "")
                   + f"; it holds the {merge}: green needs test evidence (fix the cause and "
                     "rerun iaso merge-check)")
        return out
    if verification.get("full_pending"):
        reasons = capped_join(verification.get("full_pending_reasons"), more=MORE)
        if verification.get("full_waived"):
            out.append(f"verification: full verification pending ({reasons}); waived by the "
                       "owner for this exact change")
        else:
            out.append(f"verification: full verification pending ({reasons}); it holds the "
                       f"{merge} until a full run passes (iaso merge-check --run runs it once), or "
                       "the owner waives it for this change: ask them once with the question "
                       f"tool (iaso tests ask-waiver --merge {report.base} prints it); their "
                       "waive answer is the waiver")
            if verification.get("full_run_not_counted"):   # same line: the report stays short
                out[-1] += (". No recorded full run was counted: "
                            + str(verification["full_run_not_counted"]))
    else:
        out.append("verification: no full verification pending")
    if verification.get("confirmed_not_covered"):
        out.append("confirmed but not covered: "
                   + _names(list(verification["confirmed_not_covered"])))
    rows = [failing_line(record_id, item) for record_id, items in report.failing.items()
            for item in items]
    out.extend(_capped([f"failing acceptance tests: {row}" for row in rows]))
    rows = []
    for record_id, items in report.unverified.items():
        for item in items:
            examples = " ".join(item.get("examples") or ())
            what = "never run" if item.get("state") == "none" else "stale since its last pass"
            rows.append(" ".join(p for p in (record_id, examples, str(item.get("test")),
                                             f"({what})") if p))
    out.extend(_capped([f"unverified acceptance tests: {row}" for row in rows]))
    affected = verification.get("affected") or []
    if affected:
        out.append("acceptance tests this change can affect (other requirements): "
                   + _names(list(affected)))
    if report.failing or report.unverified:
        out.append(f"verification holds the {merge}: every acceptance test the change can affect "
                   "needs a passing run on the current code (iaso tests run --nodes <test>)")
    if report.regressions:
        regressions = list(report.regressions)
        out.append(f"regression: {_names(regressions)} passed in an earlier run and now fails; "
                   f"the {merge} waits until a run passes them (iaso tests run --nodes <id>), or "
                   "the owner decides")
    return out
