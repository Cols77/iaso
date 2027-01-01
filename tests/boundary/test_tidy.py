"""SR-286: at a landing the tidy deletes, in one commit, the documents the landed decision
names; a folder outside the repository goes without a commit; a cited document stays."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from boundary.test_landing import debug_cases, decision, docs, head, land_branch
from mergedriver.mdhelpers import commit_all, record, run_git, write_record

from iaso.boundary import landing

pytestmark = pytest.mark.sr("SR-286")

SPECS = ["docs/specs/sp1-records.md", "docs/plans/sp1-records.md", "followups.md"]


def feature(cites: str) -> str:
    return record("FEAT-001", "Sub-project 1: records" if cites else "Records",
                  description=f"what {cites} specifies" if cites else "the records")


def test_ex1_the_named_files_go_in_one_tidy_commit_and_the_rest_stay(repo: Path) -> None:
    docs(repo, *SPECS, "docs/sp9-intent-loop.md", "docs/concept.md")
    write_record(repo, feature(SPECS[0]))
    commit_all(repo, "v1")

    def build(root: Path) -> None:
        decision(*SPECS)(root)
        write_record(root, feature(""))          # the landing rewords what cited the spec

    sha, before = land_branch(repo, build)
    result = landing.land(repo, sha, before)
    assert result["removed"] == SPECS
    gone = run_git(repo, "show", "--name-only", "--format=", "HEAD").stdout.split()
    assert sorted(gone) == sorted(SPECS)
    assert (repo / "docs" / "sp9-intent-loop.md").exists()
    assert (repo / "docs" / "concept.md").exists()
    texts = [p.read_text(encoding="utf-8") for p in (repo / ".iaso").rglob("FEAT-*.md")]
    assert not any(s in t for s in SPECS for t in texts)
    assert all(s in landing.lines(repo)[0][1] for s in SPECS)


def test_ex2_a_folder_outside_the_repository_goes_without_a_commit(repo: Path,
                                                                   tmp_path: Path) -> None:
    outside = tmp_path / "pruned-worktrees"
    (outside / "old").mkdir(parents=True)
    (outside / "old" / "f.txt").write_text("x", encoding="utf-8")
    sha, before = land_branch(repo, decision(str(outside)))
    result = landing.land(repo, sha, before)
    assert not outside.exists() and result["outside"] == [str(outside)]
    assert head(repo) == sha                   # nothing in the repository: no commit
    assert str(outside) in landing.lines(repo)[0][1]


def test_ex3_a_document_a_current_record_cites_stays_and_goes_to_debugging(
        repo: Path) -> None:
    docs(repo, "docs/spec.md")
    write_record(repo, record("SR-001", "rule", statement="as docs/spec.md says"))
    commit_all(repo, "cited")
    sha, before = land_branch(repo, decision("docs/spec.md"))
    result = landing.land(repo, sha, before)
    assert (repo / "docs" / "spec.md").exists() and result["removed"] == []
    rows = [r for r in debug_cases(repo, sha) if r["kind"] == "tidy-cited"]
    assert rows and "SR-001" in rows[0]["detail"]


def test_ex4_tidying_again_changes_nothing(repo: Path) -> None:
    from iaso.api import open_core

    docs(repo, "docs/a.md")
    commit_all(repo, "doc")
    sha, before = land_branch(repo, decision("docs/a.md"))
    landing.land(repo, sha, before)
    after = head(repo)
    assert landing.tidy(open_core(repo), before, sha) == ([], [], [])
    assert landing.land(repo, sha, before)["line"] == "" and head(repo) == after


def test_ex5_an_owner_file_no_landing_named_is_untouched(repo: Path) -> None:
    docs(repo, "docs/a.md", "docs/mine.md")
    commit_all(repo, "docs")
    sha, before = land_branch(repo, decision("docs/a.md"))
    landing.land(repo, sha, before)
    assert (repo / "docs" / "mine.md").read_text(encoding="utf-8") == "docs/mine.md\n"
    assert json.loads(landing.marker(repo, sha).read_text(encoding="utf-8"))["removed"] == \
        ["docs/a.md"]


def test_the_tidy_sweeps_evaluator_scratch_folders_older_than_a_day(
        repo: Path, tmp_path, monkeypatch):
    """report-0ab44aff, SR-301: a day-old iaso-eval-* folder goes; a fresh one, one named
    otherwise, one holding a worktree and one a process works in stay."""
    import os
    import subprocess
    import sys
    import time

    monkeypatch.setattr("tempfile.tempdir", str(tmp_path))
    names = ("old", "new", "wt", "busy")
    old, fresh, held, busy = (tmp_path / f"iaso-eval-{n}" for n in names)
    other = tmp_path / "pytest-x"
    for d in (old, fresh, held, busy, other):
        (d / "sub").mkdir(parents=True)
        (d / "sub" / "f").write_text("x")
    run_git(repo, "worktree", "add", "-q", str(held / "work"), "-b", "side")
    two_days = time.time() - 2 * 86400
    for d in (old, held, busy, other):
        os.utime(d, (two_days, two_days))
    proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"],
                            cwd=busy / "sub")   # Git's sleep holds no folder on Windows
    try:
        assert landing.sweep_eval_scratch(repo) == [str(old)]
    finally:
        proc.kill()
    assert not old.exists()
    assert all(d.exists() for d in (fresh, held, busy, other))


def test_the_tidy_sweeps_old_proof_cov_and_pytest_numbered_folders(
        repo: Path, tmp_path, monkeypatch):
    """report-dadc31d7: day-old iaso-proof-*, iaso-cov-* and pytest-of-<user>/pytest-N folders
    go; a fresh one and pytest's -current link stay."""
    import os
    import time

    monkeypatch.setattr("tempfile.tempdir", str(tmp_path))
    old = [tmp_path / "iaso-proof-a", tmp_path / "iaso-cov-b", tmp_path / "iaso-job-c",
           tmp_path / "pytest-of-u" / "pytest-7"]
    fresh = tmp_path / "pytest-of-u" / "pytest-8"
    for d in (*old, fresh):
        (d / "sub").mkdir(parents=True)
        (d / "sub" / "f").write_text("x")
    (tmp_path / "pytest-of-u" / "pytest-current").symlink_to(fresh)
    two_days = time.time() - 2 * 86400
    for d in old:
        os.utime(d, (two_days, two_days))
    assert sorted(landing.sweep_eval_scratch(repo)) == sorted(str(d) for d in old)
    assert fresh.exists() and not any(d.exists() for d in old)


