"""SR-273: the claude command is found where its installer put it when PATH lacks it (a
session opened in a new terminal window carries the desktop's PATH)."""

from pathlib import Path

from understand.providers_helpers import write_command

from iaso import paths


def _install(folder: Path) -> Path:
    folder.mkdir(parents=True)
    return write_command(folder / "claude", "")


def test_found_on_path_first(tmp_path, monkeypatch):
    on_path = _install(tmp_path / "bin")
    monkeypatch.setattr(paths, "CLAUDE_DIRS", (str(tmp_path / "npm"),))
    _install(tmp_path / "npm")
    assert Path(paths.claude_command(str(tmp_path / "bin"))).samefile(on_path)


def test_installer_folder_when_path_lacks_it(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "CLAUDE_DIRS", (str(tmp_path / "missing"), str(tmp_path / "npm")))
    installed = _install(tmp_path / "npm")
    assert Path(paths.claude_command(str(tmp_path / "empty"))).samefile(installed)
    monkeypatch.setattr(paths, "CLAUDE_DIRS", ())
    assert paths.claude_command(str(tmp_path / "empty")) is None
