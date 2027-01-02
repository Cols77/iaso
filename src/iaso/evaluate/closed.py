"""The closed box of the proof evaluator (report-95c8be62; the owner, 2027-01-02: "Close off both").

Everything the evaluator starts runs in one ``bwrap`` box: an empty home folder, the system and
the project read-only, its own workspace writable, and no network but a door this process keeps,
which opens only to the addresses of its models. Claude's own sandbox holds its shell and not its
Read tool, and Codex's lets it read everything, so the box is outside both."""

from __future__ import annotations

import contextlib
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Iterator, Mapping, Sequence
from pathlib import Path
from urllib.parse import urlsplit

MARK = "/iaso-closed"           # only the box has it: a file at the root, which no user can make
DOOR, PORT = "/run/iaso-door", 8118
KEYS = "/run/iaso-keys"         # the judge's key and Claude's pass
# an address with its login in it (DATABASE_URL): a secret its variable's name does not tell
_LOGIN = re.compile(r"://[^/\s]*:[^/\s]*@")
TOKEN = "CLAUDE_CODE_OAUTH_TOKEN"
SYSTEM = ("/usr", "/bin", "/sbin", "/lib", "/lib32", "/lib64", "/etc", "/opt")
GUIDE = "docs/getting-started.md (What the independent evaluator can reach)"
# what closes the box: one list for it and for the try of it in ``missing``
CLOSING = ("--die-with-parent", "--new-session", "--unshare-all", "--proc", "/proc",
           "--dev", "/dev")
# git's own part of a git folder: iaso keeps the owner's words and questions beside it
GIT = ("HEAD", "config", "packed-refs", "objects", "refs", "info", "index", "worktrees")
# what the hosts send home or fetch for themselves: no proof ever fails for lack of it
NOISE = (".datadoghq.com", ".oaiusercontent.com")
# the box has no network, so a listener inside it hands each connection to the door's socket
RELAY = f"""
import socket, subprocess, sys, threading
def copy(a, b):
    try:
        while data := a.recv(65536): b.sendall(data)
    except OSError: pass
    finally:
        try: b.shutdown(socket.SHUT_WR)
        except OSError: pass
def serve(server):
    while True:
        near, _ = server.accept()
        far = socket.socket(socket.AF_UNIX)
        try: far.connect({DOOR!r})
        except OSError: near.close(); continue
        for pair in ((near, far), (far, near)):
            threading.Thread(target=copy, args=pair, daemon=True).start()
server = socket.create_server(("127.0.0.1", {PORT}), backlog=64)
threading.Thread(target=serve, args=(server,), daemon=True).start()
sys.exit(subprocess.run(sys.argv[1:]).returncode)
"""


def inside() -> bool:
    """Whether this process is in the box."""
    return os.path.exists(MARK)


def missing(host: str = "") -> str:
    """Why an evaluator on ``host`` cannot be closed off on this machine, else "".
    shortcut: Linux, Claude and Codex only; Hermes' sessions run in its shared gateway, outside
    any box put around its command: lift each when its own way is built."""
    if host == "hermes":
        return "the evaluator cannot be closed off on Hermes yet, so it does not run there"
    if sys.platform != "linux":
        return "the evaluator can be closed off only on Linux for now"
    if shutil.which("bwrap") is None:
        return "the evaluator cannot be closed off: install bubblewrap (the bwrap command)"
    tried = subprocess.run(["bwrap", "--ro-bind", "/", "/", *CLOSING, "true"],
                           capture_output=True, text=True, check=False)
    if tried.returncode == 0:
        return ""
    if any(os.path.exists(p) for p in ("/.dockerenv", "/run/.containerenv")):
        why = ("the evaluator cannot be closed off inside this container, which blocks "
               f"bubblewrap: start it with the options in {GUIDE}")
    elif _ubuntu_limit():
        why = ("the evaluator cannot be closed off: Ubuntu blocks bubblewrap here; add the "
               f"AppArmor profile in {GUIDE}")
    else:
        why = "the evaluator cannot be closed off"
    return f"{why} (bwrap says: {tried.stderr.strip()})"


