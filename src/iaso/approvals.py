"""Approvals pinned to exact content, and the self-approval guard (spec 5.6).

Only the judge worker's entries and iaso's reading of the owner's own answers approve a record
(SR-210): no approval command exists. ``approve`` and ``revoke`` stay as library functions for
history and fixtures, behind ``require_owner`` (refused while the agent session marker
``IASO_AGENT_SESSION`` is set, and written only after a y/N answered in an interactive
terminal), the one choke point of every owner-only write.

The coding agent decides nothing about what the owner approved: there is no relay command
(SR-101 EX-9, SR-135). No fixed rule about the owner's words (affirmation words,
objection words, clause splitting, plain-words matching) is left here (INT-029).
"""

from __future__ import annotations

import json
import os
import re
import sys
from collections.abc import Callable, Iterable, Mapping, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any

from iaso.contracts import LogEntry
from iaso.normalize import sha256_bytes, sha256_text
from iaso.trace import owning_ends, record_links

if TYPE_CHECKING:
    from iaso.api import Core

MIN_PREFIX = 12


class Refused(PermissionError):
    """Refused by the guard (exit 3); nothing was written."""


class ApprovalError(ValueError):
    """An approval request naming unknown records or nothing to act on (exit 1)."""


def prompt_digest(text: str) -> str:
    """The digest the prompt hook records for a prompt: sha256 of its UTF-8 text."""
    return sha256_bytes(text.encode("utf-8"))


# The host marks a message from another Claude session with this wrapper; iaso reads the
# mark (a structured format), never the words.
_PEER_WRAPPER = re.compile(r"\s*<cross-session-message\b([^>]*)>")
# Host-marked non-owner text: a cross-session delivery or idle notice, an agent's message, and
# the caveat or command tags of a slash command the owner typed (a command, not a request).
_NOTICE = re.compile(r"\s*(?:\[Cross-session (?:delivery|idle) notice\]|<agent-message\b)")
_COMMAND = re.compile(r"\s*<(?:local-command-caveat|command-name)>")
# iaso's own prompts (a reopened loop's brief, a message sent through the loop list): found
# within the first 200 characters, as the host may frame a plugin's prompt (SR-394).
_IASO = re.compile(r"<iaso-loop-(?:brief|message)>")
_FROM_NAME = re.compile(r'from-name=(?:"([^"]*)"|(\S+))')


def prompt_origin(text: str) -> tuple[str, str]:
    """``(origin, from-name)`` of a prompt: ``peer`` when the host wrapped it as another
    session's message, ``notification`` or ``command`` for host-marked notices, ``iaso`` for
    iaso's own prompt, else ``owner`` (SR-168)."""
    wrapped = _PEER_WRAPPER.match(text)
    if _NOTICE.match(text):
        return "notification", ""
    if _COMMAND.match(text):
        return "command", ""
    if wrapped is None:
        return ("iaso", "") if _IASO.search(text[:200]) else ("owner", "")
    name = _FROM_NAME.search(wrapped.group(1))
    return "peer", (name.group(1) or name.group(2)) if name else ""


def is_owner_entry(entry: Mapping[str, Any]) -> bool:
    """Whether a prompt-log entry holds the owner's own words. Entries logged before origins
    existed have no ``origin``: they count as the owner's unless the host wrapped them."""
    origin = entry.get("origin")
    if origin is None:
        return prompt_origin(str(entry.get("text") or ""))[0] == "owner"
    return origin == "owner"


def marker() -> str | None:
    value = os.environ.get("IASO_AGENT_SESSION")
    return value or None


def refuse_under_marker(command: str) -> None:
    value = marker()
    if value:
        raise Refused(f"iaso {command} refused: the agent session marker is set "
                      f"(IASO_AGENT_SESSION={value}). Only the owner runs it, in their own "
                      "terminal.")


class Declined(Exception):
    """The owner answered no (or nothing) at the terminal question; nothing was written."""


def _interactive() -> bool:
    """Whether stdin and stdout are both interactive terminals."""
    try:
        return bool(sys.stdin.isatty() and sys.stdout.isatty())
    except (AttributeError, ValueError, OSError):
        return False


