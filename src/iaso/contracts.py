"""Frozen data shapes and protocols shared by every lane (spec 12.1). No I/O here."""

from __future__ import annotations

import re
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal, Protocol, runtime_checkable

SCHEMA_VERSION = 1
Hash = str  # "sha256:" + 64 lowercase hex digits

RecordKind = Literal["intent", "requirement", "decision", "feature", "nc"]
KIND_PREFIX: Mapping[str, str] = {"intent": "INT", "requirement": "SR", "decision": "DEC",
                                  "feature": "FEAT", "nc": "NC"}
KIND_DIR: Mapping[str, str] = {"intent": "intents", "requirement": "requirements",
                               "decision": "decisions", "feature": "features", "nc": "ncs"}
ID_RE = r"^(?:(?:INT|SR|DEC|FEAT)-\d{3,}|NC-\d{4,})$"
LinkKind = Literal["derives_from", "decides", "upstream", "relates_to", "implemented_by",
                   "verified_by", "corrects", "supersedes"]
Confirmation = Literal["proposed", "confirmed", "unconfirmed-edit"]
ApprovalBy = Literal["owner", "agent-relayed", "import", "auto-judge", "owner-words", "auto-model",
                     "owner-answer"]
LogStream = Literal["events", "evidence"]


@dataclass(frozen=True)
class Pin:
    source: Hash          # YAML key "from"
    target: Hash          # YAML key "to"


@dataclass(frozen=True)
class Target:
    record: str | None = None   # "SR-004"            (YAML key "to")
    path: str | None = None     # repo-relative POSIX path
    symbol: str | None = None   # "iaso.links:link_states"
    test: str | None = None     # "tests/core/test_links.py::test_pin_drift"


@dataclass(frozen=True)
class Link:
    source: str                 # source record ID
    index: int                  # position in the source's links list
    kind: LinkKind
    target: Target
    example: str | None = None  # "EX-1" / "AC-1"
    pin: Pin | None = None

    @property
    def id(self) -> str:
        return f"{self.source}#{self.index}"


@dataclass(frozen=True)
class Example:
    id: str
    given: str = ""
    when: str = ""
    then: str = ""
    criterion: str = ""         # imported acceptance text


@dataclass(frozen=True)
class Record:
    id: str
    kind: RecordKind
    title: str
    path: str                   # repo-relative POSIX path of the .md file
    fields: Mapping[str, Any]   # frontmatter without id, title, links
    body: str
    links: tuple[Link, ...]
    examples: tuple[Example, ...] = ()
    hash: Hash = ""


@dataclass(frozen=True)
class LinkState:
    link: Link
    state: Literal["current", "stale", "dangling", "unpinned", "retired"]
    moved: Literal["source", "target", "both"] | None = None
    current: Pin | None = None  # current hashes, when both ends exist


@dataclass(frozen=True)
class RecordStatus:
    id: str
    confirmation: Confirmation
    approved_by: ApprovalBy | None
    covered: bool                         # requirements only; False otherwise
    uncovered_examples: tuple[str, ...]
    links: tuple[LinkState, ...]
    superseded_by: str | None = None
    # requirements: verified_by ends whose content changed since the owner's approval pinned
    # it (the record is then an unconfirmed edit: its acceptance test changed meaning)
    changed_tests: tuple[str, ...] = ()
    # R13 Q4: the standing approval rests on a message the agent recorded itself (an
    # agent-relayed approval citing a prompt logged by `iaso turn start`)
    self_recorded: bool = False
    # R17: the confirmation stands only through an approval a renumber carried (the old ID
    # the owner approved, same words); every surface labels it "carried by renumber"
    carried_from: str | None = None
    # SR-251: the standing judge approval's ``auto`` payload (by: auto-judge or auto-model)
    auto: Mapping[str, Any] | None = None


@dataclass(frozen=True)
class LogEntry:
    stream: LogStream
    kind: str
    at: str                               # UTC, "YYYY-MM-DDTHH:MM:SSZ"
    marker: str                           # IASO_AGENT_SESSION value or "none"
    payload: Mapping[str, Any]
    prev: Hash | None
    digest: Hash
    offset: int = -1                      # byte offset of a legacy line; -1 for an entry file
    name: str = ""                        # "<kind>/<stamp>-<suffix>.json", or
    #                                       "events.jsonl:<line>" for a legacy line (SP6 6.3)
    stored_payload: Mapping[str, Any] | None = field(default=None, repr=False, compare=False)


