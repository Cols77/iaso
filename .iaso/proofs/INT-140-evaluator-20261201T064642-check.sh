#!/bin/sh
# SR-450: run the owner-quote tests, the one-scan test, and time the owner-quote check
# against the old per-decision flattening on this repository's decisions.
# Run from the repository on main, where the prompt logs (the owner's texts) exist.
ROOT=$(git rev-parse --show-toplevel) || exit 1
cd "$ROOT" || exit 1
pytest tests/understand/test_owner_quoted.py tests/understand/test_round_approval.py -q -p no:cacheprovider || exit 1
python3 - "$ROOT" <<'EOF'
import sys, time
from pathlib import Path
sys.path.insert(0, str(Path(sys.argv[1]) / "src"))
from iaso.api import open_core
from iaso.understand import premise, recover
core = open_core(Path(sys.argv[1]))
decs = [r for r in core.index().values() if r.kind == "decision"]
said = premise.owner_words(core)
print("decisions", len(decs), "owner texts", len(said))
if not said:
    sys.exit("no owner texts in this checkout: the prompt logs are not here")
t = time.perf_counter(); new = [r.id for r in decs if premise.owner_quoted(r, said)]; tn = time.perf_counter() - t
def old(rec):
    parts = recover.quote_parts(rec) or [str(rec.fields.get("chosen") or "")]
    return all(any(recover.holds(x, p) for x, _ in said) for p in parts)
t = time.perf_counter(); o = [r.id for r in decs if old(r)]; to = time.perf_counter() - t
print(f"new {tn:.2f}s old {to:.2f}s quoted new {len(new)} old {len(o)} same {new == o}")
EOF
