"""VS3: the content-based environment identity, cached under the env key (spec 7.4)."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from iaso.api import open_core
from iaso.verify import envid
from iaso.verify.evidence import apply_entry, single_evidence


@pytest.mark.sr("SR-255")
def test_identity_none_without_pyvenv(tmp_path: Path) -> None:
    assert envid.content_identity(tmp_path, prefix=str(tmp_path / "no-venv")) is None


@pytest.mark.sr("SR-255")
def test_identity_of_this_environment_is_stable(tmp_path: Path) -> None:
    first = envid.content_identity(tmp_path)
    if not (Path(sys.prefix) / "pyvenv.cfg").exists():
        assert first is None
        return
    assert first is not None and first.startswith("sha256:")
    assert envid.content_identity(tmp_path) == first


@pytest.mark.sr("SR-255")
def test_identity_cached_under_env_key(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    calls = []

    def fake(root: Path, prefix: str | None = None) -> str:
        calls.append(root)
        return "sha256:" + "a" * 64

    monkeypatch.setattr(envid, "content_identity", fake)
    core = open_core(repo)
    assert envid.cached_identity(core, "K1") is None
    assert envid.cached_identity(core, "K1", compute=True) == "sha256:" + "a" * 64
    assert envid.cached_identity(open_core(repo), "K1") == "sha256:" + "a" * 64
    assert envid.cached_identity(open_core(repo), "K1", compute=True) == "sha256:" + "a" * 64
    assert len(calls) == 1
    assert envid.cached_identity(open_core(repo), "K2") is None


@pytest.mark.sr("SR-255")
def test_unknown_identity_never_reused() -> None:
    index: dict = {"nodes": {}, "full": None}
    apply_entry(index, {"run_id": "r1", "env": {"env_key": "E", "identity": "I"},
                        "nodes": [{"id": "t.py::a", "outcome": "passed", "closure": "C",
                                   "test_hash": "T"}]})
    same = {"closure": "C", "test_hash": "T", "env_key": "E"}
    assert single_evidence(index, "t.py::a", identity="I", **same).state == "fresh-pass"
    for current in (None, "J"):
        got = single_evidence(index, "t.py::a", identity=current, **same)
        assert (got.state, got.reuse_miss) == ("stale", "identity")
    apply_entry(index, {"run_id": "r2", "env": {"env_key": "E", "identity": None},
                        "nodes": [{"id": "t.py::a", "outcome": "passed", "closure": "C",
                                   "test_hash": "T"}]})
    got = single_evidence(index, "t.py::a", identity="I", **same)
    assert (got.state, got.reuse_miss) == ("stale", "identity")


@pytest.mark.sr("SR-255")
def test_env_key_reuses_the_cached_platform(tmp_path: Path, monkeypatch) -> None:
    """``platform.machine()`` costs a WMI query (about 0.2 s) on Windows: the env key caches
    it under .iaso/cache, keyed by the interpreter, and the key itself is unchanged."""
    (tmp_path / ".iaso").mkdir()
    first = envid.env_key(tmp_path)

    def no_wmi():
        raise AssertionError("platform.machine() called on a warm env key")

    monkeypatch.setattr(envid.platform, "machine", no_wmi)
    assert envid.env_key(tmp_path) == first


@pytest.mark.sr("SR-255")
def test_env_key_follows_the_test_interpreter_not_iasos(tmp_path: Path, monkeypatch) -> None:
    """Field: the pre-push hook reaches iaso through the plugin's interpreter, but the tests
    run in the project's .venv. The key (and so the evidence) must be the test venv's, whatever
    interpreter iaso itself runs in, or a hook never sees a direct run's passes."""
    venv = tmp_path / ".venv"
    (venv / "Scripts").mkdir(parents=True)
    exe = venv / "Scripts" / "python.exe"
    exe.write_text("")
    (venv / "pyvenv.cfg").write_text(
        "home = C:/py\nimplementation = CPython\nversion_info = 3.12.1\n", encoding="utf-8")
    keys = set()
    for name in ("A", "B"):
        monkeypatch.setattr(sys, "prefix", str(tmp_path / name))
        monkeypatch.setattr(sys, "executable", str(tmp_path / name / "python.exe"))
        keys.add(envid.env_key(tmp_path, str(exe)))
    assert len(keys) == 1
    assert envid.env_parts(tmp_path, str(exe))["home"] == "C:/py"
    assert envid.env_parts(tmp_path, str(exe))["python"] == "CPython 3.12.1"


