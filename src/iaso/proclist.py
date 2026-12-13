"""SR-531: the per-user list of the background processes iaso started (one file per pid), and
the sweep that stops one that holds no job and went silent. Every call never raises."""

from __future__ import annotations

import json
import os
import signal
import sys
import time
from pathlib import Path
from typing import Any

STALE_S = 900.0     # silent this long with no job: stuck (workers beat every 5 s)


def list_dir() -> Path:
    env = os.environ.get("IASO_PROCLIST_DIR")
    if env:
        return Path(env)
    base = os.environ.get("XDG_STATE_HOME") or (Path.home() / ".local" / "state")
    return Path(base) / "iaso" / "processes"


def _started(pid: int) -> float | None:
    """The process's start time, to tell a reused pid; None when it is gone or unknown. One
    source per system, so every process writes and compares the same unit: /proc where it
    exists (clock ticks since boot), else psutil (epoch seconds)."""
    if Path("/proc/self/stat").exists():
        try:     # field 22 of stat, after the command's closing parenthesis
            stat = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8")
            return float(stat.rsplit(")", 1)[1].split()[19])
        except (OSError, IndexError, ValueError):
            return None
    try:
        import psutil

        return round(psutil.Process(pid).create_time(), 2)
    except ImportError:     # psutil is no dependency: ask the system itself
        return _started_by_system(pid)
    except Exception:  # noqa: BLE001 - gone
        return None


_NO_LIBPROC = object()      # libproc could not be used here: ask ps


def _started_by_libproc(pid: int) -> Any:
    """macOS: the start time from libproc's proc_bsdinfo, with no process spawned. The layout
    (136 bytes; pbi_pid at 12, pbi_start_tvsec/tvusec at 120/128) is checked against the size and
    the pid it returns; any mismatch answers ``_NO_LIBPROC`` and the caller asks ps. A process
    that is gone answers None."""
    try:
        import ctypes
        import ctypes.util
        import struct

        libproc = ctypes.CDLL(ctypes.util.find_library("proc"), use_errno=True)
        buf = ctypes.create_string_buffer(136)
        got = libproc.proc_pidinfo(pid, 3, 0, buf, 136)         # PROC_PIDTBSDINFO
        if got == 0:
            return None                                          # no such process
        if got != 136 or struct.unpack_from("=I", buf.raw, 12)[0] != pid:
            return _NO_LIBPROC
        sec, usec = struct.unpack_from("=QQ", buf.raw, 120)
        return round(sec + usec / 1e6, 2) if sec else _NO_LIBPROC
    except Exception:  # noqa: BLE001 - not macOS, or libproc unreadable
        return _NO_LIBPROC


def _started_by_system(pid: int) -> float | None:
    """macOS and Windows have no /proc: the start time from ps, or from GetProcessTimes."""
    if sys.platform == "darwin" and (started := _started_by_libproc(pid)) is not _NO_LIBPROC:
        return started          # a number, or None for a process that is gone: no ps either way
    import subprocess  # here, not at the top: the hooks' fast path imports no subprocess

    try:
        if sys.platform == "win32":
            import ctypes
            from ctypes import wintypes

            kernel32 = ctypes.windll.kernel32
            kernel32.OpenProcess.restype = wintypes.HANDLE
            handle = kernel32.OpenProcess(0x1000, False, pid)      # query limited information
            if not handle:
                return None
            try:
                code = wintypes.DWORD()     # a handle can outlive its process; a live one counts
                if (not kernel32.GetExitCodeProcess(handle, ctypes.byref(code))
                        or code.value != 259):      # 259 is STILL_ACTIVE
                    return None
                created, other = (wintypes.FILETIME() for _ in range(2))
                if not kernel32.GetProcessTimes(handle, ctypes.byref(created),
                                                ctypes.byref(other), ctypes.byref(other),
                                                ctypes.byref(other)):
                    return None
                ticks = (created.dwHighDateTime << 32) | created.dwLowDateTime
                return round(ticks / 1e7 - 11644473600, 2)         # 1601 epoch to Unix
            finally:
                kernel32.CloseHandle(handle)
        out = subprocess.run(["ps", "-o", "lstart=", "-p", str(pid)], capture_output=True,
                             text=True, timeout=5, env={**os.environ, "LC_ALL": "C"}).stdout
        return float(time.mktime(time.strptime(out.strip()))) if out.strip() else None
    except Exception:  # noqa: BLE001 - gone, or unreadable
        return None


def _write(pid: int, data: dict[str, Any]) -> None:
    folder = list_dir()
    folder.mkdir(parents=True, exist_ok=True)
    tmp = folder / f".{pid}.{os.getpid()}.tmp"
    tmp.write_text(json.dumps(data), encoding="utf-8")
    os.replace(tmp, folder / f"{pid}.json")


def register(pid: int, *, host: str = "", session: str = "", repo: str = "", kind: str = "",
             job: str = "") -> None:
    try:
        _write(pid, {"pid": pid, "host": host, "session": session, "repo": repo, "kind": kind,
                     "job": job, "heartbeat": time.time(), "started": _started(pid)})
    except OSError:
        pass


def touch(pid: int | None = None, job: str | None = None) -> None:
    """Refresh a listed process's heartbeat (and its job when given); not listed: nothing."""
    pid = pid or os.getpid()
    try:
        raw = json.loads((list_dir() / f"{pid}.json").read_text(encoding="utf-8"))
        raw["heartbeat"] = time.time()
        if job is not None:
            raw["job"] = job
        _write(pid, raw)
    except (OSError, ValueError):
        pass


def _stop(pid: int) -> None:
    try:
        # on Windows SIGTERM ends the process (TerminateProcess); a console break needs a console
        # and a process group of its own, which a hidden worker or a plain child has not
        os.kill(pid, signal.SIGTERM)
    except OSError:
        pass


def sweep(free_memory_mb: float | None = None) -> None:  # noqa: ARG001 - memory never matters
    """Drop the entries of gone or reused processes; stop a silent one that holds no job."""
    try:
        files = list(list_dir().glob("*.json"))
    except OSError:
        return
    for path in files:
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            pid = int(raw["pid"])
            now = _started(pid)
            if now is None or (raw.get("started") is not None and abs(now - raw["started"]) > 1):
                path.unlink(missing_ok=True)        # gone, or the number is another program's
            elif (not raw.get("job") and raw.get("kind") != "room"      # a room keeps its own life
                  and time.time() - float(raw.get("heartbeat") or 0) > STALE_S):
                _stop(pid)
                path.unlink(missing_ok=True)
        except (OSError, ValueError, KeyError, TypeError):
            continue
