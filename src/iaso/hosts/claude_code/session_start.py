"""SessionStart: the session lines of the one table of insights (SR-374): the intent being
worked on, what changed since the agent last looked and what blocks now, a few lines and no
separate brief (INT-114).

Every line goes through the one emitter (``iaso.present.delta``, sp5 3): a resumed
session that already has a line gets nothing new. Context, never procedure. Also writes
``.iaso/session/status.json`` so the status line has data from the first turn.

The records lines are computed first and kept (``HookContext.keep``): when the budget runs
out, they are still given and only the tests check is left out. The tests summary is cached
under the verify fingerprint, so a warm start builds no test map.
"""

from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Any, TextIO

from iaso.hosts.claude_code.hookio import (
    HookContext,
    HookOutput,
    hook_budget,
    read_json,
    run_hook,
)
from iaso.hosts.claude_code.providers import LAZY, verify_api
from iaso.paths import state_dir

HARD_CAP = 40
NOT_CHECKED = "tests: not checked (budget)"


class StepTimer:
    """Milliseconds per step, written to ``.iaso/session/<id>/timing.json`` only with
    ``IASO_HOOK_TIMING=1`` (a measurement aid; the hook records nothing otherwise)."""

    def __init__(self, ctx: HookContext) -> None:
        self.ctx = ctx
        self.on = os.environ.get("IASO_HOOK_TIMING") == "1"
        self.steps: dict[str, float] = {}
        if self.on:  # interpreter start and the hook module's imports, before the handler
            self.steps["imports"] = round(ctx.deadline.elapsed_s() * 1000, 1)
        self._last = time.monotonic()

    def mark(self, name: str) -> None:
        """Close the step ``name``: the time since the previous mark."""
        if not self.on:
            return
        now = time.monotonic()
        self.steps[name] = round(self.steps.get(name, 0.0) + (now - self._last) * 1000, 1)
        self._last = now

    def write(self) -> None:
        if not self.on:
            return
        from iaso.hosts.claude_code.hookio import write_json_atomic

        try:
            write_json_atomic(self.ctx.session_dir / self.ctx.session_id / "timing.json",
                              {"steps": self.steps, "total_ms": round(
                                  self.ctx.deadline.elapsed_s() * 1000, 1)})
        except OSError:
            pass


def _clip_list(items: list[str], shown: int = 2) -> str:
    head = ", ".join(items[:shown])
    return head + (f", +{len(items) - shown} more" if len(items) > shown else "")


def tests_summary(core: Any, verify: Any) -> dict[str, Any]:
    """The brief's test evidence, as plain JSON (cached by the verify fingerprint)."""
    from iaso.hosts.claude_code.snapshot import tests_state

    pending = verify.full_pending()
    requirement_ids = [i for i, r in core.index().items() if r.kind == "requirement"]
    mapped = verify.tests_for(requirement_ids) if requirement_ids else {}
    nodes = sorted({n for tests in mapped.values() for n in tests})
    evidence = verify.evidence(nodes) if nodes else {}
    state, failing, regressions = tests_state(evidence)
    return {
        "nodes": len(nodes),
        "fresh": sum(e.state in ("fresh-pass", "flaky-pass") for e in evidence.values()),
        "state": state, "failing": list(failing), "regressions": list(regressions),
        "not_yet": sorted(n for n, e in evidence.items()
                          if e.state == "fresh-fail" and not e.regression),
        "pending": bool(pending.pending), "reasons": list(pending.reasons)}


BACKGROUND = "tests: not checked (checking in the background)"


def cached_summary(core: Any, verify: Any) -> dict[str, Any]:
    derived = getattr(verify, "derived", None)
    if derived is not None:
        verify.full_pending()  # a cold test map raises inside and starts its detached build
        if getattr(verify, "map_missing", None) is not None:
            return {"background": True}  # never cached: the next start reads the built map
    if derived is None:  # a VerifyAPI without the cache (tests' fakes)
        return tests_summary(core, verify)
    return derived("brief_tests", lambda: tests_summary(core, verify))


