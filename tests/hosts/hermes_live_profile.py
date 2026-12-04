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

import secrets
import shutil
import subprocess
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from pathlib import Path

GUARD_BYPASS = {"HERMES_STATE_DB_GUARD_BYPASS": "1"}


@contextmanager
def live_profile(hermes_bin: str, env: Mapping[str, str]) -> Iterator[Path]:
    """A fresh Hermes profile folder, yielded as its home and deleted on the way out. It is
    made directly, not with ``hermes profile create``: Hermes's shared gateway reads a
    profile's plugins once, when it first sees the profile, so the test installs iaso in it
    before the first Hermes call shows it to the gateway."""
    from iaso.hosts.hermes.models import profiles_root

    name = "iaso-live-" + secrets.token_hex(4)
    clean = {**{k: v for k, v in env.items() if k != "HERMES_HOME"}, **GUARD_BYPASS}
    home = profiles_root() / name
    home.mkdir(parents=True)
    try:
        yield home
    finally:
        subprocess.run([hermes_bin, "profile", "delete", "-y", name], env=clean,
                       capture_output=True, text=True, timeout=120)
        shutil.rmtree(home, ignore_errors=True)
