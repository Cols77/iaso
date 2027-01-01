"""SR-721: a verdict signed by a computer the owner registered counts here.

Where iaso leaves its receipt for a verdict of its own (``SIGNED``), it also signs the entry with
this computer's key (``ssh-keygen -Y``); the signature is a file of its own beside the entry,
``<entry file>.sig``, committed with it. It covers what the entry says and the project, named by
its first commit, so neither can be changed. It carries the public key and no name of a computer
or a person: this repository may be public.

The key and the list of computers whose word counts live in the owner's home, never in a project.
Only the owner changes the list, in their own terminal (``iaso computers add|remove``). An entry
in the owner's name never counts through a signature.

Limits: a program running as the owner on a registered computer can use its key, or change the
list, as with the receipts (SR-537); and nothing shows here that somebody deleted a later "not
verified" on the way, leaving an older, rightly signed yes. Not tried on Windows."""

from __future__ import annotations

import argparse
import base64
import contextlib
import functools
import hashlib
import os
import subprocess
import tempfile
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from iaso.normalize import canonical_json

# iaso's own conclusions that a merge goes by; the judge's approvals have their own rule (SR-710)
SIGNED = ("proof-verified", "intent-closed", "test-change-verdict")
SUFFIX = ".sig"
_PURPOSE = "iaso-verdict"      # a signature made for anything else (a git commit) is none here


def _home() -> Path:
    return Path.home() / ".config" / "iaso"


def key_path() -> Path:
    return _home() / "computer.key"


def list_path() -> Path:
    """One line a computer, as ssh-keygen reads them: fingerprint, ``ssh-ed25519``, key, name."""
    return _home() / "computers"


def _keygen(*args: str, data: bytes = b"") -> bytes | None:
    """ssh-keygen's output, None when it is missing or refuses. In a session of its own: with no
    terminal it cannot stop to ask for a password."""
    try:
        done = subprocess.run(["ssh-keygen", *args], input=data, capture_output=True,
                              timeout=10, check=False, start_new_session=True,
                              env={**os.environ, "SSH_ASKPASS_REQUIRE": "never"})
    except (OSError, subprocess.SubprocessError):
        return None
    return done.stdout if done.returncode == 0 else None


def fingerprint(blob: bytes) -> str:
    """A public key's short form, as ssh shows it."""
    return "SHA256:" + base64.b64encode(hashlib.sha256(blob).digest()).decode().rstrip("=")


def own_key() -> str:
    """This computer's public key (``ssh-ed25519 <key>``), made at the first need; "" when there is
    no ssh-keygen or the key cannot be read."""
    path = key_path()
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=path.parent) as new:
            made = Path(new) / "key"
            # no password, or every verdict would stop; no comment: it would name user and computer
            if _keygen("-q", "-t", "ed25519", "-N", "", "-C", "", "-f", str(made)) is None:
                return ""
            with contextlib.suppress(FileExistsError):     # another process made it meanwhile
                os.link(made, path)
    said = (_keygen("-y", "-P", "", "-f", str(path)) or b"").decode().split()
    return " ".join(said[:2])


def computers() -> dict[str, tuple[str, str]]:
    """``{fingerprint: (name, key)}`` of the computers the owner registered."""
    try:
        lines = list_path().read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeError):
        return {}
    rows = (line.split(maxsplit=3) for line in lines)
    return {r[0]: (r[3], f"{r[1]} {r[2]}") for r in rows if len(r) == 4}


@functools.lru_cache(maxsize=8)
def _project(root: str) -> str:
    """The project's first commit, "" when it has none."""
    done = subprocess.run(["git", "-C", root, "rev-list", "--max-parents=0", "HEAD"],
                          capture_output=True, text=True, check=False)
    return (done.stdout.split() or [""])[-1]


def _message(root: Path | str, entry: Any) -> bytes | None:
    from iaso import ownerstore

    project, digest = _project(str(root)), ownerstore.own_digest(entry)
    return canonical_json({"v": 1, "project": project, "entry": digest}) \
        if project and digest else None


def signable(entry: Any) -> bool:
    from iaso import ownerstore

    kind = entry.get("kind") if isinstance(entry, Mapping) else entry.kind
    return kind in SIGNED and not ownerstore.claims_owner(entry)


def sign(root: Path | str, name: str, entry: Any) -> None:
    """Put the signature beside the entry file ``name`` (``kind/file``) iaso just wrote. Without
    ssh-keygen there is none, and the verdict stands here on its receipt as before."""
    from iaso import log
    from iaso.paths import IasoPaths

    message = _message(root, entry) if signable(entry) and own_key() else None
    said = message and _keygen("-q", "-Y", "sign", "-f", str(key_path()), "-n", _PURPOSE,
                               data=message)
    if said:
        with contextlib.suppress(OSError):      # it only saves another computer the work
            log.write_beside(IasoPaths(Path(root)), name + SUFFIX, said)


def signer(signature: bytes) -> str:
    """The fingerprint of the key a signature names, "" when it is none."""
    try:
        text = signature.decode("ascii").strip().splitlines()
        if text[0] != "-----BEGIN SSH SIGNATURE-----":
            return ""
        raw = base64.b64decode("".join(text[1:-1]), validate=True)
    except (ValueError, IndexError):
        return ""
    # "SSHSIG", a version number, then the public key with its length in front
    size = int.from_bytes(raw[10:14], "big")
    return fingerprint(raw[14:14 + size]) if raw[:6] == b"SSHSIG" and size else ""


