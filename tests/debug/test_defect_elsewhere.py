"""SR-660: a defect iaso meets in another project reaches iaso's own checkout by itself, with
nothing of that project in it."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from debug.test_elsewhere import SECRET, _config, _settings, gh, source  # noqa: F401

import iaso
from iaso import debug, elsewhere, selfdebug
from iaso.api import open_core

pytestmark = pytest.mark.sr("SR-660")
PACKAGE = Path(iaso.__file__).resolve().parent


@pytest.fixture
def here(repo: Path, source: Path, tmp_path: Path, monkeypatch) -> Path:  # noqa: F811
    """Another project of the owner, whose settings name iaso's checkout."""
    _settings(monkeypatch, tmp_path, iaso_source=str(source))
    return repo


def _trace(path: Path, code: str, error: str, *frames: tuple[str, int, str]) -> str:
    """A traceback going through iaso, then through a file of the project."""
    own = "".join(f'  File "{PACKAGE / f}", line {n}, in {name}\n    a_line_of_iaso()\n'
                  for f, n, name in frames)
    return (f'Traceback (most recent call last):\n{own}  File "{path}", line 3, in load\n'
            f"    {code}\n{error}")


def _raise_line(file: str, text: str) -> int:
    return next(n for n, line in enumerate((PACKAGE / file).read_text("utf-8").splitlines(), 1)
                if text in line)


def _there(source: Path) -> dict[str, Any]:  # noqa: F811
    (row,) = debug.all_cases(source)
    return row


def test_ex1_a_hook_failing_there_opens_a_case_in_iasos_own_repository(
        here: Path, source: Path) -> None:  # noqa: F811
    debug.hook_error(here, "stop", _trace(here / "x.py", "y", "IndexError: list index out of range",
                                          ("debug.py", 12, "hook_error")))
    row = _there(source)
    assert row["kind"] == "hook-error" and row["target"] == "stop"
    assert "IndexError: … list index out of range" in row["detail"]
    assert iaso.__version__ in row["log"] and "src/iaso/debug.py:12 in hook_error" in row["log"]
    assert debug.state(row) == "found" and row["take_up"]       # the same flow, at a turn there
    (mine,) = debug.all_cases(here)
    assert debug.state(mine) == "closed" and row["id"] in mine["closed"]


def test_ex1_a_landings_own_failed_step_goes_too_and_the_projects_records_stay(
        here: Path, source: Path) -> None:  # noqa: F811
    step = {"id": "landing:tidy", "kind": "landing-step", "target": "tidy",
            "detail": f"CalledProcessError: Command '['git', 'add', '{SECRET}']' returned "
                      "non-zero exit status 128."}
    record = {"id": "v", "kind": "validate", "target": "SR-001", "detail": "SR-001 is broken"}
    assert debug.from_landing(here, [step, record]) == [record]
    row = _there(source)
    assert "returned non-zero exit status 128" in row["detail"] and SECRET not in json.dumps(row)


def test_ex2_no_path_file_name_or_code_line_of_the_project_arrives(
        here: Path, source: Path) -> None:  # noqa: F811
    code = here / "billing" / "customer_ledger.py"
    code.parent.mkdir()
    code.write_text("def load():\n    pass\n", "utf-8")     # it exists: only its place keeps it out
    debug.hook_error(here, "post-edit", _trace(
        code, "total = ledger[customer_name]",
        f"FileNotFoundError: [Errno 2] No such file: '{code}'", ("debug.py", 12, "hook_error")))
    said = json.dumps(_there(source))
    assert "FileNotFoundError: [Errno 2] No such file or directory" in said
    for word in (str(here), here.name, "customer_ledger", "billing", "ledger", "customer_name",
                 "a_line_of_iaso"):
        assert word not in said


def test_ex2_iasos_own_message_arrives_without_the_values_in_it(
        here: Path, source: Path) -> None:  # noqa: F811
    import iaso.hosts.claude_code.install  # noqa: F401 - loaded where its error is raised

    file = "hosts/claude_code/install.py"
    line = _raise_line(file, "is not a JSON object; nothing was written")
    error = f"iaso.hosts.claude_code.install.InstallError: {here}/a.json is not a JSON object; " \
            "nothing was written"
    debug.hook_error(here, "stop", f'Traceback:\n  File "{PACKAGE / file}", line {line}, in '
                                   f"<module>\n    raise\n{error}")
    row = _there(source)
    assert "InstallError: … is not a JSON object; nothing was written" in row["detail"]
    assert here.name not in json.dumps(row)


