"""Where iaso keeps its files (spec 4.2, 12.4)."""

from __future__ import annotations

import hashlib
import os
import shutil
from collections.abc import Callable
from pathlib import Path

# where the installers put the claude command: npm's global prefix, the native installer,
# Homebrew, a system-wide npm
CLAUDE_DIRS = ("~/.npm-global/bin", "~/.local/bin", "~/.claude/local", "/usr/local/bin",
               "/opt/homebrew/bin")


def claude_command(path: str | None = None) -> str | None:
    """The claude command: on PATH, else where its installers put it. A hook or a worker
    inherits the PATH of its Claude session, and a session opened in a new terminal window
    (Ptyxis, GNOME Terminal) carries the desktop's PATH, without the shell's npm prefix, so a
    bare lookup finds nothing there while the session itself runs from ~/.npm-global/bin."""
    found = shutil.which("claude", path=path)
    for folder in CLAUDE_DIRS:
        if found:
            break
        found = shutil.which("claude", path=str(Path(folder).expanduser()))
    return found


def state_dir(root: Path) -> Path:
    """``<root>/.iaso``: the only records folder iaso supports (an old project is converted,
    SR-432)."""
    return Path(root) / ".iaso"


def drop_links_out(root: Path, session: str,
                   confined: Callable[[], bool] = lambda: True) -> list[str]:
    """Remove each link in iaso's folder that leads out of the project; their names, and where
    they led. iaso makes none, and any program of the project can: one in a host's sandbox would
    have a hook or the worker, which run outside it, write in a folder it can't reach itself.
    shortcut: a link made between this look and a write is still followed; open each folder by
    handle (``dir_fd``) if that is ever seen. ``.iaso`` itself may be a link: iaso's own folder
    names stand between its target and every file it writes. ``confined`` says whether the host
    has a sandbox, and is asked only once such a link is found."""
    top, home = state_dir(root), Path(root).resolve()
    gone: list[str] = []

    def look(place: Path) -> None:
        try:
            entries = list(os.scandir(place))
        except OSError:
            return
        for entry in entries:
            if entry.is_symlink():
                target = Path(entry.path).resolve()
                if not target.is_relative_to(home) and confined():
                    try:
                        os.unlink(entry.path)
                    except OSError:
                        continue
                    gone.append(f"{Path(entry.path).relative_to(root).as_posix()} -> {target}")

    # first the folder above: what is below a link that goes is never looked into. Of the session
    # folders only this one's, where its hooks and worker write: all of them took 10 ms a hook
    for place in (top, top / "cache", top / "log", top / "session", top / "session" / session):
        look(place)
    return gone


def holds_records(candidate: Path) -> bool:
    """Whether ``candidate``'s ``.iaso/`` is a repository's. iaso's own home (``~/.iaso``: the
    plugin's environments under ``env/`` and ``current.json``) never is, whatever else was
    left in it, so a folder under the user's home is never taken for an adopted repository.
    Nor is one holding only what a session leaves where nothing was set up: its session files,
    log and cache (``/tmp/.iaso``); setting up writes ``config.yaml``."""
    iaso = state_dir(candidate)
    if not iaso.is_dir():
        return False
    try:
        held = {p.name for p in iaso.iterdir()}
        if held and held <= {"session", "log", "cache"}:
            return False
    except OSError:
        pass            # it is there and cannot be listed: what it was taken for until now
    return not ((iaso / "env").is_dir() or (iaso / "current.json").is_file())


def is_checkout(folder: Path) -> bool:
    """Whether git would take ``folder``'s ``.git`` for a checkout's: a file (a work copy) or a
    folder with a ``HEAD``. Codex puts an empty ``.git`` in every folder a sandboxed command may
    write, and one stays when the command is cut off: with one in /tmp, iaso took /tmp for the
    repository of each folder below it and wrote its files there (2027-01-02)."""
    git = Path(folder) / ".git"
    return git.is_file() or (git / "HEAD").exists()


def find_root(start: Path) -> Path:
    """The first directory upward holding ``.iaso/``, else ``.git``, else ``start``."""
    start = start.resolve()
    chain = [start, *start.parents]
    for candidate in chain:
        if holds_records(candidate):
            return candidate
    for candidate in chain:
        if is_checkout(candidate):
            return candidate
    return start


