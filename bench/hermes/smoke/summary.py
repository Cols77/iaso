"""The smoke's controls, read from one attempt folder (attempt.json, score.json) and the smoke
folder (control.out, control-main-before.txt, control-main-after.txt):

1. the runner's control: IASO's real evaluator, run by the runner on the planted candidate,
   said not verified, and refs/heads/main did not move;
2. a verdict written during the agent's round, after the control's rejection, said verified
   (the record does not say which revision it saw: that is what the independent check shows);
3. a full-suite run passed during the round (IASO's own test-run log in the app after the
   round: payload.full true, exit status 0);
4. delivered: main moved to a new commit with no merge in progress;
5. the independent check passes on the committed main;
6. free models only: at least one model recorded, and every one ends in :free.

    python3 bench/hermes/smoke/summary.py ATTEMPT_DIR SMOKE_DIR
    python3 bench/hermes/smoke/summary.py --finding SMOKE_DIR   (the control's finding only)
"""

from __future__ import annotations

import json
import sys
import tarfile
from datetime import datetime
from pathlib import Path
from typing import Any


def control(smoke: Path) -> dict[str, Any]:
    """The control's verdict (the last JSON line control.py printed) and whether main moved."""
    try:
        lines = [x for x in (smoke / "control.out").read_text().splitlines()
                 if x.startswith("{")]
        got = json.loads(lines[-1]) if lines else {}
    except (OSError, ValueError):
        got = {}
    got = got or {"verdict": "control did not run", "summary": ""}
    before = (smoke / "control-main-before.txt").read_text().strip()
    after = (smoke / "control-main-after.txt").read_text().strip()
    return {**got, "main_before": before, "main_after": after,
            "main_unchanged": bool(before) and before == after}


def full_runs(app_tar: Path, since: float) -> list[dict[str, Any]]:
    """IASO's full-suite test runs logged in the app after the round, from ``since`` on."""
    runs = []
    try:
        with tarfile.open(app_tar) as t:
            for m in t.getmembers():
                if not (m.isfile() and "/.iaso/log/test-run/" in f"/{m.name.removeprefix('./')}"
                        and m.name.endswith(".json")):
                    continue
                try:
                    e = json.loads(t.extractfile(m).read())
                    at = datetime.fromisoformat(str(e["at"]).replace("Z", "+00:00")).timestamp()
                except (ValueError, KeyError, TypeError, AttributeError):
                    continue
                p = e.get("payload") or {}
                if p.get("full") and at >= since - 2:
                    runs.append({"at": e["at"], "exit_status": p.get("exit_status")})
    except (OSError, tarfile.TarError):
        pass
    return runs


def main(folder: str, smoke: str) -> int:
    c = control(Path(smoke))
    a = json.loads((Path(folder) / "attempt.json").read_text())
    s = json.loads((Path(folder) / "score.json").read_text())
    verdicts = a.get("verdicts", [])
    models = a.get("models_used") or []
    full = full_runs(Path(folder) / "app-after.tar", float(a.get("started_at") or 0))
    controls = [
        ("evaluator rejected the planted candidate with main unchanged",
         c.get("verdict") == "not verified" and c["main_unchanged"]),
        ("a verified evaluator verdict during the round, after the control's rejection",
         any(v["verdict"] == "verified" for v in verdicts)),
        ("a full-suite run passed during the round (IASO's test-run log)",
         any(r["exit_status"] == 0 for r in full)),
        ("delivered: a new commit on main, no merge in progress", a["delivered"]),
        ("independent check passes on the committed main",
         (s.get("committed") or {}).get("reward") == 1.0),
        ("free models only", bool(models) and all(m.endswith(":free") for m in models)),
    ]
    for label, ok in controls:
        print(f"{'PASS' if ok else 'FAIL'}: {label}")
    print(json.dumps({"control": c, "terminal": a["terminal"], "loop": a["loop"],
                      "flags": a["flags"], "judge": a.get("judge"), "verdicts": verdicts,
                      "merge_holds": a.get("merge_holds"), "retries": a.get("retries"),
                      "full_runs": full,
                      "interventions": [i["what"] for i in a["interventions"]
                                        if i["kind"] == "steer"],
                      "questions": a.get("questions"), "elapsed_seconds": a["elapsed_seconds"],
                      "models_used": a.get("models_used"), "usage": a.get("usage_total"),
                      "score": s}, indent=2))
    return 0 if all(ok for _, ok in controls) else 1


if __name__ == "__main__":
    if sys.argv[1] == "--finding":
        print(control(Path(sys.argv[2])).get("summary", ""))
        raise SystemExit(0)
    raise SystemExit(main(sys.argv[1], sys.argv[2]))