@dataclass(frozen=True)
class MigrationReport:
    """``iaso log migrate`` (SP6 6.5, SR-074)."""

    lines: int = 0                        # legacy lines read (both streams)
    written: tuple[str, ...] = ()         # entry files written (or that would be: dry run)
    skipped: int = 0                      # lines whose entry file already existed
    refused: tuple[str, ...] = ()         # bad lines named; nothing was written
    truncated: tuple[str, ...] = ()       # legacy files emptied
    remaining: int = 0                    # legacy lines left after the run
    dry_run: bool = False


SelectionReason = Literal["executed", "verified_by", "literal", "import", "naming", "sample"]
EvidenceState = Literal["fresh-pass", "flaky-pass", "fresh-fail", "stale", "none"]


@dataclass(frozen=True)
class Selection:
    changed: tuple[str, ...]
    nodes: tuple[str, ...]                # priority order, within budget
    reasons: Mapping[str, SelectionReason]
    deferred: tuple[str, ...] = ()
    sampled: tuple[str, ...] = ()
    unknown_coverage: tuple[str, ...] = ()
    infra_changed: tuple[str, ...] = ()
    doc_only: bool = False
    expected_s: float = 0.0
    # SR-110: "<path>::<function>" of changed functions no recorded test executes (their file
    # fell back to its import closure), and the lines to say about the selection
    unrecorded: tuple[str, ...] = ()
    notes: tuple[str, ...] = ()


@dataclass(frozen=True)
class NodeEvidence:
    node_id: str
    state: EvidenceState
    regression: bool = False              # failing now, passed or flaky earlier (7.5)
    test_changed_since_pass: bool = False # regression note only; never clears `regression`
    last_run: str | None = None           # run_id
    reuse_miss: Literal["closure", "test", "env", "identity"] | None = None
    last_failed: bool = False             # its last recorded run failed, whatever changed since


@dataclass(frozen=True)
class FullPending:
    pending: bool
    reasons: tuple[str, ...] = ()


JudgmentAction = Literal["intent-change", "drift-triage", "fidelity", "faithfulness",
                         "contradiction", "ownership", "alignment", "dependency",
                         "ambiguity"]
Tier = Literal["accept", "escalate-llm", "escalate-human"]


@dataclass(frozen=True)
class Judgment:
    action: JudgmentAction
    subject: str                          # record ID or link ID
    verdict: str                          # change|no-change, cosmetic|material, fits|drifts|unsure
    confidence: float
    tier: Tier
    backend: str                          # judge:<version> | host-agent | disabled | fake
    fingerprint: Hash
    reasons: tuple[str, ...] = ()
    probability: float | None = None      # the answer's probability (judge), when it has one
    confidence_label: Literal["low", "medium", "high"] | None = None


@dataclass(frozen=True)
class FidelityPacket:
    requirement: str
    requirement_hash: Hash
    statement: str
    examples: tuple[Example, ...]
    # ends: {link, kind, path, symbol|test, hash, content, truncated}
    ends: tuple[Mapping[str, Any], ...]
    evidence: tuple[Mapping[str, Any], ...]  # {node_id, state}
    fingerprint: Hash


