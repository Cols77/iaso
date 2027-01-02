"""K1: normalization, paths, config, contracts and the dispatcher."""

from __future__ import annotations

import dataclasses
import json
import re
import sys
import unicodedata
from pathlib import Path

import pytest

from iaso import cli
from iaso.awareness import gitfiles
from iaso.config import load_config
from iaso.contracts import Link, Pin, Record, Target
from iaso.normalize import canonical_json, file_digest, normalize_text, sha256_bytes, sha256_text
from iaso.paths import IasoPaths, find_root, is_checkout
from iaso.text import CHANGE_WORDS, overlap, terms

pytestmark = pytest.mark.sr("SR-230")


def test_crlf_and_lone_cr_become_lf() -> None:
    assert normalize_text("a\r\nb\rc\n") == "a\nb\nc"
    assert sha256_text("a\r\nb") == sha256_text("a\nb")


def test_trailing_whitespace_and_blank_lines_dropped() -> None:
    assert normalize_text("a  \t\nb\n\n\n  \n") == "a\nb"


def test_nfc_normalization() -> None:
    decomposed = unicodedata.normalize("NFD", "café")
    assert decomposed != "café"
    assert normalize_text(decomposed) == "café"


def test_derived_blocks_removed() -> None:
    text = "keep\n<!-- derived -->\ngenerated\n<!-- end derived -->\nalso keep\n"
    assert normalize_text(text) == "keep\nalso keep"


def test_canonical_json_sorted_compact_utf8() -> None:
    assert canonical_json({"b": 1, "a": "é"}) == '{"a":"é","b":1}'.encode()
    assert sha256_bytes(b"x").startswith("sha256:")
    assert re.fullmatch(r"sha256:[0-9a-f]{64}", sha256_bytes(b"x"))


def test_file_digest_binary_uses_raw_bytes(tmp_path: Path) -> None:
    binary = tmp_path / "b.bin"
    binary.write_bytes(b"\xff\xfe\x00\r\n")
    assert file_digest(binary) == sha256_bytes(b"\xff\xfe\x00\r\n")
    text = tmp_path / "t.txt"
    text.write_bytes(b"line \r\n")
    assert file_digest(text) == sha256_text("line")