AGENTS = {"claude", "codex", "hermes"}    # the programs of the hosts iaso runs in
_RUNS_SCRIPTS = re.compile(r"node|bun|python[\d.]*|(ba|da|z)?sh")


_PROC = Path("/proc")


def _above(pid: int) -> tuple[list[str], list[str], int]:
    """A running program: the names it goes by, its command line, and the one that started it.
    ``ps`` where the system has no ``/proc`` (macOS); no ``ps`` that answers is an OSError."""
    if (_PROC / "self" / "stat").exists():
        above = _PROC / str(pid)
        parent = int((above / "stat").read_text("utf-8", "replace").rsplit(")", 1)[1].split()[1])
        try:
            args = (above / "cmdline").read_text("utf-8", "replace").split("\0")
            return [(above / "comm").read_text("utf-8", "replace").strip()], args, parent
        except OSError:
            return [], [""], parent
    import subprocess  # here, not at the top: the hooks' fast path imports no subprocess

    try:
        said = [subprocess.run(["ps", "-ww", *fields, "-p", str(pid)], capture_output=True,
                               text=True, encoding="utf-8", errors="replace", check=False,
                               timeout=10).stdout
                for fields in (["-o", "ppid=", "-o", "comm="], ["-o", "args="])]
    except subprocess.TimeoutExpired as exc:
        raise OSError("ps did not answer") from exc
    ppid, _, name = said[0].strip().partition(" ")
    if not ppid.isdigit():
        raise OSError(f"ps does not say what started {pid}")
    return [Path(name.strip()).name], said[1].split() or [""], int(ppid)


def _under_an_agent() -> bool:
    """An agent's program runs above this process, whatever this one's own environment says: a
    terminal an agent made up to answer itself. Its marker is no use here: the host gives it to
    the commands it starts and carries none itself. A script counts by its own name, a file or
    folder another program was opened on does not. Where the system does not say what runs above
    (Windows), the terminal counts as an agent's: the owner answers iaso's question instead.
    shortcut: a process that left the agent's tree is not seen; there the marker, the terminal
    check and the guard on the agent's commands stand alone."""
    pid = os.getppid()
    while pid > 1:
        try:
            named, (program, *args), pid = _above(pid)
        except OSError:
            return not (_PROC / "self" / "stat").exists()
        except (ValueError, IndexError):
            return False
        program = Path(program.lstrip("-")).name
        named.append(program)
        if _RUNS_SCRIPTS.fullmatch(program):
            named += [Path(a).name for a in args if a[:1] != "-"][:1]
        if AGENTS & {n.removesuffix(".exe").removesuffix(".js") for n in named}:
            return True
    return False


def _drop_typed_ahead() -> None:
    """Forget keys pressed before the question shows: they answer nothing the owner has read."""
    try:
        import termios
    except ImportError:             # Windows
        import msvcrt

        while msvcrt.kbhit():       # type: ignore[attr-defined]
            msvcrt.getwch()         # type: ignore[attr-defined]
        return
    try:
        termios.tcflush(sys.stdin, termios.TCIFLUSH)
    except (termios.error, ValueError, OSError):
        pass


def owner_terminal_answer(question: str) -> str | None:
    """The answer typed at ``question`` in an interactive terminal, or None when stdin and
    stdout are not both terminals (an agent's shell tool, a pipe, a script, CI) or an agent's
    process started this one.

    Tests replace this function (``tests/conftest.py``) so the test process stands in for the
    owner's terminal; the guard's own tests restore it."""
    if not _interactive() or _under_an_agent():
        return None
    _drop_typed_ahead()
    try:
        return input(question)
    except EOFError:
        return ""