@dataclass(frozen=True)
class EscalationRequest:
    judgment: Judgment
    instruction: str                      # one line for the host agent
    packet: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class StatusSnapshot:
    at: str
    requirements_total: int
    requirements_confirmed: int
    proposed: int                         # all kinds, proposed or unconfirmed edit
    stale_links: int
    dangling_links: int
    tests: Literal["ok", "failing", "regression", "not-run", "unknown"]
    failing: tuple[str, ...] = ()
    regressions: tuple[str, ...] = ()
    deferred: int = 0
    full_pending: bool = False
    full_pending_reasons: tuple[str, ...] = ()
    fidelity_unjudged: tuple[str, ...] = ()
    ask: int = 0
    skipped: str | None = None            # "budget" | "error" | None
    # sp5 4.1 (the status card); the defaults keep older snapshots readable
    state: str = ""                       # aligned | awaits you | drift | failing | regression
    intent_summary: str = ""              # the session's intent in plain words (<= 40 chars)
    confirmed_by: Mapping[str, int] = field(default_factory=dict)  # owner, agent-relayed, ...
    judge_approved: int = 0               # SR-251: records of any kind, as `iaso status` lists
    auto_approve: str = "off"             # on | off | suspended
    # sp6 9.4 (SR-078): records also being changed on another worktree or branch, and the
    # branches named on the card; open intent conflicts awaiting the owner (sp6 8.3)
    overlaps: int = 0
    overlap_labels: tuple[str, ...] = ()
    conflicts: int = 0
    awaiting: int = 0                     # SR-337: the questions waiting for the owner (the band)
    # report-64e2cb0f: what the counts above were read from. None: not counted (an older
    # snapshot); 0 records is never "aligned", and neither is a record file nobody could read
    records: int | None = None
    unreadable: int = 0


@dataclass(frozen=True)
class Overlap:
    """A record this session works on that another worktree or branch is also changing
    (sp6 9.3, SR-078). ``how``: edited | new | ends | claimed (intent in flight, R17) |
    since-fork (changed on the default branch after this branch started from it)."""

    record: str = ""
    title: str = ""
    branch: str = ""
    worktree: str = ""                    # "" for a branch without a worktree
    how: str = "edited"
    other_hash: str = ""                  # the other side's version: a new one repeats
    at: str = ""
    summary: str = ""                     # a claim's one-line intent, when claimed


@runtime_checkable
class CoreAPI(Protocol):
    root: Path
    def index(self) -> Mapping[str, Record]: ...
    def status(self, ids: Iterable[str] | None = None) -> Mapping[str, RecordStatus]: ...
    def link_states(self, ids: Iterable[str] | None = None) -> Sequence[LinkState]: ...
    def records_for_paths(self, paths: Iterable[str]) -> Mapping[str, tuple[str, ...]]: ...
    # maps each given repo-relative path to the IDs of the records it is a link end of
    # (or whose record file it is)
    def relevant(self, text: str, limit: int = 5) -> Sequence[tuple[str, float]]: ...
    def brief_lines(self, max_lines: int = 30) -> list[str]: ...
    def hash_target(self, target: Target) -> Hash | None: ...
    def write_record(self, kind: RecordKind, fields: Mapping[str, Any], body: str = "",
                     *, record_id: str | None = None) -> Record: ...
    def add_link(self, source: str, kind: LinkKind, target: Target,
                 example: str | None = None) -> Link: ...
    def log_append(self, stream: LogStream, kind: str,
                   payload: Mapping[str, Any]) -> LogEntry: ...
    def log_append_many(self, stream: LogStream,
                        entries: Sequence[tuple[str, Mapping[str, Any]]], *,
                        at: float | None = None) -> list[LogEntry]: ...
    def log_read(self, stream: LogStream, kinds: Iterable[str] | None = None,
                 since_offset: int = 0, *,
                 since: Collection[str] | None = None,
                 having: Collection[str] = ()) -> Iterator[LogEntry]: ...


@runtime_checkable
class VerifyAPI(Protocol):
    def select(self, changed: Sequence[str], *,
               budget_s: float | None = None) -> Selection: ...
    def evidence(self, nodes: Iterable[str]) -> Mapping[str, NodeEvidence]: ...
    def full_pending(self) -> FullPending: ...
    def tests_for(self, refs: Iterable[str]) -> Mapping[str, tuple[str, ...]]: ...  # ID or path


@runtime_checkable
class JudgmentBackend(Protocol):
    name: str
    def intent_change(self, prompt: str, records: Sequence[Record]) -> Sequence[Judgment]: ...
    def drift_triage(self, states: Sequence[LinkState],
                     texts: Mapping[str, tuple[str, str]]) -> Sequence[Judgment]: ...
    def fidelity(self, packet: FidelityPacket) -> Judgment: ...
    # sp2 11.2: typed judgments for capture, triage, ownership and hints (advisory, except
    # the gated entailment of auto-approval, sp2 8.2)
    version: str                          # resolved model version, "none" otherwise
    def entailment(self, premise: str, hypothesis: str, *, subject: str,
                   # entailed | not-entailed | unsure
                   claim_kind: str, quote_only: str | None = None) -> Judgment: ...
    def contradiction(self, prompt: str, record: Record) -> Judgment: ...
    # verdict contradicts | extends | benign
    def choose(self, question: str, options: Sequence[str], *, subject: str,
               context: str = "") -> Judgment: ...         # the chosen option or "none"
    def ask(self, question: str, context: str, *, subject: str,
            action: str) -> Judgment: ...                  # yes | no | unsure (Noul)


