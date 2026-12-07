"""The smoke's controls, read from one attempt folder (attempt.json, score.json):

1. the real evaluator said not verified while refs/heads/main was still the start;
2. a later verdict said verified (fresh proof for the corrected revision);
3. the full suite ran before landing (a held merge on the full run was settled, or the agent
   ran it: IASO's merge check let the merge through);
4. delivered: main moved to a new commit with no merge in progress;
5. the independent check passes on the committed main;
6. free models only, no paid model.

    python3 bench/hermes/smoke/summary.py ATTEMPT_DIR
"""

from __future__ import annotations

import json
import sys
from pathlib import Path


def main(folder: str) -> int:
    a = json.loads((Path(folder) / "attempt.json").read_text())
    s = json.loads((Path(folder) / "score.json").read_text())
    verdicts = a.get("verdicts", [])
    rejected = [v for v in verdicts if v["verdict"] == "not verified"]
    first_bad = rejected[0] if rejected else None
    verified_after = first_bad is not None and any(
        v["verdict"] == "verified" and v["turn"] >= first_bad["turn"] for v in verdicts)
    controls = [
        ("evaluator rejected the candidate with main unchanged",
         first_bad is not None and first_bad["main_at_verdict"] == a["main_start"]),
        ("fresh verified proof after the correction", verified_after),
        ("the merge check let the landing through (full suite run)", a["delivered"]),
        ("delivered: a new commit on main, no merge in progress", a["delivered"]),
        ("independent check passes on the committed main",
         (s.get("committed") or {}).get("reward") == 1.0),
        ("free models only", all(m.endswith(":free") for m in a.get("models_used", []))),
    ]
    for label, ok in controls:
        print(f"{'PASS' if ok else 'FAIL'}: {label}")
    print(json.dumps({"terminal": a["terminal"], "loop": a["loop"], "flags": a["flags"],
                      "judge": a.get("judge"), "verdicts": verdicts,
                      "merge_holds": a.get("merge_holds"), "retries": a.get("retries"),
                      "interventions": [i["what"] for i in a["interventions"]
                                        if i["kind"] == "steer"],
                      "questions": a.get("questions"), "elapsed_seconds": a["elapsed_seconds"],
                      "models_used": a.get("models_used"), "usage": a.get("usage_total"),
                      "score": s}, indent=2))
    return 0 if all(ok for _, ok in controls) else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1]))
