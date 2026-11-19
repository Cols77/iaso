"""The time a process may still spend on steps that can wait (case hook-question-answer-e98405d1).

A hook that must end before its watchdog sets the limit once (``until``); every git call made
under it takes a timeout no longer than the time left (``cap``), and the hook asks ``left``
before it starts a step. Outside ``until`` nothing is limited. Standard library only.
"""

from __future__ import annotations

import time
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

MIN_S = 0.05     # the timeout of a call made with no time left: it ends at once, it never waits

_until: ContextVar[float | None] = ContextVar("iaso_timebox", default=None)


@contextmanager
def until(seconds: float) -> Iterator[None]:
    """Limit the steps inside to ``seconds`` from now; an inner limit never extends an outer."""
    before = _until.get()
    end = time.monotonic() + max(float(seconds), 0.0)
    token = _until.set(end if before is None else min(before, end))
    try:
        yield
    finally:
        _until.reset(token)


def left() -> float | None:
    """Seconds left under the limit (0 once it has passed); None when nothing limits."""
    end = _until.get()
    return None if end is None else max(end - time.monotonic(), 0.0)


def cap(timeout: float | None) -> float | None:
    """``timeout`` cut to the time left: the timeout a subprocess call takes under the limit."""
    remaining = left()
    if remaining is None:
        return timeout
    remaining = max(remaining, MIN_S)
    return remaining if timeout is None else min(float(timeout), remaining)