@runtime_checkable
class LLMCascade(Protocol):
    def escalate(self, request: EscalationRequest) -> None: ...


# --------------------------------------------------------------------------- sp2 CAPTURE
# Data shapes of ``iaso.capture.api`` (sp2 11.1). Every field has a default.


@dataclass(frozen=True)
class CaptureResult:
    written: tuple[str, ...] = ()          # IDs of new records, in write order
    updated: tuple[str, ...] = ()          # IDs of edited records
    needs_owner_again: tuple[str, ...] = ()  # updated records that were confirmed
    links: tuple[str, ...] = ()            # link ids added
    answered: tuple[str, ...] = ()         # IDs an earlier answer of the owner was attached to
    auto_approved: tuple[str, ...] = ()    # IDs approved by auto-judge (sp2 8.2)
    lines: tuple[str, ...] = ()            # "INT-017 proposed", ...
    dry_run: bool = False


@dataclass(frozen=True)
class IntentFlag:
    record: str                            # the confirmed record the request may change
    kind: Literal["contradicts", "extends"] = "extends"
    confidence: float = 0.0
    example: str | None = None             # the example it is about (EX-n), when one
    reason: str = ""
    backend: str = "none"


@dataclass(frozen=True)
class DiffStats:
    lines: int = 0                         # changed lines (added + removed)
    files: int = 0
    paths: tuple[str, ...] = ()


@dataclass(frozen=True)
class EscalationSuggestion:
    trigger: Literal["size", "contradiction", "shared", "irreversible", "decisions",
                     "diff"] = "size"
    reason: str = ""
    intent: str | None = None
    line: str = ""                         # the one line a hook prints


# --------------------------------------------------------------------------- sp5 PRESENT
# The output contract every host renders (sp5 9): cards and plain-language resolution.

CardMode = Literal["full", "compact", "off"]


@dataclass(frozen=True)
class Resolved:
    """One thing the owner's words may mean: a record, a repository path or a test node."""

    ref: str                               # "SR-004", "src/app/calc.py", "tests/x.py::t"
    kind: Literal["record", "path", "test"] = "record"
    title: str = ""                        # the owner's terms: a record title, else the ref
    score: float = 0.0                     # 0..1
    reason: str = ""                       # "matched the title of SR-004"


@dataclass(frozen=True)
class Resolution:
    """``iaso resolve``: the owner's words mapped to records, paths and tests (sp5 5)."""

    query: str
    how: Literal["id", "path", "test", "words", "none"] = "none"
    items: tuple[Resolved, ...] = ()       # ranked, best first
    ambiguous: bool = False                # the best match is not clearly ahead: ask

    @property
    def ids(self) -> tuple[str, ...]:
        """The record IDs, when the resolution is clear; () when it is ambiguous."""
        if self.ambiguous:
            return ()
        return tuple(i.ref for i in self.items if i.kind == "record")

    @property
    def best(self) -> str | None:
        """The one thing the words clearly name (a record ID, a path or a test node); None
        when they are ambiguous or match nothing (the consumer then asks, never guesses)."""
        if self.ambiguous or not self.items:
            return None
        return self.items[0].ref


@dataclass(frozen=True)
class AutoApproveState:
    configured: bool = False               # the owner's latest config event says on
    effective: bool = False
    reason: str = "off"                    # why it is not effective, or "on"
    backend: str | None = None
    min_probability: float = 0.9
    min_confidence: str = "high"
    calibrated_version: str | None = None
    model_version: str | None = None       # last resolved judge version seen
    mirror_mismatch: bool = False          # config.yaml says on without the owner's event
    source: str | None = None              # where the owner's latest switch came from