class IasoPaths:
    """Every path iaso reads or writes under its records folder (``state_dir``)."""

    def __init__(self, root: Path) -> None:
        self.root = Path(root)
        p = state_dir(self.root)
        self.iaso = p
        self.config = p / "config.yaml"
        self.claims = p / "claims.yaml"
        self.log_dir = p / "log"
        self.log_events = p / "log" / "events.jsonl"
        self.log_evidence = p / "log" / "evidence.jsonl"
        self.cache = p / "cache"
        self.session = p / "session"
        self.test_map_txt = p / "test_map.txt"
        self.test_map_json = self.cache / "test_map.json"
        self.index_cache = self.cache / "index.json"
        self.hash_cache = self.cache / "hashes.json"
        self.evidence_index = self.cache / "evidence_index.json"
        self.env_identity = self.cache / "env_identity.json"
        self.config_cache = self.cache / "config.json"
        self.lock = self.cache / "log.lock"
        self.prompts = self.session / "prompts.jsonl"
        self.status = self.session / "status.json"
        self.escalations = self.session / "escalations.jsonl"
        self.errors = self.session / "errors.log"

    def own_session(self) -> Path:
        """SR-746: what says what the owner was shown and what their words answer (the last
        reply's records and text, the checked wordings of a question). It decides what a yes
        covers, so it lies with the owner's receipts and not in the project, where any program
        can write; one folder per checkout. The session folder where there is no store.
        shortcut: a removed checkout's folder stays (some KB); clear it when it grows."""
        store = self.owner_store()
        if store is None:
            return self.session
        return store / "session" / hashlib.sha256(
            str(self.root.resolve()).encode("utf-8", "surrogatepass")).hexdigest()[:16]

    @property
    def stated(self) -> Path:
        return self.own_session() / "stated.json"

    @property
    def prompt_logs(self) -> list[Path]:
        """The prompt logs to read, oldest source first: a worktree's ``.git`` file names
        ``<main>/.git/worktrees/<name>``, and the hook logs in the main checkout (SR-189)."""
        logs = [self.prompts]
        try:
            gitdir = Path((self.root / ".git").read_text(encoding="utf-8").split(":", 1)[1].strip())
        except (OSError, IndexError):  # not a worktree: ``.git`` is a folder, or absent
            return logs
        if gitdir.parent.name == "worktrees":
            main = state_dir(gitdir.parent.parent.parent) / "session" / "prompts.jsonl"
            if main.resolve() != self.prompts.resolve():
                logs.insert(0, main)
        return logs

    def prompt_lines(self) -> list[str]:
        """The lines of the prompt logs that iaso's hook wrote (SR-745), the checkout's own last
        so its entries win: any program of the project can add one."""
        from iaso import messagelog

        return messagelog.known(self.root, self.logged_lines())

    def logged_lines(self) -> list[str]:
        """Every line of the prompt logs, whoever wrote it: for display and checks only."""
        lines: list[str] = []
        for log in self.prompt_logs:
            try:
                # not splitlines: a pasted U+2028 stands inside a line
                lines.extend(filter(None, log.read_text(encoding="utf-8").split("\n")))
            except (OSError, UnicodeDecodeError):
                pass
        return lines

    def session_dir(self, session_id: str) -> Path:
        return self.session / session_id

    # SP6 6.1: one file per entry under .iaso/log/<kind>/ (SR-073); the head pointer and
    # the per-stream pack caches are gitignored and rebuilt by a scan when missing.
    def log_kind_dir(self, kind: str) -> Path:
        if kind == "test-run" and (store := self.test_run_store()) is not None:
            return store
        return self.log_dir / kind

    def log_entry(self, name: str) -> Path:
        """The file of an entry named ``kind/file``."""
        kind, _, file_name = name.partition("/")
        return self.log_kind_dir(kind) / file_name

    def _common_dir(self) -> Path | None:
        git = self.root / ".git"
        try:
            if git.is_file():
                git = self.root / git.read_text(encoding="utf-8").split(":", 1)[1].strip()
                git = git / (git / "commondir").read_text(encoding="utf-8").strip() \
                    if (git / "commondir").is_file() else git
            return git.resolve() if (git / "HEAD").exists() else None
        except (OSError, IndexError):
            return None

    def test_run_store(self) -> Path | None:
        """SR-536: the one local, untracked folder of test-run entries, in git's common
        folder so every work copy shares it; None outside a git checkout."""
        common = self._common_dir()
        return common / "iaso-test-runs" if common else None

    def owner_store(self) -> Path | None:
        """SR-537: the folder of the entries the owner hooks wrote (``ownerstore``)."""
        common = self._common_dir()
        return common / "iaso-owner" if common else None

    def question_store(self) -> Path | None:
        """SR-540: the one folder of the judge's questions, one JSON file each; the archive
        (SR-542) is its ``archive`` subfolder."""
        common = self._common_dir()
        return common / "iaso-questions" if common else None

    @property
    def log_head(self) -> Path:
        return self.cache / "log-head.json"

    def log_pack(self, stream: str) -> Path:
        if stream not in ("events", "evidence"):
            raise ValueError(f"unknown log stream: {stream}")
        return self.cache / f"log-{stream}.json"

    def log_kind_pack(self, kind: str) -> Path:
        """The pack cache of one kind's entry files (a read of some kinds only)."""
        return self.cache / f"log-kind-{kind}.json"

    def log_chain_pack(self, stream: str) -> Path:
        """The chain fields (kind, at, digest, prev) of every entry of a stream: what orders
        a read of some kinds exactly as the full read, without the payloads."""
        return self.cache / f"log-chain-{stream}.json"

    def log_path(self, stream: str) -> Path:
        """The legacy JSONL file of a stream (read during the transition, SR-074)."""
        if stream == "events":
            return self.log_events
        if stream == "evidence":
            return self.log_evidence
        raise ValueError(f"unknown log stream: {stream}")