@functools.lru_cache(maxsize=256)
def _fits(signature: bytes, message: bytes, key: str) -> bool:
    who = signer(signature)
    with tempfile.TemporaryDirectory() as scratch:
        allowed, file = Path(scratch) / "allowed", Path(scratch) / "sig"
        allowed.write_text(f"{who} {key}\n", encoding="utf-8")
        file.write_bytes(signature)
        return _keygen("-Y", "verify", "-f", str(allowed), "-I", who, "-n", _PURPOSE,
                       "-s", str(file), data=message) is not None


def beside(root: Path | str, name: str, rev: str = "") -> bytes:
    """The signature beside the entry file ``name`` in the checkout, or at the commit or tree
    ``rev``; empty for none."""
    from iaso.paths import IasoPaths

    kind, _, file_name = name.partition("/")
    if kind not in SIGNED or not file_name or ":" in name:
        return b""
    if rev:
        done = subprocess.run(["git", "-C", str(root), "cat-file", "blob",
                               f"{rev}:.iaso/log/{name}{SUFFIX}"], capture_output=True, check=False)
        return done.stdout if done.returncode == 0 else b""
    path = IasoPaths(Path(root)).log_kind_dir(kind) / (file_name + SUFFIX)
    try:
        return path.read_bytes() if not path.is_symlink() else b""
    except OSError:
        return b""


def vouched(root: Path | str, name: str, entry: Any, rev: str = "") -> bool:
    """A computer on the owner's list signed ``entry``, the entry file ``name``, in this project."""
    from iaso import ownerstore

    known = computers() if signable(entry) and ownerstore.names_its_own(entry) else {}
    if not known:
        return False
    signature = beside(root, name, rev)
    row, message = known.get(signer(signature)), _message(root, entry)
    return bool(row and message) and _fits(signature, message, row[1])


def run(command: str, argv: Sequence[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="iaso computers",
        description="The owner's other computers whose signed verdicts count here. Alone: this "
                    "computer's key and the list.")
    sub = parser.add_subparsers(dest="action")
    add = sub.add_parser("add", help="the owner's own terminal only: register a computer")
    add.add_argument("name", help="what you call it; it stays on this computer")
    add.add_argument("key", nargs=2, metavar=("ssh-ed25519", "KEY"),
                     help="the key line `iaso computers` shows on that computer")
    remove = sub.add_parser("remove", help="the owner's own terminal only: take one off the list")
    remove.add_argument("name", help="its name or its fingerprint")
    args = parser.parse_args(list(argv))
    if args.action is None:
        return _show()
    from iaso.approvals import Declined, Refused

    try:
        return _add(args.name, *args.key) if args.action == "add" else _remove(args.name)
    except Refused as exc:
        print(exc)
        return 3
    except Declined as exc:
        print(exc)
        return 1


def _show() -> int:
    key = own_key()
    if key:
        print(f"this computer: {fingerprint(base64.b64decode(key.split()[1]))}")
        print(f"to register it on another one, type there: iaso computers add <name> {key}")
    else:
        print("this computer signs nothing: ssh-keygen is missing, or its key cannot be read")
    rows = computers()
    for mark, (name, _) in rows.items():
        print(f"registered here: {name}  {mark}")
    if not rows:
        print("no other computer is registered here")
    return 0


def _add(name: str, kind: str, key: str) -> int:
    from iaso.approvals import require_owner

    try:
        blob = base64.b64decode(key, validate=True)
    except ValueError:
        blob = b""
    name = " ".join(name.split())
    # the key itself says what it is, so the line cannot name another kind
    if kind != "ssh-ed25519" or not blob.startswith(b"\0\0\0\x0bssh-ed25519") or not name:
        print("iaso: that is not the key line `iaso computers` shows on the other computer")
        return 2
    mark = fingerprint(blob)
    require_owner("computers add", f"Let verdicts signed by {name} count here? Its key is\n"
                  f"  {mark}\nSay yes only if `iaso computers` shows the same on {name}.")
    rows = {m: r for m, r in computers().items() if r[0] != name}
    _write({**rows, mark: (name, f"{kind} {key}")})
    print(f"registered: {name}  {mark}")
    return 0


def _remove(name: str) -> int:
    from iaso.approvals import require_owner

    rows = computers()
    gone = [m for m, r in rows.items() if name in (m, r[0])]
    if not gone:
        print(f"iaso: no computer here is called {name}")
        return 2
    require_owner("computers remove", f"Take {rows[gone[0]][0]} off the list? Its verdicts that "
                  "are not yet on the shared main branch then count for nothing here.")
    _write({m: r for m, r in rows.items() if m not in gone})
    print(f"taken off: {rows[gone[0]][0]}")
    return 0


def _write(rows: Mapping[str, tuple[str, str]]) -> None:
    path = list_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    new = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    new.write_text("".join(f"{m} {key} {name}\n" for m, (name, key) in rows.items()),
                   encoding="utf-8", newline="\n")
    os.replace(new, path)