def require_owner(command: str, question: str) -> None:
    """The one choke point of every owner-only write (concept 4.6, guard check 4).

    Guarantee: an entry attributed to the owner (``by: owner`` approval or revocation, owner
    waiver, set or triage approval, the auto-approve ``config`` event) is written only from
    the owner's own interactive terminal, on every host. Refused (exit 3) under the session
    marker, and refused when stdin and stdout are not both terminals, which is how an agent's
    shell runs on a host whose adapter cannot set the marker; a piped "y" proves nothing.
    Otherwise the owner answers ``question`` with y/N; any other answer raises ``Declined``.
    After their yes, what this command logs goes in the owner store as proof (SR-537), so it
    counts and passes at commit, merge and push.
    """
    from iaso import log

    refuse_under_marker(command)
    answer = owner_terminal_answer(f"{question} [y/N] ")
    if answer is None:
        raise Refused(f"iaso {command} refused: not an interactive terminal. Owner-only "
                      "commands write only after a y/N answered in the owner's own terminal "
                      "(stdin and stdout both terminals; in mintty, prefix winpty). Where "
                      "iaso cannot see which program opened the terminal, as on Windows, it "
                      "takes no yes there: answer its question in the chat instead.")
    if answer.strip().lower() not in ("y", "yes"):
        raise Declined(f"iaso {command}: nothing written")
    print("iaso: saving your answer, this can take a minute; wait for the line that says it "
          "is done", file=sys.stderr, flush=True)
    log.OWNER_HOOK = True   # for the rest of this process, which is this one command


def _names(items: Sequence[Mapping[str, Any]]) -> str:
    names = [str(item["id"]) for item in items]
    shown = ", ".join(names[:6]) + (f" and {len(names) - 6} more" if len(names) > 6 else "")
    return shown


def _verified_pins(core: Core, record: Any) -> dict[str, str]:
    """``{verified_by end: content hash}`` of a requirement's existing acceptance tests."""
    from iaso.confirm import verified_end

    out: dict[str, str] = {}
    for link in record.links:
        end = verified_end(link)
        if end is None:
            continue
        digest = core.hash_target(link.target)
        if digest is not None:
            out[end] = digest
    return out


def approval_items(core: Core, ids: Iterable[str]) -> list[dict[str, Any]]:
    """The ``records`` of an approval of ``ids`` at their current hashes, with the owned
    ends and the acceptance-test pins (what the merge boundary and ``changed_tests`` check)."""
    return _records(core, ids)


def _records(core: Core, ids: Iterable[str]) -> list[dict[str, Any]]:
    index = core.index()
    out: list[dict[str, Any]] = []
    for record_id in ids:
        record = index.get(record_id)
        if record is None:
            raise ApprovalError(f"no record {record_id}")
        if all(r["id"] != record_id for r in out):
            # the links to other records are not in the hash: one added later is not approved
            item: dict[str, Any] = {"id": record_id, "hash": record.hash,
                                    "links": record_links(record)}
            ends = owning_ends(record)
            if ends:  # what the requirement owns as approved: the merge boundary asks
                item["ends"] = ends  # again for an end added later (a widened requirement)
            verified = _verified_pins(core, record)
            if verified:  # the content of each acceptance test the owner confirmed: an
                item["verified"] = verified  # edit to it is an unconfirmed edit (confirm.py)
            out.append(item)
    if not out:
        raise ApprovalError("name at least one record")
    return out


def pending(core: Core) -> list[tuple[str, str, str]]:
    """``(id, hash, confirmation)`` of every proposed or unconfirmed-edit record (a
    requirement whose confirmed acceptance test changed is an unconfirmed edit too)."""
    index = core.index()
    statuses = core.status()
    out = []
    for record_id in sorted(index):
        state = statuses[record_id].confirmation
        if state != "confirmed":
            out.append((record_id, index[record_id].hash, state))
    return out


def approve(core: Core, ids: Iterable[str], *, note: str = "") -> LogEntry:
    """Owner approval of records at their current hashes."""
    refuse_under_marker("approve")
    ids = list(ids)
    records = _records(core, ids)
    require_owner("approve", f"approve {_names(records)} at their current content, "
                  "as yourself (by: owner)?")
    payload = {"records": records, "by": "owner", "prompt_digest": None, "quote": None,
               "quote_digest": None, "affirmation": None, "stated_set": None, "note": note}
    return core.log_append("events", "approval", payload)


