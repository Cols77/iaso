"""Hermes on OpenRouter free models (SR-474, DEC-698, DEC-691).

The model order, the profile setup (``iaso hosts install hermes --model-setup``) and the
key rule (DEC-712, the owner's choice): iaso reads the key from ``OPENROUTER_API_KEY`` in the
environment and puts it into the Hermes profile's own secrets file (``.env``, owner-only
permissions), because Hermes v0.23.6 gives its background gateway the key only from that file,
never from the environment of the shell that started it. The key is never printed, and no iaso
or repository file holds it."""

from __future__ import annotations

import json
import os
import re
import secrets
import stat
import subprocess
import tempfile
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from pathlib import Path

from iaso.config import PROVIDER_DEFAULTS

KEY_ENV = "OPENROUTER_API_KEY"
BASE_URL = "https://openrouter.ai/api/v1"
DEFAULT_MODEL = PROVIDER_DEFAULTS["hermes"]["haiku"]
FREE_ALTERNATES = ("nvidia/nemotron-3.5-super-vl:free", "google/gemma-4-31b-it:free")
PAID_MODEL = "deepseek/deepseek-v4.1-flash-1017"
PLUGIN_NAME = "iaso"


def chain(model: str = DEFAULT_MODEL, paid_fallback: bool = True) -> list[str]:
    """The models to try in order for ``model``: itself, the other free ones, the paid last.
    Only a free model falls back; any other is tried alone. ``paid_fallback=False``
    (``understand.paid_fallback``) leaves the paid model out."""
    if not model.endswith(":free"):
        return [model]
    free = [model, *(m for m in (DEFAULT_MODEL, *FREE_ALTERNATES) if m != model)]
    return [*free, PAID_MODEL] if paid_fallback else free


def is_paid(model: str) -> bool:
    return model == PAID_MODEL


def missing_key_message() -> str:
    return f"{KEY_ENV} is not set in the environment; Hermes on OpenRouter needs it"


def hermes_home() -> Path:
    return Path(os.environ.get("HERMES_HOME") or Path.home() / ".hermes")


def find_key(env: Mapping[str, str] | None = None) -> str:
    """The OpenRouter key: from ``env`` (default the process environment), else from the active
    Hermes profile's ``.env`` (``HERMES_HOME``, default ``~/.hermes``). Empty when neither has
    it. The key is returned, never printed."""
    env = os.environ if env is None else env
    if env.get(KEY_ENV):
        return env[KEY_ENV]
    home = Path(env.get("HERMES_HOME") or Path.home() / ".hermes")
    try:
        lines = (home / ".env").read_text("utf-8").splitlines()
    except (OSError, ValueError):
        return ""
    for line in lines:
        if not _defines_key(line):
            continue
        body = line.strip()
        if body.startswith("export "):
            body = body[len("export "):].lstrip()
        value = body.split("=", 1)[1].strip()
        if len(value) >= 2 and value[0] == value[-1] == '"':
            return value[1:-1].replace('\\"', '"').replace("\\\\", "\\")
        if len(value) >= 2 and value[0] == value[-1] == "'":
            return value[1:-1]
        # an unquoted value ends at an inline comment, as judgment.decider.parse_env_value reads it
        return value.split(" #", 1)[0].split("\t#", 1)[0].strip()
    return ""


def _defines_key(line: str) -> bool:
    body = line.strip()
    if body.startswith("export "):
        body = body[len("export "):].lstrip()
    return body.split("=", 1)[0].strip() == KEY_ENV and "=" in body


def _quoted(value: str) -> str:
    """A ``.env`` value: bare when it is plain, else double-quoted with \\ and \" escaped."""
    if value and all(c.isalnum() or c in "-_.:/+@" for c in value):
        return value
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def write_key(home: Path, value: str, *, dry_run: bool = False) -> str:
    """Put ``OPENROUTER_API_KEY`` into ``home/.env``, keeping every other line, with owner-only
    permissions (0600). Returns ``changed``, ``already set`` or ``would change``; never the key."""
    path = home / ".env"
    lines = path.read_text("utf-8").splitlines(keepends=True) if path.exists() else []
    entry = f"{KEY_ENV}={_quoted(value)}\n"
    kept = [line for line in lines if not _defines_key(line)]
    if kept and not kept[-1].endswith("\n"):
        kept[-1] += "\n"
    new = "".join(kept) + entry
    old = "".join(lines)
    # Windows has no owner-only mode bits to check
    private = path.exists() and (os.name == "nt" or stat.S_IMODE(path.stat().st_mode) & 0o077 == 0)
    if new == old and private:
        return "already set"
    if dry_run:
        return "would change"
    home.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".env.", dir=home)   # created 0600 where modes exist
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(new)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
    return "changed"