def test_ex3_with_no_checkout_named_and_posting_off_nothing_leaves(
        repo: Path, source: Path, gh: Path) -> None:  # noqa: F811
    debug.hook_error(repo, "stop", "ValueError: boom")
    (row,) = debug.all_cases(repo)
    selfdebug.handle(open_core(repo), row)
    assert debug.all_cases(source) == [] and not gh.exists()
    assert debug.state(debug.all_cases(repo)[0]) != "closed"


def test_ex4_the_same_defect_again_files_no_second_issue(
        repo: Path, gh: Path, tmp_path: Path, monkeypatch) -> None:  # noqa: F811
    _settings(monkeypatch, tmp_path, post_defects=True)
    for _ in range(2):
        debug.hook_error(repo, "stop", f"ValueError: {SECRET}")
        for row in debug.open_cases(repo):
            selfdebug.handle(open_core(repo), row)
    sent = gh.read_text("utf-8")
    assert sent.count("issue create") == 1 and SECRET not in sent and "ValueError" in sent


def test_ex4_the_same_defect_in_the_owners_projects_is_one_case_there(
        here: Path, source: Path) -> None:  # noqa: F811
    for text in ("one", "one", "another text of the project"):
        debug.hook_error(here, "stop", f"KeyError: '{text}'")
    assert len(debug.all_cases(source)) == 1


@pytest.mark.parametrize("module", ["acme.billing", "platform.acme", "acme"])
def test_ex5_a_text_that_cannot_be_cleaned_is_left_out_and_the_case_says_so(
        here: Path, source: Path, module: str) -> None:  # noqa: F811
    debug.hook_error(here, "stop", _trace(
        here / "x.py", "y", f"{module}.LedgerError: {SECRET} is wrong"))
    row = _there(source)
    assert "an error (its text was left out" in row["detail"]
    assert "Missing: nothing shows where in IASO it failed" in row["log"]
    for word in (SECRET, "acme", "LedgerError"):
        assert word not in json.dumps(row)


@pytest.mark.parametrize("error", [
    'ValueError: x\n  File "{package}/debug.py", line 9, in secret_name\nValueError: y',
    "iaso.debug.Oops: File \"{package}/debug.py\", line 9, in secret_name"])
def test_ex5_an_error_text_dressed_as_iasos_own_frame_does_not_pass(
        here: Path, source: Path, error: str) -> None:  # noqa: F811
    debug.hook_error(here, "stop", error.format(package=PACKAGE))
    assert "secret_name" not in json.dumps(_there(source))


def test_ex6_posting_in_the_projects_shared_settings_posts_nothing(
        repo: Path, gh: Path) -> None:  # noqa: F811
    _config(repo, "debug:\n  report_issues: true\n  post_defects: true\n"
                  "understand:\n  post_defects: true\n")
    debug.hook_error(repo, "stop", "ValueError: boom")
    selfdebug.handle(open_core(repo), debug.all_cases(repo)[0])
    assert not gh.exists() and not elsewhere.posts()


@pytest.mark.parametrize("kind", ["report", "validate", "stale-refused", "eval-issue"])
def test_someones_words_and_the_projects_records_never_leave(
        here: Path, source: Path, kind: str, monkeypatch) -> None:  # noqa: F811
    monkeypatch.setattr(debug, "classify_report", lambda *a, **k: "fault")
    debug.open_case(here, id="c", kind=kind, target="t", detail="the ledger shows a wrong total")
    assert debug.all_cases(source) == [] and debug.state(debug.all_cases(here)[0]) != "closed"


def test_a_failed_job_goes_with_its_kind_and_none_of_what_it_was_given(
        here: Path, source: Path) -> None:  # noqa: F811
    debug.open_case(here, id="job-judge-9525d3dc97ec6186", kind="job-failed",
                    target="judge-9525d3dc97ec6186", detail="judge failed three times in a row",
                    log=json.dumps({"kind": "judge", "step": "run",
                                    "message": f"ValueError: {SECRET}"}))
    row = _there(source)
    assert row["target"] == "judge" and "the step run of the job" in row["log"]
    assert SECRET not in json.dumps(row) and "9525d3" not in json.dumps(row)
