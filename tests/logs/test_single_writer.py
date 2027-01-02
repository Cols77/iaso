"""SP6 6.2: ``log.append`` (and the migration in ``log.py``) is the only writer under
``.iaso/log/`` (SR-073)."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.sr("SR-232")

SRC = Path(__file__).resolve().parents[2] / "src" / "iaso"
LOG_REF = re.compile(r"log_dir|log_kind_dir|log_events|log_evidence|log_path\(|log_head|"
                     r"log_pack\(|\.iaso/log")
WRITES = re.compile(r"write_text|write_bytes|\.touch\(|os\.link|os\.replace|unlink|"
                    r"os\.remove|open\([^)]*[\"'][wa]b?[\"']")
# guard.py / pretool.py only refuse agent edits under the log
# readers and declarations that name the log directory without writing under it
# (ids/mergefix.py and mergedriver/conflicts.py only stage, with git add, the entries
# log.append wrote; boundary/premerge.py, the merge check, only reads the log folder and never
# writes it)
READERS = {"paths.py", "commands.py", "merge.py", "validate.py", "hosts/claude_code/install.py",
           "hosts/claude_code/stop.py", "ids/mergefix.py", "mergedriver/conflicts.py",
           "guard.py", "hosts/claude_code/pretool.py", "boundary/premerge.py",
           "boundary/landing.py",  # names log paths to stage the tidy commit; writes none
           "ownerstore.py",  # read the landed log names; name the folder in text
           "understand/loops.py",  # reads the closed loops and the owner's answers; writes none
           "signing.py",  # reads an entry's signature; log.write_beside writes it
           "ownresults.py",  # reads iaso's own entries and commits them; writes none
           "access.py"}  # the ownership table names the log folder to refuse writes there


def test_only_log_py_writes_under_iaso_log() -> None:
    referencing: dict[str, list[str]] = {}
    for path in SRC.rglob("*.py"):
        rel = path.relative_to(SRC).as_posix()
        lines = [line for line in path.read_text(encoding="utf-8").splitlines()
                 if LOG_REF.search(line)]
        if lines:
            referencing[rel] = lines
    assert "log.py" in referencing
    assert set(referencing) - {"log.py"} <= READERS, sorted(set(referencing) - READERS)
    for rel, lines in referencing.items():
        if rel == "log.py":
            continue
        assert not [line for line in lines if WRITES.search(line)], rel
