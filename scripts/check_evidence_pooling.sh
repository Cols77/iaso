#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."

.venv/bin/python scripts/evaluate_evidence_pooling.py --check-only
exec .venv/bin/python scripts/evaluate_evidence_pooling.py --host codex --model gpt-6.2-sol