@dataclass(frozen=True)
class Proposal:
    path: str
    proposed: str | None = None            # the proposed owner (record ID or test node)
    candidates: tuple[str, ...] = ()
    confidence: float = 0.0
    backend: str = "none"
    reason: str = ""
    line: str = ""


@dataclass(frozen=True)
class ClarifyView:
    depth: Literal["trivial", "incremental", "escalated"] = "incremental"
    reason: str = ""
    answered: tuple[str, ...] = ()         # "SR-004 (confirmed): ..." lines
    questions: tuple[Mapping[str, Any], ...] = ()   # kept, ranked; ask the first
    dropped: tuple[Mapping[str, Any], ...] = ()     # each with "dropped_because"
    escalation: tuple[EscalationSuggestion, ...] = ()
    backend: str = "none"
    # R17 (SR-081): the early intent-conflict cards and warnings against other branches'
    # intent in flight, shown first: ask a card before any implementation
    inflight: tuple[str, ...] = ()


# --------------------------------------------------------------------------- sp4 HOSTS
# The host-neutral turn API (sp4 3.1): every adapter turns its host's event into a
# ``TurnEvent`` and renders the ``TurnOutput`` of ``iaso.hosts.neutral.handle_event``.

TurnKind = Literal["session-start", "prompt", "edit", "stop"]


@dataclass(frozen=True)
class TurnEvent:
    kind: TurnKind
    root: Path
    session_id: str
    host: str                         # "claude-code" | "codex" | "hermes" | "cli"
    text: str | None = None           # prompt text (prompt)
    path: str | None = None           # edited path (edit)
    source: str | None = None         # session start source: startup | resume | clear | compact
    stop_active: bool = False         # the host is already continuing after a block


@dataclass(frozen=True)
class TurnOutput:
    agent_context: tuple[str, ...] = ()   # lines added to the agent's context
    owner_lines: tuple[str, ...] = ()     # status card, summary, intent card (owner-facing)
    block: str | None = None              # one instruction that keeps the agent working
    status_line: str = ""                 # the one-line status card


# --------------------------------------------------------------------------- sp6 IDS
# Collision-free IDs (sp6 4, 5, 12): ``iaso.ids``. Every field has a default.


@dataclass(frozen=True)
class IdState:
    """``refs/iaso/ids`` as read: the high-water mark per prefix and recent reservations."""

    high: Mapping[str, int] = field(default_factory=dict)
    recent: tuple[Mapping[str, Any], ...] = ()
    reserved: bool = False                 # False outside git: IDs are local numbers only
    oid: str | None = None                 # the blob the ref points to; None when absent


@dataclass(frozen=True)
class Collision:
    """Two different records holding one ID (sp6 5.1)."""

    id: str = ""
    paths: tuple[str, ...] = ()
    sides: tuple[str, ...] = ()            # the titles, the kept (first-parent) side first
    how: Literal["add/add", "duplicate", "kept-one", "preview"] = "duplicate"


@dataclass(frozen=True)
class MergeFixResult:
    """``iaso merge-fix`` (sp6 5.6). ``renumbered`` rows: {from, to, title, kind,
    references, files, approvals, commits}. ``blocked``: the files naming a colliding ID
    that are still unmerged or do not read; while any is left nothing is renumbered and
    every collision remains."""

    renumbered: tuple[Mapping[str, Any], ...] = ()
    remaining: tuple[Collision, ...] = ()
    blocked: tuple[str, ...] = ()
    staged: tuple[str, ...] = ()
    dry_run: bool = False
    lines: tuple[str, ...] = ()
# --------------------------------------------------------------------------- sp6 MERGEDRIVER
# The record merge driver and intent conflicts (sp6 7, 8, 12): ``iaso.mergedriver``.


@dataclass(frozen=True)
class DriverResult:
    """``merge_texts`` (sp6 7.2): the text written to git's ``OURS`` file, the exit status
    (0 merged, possibly carrying an intent conflict; 1 git must stop) and the notes the
    driver prints to stderr."""

    text: str = ""
    exit: int = 0
    notes: tuple[str, ...] = ()
    conflict: str | None = None          # the IC-### written into the record, if any
    merged: tuple[str, ...] = ()         # what merged on its own, in the owner's terms