@pytest.mark.sr("SR-255")
def test_interpreter_falls_back_to_main_checkouts_venv_in_a_worktree(tmp_path: Path) -> None:
    import subprocess

    from iaso.verify.envid import test_interpreter as pick

    main, wt = tmp_path / "main", tmp_path / "wt"
    git = ["git", "-c", "user.name=t", "-c", "user.email=t@t"]
    subprocess.run([*git, "init", "-q", str(main)], check=True)
    subprocess.run([*git, "-C", str(main), "commit", "-q", "--allow-empty", "-m", "x"], check=True)
    subprocess.run([*git, "-C", str(main), "worktree", "add", "-q", str(wt)], check=True)
    py = main / ".venv" / "bin" / "python"
    py.parent.mkdir(parents=True)
    py.write_text("")
    assert pick(wt) == str(py)


@pytest.mark.sr("SR-255")
@pytest.mark.skipif(sys.platform == "win32", reason="a venv's python is a link on POSIX only")
@pytest.mark.parametrize("recorded", ["exact", "3.12", ""])
def test_two_iaso_installs_read_the_same_linked_test_venv(tmp_path: Path, recorded: str) -> None:
    """SR-255 EX-6: the agent ran the tests through the plugin's iaso, git's merge hook reads
    the evidence through another install. The test venv's python is a link to the base python
    all three share; the key and the identity must still be the test venv's, or the hook
    calls every pass stale. uv records the version as ``3.12`` only."""
    import subprocess
    import venv

    pythons = {}
    for name in ("agent", "hook", "tests"):
        venv.create(tmp_path / name, with_pip=False, symlinks=True)
        pythons[name] = tmp_path / name / "bin" / "python"
        site = next((tmp_path / name / "lib").glob("python*/site-packages"))
        info = site / f"only_{name}-1.0.dist-info"
        info.mkdir()
        (info / "METADATA").write_text(f"Name: only-{name}\nVersion: 1.0\n", encoding="utf-8")
        (info / "RECORD").write_text("", encoding="utf-8")
    cfg = tmp_path / "tests" / "pyvenv.cfg"
    if recorded != "exact":
        lines = [ln for ln in cfg.read_text(encoding="utf-8").splitlines()
                 if not ln.startswith("version")]
        cfg.write_text("\n".join(lines + ([f"version_info = {recorded}"] if recorded else [])),
                       encoding="utf-8")
    code = ("import sys; from pathlib import Path; from iaso.verify import envid\n"
            "root, python = Path(sys.argv[1]), sys.argv[2]\n"
            "print(envid.env_key(root, python), "
            "envid.content_identity(root, envid.env_prefix(python)))")
    src = str(Path(envid.__file__).resolve().parents[2])
    seen = {name: subprocess.run([str(exe), "-c", code, str(tmp_path), str(pythons["tests"])],
                                 env={"PYTHONPATH": src}, capture_output=True, text=True,
                                 check=True).stdout.strip()
            for name, exe in pythons.items()}
    assert len(set(seen.values())) == 1, seen
    assert not next(iter(seen.values())).endswith("None")


@pytest.mark.sr("SR-255")
@pytest.mark.skipif(sys.platform == "win32", reason="the stand-in python is a shell script")
def test_a_short_recorded_version_is_completed_by_the_base_pythons_folder(tmp_path: Path) -> None:
    """SR-255 EX-6: uv records ``3.13``; iaso running in that venv reads ``3.13.5``. Every hook
    asks for it, outside any sandbox of the agent's, so the project's python is never started."""
    exe, ran = tmp_path / "venv/bin/python", tmp_path / "ran"
    base = tmp_path / "cpython-3.13.5-linux"
    (base / "bin").mkdir(parents=True)
    (tmp_path / "cpython-3.13-linux").symlink_to(base)      # as uv names it
    exe.parent.mkdir(parents=True)
    exe.write_text(f"#!/bin/sh\ntouch '{ran}'\necho 3.13.9\n", encoding="utf-8")
    exe.chmod(0o755)
    cfg = tmp_path / "venv/pyvenv.cfg"
    for home, version in ((tmp_path / "cpython-3.13-linux/bin", "3.13.5"), ("/py", "3.13")):
        cfg.write_text(f"home = {home}\nversion_info = 3.13\n", encoding="utf-8")
        assert envid.env_parts(tmp_path, str(exe))["python"].endswith(f" {version}")
    assert not ran.exists()