def brief(core: Any, session: str = "") -> list[Any]:
    """SR-374: the insight table's session lines (``delta.Line``): the intent being worked on,
    what changed since the agent last looked and what blocks now, no counts. There is no
    separate session brief (INT-114)."""
    from iaso.present import insights

    return insights.lines("session", core, {"session": session})[:HARD_CAP]


def auto_approve_off(core: Any) -> str | None:
    """``off`` when the owner never turned auto-approve on (no owner ``config`` event), else
    the last snapshot's value, both known without the judgment modules the full state would
    import (HC2); None when it must be worked out (CAPTURE's ``auto_approve_state``, which
    snapshot defaults to; the stop hook writes the full state again)."""
    from iaso.capture.ownerconfig import latest

    if latest(core.events(), core.root) is None and not core.config.auto_approve.enabled:
        return "off"
    last = read_json(state_dir(Path(core.root)) / "session" / "status.json")
    known = last.get("auto_approve") if isinstance(last, dict) else None
    return known if known in ("on", "off", "suspended") else None


def conflicts_line(core: Any) -> str | None:
    """One line counting the open intent conflicts (sp6 8.3); the cards come with
    /iaso conflicts or the stop hook."""
    try:
        from iaso.hosts.claude_code.snapshot import open_conflict_count
        from iaso.present.owner_text import CONFLICTS_BRIEF
    except ImportError:
        return None
    from iaso import levels

    count = 0 if levels.off("ask.version", core.root) else open_conflict_count(core)
    return CONFLICTS_BRIEF.format(n=count) if count and levels.held(
        "ask.version", f"{count} open conflicts", core.root) else None  # /iaso conflicts lists


def handle(ctx: HookContext, *, verify: Any = LAZY) -> HookOutput:
    """The panel's handshake first, then the records brief (kept through any cut), then the
    tests line."""
    from iaso.mod import handshake

    timer = StepTimer(ctx)
    # SR-125: host.json and the brief's record before any step the budget can cut, so the
    # panel finds iaso's interpreter even when the rest of this hook is cut short
    try:
        handshake.session_start(ctx)
    except Exception:  # noqa: BLE001 - a broken panel file never costs the records brief
        pass
    timer.mark("handshake")
    # a resumed session is live again: its folder must not go at the next landing
    (ctx.session_dir / ctx.session_id / "ended.json").unlink(missing_ok=True)
    try:
        return _handle(ctx, verify, timer)
    finally:
        timer.write()


