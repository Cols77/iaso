"""Triage of the judge's open questions: which are old and may be closed (ANSWERED, OUTDATED,
FALSE-HOLD, DUPLICATE, ENDED) and which are LIVE. ``iaso question archive`` moves the store's
closable ones into the archive; never a LIVE one, never one the judge is still reading."""

from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any

LIVE = "LIVE"
FALSE_HOLD = re.compile(r"go to release the hold|an addition to .{1,80} or a proper intent change",
                        re.IGNORECASE)


@dataclass
class Row:
    key: str
    session: str
    at: str
    records: list[str]
    verdict: str
    reason: str
    store: bool          # an entry of the shared store (movable); else a checkout's own file
    owner: str = ""      # the checkout (branch) that owns a non-store entry
    pending: bool = False


def _touched(root: Path, core: Any) -> set[str] | None:
    """Records whose code this checkout changes (uncommitted or on its branch); None if unknown."""
    paths: set[str] = set()
    for args in (["status", "--porcelain"], ["diff", "--name-only", "main...HEAD"]):
        out = subprocess.run(["git", "--no-optional-locks", *args], cwd=root, text=True,
                             capture_output=True)      # status alone would rewrite the index
        if out.returncode:
            return None
        paths |= {line[3:] if args[0] == "status" else line for line in out.stdout.splitlines()}
    return {r for ids in core.records_for_paths(sorted(paths)).values() for r in ids}


def triage(root: Path | str, *, stored: bool = False) -> list[Row]:
    """Each open question with its verdict; ``stored``: only those of the shared store, without
    reading every session's own file."""
    from iaso import questions
    from iaso.api import open_core
    from iaso.capture.clarify import superseded_ids
    from iaso.understand import judge

    root = Path(root)
    core = open_core(root)
    index = core.index()
    gone = superseded_ids(index)
    keys, topics = judge._closures(core)
    store_dir = questions._store(root)
    held = {str(q["key"]): q for q in questions.open_(root)}
    logged = {} if stored else {str(q.get("key")): q for q in judge.unanswered_anywhere(core)}
    touched = _touched(root, core)
    rows: list[Row] = []
    for key in dict.fromkeys([*held, *logged]):
        s, j = held.get(key), logged.get(key)
        hashes = {str(r["id"]): r.get("hash")      # the store keeps {id, hash} too (SR-609)
                  for r in [*((s or {}).get("records") or ()), *((j or {}).get("records") or ())]
                  if isinstance(r, dict)}
        ids = sorted(questions.ids(s)) if s else list(hashes)
        session = str((s or j or {}).get("session") or "")
        at = str((s or j or {}).get("at") or "")
        verdict, reason = LIVE, "nothing closes it"
        if judge._closed({"key": key, **(j or {})}, keys, topics):
            verdict, reason = "ANSWERED", "the log holds the owner's answer"
        elif (bad := [i for i in ids if i not in index or i in gone
                      or (hashes.get(i) and index[i].hash != hashes[i])]):
            verdict = "OUTDATED"
            reason = f"{', '.join(bad)} changed, superseded or gone since it was asked"
        elif FALSE_HOLD.search(key):
            verdict, reason = "FALSE-HOLD", "the edit-hold prompt of a false hold"
        elif (session and (store_dir / "ended" / session).exists() and touched is not None
              and not set(ids) & touched):
            verdict, reason = "ENDED", f"session {session[:8]} ended, its records stay put"
        rows.append(Row(key, session, at, ids, verdict, reason, s is not None,
                        str((j or {}).get("branch") or ""),
                        bool(s) and questions.judge_pending(root, ids)))
    live = [r for r in rows if r.verdict == LIVE]     # DUPLICATE: the newest stays
    for r in sorted(live, key=lambda r: r.at, reverse=True):
        if r.verdict != LIVE:
            continue
        for o in live:
            if o is not r and o.verdict == LIVE and o.at <= r.at \
                    and set(o.records) == set(r.records) \
                    and SequenceMatcher(None, o.key, r.key).quick_ratio() > 0.9 \
                    and SequenceMatcher(None, o.key, r.key).ratio() > 0.9:
                o.verdict, o.reason = "DUPLICATE", f"near-same as the newer one asked {r.at}"
    return rows


def archive(root: Path | str, words: list[str], apply: bool) -> int:
    """Print what closing would do (and do it with ``apply``); ``words`` limit it to the
    questions they start. Refuses, moving nothing, a named LIVE question, or one the judge reads."""
    from iaso import questions
    from iaso.understand.judge import question_key

    rows = triage(root)
    wanted = [question_key(w) for w in words]
    picked = [r for r in rows if not wanted or any(r.key.startswith(w) for w in wanted)]
    for r in picked:
        if wanted and (r.verdict == LIVE or r.pending):
            why = "LIVE" if r.verdict == LIVE else "being read by the judge"
            print(f"iaso: refused: {r.key[:70]!r} is {why}.")
            return 1
    closable = [r for r in picked if r.verdict != LIVE and not r.pending]
    for r in closable:
        where = "archive" if r.store else f"owned by {r.owner or 'another checkout'}, not moved"
        print(f"{r.verdict}: {r.key[:90]} -> {where} ({r.reason})")
    mine = [r for r in closable if r.store]
    if apply and mine:
        for verdict in sorted({r.verdict for r in mine}):
            questions.archive_keys(root, [r.key for r in mine if r.verdict == verdict],
                                   f"{verdict.lower()}: closed by iaso question archive")
    print(f"iaso: {len(mine)} store entries {'archived' if apply else 'would be archived'}, "
          f"{len(closable) - len(mine)} owned elsewhere and left, "
          f"{len([r for r in picked if r.verdict == LIVE])} live kept.")
    return 0
