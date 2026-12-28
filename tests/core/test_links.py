"""K4: hash-pinned links and staleness (spec 5.5)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from iaso import approvals, links
from iaso.api import open_core
from iaso.contracts import Pin, Target

pytestmark = pytest.mark.sr("SR-231")

INT = """---
id: INT-001
title: Grounded
quote: "make vibe coding grounded"
---
"""
SR = """---
id: SR-001
title: Links pin both ends
statement: Both ends are pinned.
examples:
  - {id: EX-1, given: g, when: w, then: t}
---
"""


@pytest.fixture
def setup(repo: Path, write_record):
    write_record(repo, INT)
    write_record(repo, SR)
    (repo / "src").mkdir()
    (repo / "src" / "mod.py").write_bytes(b"x = 1\n")
    return repo


def _state(core, link_id: str):
    return {s.link.id: s for s in core.link_states()}[link_id]


def test_add_link_pins_both_ends(setup: Path) -> None:
    core = open_core(setup)
    link = core.add_link("SR-001", "derives_from", Target(record="INT-001"))
    index = core.index()
    assert link.id == "SR-001#0"
    assert link.pin == Pin(index["SR-001"].hash, index["INT-001"].hash)
    reread = open_core(setup).index()["SR-001"].links[0]
    assert reread.pin == link.pin and reread.target.record == "INT-001"
    assert _state(open_core(setup), "SR-001#0").state == "current"


def test_pin_drift(setup: Path) -> None:
    core = open_core(setup)
    core.add_link("SR-001", "derives_from", Target(record="INT-001"))
    core.add_link("SR-001", "implemented_by", Target(path="src/mod.py"))
    (setup / "src" / "mod.py").write_bytes(b"x = 2\n")
    path = setup / ".iaso" / "intents" / "INT-001.md"
    path.write_text(INT.replace("grounded\"", "grounded on records\""), encoding="utf-8")
    core = open_core(setup)
    for link_id in ("SR-001#0", "SR-001#1"):
        state = _state(core, link_id)
        assert state.state == "stale" and state.moved == "target"
        assert state.current is not None and state.current != state.link.pin


def test_crlf_is_not_drift(setup: Path) -> None:
    core = open_core(setup)
    core.add_link("SR-001", "implemented_by", Target(path="src/mod.py"))
    (setup / "src" / "mod.py").write_bytes(b"x = 1\r\n")
    assert _state(open_core(setup), "SR-001#0").state == "current"


def test_source_edit_marks_source_moved(setup: Path) -> None:
    core = open_core(setup)
    core.add_link("SR-001", "derives_from", Target(record="INT-001"))
    path = setup / ".iaso" / "requirements" / "SR-001.md"
    path.write_text(path.read_text(encoding="utf-8").replace("Both ends", "Each end"),
                    encoding="utf-8")
    (setup / ".iaso" / "intents" / "INT-001.md").write_text(
        INT.replace("Grounded", "Grounded work"), encoding="utf-8")
    state = _state(open_core(setup), "SR-001#0")
    assert state.state == "stale" and state.moved == "both"


def test_dangling_record_and_path(setup: Path, write_record) -> None:
    write_record(setup, SR.replace("---\nid: SR-001", "---\nid: SR-002").replace(
        "examples:", "links:\n  - {kind: derives_from, to: INT-009}\n"
        "  - {kind: implemented_by, path: src/gone.py}\nexamples:"))
    core = open_core(setup)
    assert _state(core, "SR-002#0").state == "dangling"
    assert _state(core, "SR-002#1").state == "dangling"


def test_unpinned_link_warns(setup: Path, write_record) -> None:
    write_record(setup, SR.replace("---\nid: SR-001", "---\nid: SR-002").replace(
        "examples:", "links:\n  - {kind: derives_from, to: INT-001}\nexamples:"))
    state = _state(open_core(setup), "SR-002#0")
    assert state.state == "unpinned" and state.current is not None


def test_link_kind_allowed_matrix() -> None:
    allowed = links.kind_allowed
    assert allowed("derives_from", "requirement", "intent")
    assert allowed("derives_from", "decision", "intent")
    assert allowed("derives_from", "feature", "intent")
    assert not allowed("derives_from", "requirement", "requirement")
    assert allowed("decides", "decision", "requirement")
    assert allowed("decides", "decision", "intent")
    assert not allowed("decides", "requirement", "intent")
    assert allowed("upstream", "requirement", "requirement")
    assert allowed("relates_to", "requirement", "requirement")
    assert allowed("implemented_by", "requirement", "code")
    assert not allowed("implemented_by", "requirement", "test")
    assert allowed("verified_by", "requirement", "test")
    assert allowed("verified_by", "requirement", "code")
    assert allowed("corrects", "nc", "requirement")
    assert allowed("corrects", "nc", "code")
    assert allowed("supersedes", "decision", "decision")
    assert not allowed("supersedes", "decision", "requirement")
    assert not allowed("bogus", "requirement", "intent")


def test_add_link_rejects_bad_kind_and_missing_end(setup: Path) -> None:
    core = open_core(setup)
    with pytest.raises(links.LinkError):
        core.add_link("SR-001", "derives_from", Target(record="SR-001"))
    with pytest.raises(links.LinkError):
        core.add_link("SR-001", "implemented_by", Target(path="src/missing.py"))
    with pytest.raises(links.LinkError):
        core.add_link("SR-404", "derives_from", Target(record="INT-001"))
    with pytest.raises(links.LinkError):
        core.add_link("SR-001", "verified_by", Target(path="src/mod.py"), example="EX-7")
    with pytest.raises(links.LinkUsageError):
        links.parse_cli_target("src/mod.py::")
    with pytest.raises(links.LinkUsageError):
        links.parse_cli_target("/abs/path.py")
    assert links.parse_cli_target("INT-001") == Target(record="INT-001")
    assert links.parse_cli_target("src\\mod.py") == Target(path="src/mod.py")


def test_repin_refreshes_pins_and_logs_event(setup: Path) -> None:
    core = open_core(setup)
    core.add_link("SR-001", "implemented_by", Target(path="src/mod.py"))
    old_pin = core.index()["SR-001"].links[0].pin
    (setup / "src" / "mod.py").write_bytes(b"x = 3\n")
    core = open_core(setup)
    changed = links.repin(core, selector="SR-001")
    assert [c["link"] for c in changed] == ["SR-001#0"]
    core = open_core(setup)
    assert _state(core, "SR-001#0").state == "current"
    events = list(core.log_read("events", kinds=["repin"]))
    assert len(events) == 1
    entry = events[0].payload["links"][0]
    assert entry["old"] == {"from": old_pin.source, "to": old_pin.target}
    assert entry["new"]["to"] == core.hash_target(Target(path="src/mod.py"))
    assert links.repin(core, all_stale=True) == []


def test_repin_pins_unpinned_and_link_id_selector(setup: Path, write_record) -> None:
    write_record(setup, SR.replace("---\nid: SR-001", "---\nid: SR-002").replace(
        "examples:", "links:\n  - {kind: derives_from, to: INT-001}\nexamples:"))
    core = open_core(setup)
    assert [c["link"] for c in links.repin(core, selector="SR-002#0")] == ["SR-002#0"]
    assert _state(open_core(setup), "SR-002#0").state == "current"
    with pytest.raises(links.LinkError):
        links.repin(open_core(setup), selector="SR-002#5")


def test_repin_does_not_confirm(setup: Path) -> None:
    core = open_core(setup)
    core.add_link("SR-001", "derives_from", Target(record="INT-001"))
    (setup / ".iaso" / "intents" / "INT-001.md").write_text(INT.replace("Grounded", "G2"),
                                                             encoding="utf-8")
    links.repin(open_core(setup), all_stale=True)
    core = open_core(setup)
    assert core.status(["SR-001"])["SR-001"].confirmation == "proposed"
    assert list(core.log_read("events", kinds=["approval"])) == []


def test_records_for_paths(setup: Path) -> None:
    core = open_core(setup)
    core.add_link("SR-001", "implemented_by", Target(path="src/mod.py"))
    mapping = open_core(setup).records_for_paths(
        ["src/mod.py", ".iaso/requirements/SR-001.md", "other.py"])
    assert mapping["src/mod.py"] == ("SR-001",)
    assert mapping[".iaso/requirements/SR-001.md"] == ("SR-001",)
    assert mapping["other.py"] == ()


@pytest.mark.sr("SR-238")
def test_symbol_and_test_node_ends_from_the_cli_form(setup: Path) -> None:
    (setup / "src" / "mod.py").write_text("def fn():\n    return 1\n\n\ndef g():\n    pass\n",
                                          encoding="utf-8")
    (setup / "tests").mkdir()
    (setup / "tests" / "test_mod.py").write_text(
        "import pytest\n\n\n@pytest.mark.parametrize('n', [1])\ndef test_fn(n):\n"
        "    assert n\n", encoding="utf-8")
    assert links.parse_cli_target("src\\mod.py::fn") == Target(path="src/mod.py", symbol="fn")
    core = open_core(setup)
    impl = core.add_link("SR-001", "implemented_by", links.parse_cli_target("src/mod.py::fn"))
    assert impl.target == Target(path="src/mod.py", symbol="fn")
    # a verified_by end named path::name is a test node; parametrize ids are dropped
    ver = core.add_link("SR-001", "verified_by",
                        links.parse_cli_target("tests/test_mod.py::test_fn[1]"), "EX-1")
    assert ver.target == Target(test="tests/test_mod.py::test_fn")
    reread = open_core(setup).index()["SR-001"].links
    assert [link.target for link in reread] == [impl.target, ver.target]
    # an edit elsewhere in the file leaves the symbol end current
    path = setup / "src" / "mod.py"
    path.write_text(path.read_text(encoding="utf-8").replace("pass", "return 2"),
                    encoding="utf-8")
    assert {s.link.id: s.state for s in open_core(setup).link_states()} == {
        "SR-001#0": "current", "SR-001#1": "current"}
    # removing the symbol makes the link dangling
    path.write_text("def g():\n    pass\n", encoding="utf-8")
    assert _state(open_core(setup), "SR-001#0").state == "dangling"
    with pytest.raises(links.LinkError):
        open_core(setup).add_link("SR-001", "implemented_by",
                                  links.parse_cli_target("src/mod.py::fn"))


# --------------------------------------------------------------------------- unlink and relink

TWO = SR.replace("examples:\n", "examples:\n  - {id: EX-2, given: g2, when: w2, then: t2}\n")


@pytest.fixture
def edit(repo: Path, write_record) -> Path:
    write_record(repo, INT)
    write_record(repo, TWO)
    (repo / "tests").mkdir()
    for name in ("test_a.py", "test_b.py", "test_old.py"):
        (repo / "tests" / name).write_text("def test_x():\n    pass\n", encoding="utf-8")
    root = ["--root", str(repo)]
    from iaso import cli

    assert cli.main(["link", "SR-001", "derives_from", "INT-001", *root]) == 0
    assert cli.main(["link", "SR-001", "verified_by", "tests/test_old.py", "--example", "EX-1",
                     *root]) == 0
    assert cli.main(["link", "SR-001", "verified_by", "tests/test_a.py", "--example", "EX-1",
                     *root]) == 0
    assert cli.main(["link", "SR-001", "verified_by", "tests/test_b.py", "--example", "EX-2",
                     *root]) == 0
    return repo


def _cli(repo: Path, *argv: str) -> int:
    from iaso import cli

    return cli.main([*argv, "--root", str(repo)])


def _record_text(repo: Path) -> str:
    return (repo / ".iaso" / "requirements" / "SR-001.md").read_text(encoding="utf-8")


def _ends(repo: Path) -> list[str | None]:
    return [link.target.record or link.target.path
            for link in open_core(repo).index()["SR-001"].links]


@pytest.mark.sr("SR-231")
def test_unlink_removes_a_dangling_link_renumbers_and_logs(
        edit: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (edit / "tests" / "test_old.py").unlink()
    pin = open_core(edit).index()["SR-001"].links[1].pin
    capsys.readouterr()
    assert _cli(edit, "unlink", "SR-001#1", "--note", "the test moved") == 0
    out = capsys.readouterr().out
    assert _ends(edit) == ["INT-001", "tests/test_a.py", "tests/test_b.py"]
    assert "SR-001#2 is now SR-001#1" in out and "SR-001#3 is now SR-001#2" in out
    events = [e.payload for e in open_core(edit).log_read("events", kinds=["unlink"])]
    assert events == [{"link": "SR-001#1", "kind": "verified_by",
                       "target": "tests/test_old.py", "example": "EX-1",
                       "pin": {"from": pin.source, "to": pin.target},
                       "note": "the test moved",
                       "renumbered": [{"from": "SR-001#2", "to": "SR-001#1"},
                                      {"from": "SR-001#3", "to": "SR-001#2"}]}]


@pytest.mark.sr("SR-231")
def test_unlink_of_a_missing_link_exits_1_and_changes_nothing(
        edit: Path, capsys: pytest.CaptureFixture[str]) -> None:
    before = _record_text(edit)
    capsys.readouterr()
    assert _cli(edit, "unlink", "SR-001#40", "--note", "x") == 1
    assert "no link SR-001#40" in capsys.readouterr().err
    assert _record_text(edit) == before


@pytest.mark.sr("SR-231")
def test_unlink_without_a_note_is_a_usage_error(edit: Path) -> None:
    before = _record_text(edit)
    assert _cli(edit, "unlink", "SR-001#1") == 2
    assert _record_text(edit) == before
    assert list(open_core(edit).log_read("events", kinds=["unlink"])) == []


@pytest.mark.sr("SR-231")
def test_unlink_refuses_the_only_live_test_of_a_confirmed_example(
        edit: Path, capsys: pytest.CaptureFixture[str]) -> None:
    approvals.approve(open_core(edit), ["SR-001"])
    before = _record_text(edit)
    capsys.readouterr()
    assert _cli(edit, "unlink", "SR-001#3", "--note", "x") == 1
    err = capsys.readouterr().err
    assert "EX-2" in err and "only test" in err and "iaso relink" in err
    assert _record_text(edit) == before
    # EX-1 keeps another live test, so one of its two may go
    assert _cli(edit, "unlink", "SR-001#1", "--note", "a duplicate test") == 0


@pytest.mark.sr("SR-231")
def test_unlink_removes_a_dangling_only_test_of_a_confirmed_example(
        edit: Path, capsys: pytest.CaptureFixture[str]) -> None:
    approvals.approve(open_core(edit), ["SR-001"])
    (edit / "tests" / "test_b.py").unlink()
    capsys.readouterr()
    assert _cli(edit, "unlink", "SR-001#3", "--note", "the test is gone") == 0
    assert "EX-2 now has no test" in capsys.readouterr().out
    assert "tests/test_b.py" not in _ends(edit)


@pytest.mark.sr("SR-231")
def test_relink_points_a_dangling_link_at_the_new_target(
        edit: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (edit / "tests" / "mod").mkdir()
    (edit / "tests" / "test_old.py").rename(edit / "tests" / "mod" / "test_old.py")
    old = open_core(edit).index()["SR-001"].links[1]
    assert _cli(edit, "relink", "SR-001#1", "tests/mod/test_old.py", "--note", "moved") == 0
    core = open_core(edit)
    link = core.index()["SR-001"].links[1]
    assert (link.kind, link.target, link.example) == (
        "verified_by", Target(path="tests/mod/test_old.py"), "EX-1")
    assert link.pin == Pin(core.index()["SR-001"].hash,
                           core.hash_target(Target(path="tests/mod/test_old.py")))
    assert _state(core, "SR-001#1").state == "current"
    events = [e.payload for e in core.log_read("events", kinds=["relink"])]
    assert events == [{"link": "SR-001#1", "note": "moved",
                       "old": {"target": "tests/test_old.py",
                               "pin": {"from": old.pin.source, "to": old.pin.target}},
                       "new": {"target": "tests/mod/test_old.py",
                               "pin": {"from": link.pin.source, "to": link.pin.target}}}]


@pytest.mark.sr("SR-231")
def test_relink_to_a_missing_target_exits_1_and_changes_nothing(
        edit: Path, capsys: pytest.CaptureFixture[str]) -> None:
    before = _record_text(edit)
    capsys.readouterr()
    assert _cli(edit, "relink", "SR-001#1", "tests/nowhere.py", "--note", "x") == 1
    assert "tests/nowhere.py" in capsys.readouterr().err
    assert _record_text(edit) == before


@pytest.mark.sr("SR-231")
def test_relink_refuses_to_copy_another_link(
        edit: Path, capsys: pytest.CaptureFixture[str]) -> None:
    before = _record_text(edit)
    capsys.readouterr()
    assert _cli(edit, "relink", "SR-001#1", "tests/test_a.py", "--note", "x") == 1
    err = capsys.readouterr().err
    assert "SR-001#2" in err and "iaso unlink" in err
    assert _record_text(edit) == before


@pytest.mark.sr("SR-231")
def test_relink_refuses_a_kind_that_cannot_reach_the_target(
        edit: Path, capsys: pytest.CaptureFixture[str]) -> None:
    before = _record_text(edit)
    capsys.readouterr()
    assert _cli(edit, "relink", "SR-001#0", "tests/test_a.py", "--note", "x") == 1
    assert "derives_from is not allowed from requirement to code" in capsys.readouterr().err
    assert _record_text(edit) == before


@pytest.mark.sr("SR-231")
def test_unlink_lets_a_retired_examples_test_go(
        edit: Path, capsys: pytest.CaptureFixture[str]) -> None:
    approvals.approve(open_core(edit), ["SR-001"])
    path = edit / ".iaso" / "requirements" / "SR-001.md"
    # EX-2 is retired (renumbered away); SR-001#3 still names it
    path.write_text(_record_text(edit).replace("id: EX-2", "id: EX-7"), encoding="utf-8")
    assert {e.id for e in open_core(edit).index()["SR-001"].examples} == {"EX-1", "EX-7"}
    capsys.readouterr()
    assert _cli(edit, "unlink", "SR-001#3", "--note", "EX-2 was retired") == 0
    assert "no test" not in capsys.readouterr().out


@pytest.mark.sr("SR-231")
def test_unlink_lets_a_superseded_records_only_test_go(
        edit: Path, write_record, capsys: pytest.CaptureFixture[str]) -> None:
    """DEC-065: every example of a superseded record is retired, so its tests go with it."""
    approvals.approve(open_core(edit), ["SR-001"])
    write_record(edit, SR.replace("SR-001", "SR-002").replace("Links pin both ends", "New"))
    assert _cli(edit, "link", "SR-002", "supersedes", "SR-001") == 0
    capsys.readouterr()
    assert _cli(edit, "unlink", "SR-001#3", "--note", "DEC-065") == 0
    assert "tests/test_b.py" not in _ends(edit)


def _superseded(setup: Path, write_record):
    write_record(setup, SR.replace("SR-001", "SR-002").replace("Links pin both ends", "New"))
    core = open_core(setup)
    core.add_link("SR-001", "implemented_by", Target(path="src/mod.py"))
    old_pin = core.index()["SR-001"].links[0].pin
    (setup / "src" / "mod.py").write_bytes(b"x = 2\n")
    assert _state(open_core(setup), "SR-001#0").state == "stale"
    open_core(setup).add_link("SR-002", "supersedes", Target(record="SR-001"))
    return open_core(setup), old_pin


@pytest.mark.sr("SR-233")
def test_a_superseded_requirements_moved_links_are_retired_not_stale(
        setup: Path, write_record) -> None:
    """SR-164 EX-1: stale rows, validate and stale selection show nothing for the retired one."""
    from iaso import stale

    core, _ = _superseded(setup, write_record)
    assert _state(core, "SR-001#0").state == "retired"
    assert [r for r in stale.stale_rows(core) if r.link.startswith("SR-001")] == []
    assert links._select_stale(core, "SR-001") == []
    assert "SR-001#0" not in str(core.status())


@pytest.mark.sr("SR-233")
def test_repin_all_stale_leaves_a_retired_pin(setup: Path, write_record) -> None:
    core, old_pin = _superseded(setup, write_record)
    assert links.repin(core, all_stale=True) == []
    assert open_core(setup).index()["SR-001"].links[0].pin == old_pin


@pytest.mark.sr("SR-233")
def test_superseding_names_the_examples_a_test_still_verifies(
        setup: Path, write_record, capsys) -> None:
    write_record(setup, SR.replace("SR-001", "SR-002").replace("Links pin both ends", "New"))
    (setup / "tests").mkdir()
    (setup / "tests" / "test_a.py").write_text("def test_x():\n    pass\n", encoding="utf-8")
    from iaso import cli

    root = ["--root", str(setup)]
    assert cli.main(["link", "SR-001", "verified_by", "tests/test_a.py", "--example", "EX-1",
                     *root]) == 0
    assert cli.main(["link", "SR-002", "supersedes", "SR-001", *root]) == 0
    assert ("SR-001/EX-1 is still verified by tests/test_a.py: retire the test too"
            in capsys.readouterr().out)


def test_pin_on_an_uncommitted_edit_keeps_its_version_for_end_texts(
        setup: Path, monkeypatch) -> None:
    """SR-166 EX-2: the pinned version survives being edited again and committed."""
    from tests.conftest import git

    core = open_core(setup)
    git(setup, "add", "-A")
    git(setup, "commit", "-q", "-m", "mod")
    (setup / "src" / "mod.py").write_bytes(b"x = 2\n")          # uncommitted edit
    link = core.add_link("SR-001", "implemented_by", Target(path="src/mod.py"))
    (setup / "src" / "mod.py").write_bytes(b"x = 3\n")
    git(setup, "add", "-A")
    git(setup, "commit", "-q", "-m", "later")
    pinned = open_core(setup).index()["SR-001"].links[0]
    assert pinned.id == link.id
    assert links.end_texts(setup, pinned) == ("x = 2\n", "x = 3\n")
    # the kept version is one read: the file's history is not walked for it
    monkeypatch.setattr(links, "_versions", lambda root, rel: pytest.fail("walked the history"))
    assert links.end_texts(setup, pinned) == ("x = 2\n", "x = 3\n")


def test_end_texts_finds_a_pin_made_on_the_incoming_side_of_a_merge(setup: Path) -> None:
    """A link pinned on the branch being merged in keeps its version before the merge commits."""
    from tests.conftest import git

    git(setup, "add", "-A")
    git(setup, "commit", "-q", "-m", "mod")
    base = git(setup, "rev-parse", "--abbrev-ref", "HEAD").strip()
    git(setup, "checkout", "-q", "-b", "other")
    (setup / "src" / "mod.py").write_bytes(b"x = 2\n")
    git(setup, "add", "-A")
    git(setup, "commit", "-q", "-m", "two")
    open_core(setup).add_link("SR-001", "implemented_by", Target(path="src/mod.py"))
    git(setup, "add", "-A")
    git(setup, "commit", "-q", "-m", "link")
    git(setup, "checkout", "-q", base)
    git(setup, "merge", "-q", "--no-ff", "--no-commit", "other")
    (setup / "src" / "mod.py").write_bytes(b"x = 3\n")
    pinned = open_core(setup).index()["SR-001"].links[0]
    assert links.end_texts(setup, pinned) == ("x = 2\n", "x = 3\n")


def test_end_texts_finds_a_pin_made_on_the_side_a_merge_dropped(setup: Path) -> None:
    """A merge that keeps the first parent's file (TREESAME to it) hides the other side's
    versions from a plain ``git log -- <path>``; the pin made there is still found."""
    from tests.conftest import git

    git(setup, "add", "-A")
    git(setup, "commit", "-q", "-m", "mod")
    base = git(setup, "rev-parse", "--abbrev-ref", "HEAD").strip()
    git(setup, "checkout", "-q", "-b", "other")
    (setup / "src" / "mod.py").write_bytes(b"x = 2\n")
    git(setup, "add", "-A")
    git(setup, "commit", "-q", "-m", "two")
    open_core(setup).add_link("SR-001", "implemented_by", Target(path="src/mod.py"))
    git(setup, "add", "-A")
    git(setup, "commit", "-q", "-m", "link")
    git(setup, "checkout", "-q", base)
    git(setup, "merge", "-q", "--no-ff", "--no-commit", "other")
    git(setup, "checkout", "HEAD", "--", "src/mod.py")    # the merge keeps the first parent's file
    git(setup, "commit", "-q", "-m", "merge")
    (setup / "src" / "mod.py").write_bytes(b"x = 3\n")
    git(setup, "add", "-A")
    git(setup, "commit", "-q", "-m", "later")
    pinned = open_core(setup).index()["SR-001"].links[0]
    assert links.end_texts(setup, pinned) == ("x = 2\n", "x = 3\n")


def test_end_texts_finds_a_pin_made_on_a_version_only_a_merge_holds(setup: Path) -> None:
    """report-645da35a: a merge that combined both sides' edits made a version no other commit
    has; ``git log --name-only`` names no file for a merge, so the pin made on it is found only
    when merges are listed against their first parent."""
    from tests.conftest import git

    (setup / "src" / "mod.py").write_bytes(b"a = 1\n\n\n\nb = 1\n")
    git(setup, "add", "-A")
    git(setup, "commit", "-q", "-m", "mod")
    base = git(setup, "rev-parse", "--abbrev-ref", "HEAD").strip()
    git(setup, "checkout", "-q", "-b", "other")
    (setup / "src" / "mod.py").write_bytes(b"a = 2\n\n\n\nb = 1\n")
    git(setup, "commit", "-q", "-am", "a")
    git(setup, "checkout", "-q", base)
    (setup / "src" / "mod.py").write_bytes(b"a = 1\n\n\n\nb = 2\n")
    git(setup, "commit", "-q", "-am", "b")
    git(setup, "merge", "-q", "--no-ff", "-m", "merge", "other")   # a = 2 and b = 2: only here
    open_core(setup).add_link("SR-001", "implemented_by", Target(path="src/mod.py"))
    git(setup, "add", "-A")
    git(setup, "commit", "-q", "-m", "link")
    (setup / "src" / "mod.py").write_bytes(b"x = 3\n")
    git(setup, "commit", "-q", "-am", "later")
    pinned = open_core(setup).index()["SR-001"].links[0]
    assert links.end_texts(setup, pinned) == ("a = 2\n\n\n\nb = 2\n", "x = 3\n")


def test_end_texts_follows_a_file_moved_after_the_pin(setup: Path) -> None:
    """A pin made before the file was moved (the IASO rename moved every file) is still found."""
    from tests.conftest import git

    (setup / "src" / "mod.py").write_bytes(b"x = 2\nkeep = 'a long enough body to be a rename'\n")
    git(setup, "add", "-A")
    git(setup, "commit", "-q", "-m", "mod")
    open_core(setup).add_link("SR-001", "implemented_by", Target(path="src/mod.py"))
    git(setup, "add", "-A")
    git(setup, "commit", "-q", "-m", "link")
    git(setup, "mv", "src/mod.py", "src/moved.py")
    (setup / "src" / "moved.py").write_bytes(b"x = 3\nkeep = 'a long enough body to be a rename'\n")
    git(setup, "add", "-A")
    git(setup, "commit", "-q", "-m", "moved")
    from dataclasses import replace

    pinned = open_core(setup).index()["SR-001"].links[0]
    before, now = links.end_texts(setup, replace(pinned, target=Target(path="src/moved.py")))
    assert before.startswith("x = 2") and now.startswith("x = 3")


def test_end_texts_finds_a_pin_made_at_the_rename_commit_itself(setup: Path, monkeypatch) -> None:
    """``git log --follow`` names the old path for the rename commit while the file is already
    at the new one there: the version is read at the current path."""
    from tests.conftest import git

    (setup / "src" / "mod.py").write_bytes(b"x = 2\n")
    git(setup, "add", "-A")
    git(setup, "commit", "-q", "-m", "renamed")
    link = open_core(setup).add_link("SR-001", "implemented_by", Target(path="src/mod.py"))
    git(setup, "add", "-A")
    git(setup, "commit", "-q", "-m", "link")
    sha = git(setup, "rev-parse", "HEAD~1").strip()
    (setup / "src" / "mod.py").write_bytes(b"x = 3\n")
    old_path = "src/" + "plu" + "mb" + "/mod.py"   # the path --follow reports, absent at ``sha``
    monkeypatch.setattr(links, "_versions", lambda root, rel: [(sha, old_path)])
    pinned = open_core(setup).index()["SR-001"].links[0]
    assert pinned.id == link.id
    assert links.end_texts(setup, pinned) == ("x = 2\n", "x = 3\n")


@pytest.mark.parametrize("prefix, head, mark", [
    ("", "", ""),
    ("TestMod::", "class TestMod:\n", ""),                    # a method, matched nested
    ("", "", "@pytest.mark.slow\n"),                         # the text starts at the decorator
], ids=["function", "method", "decorated"])
def test_end_texts_reads_the_pinned_text_of_a_test_renamed_with_its_link(
        setup: Path, prefix: str, head: str, mark: str) -> None:
    """report-660de2f1: a test is renamed and changed after its pin and the link's name is
    moved with it, pin kept (SR-461#8, #10 at eb07103e8). The pinned text is in git under the
    old name only; the change is judged from that text, not refused as not found."""
    from dataclasses import replace
    from textwrap import indent

    from tests.conftest import git

    arg = "self" if head else ""
    old = f"{mark}def test_waits({arg}):\n    assert 1 + 1 == 2"
    new = f"{mark}def test_runs_at_once({arg}):\n    assert 2 + 2 == 4"

    def module(body: str) -> str:
        held = head + indent(body, "    ") if head else body
        return f"import pytest\n\n\n{held}\n\n\ndef test_other():\n    pass\n"

    (setup / "tests").mkdir()
    test_file = setup / "tests" / "test_mod.py"
    test_file.write_text(module(old), encoding="utf-8")
    git(setup, "add", "-A")
    git(setup, "commit", "-q", "-m", "test")
    open_core(setup).add_link("SR-001", "verified_by",
                              Target(test=f"tests/test_mod.py::{prefix}test_waits"), "EX-1")
    git(setup, "add", "-A")
    git(setup, "commit", "-q", "-m", "link")
    test_file.write_text(module(new), encoding="utf-8")
    git(setup, "add", "-A")
    git(setup, "commit", "-q", "-m", "renamed")
    pinned = open_core(setup).index()["SR-001"].links[0]
    moved = replace(pinned, target=Target(test=f"tests/test_mod.py::{prefix}test_runs_at_once"))
    # as on the cloud runner's clone: no version kept beside git on this machine
    assert not list((setup / ".git" / "iaso").glob("pin_blobs.json"))
    assert links.end_texts(setup, moved) == (old, new)
    # a pin no version holds under any name is still not found
    lost = replace(moved, pin=Pin(source=pinned.pin.source, target="sha256:" + "0" * 64))
    assert links.end_texts(setup, lost) is None


def test_pin_on_a_committed_file_stores_no_blob(setup: Path) -> None:
    from tests.conftest import git

    git(setup, "add", "-A")
    git(setup, "commit", "-q", "-m", "mod")
    open_core(setup).add_link("SR-001", "implemented_by", Target(path="src/mod.py"))
    assert not list((setup / ".git" / "iaso").glob("pin_blobs.json"))


@pytest.mark.sr("SR-233")
def test_status_and_validate_work_on_a_confirmed_superseded_record_with_a_test(
        setup: Path, write_record) -> None:
    """A retired link has no current pin: status, changed_tests and validate must not read one."""
    from iaso import approvals
    from iaso.validate import validate

    write_record(setup, SR.replace("SR-001", "SR-002").replace("Links pin both ends", "New"))
    (setup / "tests").mkdir()
    (setup / "tests" / "test_a.py").write_text("def test_x():\n    pass\n", encoding="utf-8")
    core = open_core(setup)
    core.add_link("SR-001", "verified_by", Target(path="tests/test_a.py"), "EX-1")
    approvals.approve(open_core(setup), ["SR-001"])
    open_core(setup).add_link("SR-002", "supersedes", Target(record="SR-001"))
    core = open_core(setup)
    status = core.status(["SR-001"])["SR-001"]
    assert status.superseded_by == "SR-002" and status.changed_tests == ()
    assert [s.state for s in status.links] == ["retired"]
    assert core.status() and validate(core) is not None


@pytest.mark.sr("SR-233")
def test_an_older_record_superseding_a_newer_one_does_not_retire_it(
        setup: Path, write_record) -> None:
    """SR-076 over SR-150: the owner has not settled it (INT-058 A-1), so SR-150 stays tracked."""
    from iaso.query import retired_ids

    write_record(setup, SR.replace("SR-001", "SR-002").replace("Links pin both ends", "New"))
    open_core(setup).add_link("SR-001", "supersedes", Target(record="SR-002"))
    open_core(setup).add_link("SR-002", "supersedes", Target(record="SR-001"))
    assert retired_ids(open_core(setup).index()) == {"SR-001"}


def test_a_test_the_superseder_already_verifies_is_not_named(
        setup: Path, write_record, capsys) -> None:
    """SR-164: a test copied onto the superseder is not a retired example."""
    write_record(setup, SR.replace("SR-001", "SR-002").replace("Links pin both ends", "New"))
    (setup / "tests").mkdir()
    (setup / "tests" / "test_a.py").write_text("def test_x():\n    pass\n", encoding="utf-8")
    from iaso import cli

    root = ["--root", str(setup)]
    for sr in ("SR-001", "SR-002"):
        assert cli.main(["link", sr, "verified_by", "tests/test_a.py", "--example", "EX-1",
                         *root]) == 0
    assert cli.main(["link", "SR-002", "supersedes", "SR-001", *root]) == 0
    assert "still verified" not in capsys.readouterr().out
    from iaso.validate import validate

    assert not [f for f in validate(open_core(setup)) if f.code == "retired-example"]


def test_a_retired_example_is_a_warning_naming_both_records_and_the_test(
        setup: Path, write_record, capsys) -> None:
    """SR-164: the owner's per-pair choice, so validate warns and still exits 0."""
    write_record(setup, SR.replace("SR-001", "SR-002").replace("Links pin both ends", "New"))
    (setup / "tests").mkdir()
    (setup / "tests" / "test_a.py").write_text("def test_x():\n    pass\n", encoding="utf-8")
    from iaso import cli

    root = ["--root", str(setup)]
    assert cli.main(["link", "SR-001", "verified_by", "tests/test_a.py", "--example", "EX-1",
                     *root]) == 0
    assert cli.main(["link", "SR-002", "supersedes", "SR-001", *root]) == 0
    capsys.readouterr()
    assert cli.main(["validate", "--json", *root]) == 0
    (warning,) = [w for w in json.loads(capsys.readouterr().out)["warnings"]
                  if w["code"] == "retired-example"]
    assert all(name in warning["message"] for name in ("SR-001/EX-1", "SR-002", "tests/test_a.py"))
    # DEC-065: the test is retired with the example, never moved or kept
    assert "unlink" in warning["message"] and "move it" not in warning["message"]


def test_every_test_of_a_retired_example_is_warned_not_only_the_last(
        setup: Path, write_record) -> None:
    """DEC-065: two tests of one retired example are two warnings."""
    write_record(setup, SR.replace("SR-001", "SR-002").replace("Links pin both ends", "New"))
    (setup / "tests").mkdir()
    for name in ("test_a.py", "test_b.py"):
        (setup / "tests" / name).write_text("def test_x():\n    pass\n", encoding="utf-8")
        open_core(setup).add_link("SR-001", "verified_by", Target(path=f"tests/{name}"), "EX-1")
    open_core(setup).add_link("SR-002", "supersedes", Target(record="SR-001"))
    assert links.live_examples(open_core(setup), "SR-001", "SR-002") == [
        ("EX-1", "tests/test_a.py"), ("EX-1", "tests/test_b.py")]


def test_record_end_pinned_uncommitted_is_found_after_it_is_committed(
        setup: Path, write_record) -> None:
    """A link to a record pinned on its uncommitted version still finds that version later
    (DEC-133#1: "the earlier version of the end could not be found in git")."""
    from tests.conftest import git

    git(setup, "add", "-A")
    git(setup, "commit", "-q", "-m", "base")
    write_record(setup, INT.replace('grounded"', 'grounded, always"'))   # uncommitted edit
    link = open_core(setup).add_link("SR-001", "derives_from", Target(record="INT-001"))
    write_record(setup, INT.replace('grounded"', 'grounded, never"'))
    git(setup, "add", "-A")
    git(setup, "commit", "-q", "-m", "later")
    core = open_core(setup)
    pinned = core.index()["SR-001"].links[0]
    assert pinned.id == link.id
    assert links._pinned_text(setup, core.index()["INT-001"], pinned.pin.target) is not None


def test_end_texts_finds_a_pin_made_before_the_conversion_to_iaso(setup: Path) -> None:
    """SR-432: the converter rewrites a pin to hash the renamed text, but git only holds the
    older version under its old-name path with the old name in it; it is found there."""
    from iaso import convert
    from iaso.normalize import sha256_text
    from tests.conftest import git

    old = f"src/{convert.OLD}_mod.py"
    new = convert.rewrite_text(old)
    v1, v2 = f'name = "{convert.OLD}"\n', f'name = "{convert.OLD}"\nmore = 2\n'
    (setup / old).write_text(v1, encoding="utf-8")
    link = open_core(setup).add_link("SR-001", "implemented_by", Target(path=old))
    git(setup, "add", "-A")
    git(setup, "commit", "-q", "-m", "v1")
    (setup / old).write_text(v2, encoding="utf-8")
    git(setup, "commit", "-q", "-am", "v2")
    git(setup, "mv", old, new)                      # the conversion: path, text and pin
    (setup / new).write_text(convert.rewrite_text(v2), encoding="utf-8")
    record = setup / ".iaso" / "requirements" / "SR-001.md"
    record.write_text(record.read_text("utf-8").replace(old, new).replace(
        link.pin.target, sha256_text(convert.rewrite_text(v1))), encoding="utf-8")
    git(setup, "add", "-A")
    git(setup, "commit", "-q", "-m", "convert")
    pinned = open_core(setup).index()["SR-001"].links[0]
    assert links.end_texts(setup, pinned) == (convert.rewrite_text(v1), convert.rewrite_text(v2))


def _merge_main(setup: Path, text: bytes) -> None:
    """Main commits ``src/mod.py`` as ``text``; the side branch merges it, taking main's file."""
    from tests.conftest import git

    git(setup, "checkout", "-q", "main")
    (setup / "src" / "mod.py").write_bytes(text)
    git(setup, "commit", "-qam", "main")
    git(setup, "checkout", "-q", "side")
    git(setup, "merge", "-q", "-X", "theirs", "-m", "merge main", "main")


def test_end_texts_finds_a_pin_older_than_many_merges_carrying_one_version(setup: Path) -> None:
    """report-a425a319: a branch merging main often lists the file at hundreds of merge commits
    over a few contents; the pinned version lies past the first 30 commits."""
    from dataclasses import replace

    from tests.conftest import git

    git(setup, "branch", "-M", "main")
    git(setup, "add", "-A")
    git(setup, "commit", "-q", "-m", "base")
    git(setup, "checkout", "-q", "-b", "side")
    (setup / "src" / "mod.py").write_bytes(b"x = 2\n")
    git(setup, "commit", "-qam", "pinned version")
    link = replace(open_core(setup).add_link("SR-001", "implemented_by", Target(path="src/mod.py")))
    for i in range(32):
        _merge_main(setup, b"x = %d\n" % (10 + i % 2))
    assert links.end_texts(setup, link) == ("x = 2\n", "x = 11\n")