def setup(home: Path | None = None, *, dry_run: bool = False, key: str = "",
          paid_fallback: bool = True) -> list[str]:
    """Write the OpenRouter provider, the default model and the fallback chain into the
    profile's ``config.yaml``, keeping every other entry. Returns the lines to print.
    ``dry_run`` reads the file and reports what would change, writing nothing. ``key`` is the
    key to write (default: ``find_key()``), so a caller never puts it in ``os.environ``
    (report-ebef4ca0); ``paid_fallback=False`` (understand.paid_fallback) leaves the paid model
    out of the profile's fallbacks too."""
    import yaml

    home = home or hermes_home()
    path = home / "config.yaml"
    try:
        loaded = yaml.safe_load(path.read_text("utf-8")) if path.exists() else None
    except (OSError, yaml.YAMLError) as exc:
        raise ValueError(f"{path} cannot be read: {exc}") from exc
    config = loaded if isinstance(loaded, dict) else {}
    model = config.get("model") if isinstance(config.get("model"), dict) else {}
    model.update({"provider": "openrouter", "base_url": BASE_URL, "default": DEFAULT_MODEL})
    config["model"] = model
    config["fallback_providers"] = [{"provider": "openrouter", "model": m}
                                    for m in chain(DEFAULT_MODEL, paid_fallback)[1:]]
    # Hermes loads a plugin only when the profile's plugins.enabled lists it: list iaso here
    plugins = config.get("plugins") if isinstance(config.get("plugins"), dict) else {}
    enabled = plugins.get("enabled") if isinstance(plugins.get("enabled"), list) else []
    if PLUGIN_NAME not in enabled:
        enabled = [*enabled, PLUGIN_NAME]
    plugins["enabled"] = enabled
    config["plugins"] = plugins
    text = yaml.safe_dump(config, sort_keys=False, allow_unicode=True)
    changed = not path.exists() or path.read_text("utf-8") != text
    key = key or find_key()
    if not key:
        raise ValueError(missing_key_message())
    key_state = write_key(home, key, dry_run=dry_run)
    if dry_run:
        state = "would change" if changed else "already set"
        return [f"Hermes model: {DEFAULT_MODEL} on OpenRouter ({path}: {state}, nothing written)",
                "fallbacks: " + ", ".join(chain(DEFAULT_MODEL, paid_fallback)[1:]),
                f"{KEY_ENV} in {home / '.env'}: {key_state}, nothing written"]
    if changed:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, "utf-8")
    return [f"Hermes model: {DEFAULT_MODEL} on OpenRouter ({path})",
            "fallbacks: " + ", ".join(chain(DEFAULT_MODEL, paid_fallback)[1:]),
            f"the {PLUGIN_NAME} plugin is in this profile's plugins.enabled",
            f"{KEY_ENV} from the environment is in Hermes's own secrets file {home / '.env'} "
            f"(owner-only, {key_state}); no iaso or repository file holds it",
            f"a run that falls back to the paid model {PAID_MODEL} says so"]


def profiles_root() -> Path:
    """Where Hermes keeps named profiles: ``profiles/`` under the account's Hermes home (the
    password database's home, as Hermes resolves it, not ``$HOME``)."""
    try:
        import pwd

        account = Path(pwd.getpwuid(os.getuid()).pw_dir)
    except (ImportError, KeyError, AttributeError):
        account = Path.home()
    return account / ".hermes" / "profiles"


LEFT_BEHIND_S = 3600   # a profile named without its process id is taken as left behind after
OWNER_FILE = ".iaso-owner"    # the host and process that made the profile
_PID_NAME = re.compile(r"([0-9]+)-[0-9a-f]+")


def _host() -> str:
    import socket

    return socket.gethostname()