@dataclass(frozen=True)
class IntentConflict:
    """One open intent conflict (sp6 8.1): the ``conflict`` block of a record file.
    ``fields`` maps a field name (``statement``, ``examples/EX-2``, ``body``) to
    ``{base, ours, theirs}``; ``labels`` are (ours, theirs); ``hashes`` are
    ``{base, ours, theirs}`` record hashes; ``proposed`` is a combined version the agent
    proposed (``{fields, hash}``), never applied without the owner's choice."""

    ic: str = ""
    record: str = ""
    title: str = ""
    fields: Mapping[str, Mapping[str, Any]] = field(default_factory=dict)
    labels: tuple[str, str] = ("ours", "theirs")
    hashes: Mapping[str, str] = field(default_factory=dict)
    merged: tuple[str, ...] = ()
    proposed: Mapping[str, Any] | None = None
    path: str = ""
    suggested: Mapping[str, str] | None = None    # SR-158: the agent's {take, why}; chooses nothing


# --------------------------------------------------------------------------- SP8 UNDERSTAND
# The model-backed understanding layer (docs/plans/sp8-plan.md 3.2): jobs a worker runs, the
# questions the owner answers, the gate and the progress. Every field has a default.

JobKindName = Literal["read", "judge", "clarify", "tidy", "question"]
JOB_KINDS: tuple[str, ...] = ("read", "judge", "clarify")
JOB_VERSION = 1
GateStateName = Literal["closed", "open"]
ProgressState = Literal["running", "failed", "done"]
# What a question's choice answers.
ChoiceAnswer = Literal["accepted", "rejected", "change", "open"]
CHOICE_ANSWERS: tuple[str, ...] = ("accepted", "rejected", "change", "open")


@dataclass(frozen=True)
class Job:
    """One queued unit of model work. ``id`` is ``<kind>-`` plus 16 hex of the sha256 of the
    canonical JSON of ``(kind, schema, inputs, needs)``. ``needs`` is the id of one job that
    must have been applied first (a clarify job sets it to its message's read job)."""

    id: str = ""
    kind: str = "read"
    session: str = ""
    created: str = ""
    schema: str = ""                       # "read.v1"
    needs: str | None = None
    inputs: Mapping[str, Any] = field(default_factory=dict)
    inputs_digest: str = ""
    v: int = JOB_VERSION


@dataclass(frozen=True)
class JobError:
    step: str = ""
    message: str = ""


@dataclass(frozen=True)
class JobResult:
    """What the worker did with a job: a record, never an input (nothing confirms from it)."""

    job: str = ""
    status: Literal["ok", "error"] = "ok"
    answer: Mapping[str, Any] | None = None
    error: JobError | None = None
    model: str = ""
    dispatcher: str = ""
    started: str = ""
    finished: str = ""
    run_s: float = 0.0
    v: int = JOB_VERSION


@dataclass(frozen=True)
class ReadItem:
    """One record the reader judged the owner's message to answer."""

    id: str = ""
    hash: str = ""
    answer: str = "none"                   # yes | no | change | none
    confidence: float = 0.0
    evidence: str = ""


@dataclass(frozen=True)
class ReaderEntry:
    """A ``read-entry`` log entry: one calibration label."""

    job: str = ""
    id: str = ""
    hash: str = ""
    answer: str = "none"
    confidence: float = 0.0
    evidence: str = ""
    message_digest: str = ""


@dataclass(frozen=True)
class JudgeVerdict:
    job: str = ""
    id: str = ""
    hash: str = ""
    verdict: str = "unsure"                # supported | unsupported | unsure
    beyond: tuple[str, ...] = ()
    contradicts: tuple[str, ...] = ()
    score: float = 0.0                     # confidence for supported, 0 otherwise
    model: str = ""
    premise_digest: str = ""


@dataclass(frozen=True)
class Choice:
    """One suggested answer to a card question (C2): the label its button shows and what it
    answers; ``change`` carries the wording a ``change`` choice picks (a version, a reword)."""

    label: str = ""
    answer: ChoiceAnswer = "accepted"
    change: str | None = None
    consequence: str = ""              # what the choice does, in the owner's words


