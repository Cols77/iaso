"""SR-327: outside iaso's own repository a debug case whose rerun fails again ends with a
defect report and changes nothing, unless the owner's settings name iaso's source checkout
(then it goes there, stripped, and is fixed there); posting files one issue per case through
gh. gh is a fake executable on PATH; the fixer and the runner are scripted; git is real."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from iaso import debug, selfdebug
from iaso.api import open_core
from iaso.cli import main
from iaso.commands import init_repo

pytestmark = pytest.mark.sr("SR-327")

CASE = "hook-stop-1"
LOG = "Traceback ... ValueError: boom"
SECRET = "the-repositorys-own-secret"
TEST = "tests/test_calc.py::test_add"


def _git(root: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=root, check=True, capture_output=True,
                          text=True, encoding="utf-8").stdout


def _config(repo: Path, text: str) -> None:
    (repo / ".iaso" / "config.yaml").write_text(text, "utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "config")


@pytest.fixture
def case_repo(repo: Path) -> Path:
    """Another repository (not iaso's own) with code of its own and one open debug case."""
    (repo / "app.py").write_text(f"# {SECRET}\n", "utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "app")
    debug.open_case(repo, id=CASE, kind="hook-error", target="stop", detail="ValueError: boom",
                    log=LOG)
    return repo


@pytest.fixture
def source(tmp_path: Path) -> Path:
    """A iaso-shaped source checkout with a defect in src/iaso/calc.py."""
    root = tmp_path / "iaso-src"
    (root / "src" / "iaso").mkdir(parents=True)
    (root / "pyproject.toml").write_text('[project]\nname = "iaso"\n', "utf-8")
    (root / "src" / "iaso" / "__init__.py").write_text("", "utf-8")
    (root / "src" / "iaso" / "calc.py").write_text("def add(a, b):\n    return a - b\n", "utf-8")
    _git(root, "init", "-q", "-b", "main")
    _git(root, "config", "user.email", "t@example.com")
    _git(root, "config", "user.name", "T")
    _git(root, "config", "core.autocrlf", "false")
    (root / ".iaso").mkdir()   # an old repository, as tests/conftest.py's repo (SR-431)
    init_repo(root)
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "setup")
    return root


@pytest.fixture
def gh(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A fake gh on PATH: it appends its arguments and its stdin to a log, prints an url."""
    bin_dir, log = tmp_path / "bin", tmp_path / "gh.log"
    bin_dir.mkdir()
    script = bin_dir / "gh.py"
    script.write_text(
        "import sys\nopen(sys.argv[1], 'a', encoding='utf-8').write(\n"
        "    ' '.join(sys.argv[2:]) + '\\n' + sys.stdin.read() + '\\n---\\n')\n"
        "print('https://github.com/Cols77/iaso/issues/1')\n", "utf-8")
    if sys.platform == "win32":
        (bin_dir / "gh.cmd").write_text(f'@"{sys.executable}" "{script}" "{log}" %*\r\n', "utf-8")
    else:
        launcher = bin_dir / "gh"
        launcher.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{script}" "{log}" "$@"\n',
                            "utf-8")
        launcher.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    return log


def _case(repo: Path) -> dict:
    return next(c for c in debug.all_cases(repo) if c["id"] == CASE)


def _debug(repo: Path) -> int:
    return main(["debug", "--root", str(repo), "run"])


def test_ex1_self_debug_off_ends_with_a_defect_report_and_changes_no_code(
        case_repo: Path) -> None:
    assert _debug(case_repo) == 1
    row = _case(case_repo)
    assert row["state"] == "open"
    for part in (CASE, "ValueError: boom", LOG, "Repro: iaso debug", "Missing:"):
        assert part in row["report"]
    assert _git(case_repo, "status", "--porcelain", "--untracked-files=no") == ""
    assert not (case_repo / ".iaso" / "wt").exists()


def _settings(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, **own) -> None:
    """The owner's own settings on this machine."""
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    (home / "config.yaml").write_text(json.dumps({"understand": own}), "utf-8")
    monkeypatch.setenv("IASO_HOME", str(home))


def test_ex2_a_case_whose_rerun_fails_goes_stripped_to_the_source_and_is_fixed_there(
        case_repo: Path, source: Path, tmp_path: Path, monkeypatch) -> None:
    from debug.staged import ok_stages  # SR-388: the diagnosis and the review, scripted

    _settings(monkeypatch, tmp_path, iaso_source=str(source))
    head = _git(case_repo, "rev-parse", "HEAD")
    assert _debug(case_repo) == 1
    (row,) = debug.all_cases(source)
    assert debug.state(row) == "found" and "boom" not in json.dumps(row)
    assert _case(case_repo)["closed"] == f"passed on to IASO's own checkout as {row['id']}"
    calc = source / ".iaso" / "wt" / f"debug-{selfdebug._slug(row['id'])}" / "src/iaso/calc.py"

    def fixer(**kw) -> dict:
        wt = kw["worktree"]
        (wt / "tests").mkdir(exist_ok=True)
        (wt / "tests" / "test_calc.py").write_text(
            "from iaso.calc import add\n\n\ndef test_add():\n    assert add(1, 2) == 3\n", "utf-8")
        (wt / "src" / "iaso" / "calc.py").write_text("def add(a, b):\n    return a + b\n",
                                                      "utf-8")
        return {"test": TEST}

    out = selfdebug.fix(open_core(source), row, fixer=fixer, runner=lambda paths: (
        "return a + b" in calc.read_text("utf-8"), "ran"), **ok_stages())
    assert out.state == "fixed", out.detail
    assert "return a + b" in _git(source, "show", f"{out.branch}:src/iaso/calc.py")
    assert [e.payload["case"] for e in open_core(source).log_read(
        "events", ["selfdebug-review"])] == [row["id"]]
    assert _git(case_repo, "rev-parse", "HEAD") == head
    assert _git(case_repo, "status", "--porcelain", "--untracked-files=no") == ""
    assert (case_repo / "app.py").read_text("utf-8") == f"# {SECRET}\n"


def test_ex3_self_debug_on_without_a_source_says_once_what_is_missing_and_reports(
        case_repo: Path, capsys) -> None:
    _config(case_repo, "debug:\n  self_fix: true\n")
    assert _debug(case_repo) == 1
    assert capsys.readouterr().out.count("your settings name no iaso checkout") == 1
    assert "name no iaso checkout" in _case(case_repo)["report"]
    assert selfdebug.report_elsewhere(open_core(case_repo), _case(case_repo)).line == ""


def test_ex4_issue_reporting_files_one_issue_with_iasos_own_error_and_never_the_repository(
        case_repo: Path, gh: Path, tmp_path: Path, monkeypatch) -> None:
    from iaso import __version__

    _settings(monkeypatch, tmp_path, post_defects=True)
    debug.resolve(case_repo, [CASE])
    debug.hook_error(case_repo, "stop", f'Traceback:\n    print("{SECRET}")\nValueError: {SECRET}')
    assert _debug(case_repo) == 1
    row = next(c for c in debug.all_cases(case_repo) if c["id"] != CASE)
    assert row["issue"] == "https://github.com/Cols77/iaso/issues/1"
    sent = gh.read_text("utf-8")
    assert sent.count("issue create -R Cols77/iaso") == 1
    assert "hook-error" in sent and "ValueError" in sent and __version__ in sent
    assert SECRET not in sent and case_repo.name not in sent
    assert SECRET in row["report"]                      # the report here keeps it all
    selfdebug.report_elsewhere(open_core(case_repo), row)
    assert gh.read_text("utf-8").count("issue create") == 1


def test_ex5_issue_reporting_off_or_without_gh_files_no_issue(
        case_repo: Path, gh: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert _debug(case_repo) == 1
    assert not gh.exists() and "issue" not in _case(case_repo)
    _settings(monkeypatch, tmp_path, post_defects=True)
    monkeypatch.setattr("shutil.which", lambda name, *a, **k: None)
    selfdebug.report_elsewhere(open_core(case_repo), _case(case_repo))
    assert not gh.exists() and "issue" not in _case(case_repo)
    assert "Missing:" in _case(case_repo)["report"]


def test_ex6_a_reported_case_here_says_where_it_goes_not_that_a_fix_runs(
        repo: Path, gh: Path, tmp_path: Path, monkeypatch, capsys) -> None:
    """Issue #4: outside iaso's own repository no fix runs, so ``debug report`` ends the case
    with its report at once and names the route; ``debug fix`` says the same."""
    assert main(["debug", "--root", str(repo), "report", "the band shows no version"]) == 0
    out = capsys.readouterr().out
    assert "the fix runs in the background" not in out
    assert "no fix runs here" in out and "post_defects: true" in out
    row = next(c for c in debug.all_cases(repo) if c["kind"] == "report")
    assert "the band shows no version" in row["report"] and not gh.exists()
    assert main(["debug", "--root", str(repo), "fix", row["id"]]) == 1
    assert "iaso_source: <an iaso checkout>" in capsys.readouterr().out
    _settings(monkeypatch, tmp_path, iaso_source="/nowhere", post_defects=True)
    assert main(["debug", "--root", str(repo), "report", "another wrong result"]) == 0
    out = capsys.readouterr().out                       # words of someone: they stay here
    assert "no fix runs here" in out and "report is filed" not in out and not gh.exists()
