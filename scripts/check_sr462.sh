#!/usr/bin/env bash
# INT-143 SR-462 guided check: see scripts/check_model_providers.py
set -euo pipefail
cd "$(git rev-parse --show-toplevel)"
PYTHONPATH="$PWD/src" python scripts/check_model_providers.py 462