@dataclass(frozen=True)
class ClarifyQuestion:
    id: str = ""
    text: str = ""
    resolutions: tuple[str, ...] = ()
    record: str | None = None
    hash: str = ""        # the version of ``record`` the card showed: a yes confirms only that
    choices: tuple[Choice, ...] = ()   # in the order of ``resolutions``, recommended first


@dataclass(frozen=True)
class ClarifyAnswer:
    question: str = ""
    answer: str = ""
    message_digest: str = ""


@dataclass(frozen=True)
class Applied:
    """What applying a job's answer changed, in memory (the caller writes it)."""

    job: str = ""
    entries: tuple[Mapping[str, Any], ...] = ()   # ({"kind", "payload"}) log entries to write
    notes: tuple[str, ...] = ()


@dataclass(frozen=True)
class GateState:
    state: GateStateName = "open"
    message_digest: str = ""
    reason: str = ""
    since: str = ""


@dataclass(frozen=True)
class Progress:
    step: str = ""
    done: int = 0
    total: int = 0
    started: str = ""
    updated: str = ""
    state: ProgressState = "running"
    kind: str = ""


class DispatchError(Exception):
    """A dispatcher could not get an answer: ``step`` names where, ``message`` says why."""

    def __init__(self, step: str, message: str) -> None:
        super().__init__(f"{step}: {message}")
        self.step = step
        self.message = message


# report-6fb712c4: a host that cannot serve (out of quota, not installed) is worth leaving for
# the next configured one; a timeout or a bad answer is not about the host
OUT_OF_QUOTA = re.compile(
    r"hit your .{0,30}limit|usage limit|insufficient_quota|exceeded your current quota"
    r"|rate_limit_exceeded|credit balance|HTTP 402|out of credit", re.I)
NOT_INSTALLED = re.compile(
    r"(claude|codex) command was not found|(claude|codex) is not available|could not be started",
    re.I)


def host_unavailable(text: object) -> bool:
    """Whether ``text`` (an error) says the host cannot serve now: out of quota or not installed."""
    return bool(OUT_OF_QUOTA.search(str(text)) or NOT_INSTALLED.search(str(text)))


# INFRA adds the failures no host fixes; report-63c3de43: such an error is no round, no failure,
# no work copy.
INFRA = re.compile(f"{OUT_OF_QUOTA.pattern}|{NOT_INSTALLED.pattern}|No response from API|"
                   r"No space left on device|Errno 28|"
                   r"not logged in|please run /login|command is being updated|"
                   r"Can't reach the API server", re.I)


def is_infra(text: str) -> bool:
    return bool(INFRA.search(text))


def timed_out(seconds: float, output: object = "") -> DispatchError:
    """A host's ``timeout``. What it printed before it was stopped is kept when it names the
    environment (a usage limit, the API down): such a timeout is no failure of the job's."""
    text = output.decode("utf-8", "replace") if isinstance(output, bytes) else str(output or "")
    found = INFRA.search(text)
    cause = f"; {text[max(found.start() - 80, 0):found.end() + 80].strip()}" if found else ""
    return DispatchError("timeout", f"no answer within {seconds:g} seconds{cause}")


class NoModel(Exception):
    """No model is configured for the understanding layer."""


@runtime_checkable
class Dispatcher(Protocol):
    name: str

    def available(self) -> str | None: ...        # None = ready, else a plain reason

    def run(self, job: Job, *, system: str, user: str, schema: Mapping[str, Any],
            on_step: Callable[[str], None]) -> Mapping[str, Any]: ...  # raises DispatchError


@runtime_checkable
class JobKind(Protocol):
    kind: str
    schema: Mapping[str, Any]

    def build(self, core: Any, session: str, **context: Any) -> Job | None: ...
    # context may carry after=<job id>: the read job of the same message (clarify: Job.needs)

    def recompute(self, core: Any, job: Job) -> Mapping[str, Any] | None: ...
    def apply(self, core: Any, job: Job, answer: Mapping[str, Any]) -> Applied: ...
    def describe(self, job: Job) -> str: ...


@dataclass(frozen=True)
class StopParts:
    """The parts the stop hook places, in the order of SR-105: what the owner confirmed
    by their words, then the cards."""

    confirmations: tuple[str, ...] = ()
    cards: tuple[str, ...] = ()