def test_a_folder_a_live_process_names_survives_the_sweep_and_a_run_sweeps_at_its_start(
        repo: Path, tmp_path, monkeypatch):
    """report-d5a411ff, report-52fb1885: an old iaso-pytest-* folder goes, even at the start of
    a pytest run; one a live process only names on its command line or in its environment
    (a --basetemp, IASO_COV_DATA) stays."""
    import os
    import subprocess
    import sys
    import time

    from iaso.verify import runner

    monkeypatch.setattr("tempfile.tempdir", str(tmp_path))
    old, by_cmd, by_env, young = (tmp_path / f"iaso-pytest-{n}"
                                  for n in ("old", "cmd", "env", "young"))
    others = [tmp_path / "iaso-eval-a", tmp_path / "pytest-of-u" / "pytest-7"]
    for d in (old, by_cmd, by_env, young, *others):
        (d / "sub").mkdir(parents=True)
        os.utime(d, (time.time() - 2 * 3600,) * 2)      # two hours: these are left for a day
    os.utime(young, None)
    cmd = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)",
                            f"--basetemp={by_cmd}"])
    env = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"],
                           env={**os.environ, "IASO_COV_DATA": str(by_env / "data")})
    try:
        runner._sweep_leftovers(repo)
    finally:
        cmd.kill()
        env.kill()
    assert not old.exists() and by_cmd.exists() and young.exists()
    assert all(d.exists() for d in others)
    assert by_env.exists() or sys.platform == "win32"   # Windows cannot read another's environment


def test_without_proc_a_working_process_is_asked_of_lsof(tmp_path, monkeypatch):
    """report-0ab44aff on macOS: the folder a process works in stays; no answer keeps it too."""
    import subprocess
    import sys
    from types import SimpleNamespace

    here = tmp_path.resolve()
    monkeypatch.setattr(sys, "platform", "darwin")
    said = f"p1\nfcwd\nn{here}/sub\n"
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: SimpleNamespace(stdout=said))
    assert landing._in_use(here) and not landing._in_use(here / "other")
    said = ""
    assert landing._in_use(here)


def test_without_proc_a_folder_a_process_only_names_is_asked_of_ps(tmp_path, monkeypatch):
    """report-46f59b26 on macOS: a folder a live process only names on its command line or in
    its environment stays; one nobody names goes; no answer from ps keeps it."""
    import subprocess
    import sys
    from types import SimpleNamespace

    here = tmp_path.resolve()
    monkeypatch.setattr(sys, "platform", "darwin")
    out = {"lsof": "p1\nfcwd\nn/elsewhere\n",
           "ps": f"python -c pass --basetemp={here / 'cmd'}\n"
                 f"python -c pass IASO_COV_DATA={here / 'env' / 'data'}\n"}
    monkeypatch.setattr(subprocess, "run",
                        lambda argv, *a, **k: SimpleNamespace(stdout=out[argv[0]]))
    assert landing._in_use(here / "cmd") and landing._in_use(here / "env")
    assert not landing._in_use(here / "old")
    out["ps"] = ""
    assert landing._in_use(here / "old")