def _revoked_records(core: Core, ids: Iterable[str]) -> list[dict[str, Any]]:
    """Each record with the hash of the approval being revoked (its latest one), read
    through the confirmation choke point (``confirm.remaining``: an approval a renumber
    carried to a new ID is revoked under that ID, sp6 5.4)."""
    from iaso.confirm import remaining

    approvals = {rid: [(h, by) for h, by, _ in items]
                 for rid, items in remaining(core).items()}
    out = []
    for item in _records(core, ids):
        remaining = approvals.get(item["id"], [])
        if not remaining:
            raise ApprovalError(f"{item['id']} has no approval to revoke")
        out.append({"id": item["id"], "hash": remaining[-1][0]})
    return out


def revoke(core: Core, ids: Iterable[str], *, note: str = "") -> LogEntry:
    refuse_under_marker("revoke")
    records = _revoked_records(core, ids)
    require_owner("revoke", f"revoke your approval of {_names(records)} (by: owner)?")
    payload = {"records": records, "by": "owner", "prompt_digest": None,
               "quote": None, "quote_digest": None, "note": note}
    return core.log_append("events", "revocation", payload)


# --------------------------------------------------------------------------- prompts


def _entries(lines: Any) -> list[Mapping[str, Any]]:
    out: list[Mapping[str, Any]] = []
    for line in lines:
        try:
            item = json.loads(line)
        except ValueError:
            continue
        if isinstance(item, Mapping):
            out.append(item)
    return out


def find_prompt(core: Core, given: str) -> Mapping[str, Any]:
    """The logged prompt a digest (full, or a unique prefix of 12+ hex digits) names.

    The same words sent twice ("ok" in one session, "ok" again later) share a digest; the
    entry is the LATEST one logged, the prompt the owner just sent, so its time is the one
    the stated set of the reply before it is checked against (``_stated``,
    ``_stated_group``). The prompt log is append-only, so the last line is the latest."""
    return prompt_lookup(core)(given)


def prompt_lookup(core: Core) -> Callable[[str], Mapping[str, Any]]:
    """Read one prompt snapshot for a pass that resolves multiple digests."""
    from bisect import bisect_left
    from functools import cache

    @cache
    def snapshot():
        return _prompt_snapshot(core.paths)

    def find(given: str) -> Mapping[str, Any]:
        wanted = given.strip().lower().removeprefix("sha256:")
        if not re.fullmatch(r"[0-9a-f]+", wanted or "x") or len(wanted) < MIN_PREFIX:
            raise Refused(f"prompt digest '{given}' must be at least {MIN_PREFIX} hex digits")
        latest, keys = snapshot()
        first = bisect_left(keys, (wanted, ""))
        if first == len(keys) or not keys[first][0].startswith(wanted):
            raise Refused(f"prompt {given} is not in the prompt log "
                          "(session/prompts.jsonl in the records folder)")
        if first + 1 < len(keys) and keys[first + 1][0].startswith(wanted):
            raise Refused(f"prompt digest prefix {given} is ambiguous; give more digits")
        digest = keys[first][1]
        return _checked_prompt(digest, latest[digest])

    return find


_SNAPSHOT: dict[Any, Any] = {}


def _prompt_snapshot(paths: Any) -> tuple[dict[str, Mapping[str, Any]], list[tuple[str, str]]]:
    """The latest entry by digest and the sorted digests."""
    return _prompt_log(paths)[1:]


def prompt_entries(paths: Any) -> list[Mapping[str, Any]]:
    """Every entry of the prompt logs, in order."""
    return _prompt_log(paths)[0]


