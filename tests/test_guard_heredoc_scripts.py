"""report-12cd6e6f: a script handed to an interpreter as a here-document is part of the command."""

import pytest

from iaso import guard

LOG_WRITE = "open('.iaso/log/entries.jsonl', 'a').write('x')"


def _refused(command: str) -> bool:
    return guard.denied("Bash", {"command": command}) is not None


@pytest.mark.parametrize("command", [
    f"python - <<'EOF'\n{LOG_WRITE}\nEOF",
    f"python3 <<EOF\n{LOG_WRITE}\nEOF",
    "bash <<'EOF'\necho x >> .iaso/log/entries.jsonl\nEOF",
    "sh <<'EOF'\necho x >> .iaso/log/entries.jsonl\nEOF",
    "python - <<'EOF'\nopen('/tmp/x/iaso-owner/words', 'a').write('x')\nEOF",
    *(f"{opener} <<'EOF'\necho x >> .iaso/log/entries.jsonl\nEOF" for opener in (
        "bash -euo pipefail", "bash -eo pipefail", "bash +o posix", "if true; then bash",
        "for f in a; do bash", "while ! bash")),
    *(f"{opener} <<'EOF'\n{LOG_WRITE}\nEOF" for opener in (
        "if ! python3 -", "uv run --with pytest python -", "uv run --project . python -",
        "iaso heavy -- python -", "uv run iaso heavy -- python -", "sudo -u bob python3",
        "uv run --python python3 python -")),
])
def test_interpreter_heredoc_naming_the_log_or_owner_store_is_refused(command):
    assert _refused(command), command


@pytest.mark.parametrize("command", [
    "git commit -F - <<'EOF'\nExplain why .iaso/log is guarded\nEOF",
    "cat > notes.txt <<'EOF'\nthe log lives in .iaso/log/\nEOF",
    "python - <<'EOF'\n# not .iaso/log: only the readme is read\n"
    "print(open('README.md').read())\nEOF",
    "uv run --with pytest pytest -q - <<'EOF'\n.iaso/log\nEOF",
    "if true; then cat > notes.txt <<'EOF'\n.iaso/log/\nEOF\nfi",
    "bash -euo pipefail build.sh <<'EOF'\n.iaso/log/\nEOF",
    "iaso capture --file - <<'EOF'\n.iaso/log/\nEOF",
])
def test_heredoc_that_is_data_or_only_mentions_the_path_stays_allowed(command):
    assert not _refused(command), command


def test_the_refusal_names_the_edit_tool():
    said = guard.denied("Bash", {"command": f"python - <<'EOF'\n{LOG_WRITE}\nEOF"})
    assert "edit or write tool" in said