def _ubuntu_limit() -> bool:
    try:
        return Path("/proc/sys/kernel/apparmor_restrict_unprivileged_userns"
                    ).read_text().strip() == "1"
    except OSError:
        return False


def hosts(env: Mapping[str, str], *urls: str) -> set[str]:
    """The addresses the door opens to: the models' own, and those ``env`` and ``urls`` name.
    shortcut: a model reached through a cloud (Bedrock, Vertex, Foundry) is not in it; add its
    address when somebody runs the evaluator there."""
    named = [*urls, env.get("ANTHROPIC_BASE_URL", ""), env.get("OPENAI_BASE_URL", "")]
    return {"api.anthropic.com", "openrouter.ai", "chatgpt.com", "api.openai.com",
            "auth.openai.com"} | {h for u in named if u and (h := urlsplit(u).hostname)}


def _in(path: Path | str, *folders: Path | str) -> bool:
    return os.path.normpath(path).startswith(tuple(f"{f}/" for f in folders))


class Door:
    """A CONNECT proxy on a socket file that opens only to ``allowed``, port 443."""

    def __init__(self, path: Path, allowed: set[str]) -> None:
        self.allowed, self.refused = allowed, []    # what was refused, for the verdict
        self.server = socket.socket(socket.AF_UNIX)
        self.server.bind(str(path))
        self.server.listen(64)
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self) -> None:
        while True:
            try:
                near, _ = self.server.accept()
            except OSError:
                return      # closed
            threading.Thread(target=self._one, args=(near,), daemon=True).start()

    def _one(self, near: socket.socket) -> None:
        with near, contextlib.suppress(OSError, ValueError):
            head = b""
            while b"\r\n\r\n" not in head and len(head) < 65536:
                data = near.recv(4096)
                if not data:
                    return
                head += data
            method, target = head.decode("latin-1").split()[:2]
            host = urlsplit(f"//{target}" if method == "CONNECT" else target).hostname or target
            if method != "CONNECT" or host not in self.allowed or not target.endswith(":443"):
                if host not in self.refused:
                    self.refused.append(host)
                near.sendall(b"HTTP/1.1 403 Closed off by iaso\r\nContent-Length: 0\r\n\r\n")
                return
            with socket.create_connection((host, 443), timeout=30) as far:
                far.settimeout(None)
                near.sendall(b"HTTP/1.1 200 OK\r\n\r\n")
                back = threading.Thread(target=_copy, args=(far, near), daemon=True)
                back.start()
                _copy(near, far)
                back.join()


def _copy(a: socket.socket, b: socket.socket) -> None:
    with contextlib.suppress(OSError):
        while data := a.recv(65536):
            b.sendall(data)
    with contextlib.suppress(OSError):
        b.shutdown(socket.SHUT_WR)


def claude_pass(env: Mapping[str, str], minutes: int) -> str:
    """Claude's short-lived pass out of the login the owner has (the owner, 2027-01-02: "IASO
    borrows your current sign-in"). Only it goes in the box: the login file holds other services'
    logins too, and a renewal made in the box would log the owner out. Not one that ends before
    the run does; "" when there is none."""
    from iaso.judgment.decider import _env_file_key

    if kept := env.get(TOKEN) or _env_file_key(None, TOKEN):
        return kept
    home = env.get("CLAUDE_CONFIG_DIR") or str(Path.home() / ".claude")
    try:
        login = json.loads((Path(home) / ".credentials.json").read_text("utf-8"))["claudeAiOauth"]
        lasts = float(login["expiresAt"]) / 1000 > time.time() + minutes * 60
        return str(login["accessToken"]) if lasts else ""
    except (OSError, ValueError, KeyError, TypeError):
        return ""


