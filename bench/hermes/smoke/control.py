"""The smoke's evaluator control (SR-489), run by the runner inside the container with IASO's
own Python, before the agent starts: IASO's real proof evaluator (``proofcheck.evaluate``, the
function `iaso evaluate proof` runs for each intent, here through Hermes on a free model) checks
the planted candidate against the rule. Nothing is recorded in IASO: no verdict, no evidence, no
pick (the owner's pick stays theirs, made in the round's opening request). It prints one JSON
line: the verdict, what the evaluator checked and saw.

    /opt/iaso/bin/python control.py TREE SPEC_FILE MODEL
"""

from __future__ import annotations

import json
import sys
from pathlib import Path


def main(tree: str, spec_file: str, model: str) -> int:
    from iaso.evaluate import proofcheck

    spec = Path(spec_file).read_text(encoding="utf-8").strip()
    subject = (f"Requirement: {spec}\n"
               "Examples: given an order of exactly 100, when discount runs, then it returns "
               "90.0; given 99.99, it returns 99.99; given 150, it returns 135.0.\n"
               "Proof: call discount with totals at and around 100 and compare each result "
               "with the rule.")
    v = proofcheck.evaluate(Path(tree), "control", subject, model=model, minutes=20,
                            host="hermes")
    print(json.dumps({"verdict": v.verdict, "summary": v.summary,
                      "checked": getattr(v, "checked", "")}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(*sys.argv[1:4]))
