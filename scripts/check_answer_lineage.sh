#!/usr/bin/env bash
set -euo pipefail

cd "$(git rev-parse --show-toplevel)"
common_git_dir=$(git rev-parse --path-format=absolute --git-common-dir)
proof_python=${IASO_PROOF_PYTHON:-"${common_git_dir%/*}/.venv/bin/python"}
if [[ ! -x "$proof_python" ]]; then
    proof_python=python3
fi

git merge-base --is-ancestor 864b5a73d HEAD
export PYTHONPATH="$PWD/src:$PWD/tests${PYTHONPATH:+:$PYTHONPATH}"
"$proof_python" -m pytest -p conftest -o addopts= -q docs/fixtures/check_answer_lineage_baseline.py
tests=(
    tests/understand/test_answer_lineage.py
    tests/understand/test_answer_reaches_its_decision.py
    tests/understand/test_auto_model.py
    tests/understand/test_judge_cascade.py
    tests/understand/test_question_withdrawal.py
    tests/understand/test_clarify_job.py
    tests/understand/test_read_typed_judge_answer.py
    tests/host/test_agent_questions.py
    tests/host/test_answer_rejudge.py
    tests/host/test_question_answer.py
    tests/hosts/test_codex.py
    tests/hosts/test_hermes.py
    tests/core/test_explain.py
    tests/ids/test_collisions.py
)
"$proof_python" -m pytest -o addopts= -q "${tests[@]}"