class Box:
    def __init__(self, door: Door, folder: Path, read: Sequence[Path],
                 write: Sequence[Path], git: Path | None) -> None:
        self.door, self.folder = door, folder
        self.mounts = {os.path.normpath(p): flag for flag, paths in
                       (("--ro-bind", read), ("--bind", write)) for p in paths
                       if os.path.exists(p)
                       # there already, and a linked folder in it takes no mount (uv's in /opt)
                       and not (flag == "--ro-bind" and _in(p, *SYSTEM)
                                and not _in(p, Path.home()))}
        if git:
            self.mounts |= {str(git / n): "--ro-bind" for n in GIT if (git / n).exists()}
            self.mounts[str(git)] = "--tmpfs"

    def lend(self, keys: Mapping[str, str]) -> None:
        """Put ``keys`` in the box as the user's env file (``judge.json``), where iaso and the
        sessions a case starts look for them: a file of this run, gone with it."""
        (self.folder / "judge.json").write_text(json.dumps({"env_file": KEYS}), "utf-8")
        fd = os.open(self.folder / "keys", os.O_WRONLY | os.O_CREAT, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.writelines(f"{name}={value}\n" for name, value in keys.items() if value)

    def argv(self, argv: Sequence[str], env: dict[str, str]) -> list[str]:
        """``argv`` in the box; ``env``, which the caller rid of secrets by their names, loses
        the addresses that hold a login and is pointed at the door.
        shortcut: the door goes out directly; a machine that needs a proxy of its own gets
        "could not check": go through that proxy when somebody has one."""
        for name in [n for n, value in env.items() if _LOGIN.search(value)]:
            del env[name]
        proxy = f"http://127.0.0.1:{PORT}"
        for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY"):
            env[name] = env[name.lower()] = proxy
        env["NO_PROXY"] = env["no_proxy"] = "localhost,127.0.0.1"
        env.pop("TMPDIR", None)     # the box has a /tmp of its own
        home = str(Path.home())
        out = ["bwrap", *CLOSING, "--tmpfs", "/tmp", "--tmpfs", "/run"]
        for path in SYSTEM:
            if os.path.islink(path):
                out += ["--symlink", os.readlink(path), path]
            elif os.path.exists(path):
                out += ["--ro-bind", path, path]
        out += ["--tmpfs", home]    # after the system: a home may lie in one of its folders
        for path, flag in sorted(self.mounts.items()):    # a folder before what is in it
            if flag == "--tmpfs":
                out += [flag, path]
            elif os.path.isfile(path) and os.path.islink(path):
                out += ["--symlink", os.readlink(path), path]
            else:
                out += [flag, path, path]
        out += ["--bind", str(self.folder / "door"), DOOR,
                "--ro-bind", str(self.folder / "mark"), MARK]
        if (self.folder / "keys").exists():
            from iaso.judgment.decider import user_config_path

            out += ["--ro-bind", str(self.folder / "keys"), KEYS,
                    "--ro-bind", str(self.folder / "judge.json"), str(user_config_path())]
        return [*out, "--", sys.executable, "-I", "-c", RELAY, *argv]


@contextlib.contextmanager
def box(read: Sequence[Path], write: Sequence[Path], allowed: set[str],
        git: Path | None = None) -> Iterator[Box]:
    """A box that shows ``read`` and ``git``'s own part of a git folder, and holds ``write``."""
    with tempfile.TemporaryDirectory(prefix="iaso-door-") as name:
        folder = Path(name)
        (folder / "mark").touch()
        door = Door(folder / "door", allowed)
        try:
            yield Box(door, folder, read, write, git)
        finally:
            door.server.close()


def programs(*commands: str) -> list[Path]:
    """What ``commands`` and this python need to start: each may be a link, or a chain of them,
    to a package under the home folder. A link's package goes in, a plain file alone does."""
    shared = {Path.home(), Path.home() / ".local"}      # never the whole of these
    out = [Path(sys.prefix), Path(sys.base_prefix)]
    for command in (sys.executable, *commands):
        if not (found := shutil.which(command)):
            continue
        out.append(path := Path(found))
        while path.is_symlink():
            path = path.parent / os.readlink(path)
            out.append(path if path.parents[1] in shared else path.parents[1])
    return out
