import traceback
from pathlib import Path
from plumb.api import open_core
from plumb.understand import judge
core = open_core(Path("."))
ids = [i for i, r in core.index().items() if r.kind in judge.KINDS_JUDGED]
print(len(ids))
bad = 0
for i in ids:
    try:
        judge.entries_for(core, [i])
    except Exception:
        bad += 1
        print(i)
        traceback.print_exc(limit=-3)
        if bad > 2:
            break