def _prompt_log(paths: Any) -> tuple[list[Mapping[str, Any]], dict[str, Mapping[str, Any]],
                                     list[tuple[str, str]]]:
    """The entries, the latest by digest and the sorted digests, parsed again only when a prompt
    log changed (report-e8bbe3f7: each lookup parsed the whole 4.5 MB log, 68 times per judge
    job)."""
    key = []
    store = paths.owner_store()
    # with the rows that say which lines are the owner's (SR-745): one can come later
    for log in (*paths.prompt_logs, *([store / "messages"] if store is not None else ())):
        try:
            st = log.stat()
            key.append((str(log), st.st_mtime_ns, st.st_size))
        except OSError:
            key.append((str(log), None, None))
    # the logs are append-only: an append moves the size, so the key moves
    if _SNAPSHOT.get("key") != key:
        entries = _entries(paths.prompt_lines())
        latest = {str(entry.get("digest", "")): entry for entry in entries}
        keys = sorted((digest.removeprefix("sha256:"), digest) for digest in latest)
        _SNAPSHOT.clear()
        _SNAPSHOT.update(key=key, value=(entries, latest, keys))
    return _SNAPSHOT["value"]


def _checked_prompt(digest: str, entry: Mapping[str, Any]) -> Mapping[str, Any]:
    if not is_owner_entry(entry):
        raise Refused(f"prompt {digest[:19]} is not the owner's words (origin: "
                      f"{entry.get('origin') or 'peer'})")
    text = entry.get("text")
    if not isinstance(text, str) or digest not in (prompt_digest(text), sha256_text(text)):
        raise Refused(f"logged prompt {digest[:19]} does not hash to its digest")
    return {**entry, "digest": digest}


# Hosts whose prompt hook logs every owner prompt once iaso is installed there: the install
# writes the hooks and the session marker together (``iaso install claude-code``).
PROMPT_HOOK_HOSTS = ("claude-code",)


def host_logs_prompts(core: Core, host: str | None) -> bool:
    """Whether the host named by the session marker has a working prompt hook.

    Claude Code always does (the marker and the hooks are installed together). Another
    host's hooks run only once the owner trusts them (Codex keeps a hash per hook), so
    there a prompt the hook already logged for that host is the proof. Without a marker
    (the owner's own terminal, or a host that cannot set one) nothing says so."""
    if not host or host == "cli":
        return False
    if host in PROMPT_HOOK_HOSTS:
        return True
    return any(item.get("via") == "hook" and item.get("host") == host
               for item in _entries(core.paths.prompt_lines()))


def owner_prompt(core: Core, given: str) -> Mapping[str, Any]:
    """The logged prompt that grounds an owner decision the agent presents (``iaso escalate
    decline --prompt``, a conflict answer): the one choke point of R2's "the owner's explicit
    words".

    Guarantee: on a host whose prompt hook is installed, only a prompt that hook logged
    (``via: hook``) grounds a relay. A message the agent recorded itself (``iaso turn
    start``, ``via: turn``) is the CLI-only fallback's path for hosts WITHOUT a prompt hook
    (R13 Q4, labelled "self-recorded message"); where the hook exists, it would let the
    agent write the owner's words itself, so it is refused (exit 3)."""
    entry = find_prompt(core, given)
    host = marker()
    if entry.get("via") != "hook" and host_logs_prompts(core, host):
        raise Refused(f"prompt {str(entry['digest'])[:19]} was not logged by the prompt hook "
                      f"(via: {entry.get('via') or '?'}); on this host "
                      f"(IASO_AGENT_SESSION={host}) only the owner's own prompts, as the "
                      "hook logged them, confirm anything. A message the agent recorded "
                      "itself (iaso turn start) is for hosts without a prompt hook")
    return entry


def _named(record_id: str, quote: str) -> bool:
    return re.search(rf"(?<![A-Za-z0-9-]){re.escape(record_id)}(?![0-9])", quote) is not None


def _quote_pattern(quote: str) -> re.Pattern[str]:
    head = r"(?<!\w)" if re.match(r"\w", quote[0]) else ""
    tail = r"(?!\w)" if re.match(r"\w", quote[-1]) else ""
    return re.compile(head + re.escape(quote) + tail)


def quote_in_prompt(quote: str, text: str) -> bool:
    """Whether ``quote`` occurs verbatim in ``text`` on whole-word boundaries.

    A quote whose first (last) character is a word character must not be preceded (followed)
    by a word character in the prompt, so a fragment cut from inside a word ("ok" from
    "looks", "yes" from "yesterday") is not the owner's words.
    """
    if not quote:
        return False
    return _quote_pattern(quote).search(text) is not None
