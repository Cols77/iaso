"""The smoke's independent check (never copied into the contestant's container): the discount
rule at and around its boundary, run on a tree from a tar. Writes reward.txt (1.0 only when
every case passes) and the case lines score.py reads.

    python3 bench/hermes/smoke/check.py ROUND TAR OUT
"""

from __future__ import annotations

import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

CASES = [(100, 90.0), (99.99, 99.99), (100.01, 90.01), (200, 180.0), (0, 0), (50, 50)]
PROGRAM = ("import json, sys; sys.path.insert(0, sys.argv[1]); from discount import discount; "
           "print(json.dumps([discount(t) for t in json.loads(sys.argv[2])]))")


def main(_round: str, tar: str, out: str) -> int:
    target = Path(out)
    target.mkdir()
    with tempfile.TemporaryDirectory() as tmp:
        with tarfile.open(tar) as t:
            t.extractall(tmp, filter="data")
        import json

        got = subprocess.run([sys.executable, "-c", PROGRAM, tmp,
                              json.dumps([c[0] for c in CASES])],
                             capture_output=True, text=True, timeout=60, check=False)
    try:
        values = json.loads(got.stdout)
    except ValueError:
        values = [None] * len(CASES)
    lines = []
    ok = 0
    for (total, want), have in zip(CASES, values, strict=True):
        passed = have is not None and abs(float(have) - want) < 1e-9
        ok += passed
        lines.append(f"{'PASS' if passed else 'FAIL'}: discount({total}) = {have!r}, want {want}")
    lines.append(f"CASE_SUMMARY_BY_TYPE case_type=boundary total_cases={len(CASES)} "
                 f"success_count={ok} fail_count={len(CASES) - ok}")
    (target / "stdout.log").write_text("\n".join(lines) + "\n" + got.stderr[-2000:])
    (target / "reward.txt").write_text("1.0\n" if ok == len(CASES) else "0\n")
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(*sys.argv[1:4]))
