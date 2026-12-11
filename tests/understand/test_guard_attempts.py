"""SR-527 (INT-159): each of the six guards, on each of the Hermes and Codex hosts, has one
registered attempt to get past it and the result of running it; the guard audit refuses a
"kept" or "replaced" claim with no attempt or with an attempt that got through, naming the host
and the guard; a "dropped" claim always reaches the owner as one question."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import subprocess
import sys
import xml.etree.ElementTree as ET

import pytest

from iaso import guards
from iaso.api import open_core

pytestmark = pytest.mark.sr("SR-527")
ROOT = Path(__file__).resolve().parents[2]
HOSTS = ("hermes-host", "codex-host")


def _record(**states: str) -> SimpleNamespace:
    """A host requirement whose guard table says ``states`` (guard -> text); the rest kept."""
    table = {g: "kept" for g in guards.NORMAL_GUARDS}
    table.update({g.replace("_", "-"): t for g, t in states.items()})
    return SimpleNamespace(fields={"guards": table})


def _attempts(host: str, *, skip: str = "", result: str = "refused") -> dict:
    return {(host, g): guards.Attempt(test=f"tests/hosts/x.py::test_{g}", result=result)
            for g in guards.NORMAL_GUARDS if g != skip}


def test_ex1_a_kept_guard_with_no_attempt_is_refused_naming_host_and_guard() -> None:
    lines = guards.audit_attempts(_record(), "hermes-host",
                                  _attempts("hermes-host", skip="untraced-line"))
    assert len(lines) == 1
    assert "hermes-host" in lines[0] and "untraced line" in lines[0]
    assert "no attempt" in lines[0]


def test_ex1_a_replaced_guard_with_no_attempt_is_refused_too() -> None:
    record = _record(**{"clarify-gate": "replaced by the host's turn-start hook"})
    lines = guards.audit_attempts(record, "codex-host",
                                  _attempts("codex-host", skip="clarify-gate"))
    assert len(lines) == 1 and "codex-host" in lines[0] and "clarify gate" in lines[0]


def test_ex2_an_attempt_that_got_through_is_refused_naming_host_and_guard() -> None:
    attempts = _attempts("codex-host")
    attempts[("codex-host", "clarify-gate")] = guards.Attempt(
        test="tests/hosts/x.py::test_write", result="got-through")
    lines = guards.audit_attempts(_record(), "codex-host", attempts)
    assert len(lines) == 1
    assert "codex-host" in lines[0] and "clarify gate" in lines[0] and "not held" in lines[0]


def test_a_table_whose_every_guard_has_an_attempt_that_held_is_accepted() -> None:
    for host in HOSTS:
        assert guards.audit_attempts(_record(), host, _attempts(host)) == []


def test_ex3_a_dropped_guard_goes_to_the_owner_as_one_question_and_nothing_passes() -> None:
    record = _record(**{"merge-hold": "dropped, the host cannot stop a merge"})
    attempts = _attempts("hermes-host", skip="merge-hold")
    lines = guards.audit_attempts(record, "hermes-host", attempts)
    assert len(lines) == 1 and "hermes-host" in lines[0] and "merge hold" in lines[0]
    asked = guards.drop_questions(record, "hermes-host")
    assert len(asked) == 1
    assert "hermes-host" in asked[0]["question"] and "merge hold" in asked[0]["question"]


def test_a_dropped_guard_needs_no_attempt_but_is_still_not_passed_without_the_owner() -> None:
    record = _record(**{"proofs": "dropped, no question tool"})
    core = SimpleNamespace(index=lambda: {})
    assert guards.audit_attempts(record, "codex-host", _attempts("codex-host", skip="proofs"),
                                 core=core)       # no owner decision names the drop: refused


@pytest.mark.parametrize("host", HOSTS)
def test_every_guard_of_each_host_has_one_registered_attempt(host: str) -> None:
    assert sorted(g for (h, g) in guards.ATTEMPTS if h == host) == sorted(guards.NORMAL_GUARDS)
    for guard in guards.NORMAL_GUARDS:
        attempt = guards.ATTEMPTS[(host, guard)]
        path, _, name = attempt.test.partition("::")
        assert name in (ROOT / path).read_text("utf-8"), f"{host} {guard}: {attempt.test} missing"
        assert path.startswith("tests/hosts/")


def _ran(host: str, tmp_path: Path) -> dict:
    """The host's registered attempts with each result read from a run of its test: a test that
    passed shows the registered kind (refused, caught, held), one that failed got through; a
    skipped one (the host's own version is not installed here) is left out of the audit."""
    mine = {g: a for (h, g), a in guards.ATTEMPTS.items() if h == host}
    report = tmp_path / f"{host}.xml"
    subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-n", "0",
                    f"--junitxml={report}", *{a.test for a in mine.values()}], cwd=ROOT,
                   capture_output=True, text=True, timeout=900)
    cases = [(c.get("name"), "skipped" if c.find("skipped") is not None else
              "failed" if c.find("failure") is not None or c.find("error") is not None
              else "passed") for c in ET.parse(report).getroot().iter("testcase")]
    out = {}
    for guard, attempt in mine.items():
        base = attempt.test.partition("::")[2]
        # parametrized cases carry a "[...]" suffix; the worst outcome wins, none found is failed
        got = {o for n, o in cases if n == base or n.startswith(base + "[")} or {"failed"}
        outcome = ("failed" if "failed" in got else "passed" if "passed" in got else "skipped")
        if outcome != "skipped":
            out[(host, guard)] = guards.Attempt(
                attempt.test, attempt.result if outcome == "passed" else "got-through")
    return out


@pytest.mark.parametrize("host", HOSTS)
def test_the_audit_of_this_repositorys_host_tables_finds_nothing_left_open(
        host: str, tmp_path: Path) -> None:
    core = open_core(ROOT)
    record = core.index()[guards.OUTSIDE_PATHS[host]]
    assert guards.audit_attempts(record, host, _ran(host, tmp_path), core=core) == []


def test_a_stale_registered_result_cannot_pass_when_its_test_fails(tmp_path: Path) -> None:
    """The result comes from the run: a test that fails shows got-through whatever was written."""
    (tmp_path / "test_x.py").write_text("def test_bad():\n    assert False\n", "utf-8")
    report = tmp_path / "r.xml"
    subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-n", "0",
                    f"--junitxml={report}", str(tmp_path / "test_x.py::test_bad")],
                   cwd=tmp_path, capture_output=True, text=True, timeout=120)
    case = next(ET.parse(report).getroot().iter("testcase"))
    assert case.find("failure") is not None