def _left_behind(old: Path, prefix: str) -> bool:
    """Whether profile ``old`` belongs to no running evaluator: made on this host by a process
    that is gone, or named the old way (no process id) and ``LEFT_BEHIND_S`` old. A profile of
    another host (a shared home) is never taken: its process cannot be seen from here."""
    import time

    from iaso.understand.worker import _pid_alive  # Windows-safe: os.kill would end it there

    named = _PID_NAME.fullmatch(old.name[len(prefix):])
    try:
        host = json.loads((old / OWNER_FILE).read_text("utf-8")).get("host")
    except (OSError, ValueError, AttributeError):
        host = None
    aged = time.time() - old.stat().st_mtime >= LEFT_BEHIND_S
    if named is None:   # no process id in the name (made before it was there): age alone
        return aged
    if host is None:    # no host marker (never written, or caught between folder and marker):
        # old and its process gone, so a live evaluator running past the hour keeps it
        return aged and not _pid_alive(int(named.group(1)))
    return host == _host() and not _pid_alive(int(named.group(1)))


def _sweep_left_behind(root: Path, prefix: str) -> None:
    """report-ba4b4059: an evaluator killed mid-run (a terminal's timeout) never reaches its
    cleanup and leaves its profile behind, key file included. Before a new profile is made,
    every ``prefix`` profile left behind (``_left_behind``) loses its key file first, then its
    folder. Nothing here may stop the new profile: a profile that cannot be read or removed
    is left for a later sweep."""
    import shutil

    for old in root.glob(prefix + "*") if root.is_dir() else ():
        try:
            if not old.is_dir() or not _left_behind(old, prefix):
                continue
            (old / ".env").unlink(missing_ok=True)
        except (OSError, ValueError, OverflowError):
            continue
        shutil.rmtree(old, ignore_errors=True)


@contextmanager
def throwaway_profile(binary: str, env: Mapping[str, str] | None = None,
                      prefix: str = "iaso-eval-", paid_fallback: bool = True,
                      register: bool = False) -> Iterator[Path]:
    """A fresh Hermes profile, set up for OpenRouter with the key in its own secrets file
    (DEC-712), yielded as its home folder and deleted, secrets file included, on the way out.

    A profile and not an empty ``HERMES_HOME``: Hermes keeps its own packages under the
    account's Hermes home, and the default gateway serves a profile from its own ``.env``.
    The folder is made here, not with ``hermes profile create``: Hermes's shared gateway reads
    a profile's plugins once, the first time it sees the profile, so nothing may show the
    profile to Hermes before iaso's plugin is installed in it (the caller installs it, then
    makes the first Hermes call).

    ``register`` (the proof evaluator, which installs no plugin): the profile is made with
    ``hermes profile create``, so Hermes knows it. A folder made by hand is no profile to
    Hermes's shared gateway, which then counts one profile, stays parked and refuses the
    session ("Gateway inaccessible: profile_parked", report-ad5490b7). A create that fails
    leaves the folder to be made here, as without ``register``."""
    base = {k: v for k, v in (os.environ if env is None else env).items() if k != "HERMES_HOME"}
    _sweep_left_behind(profiles_root(), prefix)
    # the process id in the name and the host beside it tell a later run whether this one can
    # still clean up itself
    name = f"{prefix}{os.getpid()}-{secrets.token_hex(4)}"
    home = profiles_root() / name
    if register:
        try:
            subprocess.run([binary, "profile", "create", name], env=base,
                           capture_output=True, text=True, timeout=120)
        except (OSError, subprocess.SubprocessError):
            pass   # the folder is made below; the session may still find a gateway
    home.mkdir(parents=True, exist_ok=register)
    try:
        (home / OWNER_FILE).write_text(json.dumps({"host": _host(), "pid": os.getpid()}),
                                       "utf-8")
        # the key goes straight to setup: os.environ is never changed, so evaluator groups
        # running in threads cannot leave it there for later children (report-ebef4ca0)
        setup(home, key=find_key(os.environ if env is None else env),
              paid_fallback=paid_fallback)
        yield home
    finally:
        import shutil

        try:   # the key goes first: nothing that fails after it may leave the secrets file
            (home / ".env").unlink(missing_ok=True)
            subprocess.run([binary, "profile", "delete", "-y", name], env=base,
                           capture_output=True, text=True, timeout=120)
        except (OSError, subprocess.SubprocessError):
            pass   # Hermes could not forget the profile; its folder still goes below
        finally:
            shutil.rmtree(home, ignore_errors=True)
