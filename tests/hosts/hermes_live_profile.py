"""A throwaway Hermes profile for the live tests (SR-474, SR-476).

Hermes keeps its own Python packages under the account's Hermes home, so a live test cannot point
HERMES_HOME at an empty temporary folder: Hermes then starts without its packages (no ruamel). A
profile is Hermes's own isolated home: its config, sessions and plugins are its own, and it finds
the shared packages. Each live test makes one with a random name and deletes it afterwards.

Hermes refuses to open a state database under its real root from any process with pytest in its
ancestry; a spawned child that genuinely needs one exports HERMES_STATE_DB_GUARD_BYPASS=1 (Hermes's
own escape for that case). Here the database is the throwaway profile's, never the default one, so
the live tests add GUARD_BYPASS to the child's environment."""

from __future__ import annotations

import re
import secrets
import subprocess
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from pathlib import Path

GUARD_BYPASS = {"HERMES_STATE_DB_GUARD_BYPASS": "1"}


@contextmanager
def live_profile(hermes_bin: str, env: Mapping[str, str]) -> Iterator[Path]:
    """Create a fresh Hermes profile and yield its home folder; delete it on the way out."""
    name = "iaso-live-" + secrets.token_hex(4)
    clean = {**{k: v for k, v in env.items() if k != "HERMES_HOME"}, **GUARD_BYPASS}
    subprocess.run([hermes_bin, "profile", "create", name], env=clean, check=True,
                   capture_output=True, text=True, timeout=120)
    try:
        shown = subprocess.run([hermes_bin, "profile", "show", name], env=clean, check=True,
                               capture_output=True, text=True, timeout=60).stdout
        found = re.search(r"^Path:\s*(\S.*)$", shown, re.MULTILINE)
        assert found, shown
        yield Path(found.group(1).strip())
    finally:
        subprocess.run([hermes_bin, "profile", "delete", "-y", name], env=clean,
                       capture_output=True, text=True, timeout=120)
