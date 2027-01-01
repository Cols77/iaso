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
])
def test_interpreter_heredoc_naming_the_log_or_owner_store_is_refused(command):
    assert _refused(command), command


@pytest.mark.parametrize("command", [
    "git commit -F - <<'EOF'\nExplain why .iaso/log is guarded\nEOF",
    "cat > notes.txt <<'EOF'\nthe log lives in .iaso/log/\nEOF",
    "python - <<'EOF'\n# not .iaso/log: only the readme is read\nprint(open('README.md').read())\nEOF",
])
def test_heredoc_that_is_data_or_only_mentions_the_path_stays_allowed(command):
    assert not _refused(command), command