def _handle(ctx: HookContext, verify: Any, timer: StepTimer) -> HookOutput:
    from iaso.api import open_core
    from iaso.contracts import FullPending
    from iaso.hosts.claude_code.hygiene import GIT_TIMEOUT_S, TreeScan
    from iaso.hosts.claude_code.snapshot import build_snapshot, write_snapshot
    from iaso.present.delta import Line, open_emitter, reset

    timer.mark("imports")
    try:  # advisory: older git hooks are brought up to date (SR-132, SR-539)
        from iaso.boundary.premerge import refresh_post_hook, refresh_pre_commit_hook
        from iaso.boundary.prepush import refresh_pre_push_hook

        refresh_post_hook(ctx.root)
        refresh_pre_commit_hook(ctx.root)
        refresh_pre_push_hook(ctx.root)
    except Exception:  # noqa: BLE001
        pass
    # work left in the tree from before is told only at the start of a conversation
    scan = TreeScan(ctx.root) if ctx.data.get("source") not in ("resume", "compact") else None
    core = open_core(ctx.root)
    timer.mark("core_open")
    if ctx.data.get("source") != "resume":
        # a new conversation, /clear or compaction: the agent's context lost what earlier
        # hooks injected, so records come again (R9); a resumed one keeps its transcript
        reset(ctx.session_dir, ctx.session_id)
    emitter = open_emitter(ctx, "session-start", config=core.config)
    if timer.on:
        core.index()
        timer.mark("index")
    # no soft-budget check before the records brief: only the watchdog bounds it
    records_brief = [x if isinstance(x, Line) else Line(x)
                     for x in brief(core, ctx.session_id)]
    ctx.keep(emitter.add(records_brief, commit=False))
    timer.mark("brief")
    # the status line's snapshot as soon as the records are read, tests unknown: the tests
    # check can outlast the hook's watchdog, which must not leave the line on an older session
    present = getattr(core.config, "present", None)
    auto_off = auto_approve_off(core)
    write_snapshot(ctx.root, build_snapshot(core, auto_approve=auto_off), present=present)
    timer.mark("snapshot")
    verify = verify_api(core, verify)
    summary = None
    if verify is not None:
        ctx.deadline.check("tests")
        summary = cached_summary(core, verify)
    timer.mark("tests_summary")
    from iaso.present.insights import blocks_line  # SR-374 EX-9: the tests only when they block

    blocks = blocks_line(summary)
    lines = emitter.add([*records_brief, *([Line(blocks)] if blocks else [])])
    ctx.keep(lines)
    conflicts = conflicts_line(core)  # sp6 8.3: a merge left intent awaiting the owner
    if conflicts:
        lines += emitter.add([Line(conflicts)])
        ctx.keep(lines)
    if summary is not None and not summary.get("background"):
        # the tests known: the snapshot again, before the optional lines
        pending = FullPending(summary["pending"], tuple(summary["reasons"]))
        tests = (summary["state"], tuple(summary["failing"]), tuple(summary["regressions"]))
        write_snapshot(ctx.root, build_snapshot(core, full_pending=pending, tests_summary=tests,
                                      auto_approve=auto_off),
                       present=present)
    timer.mark("snapshot")
    leftover = None if scan is None else scan.line(min(GIT_TIMEOUT_S, ctx.deadline.remaining_s()))
    timer.mark("tree_scan")
    if leftover:  # INT-027: work from before this session, said before any new work
        del lines[HARD_CAP - 1:]  # the cap holds: at worst the brief's last line makes room
        lines += emitter.add([Line(leftover)])
        ctx.keep(lines)
    from iaso import levels
    from iaso.hosts.claude_code.hookio import hard_limit_note

    if told := levels.notice(ctx.root):
        lines += emitter.add([Line(told, must=True)])
        ctx.keep(lines)
    clamped = hard_limit_note(ctx.root)  # SR-310 EX-7: a limit asked above the host's is said
    if clamped:  # SR-277, SR-374: through the emitter, once per session; never cut by the budget
        lines += emitter.add([Line(clamped, must=True)])
        ctx.keep(lines)
    try:  # SR-619: the plugin's own freshness; advisory, never costs the brief
        from iaso.hosts.claude_code import plugin_refresh

        stale = plugin_refresh.at_session_start(ctx.root)
    except Exception:  # noqa: BLE001
        stale = None
    if stale:
        lines += emitter.add([Line(stale, must=True)])
        ctx.keep(lines)
    if not ctx.deadline.expired():  # sp6 9.4: other worktrees and branches, R17 conflicts
        from iaso.awareness.turn import at_session_start

        lines += emitter.add(at_session_start(core, ctx.deadline))
        ctx.keep(lines)
    # SR-298: records waiting on a judge are queued in the background
    if not ctx.deadline.expired():
        from iaso.understand import backlog

        backlog.spawn(core, ctx.session_id)
        if scan is not None:        # SR-661: a new session, not one that goes on
            from iaso.understand import issues

            issues.queue_look(core, ctx.session_id)
    timer.mark("awareness")
    emitter.close()
    return HookOutput(text="\n".join(lines))


def main(*, stdin: TextIO | None = None, stdout: TextIO | None = None,
         root: Path | str | None = None, watchdog: bool = False, start: float | None = None,
         verify: Any = LAZY) -> int:
    return run_hook("session-start", lambda ctx: handle(ctx, verify=verify), stdin=stdin,
                    stdout=stdout, root=root, budget_ms=hook_budget("session_start"),
                    watchdog=watchdog, start=start)