def test_find_root_prefers_iaso_dir(tmp_path: Path) -> None:
    (tmp_path / ".git").mkdir()
    (tmp_path / ".git" / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
    inner = tmp_path / "pkg"
    (inner / ".iaso").mkdir(parents=True)
    deep = inner / "a" / "b"
    deep.mkdir(parents=True)
    assert find_root(deep) == inner.resolve()
    other = tmp_path / "other" / "x"
    other.mkdir(parents=True)
    assert find_root(other) == tmp_path.resolve()



def test_a_folder_with_a_sessions_leftovers_alone_is_no_repository(tmp_path: Path) -> None:
    """report-3074fcc7: a stray /tmp/.iaso/session made every folder below /tmp part of it."""
    work = tmp_path / "x"
    work.mkdir()
    (tmp_path / ".iaso" / "session" / "s1").mkdir(parents=True)
    assert find_root(work) == work.resolve()
    # a session opened there also leaves a log and a cache: `iaso init` refused in each new
    # project below, and other commands wrote to the folder above
    (tmp_path / ".iaso" / "log" / "mod-hello").mkdir(parents=True)
    (tmp_path / ".iaso" / "cache").mkdir()
    assert find_root(work) == work.resolve()
    (tmp_path / ".iaso" / "requirements").mkdir()
    assert find_root(work) == tmp_path.resolve()


def test_an_empty_git_folder_makes_no_repository(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Codex leaves an empty .git in a folder its sandbox may write (2027-01-02): iaso took /tmp
    for the repository of each folder below it, wrote there, and set nothing up in the folder."""
    (tmp_path / ".git").mkdir()
    work = tmp_path / "work"
    (work / ".git").mkdir(parents=True)
    below = work / "x"
    below.mkdir()
    assert find_root(below) == below.resolve()
    assert gitfiles.common_dir(work) is None and IasoPaths(work).owner_store() is None
    monkeypatch.chdir(below)
    cli.main(["brief"])
    assert not (tmp_path / ".iaso").exists() and not (work / ".iaso").exists()
    monkeypatch.chdir(work)
    assert cli.main(["init"]) == 0 and (work / ".iaso" / "config.yaml").is_file()
    (work / ".git").rmdir()                         # a work copy's .git is a file
    (work / ".git").write_text("gitdir: /elsewhere\n", encoding="utf-8")
    assert is_checkout(work)


def test_config_yaml_overrides_and_cache(tmp_path: Path) -> None:
    (tmp_path / ".iaso").mkdir()
    (tmp_path / ".iaso" / "config.yaml").write_text(
        "verify:\n  turn_budget_s: 5\n  infra_globs: [uv.lock, x.py]\n", encoding="utf-8")
    config = load_config(tmp_path)
    assert config.verify.turn_budget_s == 5
    assert config.verify.infra_globs == ("uv.lock", "x.py")
    assert config.verify.sample_size == 10
    assert (tmp_path / ".iaso" / "cache" / "config.json").exists()
    assert load_config(tmp_path) == config


def test_paths_attributes(tmp_path: Path) -> None:
    paths = IasoPaths(tmp_path)
    assert paths.log_events == tmp_path / ".iaso" / "log" / "events.jsonl"
    assert paths.prompts == tmp_path / ".iaso" / "session" / "prompts.jsonl"
    assert paths.session_dir("s1") == tmp_path / ".iaso" / "session" / "s1"
    for name in ("iaso", "config", "claims", "log_evidence", "cache", "session",
                 "test_map_txt", "test_map_json", "index_cache", "hash_cache",
                 "evidence_index", "env_identity", "lock", "status", "stated",
                 "escalations", "errors"):
        assert isinstance(getattr(paths, name), Path)


def test_dataclasses_are_frozen() -> None:
    pin = Pin("sha256:a", "sha256:b")
    with pytest.raises(dataclasses.FrozenInstanceError):
        pin.source = "x"  # type: ignore[misc]
    link = Link(source="SR-001", index=2, kind="derives_from", target=Target(record="INT-001"))
    assert link.id == "SR-001#2"
    record = Record(id="SR-001", kind="requirement", title="t", path="p", fields={}, body="",
                    links=())
    with pytest.raises(dataclasses.FrozenInstanceError):
        record.title = "x"  # type: ignore[misc]


def test_text_terms_and_overlap() -> None:
    assert terms("The Links pin both ends") == frozenset({"links", "pin", "both", "ends"})
    assert overlap(frozenset(), frozenset({"a"})) == 0
    assert overlap(frozenset({"links", "pin"}), frozenset({"links", "pin", "ends", "both"})) == 1
    assert "instead" in CHANGE_WORDS


def test_unknown_command_exits_2(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["no-such-command"]) == 2
    assert "unknown command" in capsys.readouterr().err


def test_missing_module_reports_not_available(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setitem(cli.ROUTES, "ghost", "iaso.no_such_lane.cli")
    assert cli.main(["ghost"]) == 2
    assert "iaso: 'ghost' is not available in this build" in capsys.readouterr().err


def test_every_route_names_a_module_path() -> None:
    expected = {"init", "new", "show", "link", "repin", "validate", "check", "status", "drift",
                "debug",   # SR-220, SR-325: the debug workflow
                # SR-148, SR-149: `iaso unlink`, `iaso relink`
                "unlink", "relink",
                "brief", "explain", "why", "tests", "map",
                # SR-210: refused as gone, still routed so they say so
                "approve", "confirm", "relay", "revoke",
                "verify", "impact", "hook", "hooks", "install", "statusline", "trailers",
                "claims", "fidelity", "judge", "judgment",
                # sub-projects 2 to 5 (next-plan 3.2 item 4)
                "capture", "intent", "example", "decide", "escalate", "spec",
                "config", "clarify", "merge-check", "hosts", "turn", "resolve",
                "review", "align",
                # sub-project 6 (sp6 plan 3.2 item 5)
                "log", "merge-fix", "ids", "merge-driver", "conflict", "conflicts",
                "inflight",
                # SR-127: a requirement's proof plan and evidence
                "proof",
                # SR-386: the one-heavy-job lock and the landing queue
                "heavy", "landing",
                # SR-721: `iaso computers`, whose signed verdicts count here
                "computers",
                "replace",   # SR-724: an earlier rule, in one step
                # sub-project 8 (understanding layer, phase C stubs)
                "understand",
                # INT-090: `iaso study add|list|candidates|mark`
                "study",
                # sub-project 7 PLUGIN: `iaso plugin ignore|unignore|migrate`
                "plugin",
                # sp7 slice 4: the panel's own commands (not advertised in --help)
                "mod",
                # SR-118: `iaso quotes recover`
                "quotes",
                # SR-176: the browser issue workspace, `iaso ui`
                "ui",
                # INT-105: `iaso evaluate`, the benchmark
                "evaluate",
                # SR-362: `iaso question reword`
                "question",
                # SR-374: `iaso context <condition>`, the full picture of one condition
                "context",
                # SR-390: `iaso loops`, every loop of the project
                "loops",
                # SR-467: `iaso models`, which model ran each job
                "models",
                # SR-532: `iaso workcopy`, the one command that makes a work copy
                "workcopy",
                # SR-646: `iaso ideas`, the ledger of draft ideas
                "ideas",
                    # SR-664: `iaso overview`, where the project stands
                    "overview",
                    # SR-706: `iaso levels`, how hard each check bites here
                    "levels"}
    assert set(cli.ROUTES) == expected
    for module in cli.ROUTES.values():
        assert re.fullmatch(r"iaso(\.[a-z_]+)+", module)


def test_help_lists_commands(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["--help"]) == 0
    out = capsys.readouterr().out
    assert "usage: iaso" in out
    assert "validate" in out


@pytest.mark.sr("SR-202")
def test_help_lists_context_as_the_agents_command_not_an_owner_view() -> None:
    """SR-374: `iaso context` is the agent's, never shown to the owner as an owner view."""
    owner = cli._HELP.split("owner views")[1].split("\n\n")[0]
    assert "context" not in owner
    assert "  context " in cli._HELP.split("agent views")[1]


def test_entry_point_imports_stay_light() -> None:
    import subprocess

    code = ("import sys; from iaso import cli; "
            "print(json.dumps(sorted(m for m in ('yaml','argparse','subprocess','ast') "
            "if m in sys.modules)))")
    out = subprocess.run([sys.executable, "-c", "import json; " + code], capture_output=True,
                         text=True, check=True).stdout
    assert json.loads(out) == []


def test_iasos_own_home_is_never_taken_for_a_repository(tmp_path: Path) -> None:
    """~/.iaso holds the plugin's environments (env/, current.json): a folder under the
    user's home walks past it, even when records were once written there by mistake."""
    from iaso.paths import holds_records

    home = tmp_path / "home"
    (home / ".iaso" / "env").mkdir(parents=True)
    (home / ".iaso" / "requirements").mkdir()             # left there by an earlier mistake
    (home / ".iaso" / "config.yaml").write_text("{}\n", encoding="utf-8")
    work = home / "scratch" / "x"
    work.mkdir(parents=True)
    assert holds_records(home) is False
    assert find_root(work) == work.resolve()
    (work / ".iaso").mkdir()                              # a repository's own records count
    assert holds_records(work) is True and find_root(work) == work.resolve()
