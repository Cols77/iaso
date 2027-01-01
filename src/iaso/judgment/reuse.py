"""A decision model's answer to a question that only hints, kept a week for the same request: same
model, state and questions. At most 30% of the judgments since October were such a repeat, most
within a day, and the verdict changed in 2% of repeats. Nothing here may decide alone: any program
of this machine can write the file (``DeciderBackend._ask``). The file is in the git common
directory (this machine only, every work copy reads it): hashes, labels and numbers, never the text
asked about. A store that cannot be read or written only costs the call it would have saved."""

from __future__ import annotations

import contextlib
import json
import sqlite3
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from iaso.judgment.model import (
    JudgmentAnswer,
    JudgmentRecord,
    JudgmentRequest,
    make_record,
    question_set_hash,
    request_fingerprint,
    state_hash,
)

FILE = "iaso-judge-answers.sqlite"
KEEP_S = 7 * 86_400


@contextlib.contextmanager
def _open(root: Any) -> Iterator[sqlite3.Connection]:
    from iaso.heavy import common_dir

    db = sqlite3.connect(common_dir(Path(root)) / FILE, timeout=1)
    try:
        with db:
            db.execute("CREATE TABLE IF NOT EXISTS answers "
                       "(request TEXT PRIMARY KEY, at REAL, model TEXT, answers TEXT)")
            yield db
    finally:
        db.close()


def _key(request: JudgmentRequest) -> str:
    return request_fingerprint(state_hash(request.state), question_set_hash(request.questions),
                               request.model)


def get(root: Any, request: JudgmentRequest) -> JudgmentRecord | None:
    with contextlib.suppress(Exception), _open(root) as db:
        row = db.execute("SELECT at, model, answers FROM answers WHERE request = ? AND at > ?",
                         (_key(request), time.time() - KEEP_S)).fetchone()
        if row is not None:
            return make_record(
                request, outcome="ok", resolved_version=row[1],
                timestamp=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(row[0])),
                answers={name: JudgmentAnswer(**a) for name, a in json.loads(row[2]).items()})
    return None


def put(root: Any, request: JudgmentRequest, record: JudgmentRecord) -> None:
    with contextlib.suppress(Exception), _open(root) as db:
        now = time.time()
        db.execute("DELETE FROM answers WHERE at <= ?", (now - KEEP_S,))
        db.execute("INSERT OR REPLACE INTO answers VALUES (?, ?, ?, ?)",
                   (_key(request), now, record.resolved_version,
                    json.dumps({name: vars(a) for name, a in record.answers.items()})))
