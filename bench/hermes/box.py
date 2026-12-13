"""Where a contestant runs: a Docker container (``DockerBox``) or, in the fixtures, this
machine (``LocalBox``). The driver only ever runs commands through a box."""

from __future__ import annotations

import os
import shutil
import subprocess
from collections.abc import Mapping, Sequence


class Box:
    app = "/app"

    def run(self, argv: Sequence[str], *, cwd: str | None = None, timeout: float | None = None,
            stdin: str | None = None) -> subprocess.CompletedProcess[str]:
        raise NotImplementedError

    def kill_agent(self) -> None:
        """Stop a Hermes turn that outlived its budget (the exec'd process outlives the
        caller's timeout)."""


class DockerBox(Box):
    def __init__(self, container: str, app: str = "/app") -> None:
        self.container, self.app = container, app

    def run(self, argv, *, cwd=None, timeout=None, stdin=None):
        cmd = ["docker", "exec", *(["-i"] if stdin is not None else []),
               "-w", cwd or self.app, self.container, *argv]
        return subprocess.run(cmd, input=stdin, capture_output=True, text=True,
                              timeout=timeout, check=False)

    def kill_agent(self) -> None:
        # shortcut: every hermes process goes, IASO's helpers too (the turn is over anyway)
        try:
            subprocess.run(["docker", "exec", self.container, "pkill", "-f", "hermes"],
                           capture_output=True, check=False, timeout=60)
        except subprocess.TimeoutExpired:
            pass   # the round's own budget and the container stop still end it


class LocalBox(Box):
    """The fixtures' box: commands run here, ``app`` is a temporary repository, ``env`` puts
    a fake ``hermes`` first on PATH."""

    def __init__(self, app: str, env: Mapping[str, str] | None = None) -> None:
        self.app, self.env = app, {**os.environ, **(env or {})}
        self._procs: list[subprocess.Popen[str]] = []

    def run(self, argv, *, cwd=None, timeout=None, stdin=None):
        argv = list(argv)
        if os.name == "nt":   # CreateProcess finds only .exe: look the command up with PATHEXT
            argv[0] = shutil.which(argv[0], path=self.env.get("PATH")) or argv[0]
        proc = subprocess.Popen(argv, cwd=cwd or self.app, env=self.env, text=True,
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, start_new_session=True)
        self._procs.append(proc)
        try:
            out, err = proc.communicate(stdin, timeout=timeout)
        except subprocess.TimeoutExpired:
            self.kill_agent()
            out, err = proc.communicate()
            raise subprocess.TimeoutExpired(argv, timeout or 0, out, err) from None
        return subprocess.CompletedProcess(list(argv), proc.returncode, out, err)

    def kill_agent(self) -> None:
        import signal

        for proc in self._procs:
            if proc.poll() is None:
                if os.name == "nt":   # no process groups: kill the tree
                    subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                                   capture_output=True, check=False)
                else:
                    os.killpg(proc.pid, signal.SIGKILL)
