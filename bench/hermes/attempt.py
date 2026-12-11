"""The attempt record and the delivery rule (SR-487).

Every attempt of a round writes ``attempt.json`` in its own folder (``attempt-NN``) and none is
ever removed. Each runner action is listed as an intervention, marked ``observe`` (it only read
or graded) or ``steer`` (it sent the agent words: a policy answer, an evaluator finding, a held
merge's condition, a loop the runner started). Only a new commit on refs/heads/main, with no
merge left in progress, is delivery: a setup response, a proposed record, a closed intent, a
staged merge or the agent's own claim never is.
"""

from __future__ import annotations

import json
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

# terminal reasons (SR-486)
DELIVERED = "delivered"
NOT_DELIVERED = "agent_stopped_not_delivered"
LOOP_SKIPPED = "loop_skipped"
OWNER_DECISION = "owner_decision_required"
JUDGE_NOT_DISPATCHED = "judge_not_dispatched"
JUDGE_FAILED = "judge_dispatch_failed"
JUDGE_TIMEOUT = "judge_dispatch_timeout"
EVALUATOR_REJECTED = "evaluator_rejected_retries_exhausted"
MERGE_HELD_OWNER = "merge_held_owner_decision"
RECOVERY_EXHAUSTED = "recovery_exhausted"
WALL_TIMEOUT = "wall_timeout"
PAID_MODEL = "paid_model_used"
INFRA = "infrastructure_failure"


def delivered(main_start: str | None, main_end: str | None, merging: bool) -> bool:
    """SR-487: a new commit on main, with no merge left half done."""
    return bool(main_end) and main_end != main_start and not merging


@dataclass
class Attempt:
    wave: str
    arm: str
    round: int
    number: int
    mode: str                       # observe | full-loop | none (stock)
    model_requested: str
    policy_sha256: str
    iaso_revision: str = ""
    wheel_sha256: str = ""
    started_at: float = field(default_factory=time.time)
    session_id: str | None = None
    previous_session_id: str | None = None
    loop: dict[str, Any] | None = None            # {digest, intent, started_by, checkout}
    intent_ids: list[str] = field(default_factory=list)
    main_start: str | None = None
    main_end: str | None = None
    merging_at_end: bool = False
    delivered: bool = False
    terminal: dict[str, Any] = field(default_factory=lambda: {"reason": INFRA, "detail": ""})
    interventions: list[dict[str, Any]] = field(default_factory=list)
    questions: list[dict[str, Any]] = field(default_factory=list)
    retries: dict[str, int] = field(default_factory=dict)
    judge: dict[str, Any] = field(default_factory=dict)
    verdicts: list[dict[str, Any]] = field(default_factory=list)
    merge_holds: list[dict[str, Any]] = field(default_factory=list)
    calls: list[dict[str, Any]] = field(default_factory=list)
    models_used: list[str] = field(default_factory=list)
    flags: list[str] = field(default_factory=list)
    usage_total: dict[str, float] = field(default_factory=dict)
    elapsed_seconds: float = 0.0

    def intervene(self, kind: str, what: str, text: str = "") -> None:
        assert kind in ("observe", "steer"), kind
        self.interventions.append({"at": round(time.time() - self.started_at, 2), "kind": kind,
                                   "what": what, **({"text": text} if text else {})})

    def end(self, reason: str, detail: str = "") -> None:
        self.terminal = {"reason": reason, "detail": detail}

    def save(self, folder: Path) -> Path:
        self.elapsed_seconds = round(time.time() - self.started_at, 2)
        path = Path(folder) / "attempt.json"
        path.write_text(json.dumps(asdict(self), indent=2) + "\n")
        return path


def next_folder(round_dir: Path) -> tuple[int, Path]:
    """A new ``attempt-NN`` under ``round_dir``; earlier attempts are kept as they are."""
    round_dir.mkdir(parents=True, exist_ok=True)
    n = 1 + max((int(p.name[8:]) for p in round_dir.glob("attempt-[0-9][0-9]")), default=0)
    folder = round_dir / f"attempt-{n:02d}"
    folder.mkdir()
    return n, folder
